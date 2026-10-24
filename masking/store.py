from __future__ import annotations

import csv
import json
import random
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from masking import semantics

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "lookup.db"

# Token biçimi: msk-<tip>-<sayı>, ör. msk-ip-1023845
#
# Tip parçası yapay zekânın metni anlamasını sağlar: aksi hâlde bir cümledeki IP,
# e-posta ve telefon birbirinden ayırt edilemeyen opak dizgelere dönüşür ve model
# neyin ne olduğunu kaybeder.
#
# Gruplanan tiplerde (bkz. semantics) token bir aile gövdesi ve üye numarası
# taşır: msk-cust-4821930-2. Aynı gövdeyi paylaşan token'lar aynı köke aittir.
#
# Tip parçası isteğe bağlı olarak eşleşir; böylece bu değişiklikten önce üretilmiş
# msk-1023845 biçimindeki token'lar da çözülmeye devam eder.
TOKEN_RE = re.compile(r"msk-(?:[a-z0-9_]+-)?\d{7,10}(?:-\d{1,6})?")
# Aynı desen, gövde ve üye numarası ayrı yakalanmış hâlde (findall'ın dönüşü
# değişmesin diye TOKEN_RE grupsuz kalıyor).
_TOKEN_PARTS = re.compile(r"(?P<base>msk-(?:[a-z0-9_]+-)?\d{7,10})(?P<member>-\d{1,6})?")


def type_slug(entity_type: str) -> str:
    """Entity adını token içinde kullanılabilecek kısa bir etikete çevirir."""
    return semantics.type_config(entity_type)["slug"]


_local = threading.local()

# Aynı değer her zaman aynı token'ı aldığı için eşleşmeler süreç içinde
# önbelleklenebilir. Tabloyu değiştiren işlemler önbelleği boşaltır.
_token_cache: dict[tuple[str, str], str] = {}
_original_cache: dict[str, str] = {}
# shortcut: sınıra gelince önbellek topluca boşaltılır (LRU değil); çok uzun
# süre açık kalan ve milyonlarca farklı değer gören bir süreçte gerekirse LRU'ya geçilir.
_CACHE_LIMIT = 2_000_000

# SQLite'ın tek sorgudaki parametre sınırı; IN (...) listeleri bu boyutta bölünür.
_MAX_PARAMS = 500

# TOKEN_RE üye numarasını en çok 6 hane okur; dolan aile yeni bir gövdeyle sürer.
_MAX_MEMBERS = 999_999

# folded: original_value'nun Türkçe katlanmış kopyası; arama her satırda Python
# çağırmasın diye yazarken bir kez hesaplanır.
_MAPPINGS = """
CREATE TABLE IF NOT EXISTS mappings (
    token TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    original_value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    family TEXT,
    folded TEXT,
    UNIQUE(entity_type, original_value)
)"""
# Bir aile anahtarının birden çok gövdesi olabilir (bkz. _MAX_MEMBERS); bu yüzden
# (entity_type, family_key) benzersiz değil.
_FAMILIES = """
CREATE TABLE IF NOT EXISTS families (
    stem TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    family_key TEXT NOT NULL,
    members INTEGER NOT NULL DEFAULT 0
)"""
# generation: silme ve temizlemede artar; diğer süreçler önbelleklerini buna göre atar.
_META = "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL)"
_SCHEMA_VERSION = 1
_BACKFILL_ROWS = 50_000


