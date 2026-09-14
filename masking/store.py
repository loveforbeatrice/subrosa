from __future__ import annotations

import csv
import json
import random
import re
import sqlite3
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


@contextmanager
def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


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
    with _connect() as conn:
        row = conn.execute(
            "SELECT token FROM mappings WHERE entity_type = ? AND original_value = ?",
            (entity_type, original_value),
        ).fetchone()
        if row:
            return row["token"]

        token = _generate_token(conn, entity_type)
        conn.execute(
            "INSERT INTO mappings (token, entity_type, original_value, created_at) VALUES (?, ?, ?, ?)",
            (token, entity_type, original_value, datetime.utcnow().isoformat()),
        )
        return token


def get_original(token: str) -> str | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT original_value FROM mappings WHERE token = ?", (token,)
        ).fetchone()
        return row["original_value"] if row else None


def unmask_text(text: str) -> str:
    def _replace(match: re.Match) -> str:
        original = get_original(match.group(0))
        return original if original is not None else match.group(0)

    return TOKEN_RE.sub(_replace, text)


def list_all() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT token, entity_type, original_value, created_at FROM mappings ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def delete_token(token: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM mappings WHERE token = ?", (token,))
        return cursor.rowcount > 0


def clear_all():
    with _connect() as conn:
        conn.execute("DELETE FROM mappings")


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
