import re

from masking import store


def test_ayni_deger_ayni_token_alir():
    first = store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    second = store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    assert first == second


def test_farkli_degerler_farkli_token_alir():
    a = store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    b = store.get_or_create_token("IP_ADDRESS", "10.0.0.2")
    assert a != b


def test_token_tip_etiketi_tasir():
    assert store.get_or_create_token("IP_ADDRESS", "10.0.0.1").startswith("msk-ip-")
    assert store.get_or_create_token("EMAIL_ADDRESS", "a@b.com").startswith("msk-mail-")
    assert store.get_or_create_token("CREDIT_CARD", "4111111111111111").startswith("msk-card-")


def test_ozel_tip_adi_etikete_cevrilir():
    assert store.type_slug("IP_PORT") == "ip_port"
    assert store.type_slug("Sipariş No") == "sipari_no"
    assert store.type_slug("") == "data"


def test_token_deseni_kendi_urettigi_tokenlari_yakalar():
    token = store.get_or_create_token("IP_PORT", "10.0.0.1:80")
    assert store.TOKEN_RE.fullmatch(token)


def test_eski_bicimli_tokenlar_hala_cozulur():
    """Tip etiketi eklenmeden önce üretilmiş kayıtlar çözülmeye devam etmeli."""
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO mappings (token, entity_type, original_value, created_at) VALUES (?,?,?,?)",
            ("msk-1234567", "IP_ADDRESS", "192.168.1.1", "2026-01-01T00:00:00"),
        )
    assert store.unmask_text("sunucu msk-1234567 kapalı") == "sunucu 192.168.1.1 kapalı"


def test_bilinmeyen_token_oldugu_gibi_kalir():
    assert store.unmask_text("msk-ip-9999999 yok") == "msk-ip-9999999 yok"


def test_token_silinince_cozulemez():
    token = store.get_or_create_token("IP_ADDRESS", "10.0.0.5")
    assert store.delete_token(token) is True
    assert store.get_original(token) is None
    assert store.delete_token(token) is False


def test_listeleme_ve_temizleme():
    store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    store.get_or_create_token("EMAIL_ADDRESS", "a@b.com")
    assert len(store.list_all()) == 2
    store.clear_all()
    assert store.list_all() == []


def test_token_metnin_icinde_sinir_karakterleriyle_bulunur():
    token = store.get_or_create_token("IP_ADDRESS", "10.0.0.9")
    for template in ("({t})", "[{t}]", "{t}.", "{t},", "'{t}'", "<{t}>"):
        assert store.unmask_text(template.format(t=token)) == template.format(t="10.0.0.9")


def test_uretilen_tokenlar_benzersiz():
    tokens = {store.get_or_create_token("IP_ADDRESS", f"10.0.0.{i}") for i in range(50)}
    assert len(tokens) == 50
    assert all(re.fullmatch(r"msk-ip-\d{7}", t) for t in tokens)


# ── önbellek ve toplu çözme ──────────────────────────────────────────

def test_cok_tokenli_metin_tek_seferde_cozulur():
    tokens = [store.get_or_create_token("IP_ADDRESS", f"10.0.0.{i}") for i in range(600)]
    text = " ".join(tokens)
    restored = store.unmask_text(text)
    assert restored == " ".join(f"10.0.0.{i}" for i in range(600))


def test_silinen_token_onbellekten_de_dusurulur():
    token = store.get_or_create_token("IP_ADDRESS", "10.1.2.3")
    assert store.unmask_text(token) == "10.1.2.3"

    store.delete_token(token)
    assert store.get_original(token) is None
    assert store.unmask_text(token) == token


def test_kasa_temizlendikten_sonra_yeni_token_uretilir():
    first = store.get_or_create_token("IP_ADDRESS", "10.9.9.9")
    store.clear_all()
    second = store.get_or_create_token("IP_ADDRESS", "10.9.9.9")
    assert store.get_original(second) == "10.9.9.9"
    assert store.get_original(first) is None or first == second