def _ensure_schema(conn: sqlite3.Connection) -> None:
    if conn.execute("PRAGMA user_version").fetchone()[0] >= _SCHEMA_VERSION:
        return
    # Denetim ile ALTER aynı yazma kilidi altında: eski bir kasayı iki bağlantı aynı
    # anda ilk kez açarsa ikincisi sütunu yeniden eklemeye kalkmasın.
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] >= _SCHEMA_VERSION:
            conn.commit()
            return
        for statement in (_MAPPINGS, _FAMILIES, _META):
            conn.execute(statement)
        # Aile ve katlama sütunları sonradan geldi; eski kasalara eklenir.
        columns = {row[1] for row in conn.execute("PRAGMA table_info(mappings)")}
        for column in ("family", "folded"):
            if column not in columns:
                conn.execute(f"ALTER TABLE mappings ADD COLUMN {column} TEXT")
        # SQLite kısıt silemez: eski benzersiz families tablosu yeniden kurulur.
        if any(row["origin"] == "u" for row in conn.execute("PRAGMA index_list(families)")):
            conn.execute("ALTER TABLE families RENAME TO families_old")
            conn.execute(_FAMILIES)
            conn.execute("INSERT INTO families SELECT stem, entity_type, family_key, members FROM families_old")
            conn.execute("DROP TABLE families_old")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mappings_family ON mappings(family)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mappings_created ON mappings(created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_families_key ON families(entity_type, family_key)")
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    # Eski kayıtlar parça parça katlanır: büyük bir kasada yazma kilidi uzun süre tutulmasın.
    conn.create_function("fold", 1, semantics.fold_chars, deterministic=True)
    last = conn.execute("SELECT MAX(rowid) FROM mappings").fetchone()[0] or 0
    for start in range(0, last, _BACKFILL_ROWS):
        conn.execute(
            "UPDATE mappings SET folded = fold(original_value)"
            " WHERE rowid > ? AND rowid <= ? AND folded IS NULL",
            (start, start + _BACKFILL_ROWS),
        )
        conn.commit()
    conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
    conn.commit()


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
    # Arayüz ile komut satırı aynı kasaya aynı anda yazabilir; büyük bir toplu
    # yazım sürerken diğeri hata vermek yerine beklesin.
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    # WAL okuma ile yazmanın birbirini kilitlemesini önler (arayüz ile CLI aynı
    # kasaya bakabilir); NORMAL her commit'te disk senkronunu beklemez.
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError as exc:
        # Bu pragma meşgul beklemez; aynı anda açılan başka bir bağlantı dosyayı
        # WAL'a çeviriyordur ve WAL kalıcıdır.
        if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
            raise
    conn.execute("PRAGMA synchronous=NORMAL")
    # Şema ilk bağlantıda kurulur: modülü içe aktarmak diske dokunmasın (paralel
    # analiz süreçleri bu modülü yükler ama kasaya hiç yazmaz).
    _ensure_schema(conn)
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
    _connection()


def _now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


# Önbelleğin dayandığı kasa kuşağı; başka bir süreç (ör. CLI'da `vault clear`)
# kayıt sildiyse kasadaki sayaç artmıştır ve önbellek silinmiş token'ları dağıtmasın.
_generation: int | None = None


def _sync_cache(conn) -> None:
    global _generation
    row = conn.execute("SELECT value FROM meta WHERE key = 'generation'").fetchone()
    current = row[0] if row else 0
    if current != _generation:
        _clear_caches()
        _generation = current


def _bump_generation(conn) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES ('generation', 1)"
        " ON CONFLICT(key) DO UPDATE SET value = value + 1"
    )


def _remember(entity_type: str, value: str, token: str) -> None:
    if len(_token_cache) >= _CACHE_LIMIT:
        _clear_caches()
    _token_cache[(entity_type, value)] = token
    _original_cache[token] = value


