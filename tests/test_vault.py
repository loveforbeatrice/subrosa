"""Kasanın ölçek, göç ve süreçler arası tutarlılık davranışları."""

import sqlite3
import threading

from masking import semantics, store

_HEAD_SCHEMA = (
    "CREATE TABLE mappings (token TEXT PRIMARY KEY, entity_type TEXT NOT NULL,"
    " original_value TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(entity_type, original_value))"
)


def _stem(token):
    return token.rsplit("-", 1)[0]


# ── aile üye sınırı ──────────────────────────────────────────────────

def test_dolan_aile_yeni_govdeyle_surer(rules):
    first = store.get_or_create_token("CUSTOMER", "Kuzey A.Ş.")
    with store._connect() as conn:
        conn.execute("UPDATE families SET members = ? WHERE stem = ?", (store._MAX_MEMBERS - 1, _stem(first)))
    store._clear_caches()

    names = ["Kuzey Telekom", "Kuzey Ltd", "Kuzey Bilişim"]
    tokens = store.tokens_for([("CUSTOMER", n) for n in names])
    last, *overflow = [tokens[("CUSTOMER", n)] for n in names]
    assert last == f"{_stem(first)}-{store._MAX_MEMBERS}"
    assert {_stem(t) for t in overflow} != {_stem(first)} and [t[-2:] for t in overflow] == ["-1", "-2"]
    # Dolu gövdeye bir daha üye eklenmez; yeni gövde kaldığı yerden sürer.
    assert store.get_or_create_token("CUSTOMER", "Kuzey Yazılım") == f"{_stem(overflow[0])}-3"

    assert all(store.TOKEN_RE.fullmatch(t) for t in tokens.values())
    text = " ".join(tokens[("CUSTOMER", n)] for n in names)
    assert store.unmask_text(text) == " ".join(names)


# ── eski kasaların göçü ──────────────────────────────────────────────

def test_eski_kasayi_ayni_anda_acan_baglantilar_cakismaz(tmp_path, monkeypatch):
    errors = []

    def work(barrier):
        barrier.wait()
        try:
            store.count()
        except Exception as exc:  # noqa: BLE001 — iş parçacığı hatası teste taşınsın
            errors.append(exc)
        finally:
            conn = getattr(store._local, "conn", None)
            if conn is not None:
                conn.close()
                store._local.conn = None

    for run in range(20):
        old = tmp_path / f"old{run}.db"
        conn = sqlite3.connect(old)
        conn.execute(_HEAD_SCHEMA)
        conn.execute("INSERT INTO mappings VALUES ('msk-ip-1234567', 'IP_ADDRESS', '1.2.3.4', '2026-01-01')")
        conn.commit()
        conn.close()
        monkeypatch.setattr(store, "DB_PATH", old)
        barrier = threading.Barrier(8)
        threads = [threading.Thread(target=work, args=(barrier,)) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert not errors
    assert store.unmask_text("msk-ip-1234567") == "1.2.3.4"


def test_benzersiz_aile_tablolu_kasa_yeniden_kurulur(tmp_path, monkeypatch, rules):
    key = semantics.family_key("CUSTOMER", "ŞİMŞEK Ltd")
    dev = tmp_path / "dev.db"
    conn = sqlite3.connect(dev)
    conn.execute(_HEAD_SCHEMA.replace("created_at TEXT NOT NULL,", "created_at TEXT NOT NULL, family TEXT,"))
    conn.execute("CREATE TABLE families (stem TEXT PRIMARY KEY, entity_type TEXT NOT NULL, family_key TEXT NOT NULL,"
                 " members INTEGER NOT NULL DEFAULT 0, UNIQUE(entity_type, family_key))")
    conn.execute("INSERT INTO families VALUES ('msk-cust-1234567', 'CUSTOMER', ?, 1)", (key,))
    conn.execute("INSERT INTO mappings VALUES ('msk-cust-1234567-1', 'CUSTOMER', 'ŞİMŞEK Ltd', '2026-01-01',"
                 " 'msk-cust-1234567')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(store, "DB_PATH", dev)

    # Eski kayıtlar da katlanmış kopyayla aranabilir.
    assert store.lookup_page(q="simsek")["total"] == 1
    assert store.get_or_create_token("CUSTOMER", "Şimşek Telekom") == "msk-cust-1234567-2"
    with store._connect() as conn:
        conn.execute("UPDATE families SET members = ?", (store._MAX_MEMBERS,))
    # Eski benzersizlik kısıtı kalsaydı ikinci gövde eklenemezdi.
    assert _stem(store.get_or_create_token("CUSTOMER", "Şimşek Bilişim")) != "msk-cust-1234567"


# ── arama ────────────────────────────────────────────────────────────

def test_harfli_arama_satir_basina_katlama_yapmaz(monkeypatch, rules):
    store.tokens_for([("CUSTOMER", f"Firma{i} LTD ŞTİ") for i in range(40)]
                     + [("IP_ADDRESS", f"10.2.0.{i}") for i in range(40)])
    calls = []
    real = semantics.fold_chars
    monkeypatch.setattr(semantics, "fold_chars", lambda v: calls.append(v) or real(v))

    page = store.lookup_page(q="FİRMA1", types=["CUSTOMER", "CUSTOMER"], limit=5)
    assert page["total"] == 11 and len(page["rows"]) == 5
    assert page["types"] == {"CUSTOMER": 11}
    assert calls == ["FİRMA1"]  # yalnızca sorgunun kendisi


# ── başka süreçlerin silmeleri ───────────────────────────────────────

def _as_other_process(action):
    """Eylemi, bu sürecin önbelleğine dokunmayan başka bir süreç yapmış gibi çalıştırır."""
    saved = dict(store._token_cache), dict(store._original_cache)
    action()
    store._token_cache.update(saved[0])
    store._original_cache.update(saved[1])


def test_baska_surecin_temizledigi_token_onbellekten_verilmez():
    token = store.get_or_create_token("IP_ADDRESS", "10.1.2.3")
    _as_other_process(store.clear_all)

    again = store.get_or_create_token("IP_ADDRESS", "10.1.2.3")
    assert store.rows_for_tokens([again])  # verilen token kasada var
    assert store.get_original(token) is None or again == token


def test_baska_surecin_sildigi_token_cozulmez():
    token = store.get_or_create_token("IP_ADDRESS", "10.1.2.4")
    _as_other_process(lambda: store.delete_token(token))

    assert store.get_original(token) is None
    assert store.unmask_text(token) == token
    assert store.existing_tokens([("IP_ADDRESS", "10.1.2.4")]) == {}
