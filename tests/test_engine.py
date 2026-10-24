"""Motor testleri.

Bu testler asıl güvenlik garantisini korur: maskelenen bir değer çıktıda
görünmemeli ve geri dönüştürüldüğünde metin birebir aynı olmalı.
"""

import pytest

from masking import store
from masking.engine import analyze_spans, mask, mask_with_stats


def _types(text, **kwargs):
    return {span["entity_type"] for span in analyze_spans(text, **kwargs)}


# ── temel güvence ────────────────────────────────────────────────────

def test_gidis_donus_metni_bozmaz():
    original = "Sunucu 10.10.10.10 yanıt vermiyor, admin@sirket.com ile görüşün."
    masked = mask(original)
    assert "10.10.10.10" not in masked
    assert "admin@sirket.com" not in masked
    assert store.unmask_text(masked) == original


def test_ayni_deger_metin_boyunca_ayni_tokeni_alir():
    masked = mask("10.0.0.1 ve yine 10.0.0.1 sonra 10.0.0.2")
    tokens = store.TOKEN_RE.findall(masked)
    assert len(tokens) == 3
    assert tokens[0] == tokens[1] != tokens[2]


def test_maskeleme_iki_calistirmada_ayni_sonucu_verir():
    text = "mail a@b.com"
    assert mask(text) == mask(text)


def test_hassas_veri_icermeyen_metin_degismez():
    text = "Bu cümlede maskelenecek hiçbir şey yok."
    assert mask(text) == text


def test_bos_istatistik_bos_metin():
    masked, stats = mask_with_stats("merhaba dünya")
    assert stats == {}
    assert masked == "merhaba dünya"


# ── tespit kapsamı ───────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("sunucu 192.168.1.1 kapalı", "IP_ADDRESS"),
        ("mail: kisi@ornek.com", "EMAIL_ADDRESS"),
        ("adres https://ornek.com/a", "URL"),
        ("kart 4111 1111 1111 1111", "CREDIT_CARD"),
    ],
)
def test_hazir_tipler_yakalanir(text, expected):
    assert expected in _types(text)


def test_luhn_gecmeyen_kart_numarasi_yakalanmaz():
    assert "CREDIT_CARD" not in _types("numara 1234 5678 9012 3456")


def test_turkiye_cep_numarasi_yakalanir():
    assert "PHONE_NUMBER" in _types("ara 0532 123 45 67")
    assert "PHONE_NUMBER" in _types("ara +90 532 123 45 67")


def test_gecersiz_numara_plani_yakalanmaz():
    assert "PHONE_NUMBER" not in _types("kod 0132 123 45 67")


def test_kisi_adi_varsayilan_olarak_taranmaz():
    text = "Contact John Smith about this"
    assert "PERSON" not in _types(text)
    assert "PERSON" in _types(text, include_ner=True)


# ── çakışma çözümü ───────────────────────────────────────────────────

def test_tespitler_cakismaz():
    spans = analyze_spans("mail a@b.com adres https://b.com sunucu 10.0.0.1")
    for earlier, later in zip(spans, spans[1:]):
        assert earlier["end"] <= later["start"]


def test_her_sayiyi_yakalayan_ozel_kural_ip_ve_telefonu_bolmez(rules):
    # Skoru yüksek (0.8) ama kısa bir parça, onu içeren doğrulanmış bir değeri (0.6)
    # "10", "20", "30" diye parçalamamalı: içeren kazanır.
    rules({"entity_type": "SAYI", "patterns": [{"name": "s", "regex": r"\b\d+\b", "score": 0.8}]})
    spans = analyze_spans("peer 10.20.30.40 down, irtibat 0532 123 45 67, port 8080")
    assert [(s["text"], s["entity_type"]) for s in spans] == [
        ("10.20.30.40", "IP_ADDRESS"), ("0532 123 45 67", "PHONE_NUMBER"), ("8080", "SAYI"),
    ]


def test_alanin_kestigi_yerlesik_tespitin_kisa_kalintisi_atilir(rules):
    # Kayıt no alanı "07 525700012345" telefonunun çoğunu alınca kalan "07" saatin
    # saniyesidir, telefon değil; "+90 532 123 45" ise hâlâ telefondur.
    kayit_no = {"entity_type": "KAYIT_NO", "patterns": [{"name": "k", "regex": r"(?P<no>\d+)[ \t]*\|", "score": 1.0}],
                "fields": [{"group": "no", "type": "RECORD_ID", "action": "mask"}]}
    rules(kayit_no)

    def spans(text):
        return [(s["text"], s["entity_type"]) for s in analyze_spans(text)]

    assert spans("2026-10-21 09:14:07 525700012345|x") == [("525700012345", "RECORD_ID")]
    assert spans("tel +90 532 123 45 67 | x") == [("+90 532 123 45", "PHONE_NUMBER"), ("67", "RECORD_ID")]
    # Özel kuralın parçası eskisi gibi her uzunlukta kalır.
    rules(kayit_no, {"entity_type": "SAAT_NO", "patterns": [{"name": "s", "regex": r"\b\d{2} \d{12}\b", "score": 0.8}]})
    assert spans("2026-10-21 09:14:07 525700012345|x") == [("07", "SAAT_NO"), ("525700012345", "RECORD_ID")]


