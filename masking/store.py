from __future__ import annotations

import csv
import json
import random
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "lookup.db"

# Token biçimi: msk-<tip>-<sayı>, ör. msk-ip-1023845
#
# Tip parçası yapay zekânın metni anlamasını sağlar: aksi hâlde bir cümledeki IP,
# e-posta ve telefon birbirinden ayırt edilemeyen opak dizgelere dönüşür ve model
# neyin ne olduğunu kaybeder.
#
# Tip parçası isteğe bağlı olarak eşleşir; böylece bu değişiklikten önce üretilmiş
# msk-1023845 biçimindeki token'lar da çözülmeye devam eder.
TOKEN_RE = re.compile(r"msk-(?:[a-z0-9_]+-)?\d{7,10}")

# Uzun ve teknik entity adları yerine kısa, okunur karşılıklar.
_TYPE_SLUGS = {
    "CREDIT_CARD": "card",
    "CRYPTO": "crypto",
    "EMAIL_ADDRESS": "mail",
    "IBAN_CODE": "iban",
    "IP_ADDRESS": "ip",
    "LOCATION": "loc",
    "ORGANIZATION": "org",
    "PERSON": "person",
    "PHONE_NUMBER": "tel",
    "URL": "url",
    "RECORD_ID": "id",
    "DESCRIPTION": "desc",
}


def type_slug(entity_type: str) -> str:
    """Entity adını token içinde kullanılabilecek kısa bir etikete çevirir."""
    if entity_type in _TYPE_SLUGS:
        return _TYPE_SLUGS[entity_type]
    slug = re.sub(r"[^a-z0-9]+", "_", (entity_type or "").lower()).strip("_")
    return slug[:16] or "data"


_local = threading.local()

# Aynı değer her zaman aynı token'ı aldığı için eşleşmeler süreç içinde
# önbelleklenebilir. Tabloyu değiştiren işlemler önbelleği boşaltır.
_token_cache: dict[tuple[str, str], str] = {}
_original_cache: dict[str, str] = {}

# SQLite'ın tek sorgudaki parametre sınırı; IN (...) listeleri bu boyutta bölünür.
_MAX_PARAMS = 500


def _connection() -> sqlite3.Connection:
    """İş parçacığı başına bir kez açılan, açık kalan bağlantı.

    Her token için yeni bağlantı açmak 1800 değerli bir dökümde maskelemenin
    1.1 saniyesini yalnızca bağlantı kurmaya harcıyordu. sqlite3 bağlantıları
    iş parçacıkları arasında paylaşılamadığı için bağlantı thread-local tutulur.
    """
    conn = getattr(_local, "conn", None)
    # DB_PATH modül düzeyinde değiştirilebiliyor (testler başka bir kasaya
    # yöneltiyor); bağlantı hangi dosyaya açıldığıyla birlikte saklanır ki yol
    # değiştiğinde eski dosyaya yazmaya devam etmesin.
    if conn is not None and getattr(_local, "path", None) == DB_PATH:
        return conn

    if conn is not None:
        conn.close()
        _clear_caches()

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    # WAL okuma ile yazmanın birbirini kilitlemesini önler (arayüz ile CLI aynı
    # kasaya bakabilir); NORMAL her commit'te disk senkronunu beklemez.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    _local.conn, _local.path = conn, DB_PATH
    return conn


@contextmanager
def _connect():
    conn = _connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mappings (
                token TEXT PRIMARY KEY,
                entity_type TEXT NOT NULL,
                original_value TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(entity_type, original_value)
            )
            """
        )


def _generate_token(conn, entity_type: str) -> str:
    slug = type_slug(entity_type)
    while True:
        candidate = f"msk-{slug}-{random.randint(10_000_00, 99_999_99)}"
        exists = conn.execute(
            "SELECT 1 FROM mappings WHERE token = ?", (candidate,)
        ).fetchone()
        if not exists:
            return candidate


def get_or_create_token(entity_type: str, original_value: str) -> str:
    key = (entity_type, original_value)
    cached = _token_cache.get(key)
    if cached is not None:
        return cached

    with _connect() as conn:
        row = conn.execute(
            "SELECT token FROM mappings WHERE entity_type = ? AND original_value = ?", key
        ).fetchone()
        if row is None:
            # INSERT OR IGNORE + yeniden okuma: iki iş parçacığı aynı değeri aynı anda
            # maskelerse ikincisi hata almak yerine birincinin token'ını kullanır.
            conn.execute(
                "INSERT OR IGNORE INTO mappings (token, entity_type, original_value, created_at)"
                " VALUES (?, ?, ?, ?)",
                (_generate_token(conn, entity_type), entity_type, original_value,
                 datetime.utcnow().isoformat()),
            )
            row = conn.execute(
                "SELECT token FROM mappings WHERE entity_type = ? AND original_value = ?", key
            ).fetchone()

    token = row["token"]
    _token_cache[key] = token
    _original_cache[token] = original_value
    return token


def get_original(token: str) -> str | None:
    if token in _original_cache:
        return _original_cache[token]

    with _connect() as conn:
        row = conn.execute(
            "SELECT original_value FROM mappings WHERE token = ?", (token,)
        ).fetchone()
    if row is None:
        return None

    _original_cache[token] = row["original_value"]
    return row["original_value"]


def unmask_text(text: str) -> str:
    """Metindeki tüm token'ları tek seferde çözer.

    Token başına ayrı sorgu, uzun bir AI cevabında yüzlerce gidiş-dönüş demekti.
    """
    tokens = set(TOKEN_RE.findall(text))
    missing = [t for t in tokens if t not in _original_cache]

    if missing:
        with _connect() as conn:
            for start in range(0, len(missing), _MAX_PARAMS):
                batch = missing[start : start + _MAX_PARAMS]
                placeholders = ",".join("?" * len(batch))
                for row in conn.execute(
                    f"SELECT token, original_value FROM mappings WHERE token IN ({placeholders})",
                    batch,
                ):
                    _original_cache[row["token"]] = row["original_value"]

    return TOKEN_RE.sub(lambda m: _original_cache.get(m.group(0), m.group(0)), text)


def list_all() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT token, entity_type, original_value, created_at FROM mappings ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def _clear_caches() -> None:
    _token_cache.clear()
    _original_cache.clear()


def delete_token(token: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM mappings WHERE token = ?", (token,))
        deleted = cursor.rowcount > 0
    _clear_caches()
    return deleted


def clear_all():
    with _connect() as conn:
        conn.execute("DELETE FROM mappings")
    _clear_caches()


def export_csv(path: str):
    rows = list_all()
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["token", "entity_type", "original_value", "created_at"])
        writer.writeheader()
        writer.writerows(rows)


def export_json(path: str):
    rows = list_all()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)


init_db()