def _chunks(items: list, size: int = _MAX_PARAMS):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _select_existing(conn, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Kasada zaten bulunan (tip, değer) çiftlerinin token'ları; tip başına toplu sorgu."""
    by_type: dict[str, list[str]] = {}
    for entity_type, value in pairs:
        by_type.setdefault(entity_type, []).append(value)

    found: dict[tuple[str, str], str] = {}
    for entity_type, values in by_type.items():
        for batch in _chunks(values):
            placeholders = ",".join("?" * len(batch))
            for row in conn.execute(
                "SELECT token, original_value FROM mappings"
                f" WHERE entity_type = ? AND original_value IN ({placeholders})",
                [entity_type, *batch],
            ):
                found[(entity_type, row["original_value"])] = row["token"]
                _remember(entity_type, row["original_value"], row["token"])
    return found


def _fresh_ids(conn, slugs: list[str]) -> list[str]:
    """Her etiket için kasada ve bu partide kullanılmamış bir msk-<etiket>-<7 hane> üretir.

    Düz token'lar ile aile gövdeleri aynı biçimi paylaşır; ikisi de iki tabloya
    karşı denetlenir ki bir düz token bir ailenin gövdesiyle karışmasın.
    """
    result: list[str | None] = [None] * len(slugs)
    pending = list(range(len(slugs)))
    taken: set[str] = set()
    while pending:
        candidates = {}
        for index in pending:
            while True:
                candidate = f"msk-{slugs[index]}-{random.randint(10_000_00, 99_999_99)}"
                if candidate not in taken:
                    break
            taken.add(candidate)
            candidates[candidate] = index

        clashes: set[str] = set()
        names = list(candidates)
        for batch in _chunks(names):
            placeholders = ",".join("?" * len(batch))
            clashes.update(
                row[0] for row in conn.execute(
                    f"SELECT token FROM mappings WHERE token IN ({placeholders})", batch)
            )
            clashes.update(
                row[0] for row in conn.execute(
                    f"SELECT stem FROM families WHERE stem IN ({placeholders})", batch)
            )

        pending = []
        for candidate, index in candidates.items():
            if candidate in clashes:
                pending.append(index)
            else:
                result[index] = candidate
    return result  # type: ignore[return-value]


def _insert_new(conn, pairs: list[tuple[str, str]]) -> dict[tuple[str, str], str]:
    plain: list[tuple[str, str]] = []
    grouped: dict[tuple[str, str], list[str]] = {}
    for entity_type, value in pairs:
        key = semantics.family_key(entity_type, value)
        if key is None:
            plain.append((entity_type, value))
        else:
            grouped.setdefault((entity_type, key), []).append(value)

    now = _now()
    rows: list[tuple] = []
    for (entity_type, value), token in zip(plain, _fresh_ids(conn, [type_slug(t) for t, _ in plain])):
        rows.append((token, entity_type, value, now, None))

    families: dict[tuple[str, str], list] = {}
    keys = list(grouped)
    for entity_type in {t for t, _ in keys}:
        typed = [k for t, k in keys if t == entity_type]
        for batch in _chunks(typed):
            placeholders = ",".join("?" * len(batch))
            for row in conn.execute(
                "SELECT stem, family_key, members FROM families"
                f" WHERE entity_type = ? AND members < ? AND family_key IN ({placeholders})",
                [entity_type, _MAX_MEMBERS, *batch],
            ):
                families[(entity_type, row["family_key"])] = [row["stem"], row["members"]]

    new_stem_sql = "INSERT INTO families (stem, entity_type, family_key, members) VALUES (?, ?, ?, 0)"
    new_keys = [k for k in keys if k not in families]
    stems = _fresh_ids(conn, [type_slug(t) for t, _ in new_keys])
    conn.executemany(new_stem_sql, [(stem, t, k) for (t, k), stem in zip(new_keys, stems)])
    for key, stem in zip(new_keys, stems):
        families[key] = [stem, 0]

    touched = list(families.values())
    for (entity_type, key), values in grouped.items():
        family = families[(entity_type, key)]
        for value in values:
            if family[1] >= _MAX_MEMBERS:
                family = [_fresh_ids(conn, [type_slug(entity_type)])[0], 0]
                conn.execute(new_stem_sql, (family[0], entity_type, key))
                touched.append(family)
            family[1] += 1
            rows.append((f"{family[0]}-{family[1]}", entity_type, value, now, family[0]))
    conn.executemany(
        "UPDATE families SET members = ? WHERE stem = ?",
        [(members, stem) for stem, members in touched],
    )
    conn.executemany(
        "INSERT INTO mappings (token, entity_type, original_value, created_at, family, folded)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [(*row, semantics.fold_chars(row[2])) for row in rows],
    )

    created = {}
    for token, entity_type, value, _, _ in rows:
        created[(entity_type, value)] = token
        _remember(entity_type, value, token)
    return created


def tokens_for(pairs) -> dict[tuple[str, str], str]:
    """(tip, değer) çiftlerinin token'larını tek işlemde verir; eksikleri üretir.

    Değer başına ayrı sorgu ve commit, 50.000 alanlı bir dökümde maskelemenin
    çoğunu yiyordu. Burada önce önbellek, sonra tip başına toplu bir sorgu,
    en son yalnızca gerçekten yeni olanlar için tek bir yazma işlemi var.
    Sıra korunur: bir ailenin üye numaraları metindeki ilk geçiş sırasını izler.
    """
    wanted = list(dict.fromkeys(pairs))
    with _connect() as conn:
        _sync_cache(conn)
        found = {p: _token_cache[p] for p in wanted if p in _token_cache}
        missing = [p for p in wanted if p not in found]
        if not missing:
            return found

        found.update(_select_existing(conn, missing))
        missing = [p for p in missing if p not in found]
        if missing:
            # Yazma kilidi okumadan önce alınır: başka bir süreç aynı değeri ya da
            # aynı aileye üye eklediyse onu görüp üzerine yazmayız.
            conn.execute("BEGIN IMMEDIATE")
            found.update(_select_existing(conn, missing))
            missing = [p for p in missing if p not in found]
            if missing:
                found.update(_insert_new(conn, missing))
    return found


def existing_tokens(pairs) -> dict[tuple[str, str], str]:
    """Yalnızca kasada zaten bulunan token'lar; hiçbir şey üretmez."""
    wanted = list(dict.fromkeys(pairs))
    with _connect() as conn:
        _sync_cache(conn)
        found = {p: _token_cache[p] for p in wanted if p in _token_cache}
        missing = [p for p in wanted if p not in found]
        if missing:
            found.update(_select_existing(conn, missing))
    return found


def get_or_create_token(entity_type: str, original_value: str) -> str:
    key = (entity_type, original_value)
    return tokens_for([key])[key]


def get_original(token: str) -> str | None:
    with _connect() as conn:
        _sync_cache(conn)
        if token in _original_cache:
            return _original_cache[token]
        row = conn.execute(
            "SELECT original_value FROM mappings WHERE token = ?", (token,)
        ).fetchone()
    if row is None:
        return None

    _original_cache[token] = row["original_value"]
    return row["original_value"]


def _load_originals(tokens: set[str]) -> None:
    with _connect() as conn:
        _sync_cache(conn)
        missing = [t for t in tokens if t not in _original_cache]
        for batch in _chunks(missing):
            placeholders = ",".join("?" * len(batch))
            for row in conn.execute(
                f"SELECT token, original_value FROM mappings WHERE token IN ({placeholders})",
                batch,
            ):
                _original_cache[row["token"]] = row["original_value"]


def unmask_with_spans(text: str) -> tuple[str, list[dict], int]:
    """Token'ları çözer; geri konan değerlerin yeni metindeki konumlarını ve
    çözülemeyen token sayısını da döndürür (arayüz vurguyu tek geçişte yapar).

    Bir düz token'ın hemen ardından '-<sayı>' geliyorsa ("msk-ip-1234567-8080")
    desen bunu aile üyesi sanar; tam hâli kasada yoksa gövdesi denenir.
    """
    matches = list(_TOKEN_PARTS.finditer(text))
    candidates = {m.group(0) for m in matches} | {m.group("base") for m in matches if m.group("member")}
    _load_originals(candidates)

    pieces: list[str] = []
    spans: list[dict] = []
    unresolved: set[str] = set()
    cursor = length = 0
    for match in matches:
        token, tail = match.group(0), ""
        original = _original_cache.get(token)
        if original is None and match.group("member"):
            token, tail = match.group("base"), match.group("member")
            original = _original_cache.get(token)
        if original is None:
            unresolved.add(match.group(0))
            continue

        before = text[cursor : match.start()]
        pieces.append(before)
        length += len(before)
        pieces.append(original)
        spans.append({"start": length, "end": length + len(original), "token": token})
        length += len(original)
        pieces.append(tail)
        length += len(tail)
        cursor = match.end()

    pieces.append(text[cursor:])
    return "".join(pieces), spans, len(unresolved)


def unmask_text(text: str) -> str:
    """Metindeki tüm token'ları tek seferde çözer.

    Token başına ayrı sorgu, uzun bir AI cevabında yüzlerce gidiş-dönüş demekti.
    """
    return unmask_with_spans(text)[0]


_ROW_COLUMNS = "token, entity_type, original_value, created_at, family"


def list_all() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT {_ROW_COLUMNS} FROM mappings ORDER BY created_at DESC"
        ).fetchall()
        return [dict(row) for row in rows]


