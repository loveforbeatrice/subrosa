"""Tip anlamları: kapasite ve sayı normalleştirme, tip kayıt defterinin önbelleği."""

import json
import os
import threading
from types import SimpleNamespace

import pytest

from masking import semantics


@pytest.fixture
def types_path(tmp_path, monkeypatch):
    """Gerçek config/types.json'a dokunulmasın; önbellek de temiz başlasın."""
    path = tmp_path / "types.json"
    monkeypatch.setattr(semantics, "TYPES_PATH", path)
    monkeypatch.setattr(semantics, "_registry_cache", None)
    return path


# ── kapasite ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["1.000 Mbps", "1,000 Mbps", "1 Gbps", "1000M"])
def test_binlik_gruplamali_kapasite_okunur(value):
    assert semantics.equivalence_key("BANDWIDTH", value) == "1G"


@pytest.mark.parametrize("value, key", [
    ("2.048 Mbps", "2048K"), ("2,048 Mbps", "2048K"), ("1.544 Mbps", "1544K"), ("34.368 Mbps", "34368K"),
    ("44.736 Mbps", "44736K"), ("1.500 Gbps", "1500M"), ("10.500M", "10500K"),
    ("10.000 Mbps", "10G"), ("100,000 Kbps", "100M"), ("1.000.000 Kbps", "1G"),
])
def test_yalnizca_sifir_gruplari_binlik_sayilir(value, key):
    # E1/T1/E3/DS3 hızları üç ondalıklı yazılır; binlik sanılırsa 1000 kat büyür.
    assert semantics.equivalence_key("BANDWIDTH", value) == key


def test_karisik_ayracli_kapasite_cozulmez():
    assert semantics.bandwidth_kbps("1.000,000 Mbps") is None


def test_kesirli_kapasite_ondalik_kalir():
    assert semantics.equivalence_key("BANDWIDTH", "1.5 Gbps") == "1500M"
    assert semantics.equivalence_key("BANDWIDTH", "0.500G") == "500M"
    assert semantics.equivalence_key("BANDWIDTH", "1,5G") == "1500M"
    assert semantics.bandwidth_kbps("1.1M") == 1100


def test_kbps_alti_yuvarlanmaz():
    assert semantics.bandwidth_kbps("2.5K") == 2.5
    assert semantics.equivalence_key("BANDWIDTH", "2.5K") != semantics.equivalence_key("BANDWIDTH", "2K")
    assert semantics.equivalence_key("BANDWIDTH", "0.5K") != semantics.equivalence_key("BANDWIDTH", "0M")
    assert semantics.equivalence_key("BANDWIDTH", "0.5K") == semantics.equivalence_key("BANDWIDTH", "0.0005M")
    assert semantics.family_key("BANDWIDTH", "2.5K") == "2.5K"


def test_cok_haneli_kapasite_cokmez():
    assert semantics.bandwidth_kbps("9" * 400 + "M") is None
    assert semantics.equivalence_key("BANDWIDTH", "9" * 400 + ".5M")


# ── sayı ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("a, b", [("-40", "40"), ("12,5", "125"), ("0,5", "5"), ("1.250,00", "125000")])
def test_sayinin_isareti_ve_ondaligi_korunur(a, b):
    assert semantics.normalize("number", a) != semantics.normalize("number", b)


@pytest.mark.parametrize("value, key", [
    ("1.250,00", "1250"), ("1,250.00", "1250"), ("1.250", "1250"), ("1.250.000,5", "1250000.5"),
    ("12,50", "12.5"), ("-007", "-7"), ("-0", "0"), ("+5", "5"), ("0,500", "0.5"),
])
def test_sayi_yazimlari_tek_anahtara_iner(value, key):
    assert semantics.normalize("number", value) == key


def test_telefon_ve_kart_yazimlari_rakamlariyla_esit_kalir():
    phones = {semantics.equivalence_key("PHONE_NUMBER", v)
              for v in ["0532 123 45 67", "05321234567", "0532.123.45.67", "0532-123-45-67"]}
    assert phones == {"5321234567"}
    assert semantics.equivalence_key("CREDIT_CARD", "4111.1111.1111.1111") == "4111111111111111"


@pytest.mark.parametrize("entity_type", ["RECORD_ID", "PHONE_NUMBER", "CREDIT_CARD"])
def test_kimlik_tiplerinde_ondalik_anlami_yok(entity_type):
    key = lambda value: semantics.equivalence_key(entity_type, value)  # noqa: E731
    assert key("2023.10") == "202310" and key("2023.1") == "20231"
    assert key("1.10") != key("1.1")
    assert key("-40") == key("40") == "40"
    assert key("007") == "7" and key("000") == "0" and key("abc-X") == "abc x"
    assert key("9" * 5000) == "9" * 5000