def test_onizleme_ve_maskeleme_ayni_alanlari_secer():
    text = "10.10.10.10 sunucusu, mail a@b.com, kart 4111 1111 1111 1111"
    spans = analyze_spans(text)
    _, stats = mask_with_stats(text)
    assert len(spans) == sum(stats.values())


# ── manuel dahil / hariç ─────────────────────────────────────────────

def test_haric_tutulan_deger_maskelenmez():
    text = "sunucu 10.10.10.10 ve 10.10.10.11"
    masked = mask(text, exclude=["10.10.10.10"])
    assert "10.10.10.10" in masked
    assert "10.10.10.11" not in masked


def test_elle_eklenen_deger_maskelenir_ve_geri_donusur():
    text = "sipariş kodu ABC-999 iptal"
    masked = mask(text, include=[{"text": "ABC-999"}])
    assert "ABC-999" not in masked
    assert store.unmask_text(masked) == text


def test_elle_eklenen_deger_tum_gecislerde_maskelenir():
    masked = mask("ABC-999 ve ABC-999 tekrar", include=[{"text": "ABC-999"}])
    tokens = store.TOKEN_RE.findall(masked)
    assert len(tokens) == 2 and tokens[0] == tokens[1]


def test_elle_eklenen_deger_otomatik_tespiti_gecersiz_kilar():
    """Elle işaretlenen alan, onunla çakışan otomatik tespitin yerine geçer."""
    text = "adres 10.20.30.40:8080 kontrol"
    spans = analyze_spans(text, include=[{"text": "10.20.30.40:8080", "entity_type": "ENDPOINT"}])
    assert [s["entity_type"] for s in spans] == ["ENDPOINT"]


def test_elle_eklenen_ozel_tip_token_etiketine_yansir():
    masked = mask("kod ABC-999", include=[{"text": "ABC-999", "entity_type": "ORDER_ID"}])
    assert "msk-order_id-" in masked


def test_bos_elle_ekleme_yok_sayilir():
    text = "sunucu 10.0.0.1"
    assert mask(text, include=[{"text": "   "}]) == mask(text)


def test_haric_tutma_ve_elle_ekleme_birlikte_calisir():
    text = "10.10.10.10 sunucusu, kod ABC-999"
    masked = mask(text, exclude=["10.10.10.10"], include=[{"text": "ABC-999"}])
    assert "10.10.10.10" in masked
    assert "ABC-999" not in masked


# ── karakter kodlaması ───────────────────────────────────────────────

def test_turkce_karakterli_metin_bozulmaz():
    original = "Şirket sunucusu 10.0.0.1 çalışmıyor, ığüşöç"
    restored = store.unmask_text(mask(original))
    assert restored == original


# ── satır satır analiz (CHUNK_MIN_LINES) ─────────────────────────────

def test_bolunmus_analiz_tek_parca_ile_ayni_sonucu_verir():
    """Büyük metin satır satır analiz edilir; bulunan alanlar değişmemeli."""
    from masking import engine

    rows = [
        f"{1000 + i} | Ahmet Yilmaz {i} | ahmet{i}@firma.com | 192.168.1.{i % 255}:8080 | Aciklama {i}"
        for i in range(40)
    ]
    text = "\n".join(rows)
    assert text.count("\n") + 1 >= engine.CHUNK_MIN_LINES

    chunked = analyze_spans(text)
    original_limit = engine.CHUNK_MIN_LINES
    engine.CHUNK_MIN_LINES = 10**9  # bölmeyi kapat
    try:
        whole = analyze_spans(text)
    finally:
        engine.CHUNK_MIN_LINES = original_limit

    assert chunked == whole


def test_bolunmus_analiz_gidis_donusu_bozmaz():
    rows = [f"satir {i}: mail kullanici{i}@firma.com ip 10.0.0.{i % 255}" for i in range(40)]
    original = "\n".join(rows)

    masked = mask(original)
    assert "kullanici7@firma.com" not in masked
    assert store.unmask_text(masked) == original


# ── URL yanlış pozitifleri ───────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "masking/engine.py dosyasina bak",
    "README.md guncellendi",
    "run.sh ve setup.sh calistirildi",
    "main.rs ile lib.rs derlendi",
])
def test_dosya_adlari_url_sayilmaz(text):
    """Ülke uzantısı listesinde py/md/sh/rs de var; dosya adları maskelenmemeli."""
    assert mask(text) == text


@pytest.mark.parametrize("text,leak", [
    ("adres https://ornek.com/sayfa", "ornek.com"),
    ("siteye www.ornek.com uzerinden gir", "www.ornek.com"),
])
def test_gercek_adresler_hala_maskelenir(text, leak):
    masked = mask(text)
    assert leak not in masked
    assert "URL" in {s["entity_type"] for s in analyze_spans(text)}