def iter_all(batch: int = 1000):
    """list_all ile aynı sırayla kayıtları parça parça (dict listeleri) verir.

    Dışa aktarım milyonlarca kaydı belleğe almasın diye. Kendi bağlantısını açar:
    akışlı yanıt parçaları farklı iş parçacıklarından isteyebilir.
    """
    _connection()  # şema/göç hazır olsun
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.execute(f"SELECT {_ROW_COLUMNS} FROM mappings ORDER BY created_at DESC")
        while rows := cursor.fetchmany(batch):
            yield [dict(row) for row in rows]
    finally:
        conn.close()


def count() -> int:
    with _connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM mappings").fetchone()[0]


def lookup_page(
    q: str = "", types: list[str] | None = None, family: str = "", limit: int = 200, offset: int = 0
) -> dict:
    """Kasayı sunucu tarafında arar, süzer ve sayfalar.

    Arayüz her maskelemeden sonra tüm kasayı çekiyordu; yüz binlerce kayıtta bu
    hem ağı hem tarayıcıyı kilitler.
    """
    where: list[str] = []
    params: list = []
    with _connect() as conn:
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            if q.startswith("msk-") or not any(ch.isalpha() for ch in q):
                # Token ya da IP/numara araması: SQLite'ın kendi LIKE'ı yeterli ve hızlı.
                where.append("(token LIKE ? ESCAPE '\\' OR original_value LIKE ? ESCAPE '\\')")
                params += [like, like]
            else:
                # LIKE yalnızca ASCII'de harf duyarsız; "şimşek", "ŞİMŞEK" ve "simsek"
                # aynı kaydı bulsun diye yazarken katlanmış kopyada aranır.
                # shortcut: göçten sonra store dışından (eski sürüm, elle SQL) eklenip folded'ı
                # boş kalan satırlar harfle bulunmaz; gerekirse user_version 0'a çekilip göç yinelenir.
                where.append("(token LIKE ? ESCAPE '\\' OR instr(folded, ?) > 0)")
                params += [like, semantics.fold_chars(q)]
        if family:
            where.append("family = ?")
            params.append(family)

        # Arama hiçbir dizini kullanamaz; tip ya da tarih dizini sırasıyla gezmek her
        # satır için rastgele okuma demek (az eşleşmede 1M kayıtta saniyeler). '+'
        # dizini yalnızca sıralama/gruplama için kapatır, tablo sırayla taranır.
        scan = "+" if q else ""
        base_clause = " WHERE " + " AND ".join(where) if where else ""
        type_counts = {
            row[0]: row[1]
            for row in conn.execute(
                f"SELECT entity_type, COUNT(*) FROM mappings{base_clause} GROUP BY {scan}entity_type", params
            )
        }
        # Tip süzgeci yalnızca sayaçlardan hangilerinin toplandığını değiştirir;
        # toplam için tabloyu ikinci kez taramaya gerek yok.
        total = sum(type_counts.get(t, 0) for t in set(types)) if types else sum(type_counts.values())

        if types:
            where.append(f"entity_type IN ({','.join('?' * len(types))})")
            params += list(types)
        clause = " WHERE " + " AND ".join(where) if where else ""
        rows = conn.execute(
            f"SELECT {_ROW_COLUMNS} FROM mappings{clause}"
            f" ORDER BY {scan}created_at DESC, token LIMIT ? OFFSET ?",
            [*params, max(1, min(limit, 5000)), max(0, offset)],
        ).fetchall()
    return {"rows": [dict(row) for row in rows], "total": total, "types": type_counts}


def rows_for_tokens(tokens) -> dict[str, dict]:
    tokens = list(dict.fromkeys(tokens))
    found: dict[str, dict] = {}
    with _connect() as conn:
        for batch in _chunks(tokens):
            placeholders = ",".join("?" * len(batch))
            for row in conn.execute(
                f"SELECT {_ROW_COLUMNS} FROM mappings WHERE token IN ({placeholders})", batch
            ):
                found[row["token"]] = dict(row)
    return found


def _clear_caches() -> None:
    _token_cache.clear()
    _original_cache.clear()


def delete_token(token: str) -> bool:
    with _connect() as conn:
        cursor = conn.execute("DELETE FROM mappings WHERE token = ?", (token,))
        deleted = cursor.rowcount > 0
        if deleted:
            _bump_generation(conn)
    _clear_caches()
    return deleted


def clear_all():
    with _connect() as conn:
        conn.execute("DELETE FROM mappings")
        conn.execute("DELETE FROM families")
        _bump_generation(conn)
    _clear_caches()


_EXPORT_FIELDS = ["token", "entity_type", "original_value", "created_at", "family"]


def export_csv(path: str):
    rows = list_all()
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_EXPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def export_json(path: str):
    rows = list_all()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