def test_rakam_normallestiricisi_secilebilir():
    assert "digits" in semantics.NORMALIZERS
    semantics.validate_type({"type": "ABONE_NO", "slug": "abone", "normalize": "digits", "group": "digits"})
    assert semantics.equivalence_key("NUMBER", "2023.10") == "2023.1"


# ── kayıt defteri ────────────────────────────────────────────────────


def test_kayit_defteri_her_cagrida_dosyayi_okumaz(types_path, monkeypatch):
    monkeypatch.setattr(semantics, "time", SimpleNamespace(monotonic=lambda: 1000.0))
    calls = []
    original = semantics.load_user_types
    monkeypatch.setattr(semantics, "load_user_types", lambda path=None: calls.append(1) or original(path))
    for _ in range(1000):
        semantics.type_config("CUSTOMER")
        semantics.family_key("CUSTOMER", "ABCDE LTD")
    assert len(calls) == 1


def test_kaydedilen_tip_hemen_gorunur(types_path):
    assert semantics.type_config("ROUTER")["slug"] == "router"
    semantics.upsert_type({"type": "ROUTER", "slug": "rtr"})
    assert semantics.type_config("ROUTER")["slug"] == "rtr"
    semantics.upsert_type({"type": "CUSTOMER", "slug": "cust", "normalize": "text", "group": ""})
    assert semantics.family_key("CUSTOMER", "ABCDE LTD") is None
    assert semantics.delete_type("ROUTER") is True
    assert semantics.type_config("ROUTER")["slug"] == "router"
    semantics.import_types([{"type": "ROUTER", "slug": "yonlendirici"}])
    assert semantics.type_config("ROUTER")["slug"] == "yonlendirici"


def test_baska_surecin_degisikligi_sure_dolunca_gorunur(types_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(semantics, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    assert semantics.type_config("ROUTER")["slug"] == "router"
    # Başka bir süreç (CLI) dosyayı doğrudan yazar.
    types_path.write_text(json.dumps([{"type": "ROUTER", "slug": "rtr", "normalize": "exact",
                                       "group": "", "label": ""}]), encoding="utf-8")
    clock[0] += semantics._REGISTRY_TTL + 0.1
    assert semantics.type_config("ROUTER")["slug"] == "rtr"
    assert semantics.registry()["ROUTER"]["builtin"] is False


def test_yol_degisince_onbellek_kullanilmaz(tmp_path, types_path):
    other = tmp_path / "baska.json"
    other.write_text(json.dumps([{"type": "ROUTER", "slug": "rtr"}]), encoding="utf-8")
    assert semantics.type_config("ROUTER")["slug"] == "router"
    assert semantics.type_config("ROUTER", other)["slug"] == "rtr"


def test_tazeleme_sirasinda_kaydedilen_tip_kaybolmaz(types_path, monkeypatch):
    """Bir iş parçacığı tazelerken başka biri kaydederse eski kayıt defteri önbelleğe dönmemeli."""
    clock = [1000.0]
    monkeypatch.setattr(semantics, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    semantics.registry()
    clock[0] += semantics._REGISTRY_TTL + 0.1
    original = semantics.load_user_types
    read, resume = threading.Event(), threading.Event()

    def slow(path=None):
        definitions = original(path)
        read.set()
        resume.wait(5)
        return definitions

    monkeypatch.setattr(semantics, "load_user_types", slow)
    refresh = threading.Thread(target=semantics.registry)
    refresh.start()
    assert read.wait(5)
    monkeypatch.setattr(semantics, "load_user_types", original)
    semantics.upsert_type({"type": "ROUTER", "slug": "rtr"})
    resume.set()
    refresh.join(5)
    assert semantics.type_config("ROUTER")["slug"] == "rtr"


def test_okuma_sirasinda_kaydedilen_dosya_eski_haliyle_onbelleklenmez(types_path, monkeypatch):
    # Kaba zaman damgalı dosya sisteminde (HFS+, ağ diski) aynı boyutlu yeni dosya aynı damgayı taşır.
    semantics.save_user_types([{"type": "ROUTER", "slug": "rta"}])
    old = types_path.stat()
    read, resume = threading.Event(), threading.Event()

    def slow_load(f):
        definitions = json.load(f)
        read.set()
        resume.wait(5)
        return definitions

    monkeypatch.setattr(semantics, "json", SimpleNamespace(load=slow_load, dumps=json.dumps))
    reader = threading.Thread(target=semantics.load_user_types)
    reader.start()
    assert read.wait(5)
    semantics.save_user_types([{"type": "ROUTER", "slug": "rtb"}])
    os.utime(types_path, ns=(old.st_atime_ns, old.st_mtime_ns))
    resume.set()
    reader.join(5)
    assert semantics.load_user_types()[0]["slug"] == "rtb"
