"""Yapılandırılmış kayıt kuralları, aile token'ları, toplu kasa ve paralel analiz.

Kural ve tip dosyaları her testte geçici bir klasöre yöneltilir; gerçek
config/ dosyalarına dokunulmaz.
"""

import threading

import pytest

from masking import engine, recognizers, semantics, store

DEVRE = {
    "entity_type": "DEVRE",
    "description": "",
    "patterns": [{
        "name": "devre_pattern",
        "regex": r"^[ \t]*(?P<musteri>[^|\s](?:[^|\n]*[^|\s])?)[ \t]*\|[ \t]*(?P<kapasite>\d+[ \t]*[KMGT]?)"
                 r"[ \t]*\|[ \t]*(?P<tur>[^|\s]+)[ \t]*$",
        "score": 1.0,
    }],
    "fields": [
        {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
        {"group": "kapasite", "type": "BANDWIDTH", "action": "keep"},
        {"group": "tur", "type": "SERVICE_TYPE", "action": "keep"},
    ],
    "examples": ["ABCDE LTD ŞTİ | 50M | METRO_ETHERNET"],
}

# İkinci bir kaynak: aynı müşteri başka biçimde, başka bir kuralla gelir.
ALARM = {
    "entity_type": "ALARM",
    "patterns": [{"name": "alarm", "regex": r"alarm musteri=(?P<musteri>[^;\n]+);", "score": 1.0}],
    "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"}],
}

PIPE_SEGMENT = {
    "entity_type": "DESCRIPTION",
    "patterns": [{
        "name": "pipe_segment",
        "regex": r"\|[ \t]*(?P<value>[^|\s][^|\n]*?)[ \t]*(?=\||$)",
        "score": 1.0,
    }],
}


def _family(token):
    return token.rsplit("-", 1)[0]


def _acik(masked):
    """Maskeli metnin token'lar çıkarılmış hâli; token'ın rastgele rakamları ("msk-sayi-9953268")
    aranan bir sayıyı ("532") içerebilir, açıkta kalan değer sanılmasın."""
    return store.TOKEN_RE.sub("", masked)


# ── alanlar ──────────────────────────────────────────────────────────

def test_maskelenen_alan_token_alir_korunan_alan_acik_kalir(rules):
    rules(DEVRE)
    masked, stats = engine.mask_with_stats("ABCDE LTD ŞTİ | 50M | METRO_ETHERNET")
    customer, rest = masked.split(" | ", 1)
    assert rest == "50M | METRO_ETHERNET"
    assert customer.startswith("msk-cust-")
    assert stats == {"CUSTOMER": 1}
    assert store.unmask_text(masked) == "ABCDE LTD ŞTİ | 50M | METRO_ETHERNET"


def test_ayni_musteri_farkli_kaynaklarda_ayni_tokeni_alir(rules):
    rules(DEVRE, ALARM)
    inventory = engine.mask("ABCDE LTD ŞTİ | 50M | METRO_ETHERNET")
    alarm = engine.mask("alarm musteri=ABCDE LTD ŞTİ; kritik")
    assert inventory.split(" | ")[0] in alarm


def test_ayni_kokten_musteriler_ayni_aile_govdesini_paylasir(rules):
    rules(DEVRE)
    masked = engine.mask(
        "ABCDE LTD ŞTİ | 50M | METRO_ETHERNET\n"
        "ABCDE Telekom | 100M | MPLS\n"
        "Mavi Holding | 50M | MPLS"
    )
    first, second, third = (line.split(" | ")[0] for line in masked.splitlines())
    assert first != second
    assert _family(first) == _family(second)
    assert _family(third) != _family(first)
    assert first.endswith("-1") and second.endswith("-2")


def test_alan_degerinin_etrafindaki_bosluk_degerin_parcasi_degildir(rules):
    rules({**DEVRE, "patterns": [{"name": "p", "regex": r"^(?P<musteri>[^|]+)\|(?P<kapasite>[^|]+)\|(?P<tur>.+)$", "score": 1.0}]})
    masked = engine.mask("  ABCDE LTD  |50M|MPLS\nABCDE LTD|50M|MPLS")
    first, second = masked.splitlines()
    assert first.startswith("  msk-cust-") and "  |50M|MPLS" in first
    assert first.split()[0] == second.split("|")[0]


def test_korunan_alan_ozel_kurallardan_korunur_ama_yerlesik_tespit_calisir(rules):
    rules(DEVRE, PIPE_SEGMENT)
    masked = engine.mask("ABCDE LTD | 50M | noc@abcde.com.tr")
    # Pipe parçası kuralı kapasiteyi ve türü maskelemez...
    assert " | 50M | " in masked
    # ...ama korunan alana düşmüş bir e-posta yine de maskelenir.
    assert "noc@abcde.com.tr" not in masked
    assert "msk-mail-" in masked


def test_kayit_disindaki_parcalar_normal_taranir(rules):
    rules({**DEVRE, "patterns": [{"name": "p", "regex": r"(?P<musteri>[A-Z]+ LTD) \| (?P<kapasite>\d+M) \| (?P<tur>\w+)", "score": 1.0}]})
    masked = engine.mask("ABCDE LTD | 50M | MPLS pe=10.20.30.40")
    assert "10.20.30.40" not in masked
    assert "msk-ip-" in masked


def test_haric_tutulan_alan_degeri_maskelenmez(rules):
    rules(DEVRE)
    masked = engine.mask("ABCDE LTD ŞTİ | 50M | MPLS", exclude=["ABCDE LTD ŞTİ"])
    assert masked == "ABCDE LTD ŞTİ | 50M | MPLS"


def test_elle_isaretlenen_parcayi_iceren_alan_onu_yutar(rules):
    # Elle işaretlenen "ABCDE" alanın içinde zaten maskeleniyor; alan bütün kalmazsa
    # " LTD ŞTİ" açıkta kalırdı.
    rules(DEVRE)
    spans = engine.analyze_spans(
        "ABCDE LTD ŞTİ | 50M | MPLS", include=[{"text": "ABCDE", "entity_type": "MANUAL"}]
    )
    assert [(s["text"], s["entity_type"]) for s in spans] == [("ABCDE LTD ŞTİ", "CUSTOMER")]


def test_elle_isaretleme_alani_kismen_kesince_kalan_parca_da_maskelenir(rules):
    rules(DEVRE)
    spans = engine.analyze_spans("ABCDE LTD ŞTİ | 50M | MPLS", include=["ŞTİ | 50M"])
    assert [(s["text"], s["entity_type"]) for s in spans] == [
        ("ABCDE LTD", "CUSTOMER"), ("ŞTİ | 50M", "MANUAL"),
    ]


def test_elle_isaretlenen_parcayi_iceren_eposta_bolunmez():
    spans = engine.analyze_spans("iletisim: ahmet.yilmaz@abcde.com.tr", include=["abcde"])
    assert [(s["text"], s["entity_type"]) for s in spans] == [
        ("ahmet.yilmaz@abcde.com.tr", "EMAIL_ADDRESS"),
    ]


def test_onizleme_ile_maskeleme_ayni_alanlari_bulur(rules):
    rules(DEVRE, ALARM, PIPE_SEGMENT)
    text = "ABCDE LTD | 50M | MPLS\nalarm musteri=Mavi A.Ş.; x\nkayıt | serbest metin | 10.0.0.1"
    _, stats = engine.mask_with_stats(text)
    assert sum(stats.values()) == len(engine.analyze_spans(text))


def test_cakisan_kayitlardan_uzun_olan_kazanir(rules):
    short = {**ALARM, "entity_type": "KISA",
             "patterns": [{"name": "k", "regex": r"(?P<musteri>ABCDE)", "score": 1.0}]}
    rules(short, DEVRE)
    masked = engine.mask("ABCDE LTD ŞTİ | 50M | MPLS")
    assert store.unmask_text(masked.split(" | ")[0]) == "ABCDE LTD ŞTİ"


def test_devre_disi_kural_calismaz(rules):
    rules({**DEVRE, "enabled": False})
    assert engine.mask("ABCDE LTD | 50M | MPLS") == "ABCDE LTD | 50M | MPLS"


def test_kural_dosyasi_disaridan_degisince_motor_tazelenir(rules):
    rules()
    assert engine.mask("ABCDE LTD | 50M | MPLS") == "ABCDE LTD | 50M | MPLS"
    # reload_custom_recognizers çağrılmadan, yalnızca dosya değişir.
    recognizers.save_rule_definitions([DEVRE])
    assert engine.mask("ABCDE LTD | 50M | MPLS").startswith("msk-cust-")


# ── doğrulama ────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "change, code",
    [
        ({"fields": [{"group": "yok", "type": "CUSTOMER", "action": "mask"}]}, "err.fieldGroupMissing"),
        ({"fields": [{"group": "musteri", "type": "CUSTOMER", "action": "sil"}]}, "err.badFieldAction"),
        ({"fields": [{"group": "musteri", "type": "küçük harf", "action": "mask"}]}, "err.badTypeName"),
        ({"examples": ["hiç uymayan bir satır"]}, "err.exampleNoMatch"),
    ],
)
def test_hatali_yapilandirilmis_kural_reddedilir(change, code):
    with pytest.raises(ValueError, match=code):
        recognizers.validate_rule_definition({**DEVRE, **change})


def test_duzenlenen_kural_adi_degisince_eskisinin_yerini_alir(rules):
    rules(ALARM, DEVRE)
    recognizers.upsert_rule_definition({**DEVRE, "entity_type": "HAT"}, replaces="DEVRE")
    assert [d["entity_type"] for d in recognizers.load_rule_definitions()] == ["ALARM", "HAT"]


def test_yapilandirilmis_kural_presidioya_verilmez_ve_bolmeyi_engellemez(rules):
    rules({**DEVRE, "multiline": True})
    assert recognizers.load_custom_recognizers() == []
    assert recognizers.rules_span_lines() is False


# ── anlamlar ─────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "a, b",
    [("ABCDE LTD ŞTİ", "ABCDE Telekom"), ("Abcde Ltd. Şti.", "ABCDE A.Ş."), ("Mavi Bilişim ve Tic. Ltd.Şti.", "MAVİ")],
)
def test_kurum_adlari_kokune_indirgenir(a, b):
    assert semantics.family_key("CUSTOMER", a) == semantics.family_key("CUSTOMER", b)


def test_tumuyle_genel_kelimelerden_olusan_ad_bos_koke_dusmez():
    assert semantics.family_key("CUSTOMER", "Telekom A.Ş.") == "telekom"
    assert semantics.family_key("CUSTOMER", "Telekom A.Ş.") != semantics.family_key("CUSTOMER", "Holding A.Ş.")


@pytest.mark.parametrize("value", ["50M", "50 Mbps", "50MB", "50 mbit/s", "0.05G"])
def test_kapasite_yazimlari_esdeger(value):
    assert semantics.equivalence_key("BANDWIDTH", value) == "50M"


def test_kapasite_birimleri_arasinda_cevrilir():
    assert semantics.equivalence_key("BANDWIDTH", "1000M") == semantics.equivalence_key("BANDWIDTH", "1G") == "1G"
    assert semantics.equivalence_key("BANDWIDTH", "1.5 Gbps") == "1500M"


def test_sayi_esdegerligi_cok_uzun_rakam_dizisinde_patlamaz():
    assert semantics.equivalence_key("NUMBER", "007") == semantics.equivalence_key("NUMBER", "7") == "7"
    assert semantics.equivalence_key("NUMBER", "000") == "0"
    assert semantics.equivalence_key("NUMBER", "9" * 5000) == "9" * 5000


def test_kullanici_yerlesik_tipi_gruplayabilir(rules):
    semantics.upsert_type({"type": "IP_ADDRESS", "slug": "ip", "normalize": "exact", "group": "ipv4_24"})
    a = store.get_or_create_token("IP_ADDRESS", "10.1.2.3")
    b = store.get_or_create_token("IP_ADDRESS", "10.1.2.99")
    c = store.get_or_create_token("IP_ADDRESS", "10.1.3.1")
    assert _family(a) == _family(b) != _family(c)
    assert semantics.delete_type("IP_ADDRESS") is True
    assert semantics.type_config("IP_ADDRESS")["group"] == ""


@pytest.mark.parametrize(
    "definition, code",
    [
        ({"type": "küçük"}, "err.badTypeName"),
        ({"type": "POP", "slug": "Büyük"}, "err.badSlug"),
        ({"type": "POP", "normalize": "yok"}, "err.badNormalizer"),
        ({"type": "POP", "group": "yok"}, "err.badGroup"),
    ],
)
def test_hatali_tip_reddedilir(rules, definition, code):
    with pytest.raises(ValueError, match=code):
        semantics.upsert_type(definition)


def test_ozel_tipin_etiketi_tokende_kullanilir(rules):
    semantics.upsert_type({"type": "POP_NOKTASI", "slug": "pop"})
    assert store.get_or_create_token("POP_NOKTASI", "IST-KOZYATAGI").startswith("msk-pop-")


# ── kasa ─────────────────────────────────────────────────────────────

def test_toplu_token_alma_tekil_ile_ayni_sonucu_verir():
    pairs = [("IP_ADDRESS", f"10.0.{i // 250}.{i % 250}") for i in range(1200)]
    bulk = store.tokens_for(pairs)
    store._clear_caches()
    assert all(store.get_or_create_token(*pair) == bulk[pair] for pair in pairs)


def test_aile_uyeleri_metindeki_sirayla_numaralanir():
    tokens = store.tokens_for([("CUSTOMER", "Kuzey A.Ş."), ("CUSTOMER", "Kuzey Telekom"), ("CUSTOMER", "Kuzey Ltd")])
    assert [t.rsplit("-", 1)[1] for t in tokens.values()] == ["1", "2", "3"]


def test_aile_yeni_uyeyi_kaldigi_numaradan_surdurur():
    first = store.get_or_create_token("CUSTOMER", "Kuzey A.Ş.")
    store._clear_caches()
    second = store.get_or_create_token("CUSTOMER", "Kuzey Telekom")
    assert _family(first) == _family(second)
    assert second.endswith("-2")


def test_es_zamanli_yazimlar_ayni_tokenlari_uretir():
    pairs = [("CUSTOMER", f"Firma{i} Ltd") for i in range(200)] + [("IP_ADDRESS", f"10.9.0.{i}") for i in range(200)]
    results, errors = [], []

    def work():
        try:
            results.append(store.tokens_for(pairs))
        except Exception as exc:  # noqa: BLE001 — iş parçacığı hatası teste taşınsın
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert all(r == results[0] for r in results)
    assert len(store.list_all()) == len(pairs)


def test_aile_tokeni_cozulur_ve_bitisik_sayi_tokeni_bozmaz():
    token = store.get_or_create_token("CUSTOMER", "ABCDE LTD")
    ip = store.get_or_create_token("IP_ADDRESS", "10.0.0.1")
    text = f"{token} ve {ip}-8080"
    restored, spans, unresolved = store.unmask_with_spans(text)
    assert restored == "ABCDE LTD ve 10.0.0.1-8080"
    assert [restored[s["start"]:s["end"]] for s in spans] == ["ABCDE LTD", "10.0.0.1"]
    assert unresolved == 0


def test_cozulemeyen_tokenlar_sayilir():
    _, spans, unresolved = store.unmask_with_spans("msk-ip-1234567 msk-cust-7654321-3 msk-ip-1234567")
    assert spans == [] and unresolved == 2


def test_kasa_sunucu_tarafinda_aranir_suzulur_ve_sayfalanir():
    store.tokens_for([("CUSTOMER", "ŞİMŞEK Ltd"), ("CUSTOMER", "Şimşek Telekom"), ("IP_ADDRESS", "10.0.0.1")]
                     + [("IP_ADDRESS", f"10.1.0.{i}") for i in range(30)])
    page = store.lookup_page(q="şimşek")
    assert page["total"] == 2
    assert page["types"] == {"CUSTOMER": 2}
    family = page["rows"][0]["family"]
    assert family and store.lookup_page(family=family)["total"] == 2

    first = store.lookup_page(types=["IP_ADDRESS"], limit=10)
    second = store.lookup_page(types=["IP_ADDRESS"], limit=10, offset=10)
    assert first["total"] == 31 and len(first["rows"]) == 10
    assert not {r["token"] for r in first["rows"]} & {r["token"] for r in second["rows"]}
    assert store.lookup_page(q="10.0.0.1")["total"] == 1
    assert store.lookup_page(q="%")["total"] == 0


def test_eski_kasaya_aile_sutunu_eklenir(tmp_path, monkeypatch):
    import sqlite3

    old = tmp_path / "old.db"
    with sqlite3.connect(old) as conn:
        conn.execute("CREATE TABLE mappings (token TEXT PRIMARY KEY, entity_type TEXT NOT NULL,"
                     " original_value TEXT NOT NULL, created_at TEXT NOT NULL,"
                     " UNIQUE(entity_type, original_value))")
        conn.execute("INSERT INTO mappings VALUES ('msk-ip-1234567', 'IP_ADDRESS', '10.0.0.1', '2026-01-01')")
    original = store.DB_PATH
    monkeypatch.setattr(store, "DB_PATH", old)
    try:
        assert store.unmask_text("msk-ip-1234567") == "10.0.0.1"
        assert store.get_or_create_token("CUSTOMER", "ABCDE LTD").count("-") == 3
    finally:
        store.DB_PATH = original
        store._connection()


# ── performans yolları sonucu değiştirmez ────────────────────────────

def test_telefon_kisayolu_presidio_ile_ayni_sonucu_verir():
    from presidio_analyzer.predefined_recognizers import PhoneRecognizer

    lines = [
        "Musteri aradi 0532 123 45 67, ikinci hat +90 212 555 12 12",
        "+49 30 1234567 / +1 (212) 555-1234 ref 33 192.168.1.1 2026-10-22 12:00:01",
        "kart 4111 1111 1111 1111 iban TR33 0006 1005 1978 6457 8413 26",
        "kısa: 112 155 1234 12345 030 1234",
    ]
    fast = engine.LocalPhoneRecognizer(supported_regions=engine.PHONE_REGIONS)
    for line in lines:
        expected = PhoneRecognizer.analyze(fast, line, ["PHONE_NUMBER"])
        actual = fast.analyze(line, ["PHONE_NUMBER"])
        assert [(r.start, r.end) for r in actual] == [(r.start, r.end) for r in expected]


def test_tekrar_eden_satirlar_tek_seferde_analiz_edilir_ama_hepsi_maskelenir(rules, monkeypatch):
    calls = []
    original = engine._analyze_lines
    monkeypatch.setattr(engine, "_analyze_lines", lambda a, lines, *rest: calls.append(len(lines)) or original(a, lines, *rest))
    text = "\n".join(["sunucu 10.0.0.1 kapalı"] * 40 + ["yedek 10.0.0.2"])
    masked, stats = engine.mask_with_stats(text)
    assert calls == [2]
    assert stats == {"IP_ADDRESS": 41}


@pytest.mark.slow
def test_paralel_analiz_tek_surecle_ayni_sonucu_verir(rules, monkeypatch):
    rules(PIPE_SEGMENT)
    lines = [
        f"kayit {i} | Firma{i % 37} Ltd | 10.{i % 250}.0.{i % 200} | user{i}@ornek.com | +90 532 {100 + i % 900} 45 67"
        for i in range(400)
    ]
    text = "\n".join(lines)
    monkeypatch.setenv("SUBROSA_WORKERS", "1")
    sequential = [(r.start, r.end, r.entity_type) for r in engine.detect(text)]

    monkeypatch.setenv("SUBROSA_WORKERS", "2")
    monkeypatch.setattr(engine, "PARALLEL_MIN_LINES", 50)
    monkeypatch.setattr(engine, "COLD_POOL_MIN_LINES", 50)
    used = []
    original = engine._analyze_parallel
    monkeypatch.setattr(engine, "_analyze_parallel", lambda *a: used.append(1) or original(*a))
    parallel = [(r.start, r.end, r.entity_type) for r in engine.detect(text)]
    assert used and parallel == sequential


# ── kayıt çıkarma ve karşılaştırma ───────────────────────────────────

def test_kayitlar_alanlariyla_cikarilir(rules):
    rules(DEVRE)
    records = engine.extract_records("başlık\nABCDE LTD | 50M | MPLS\nMavi A.Ş. | 1G | METRO")
    assert [r["line"] for r in records] == [2, 3]
    assert [(f["name"], f["value"]) for f in records[0]["fields"]] == [
        ("musteri", "ABCDE LTD"), ("kapasite", "50M"), ("tur", "MPLS")]


def test_iki_kaynak_alan_alan_karsilastirilir(rules):
    rules(DEVRE)
    a = engine.mask("ABCDE LTD ŞTİ | 50M | METRO_ETHERNET\nMavi Holding | 1G | MPLS")
    b = "ABCDE Telekom | 50 M | MPLS\nZirve Enerji | 100M | MPLS"
    result = engine.compare_texts(a, b)
    assert result["summary"]["records_a"] == result["summary"]["records_b"] == 2

    pair = next(p for p in result["pairs"] if p["a"]["fields"][0]["value"] == "ABCDE LTD ŞTİ")
    relations = {f["name"]: f["relation"] for f in pair["fields"]}
    assert relations == {"musteri": "family", "kapasite": "same", "tur": "different"}
    # Karşılaştırma kasaya yazmaz: B tarafındaki ham değerin token'ı yok.
    musteri = next(f for f in pair["fields"] if f["name"] == "musteri")
    assert musteri["a_token"] and musteri["b_token"] is None


def test_benzerlik_notu_yalnizca_token_icerir(rules):
    rules(DEVRE)
    document = engine.mask_document(
        "ABCDE Teknik LTD | 50M | MPLS\nABCDEF Teknik LTD | 50M | MPLS\nZirve Holding | 1G | MPLS", relations=True
    )
    assert document["relations"], document
    assert "ABCDE" not in document["legend"]
    first, second = document["masked"].splitlines()[:2]
    assert first.split(" | ")[0] in document["legend"] and second.split(" | ")[0] in document["legend"]


def test_akis_icin_satir_asan_kural_engeldir(rules):
    rules(DEVRE)
    assert engine.can_stream() is True
    assert engine.can_stream(include_ner=True) is False
    rules({**DEVRE, "multiline": True})
    assert engine.can_stream() is False


# ── inceleme bulguları ───────────────────────────────────────────────


def test_yerlesik_tip_adli_ozel_kural_acik_alandaki_kisisel_veriyi_birakmaz(rules):
    not_kept = {
        "entity_type": "NOTLU",
        "patterns": [{"name": "n", "regex": r"^(?P<musteri>[^|\n]+?) \| (?P<kap>\d+M) \| (?P<not>[^\n]+)$", "score": 1.0}],
        "fields": [
            {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
            {"group": "kap", "type": "BANDWIDTH", "action": "keep"},
            {"group": "not", "type": "TEXT", "action": "keep"},
        ],
    }
    phone_rule = {"entity_type": "PHONE_NUMBER", "patterns": [{"name": "d", "regex": r"\bdahili \d{4}\b", "score": 0.8}]}
    rules(not_kept, phone_rule)
    masked = engine.mask("ABCDE LTD | 50M | yetkili ali@ornek.com +90 532 123 45 67")
    assert "ali@ornek.com" not in masked and "532 123" not in masked
    assert "| 50M | yetkili msk-mail-" in masked


def test_acik_alandan_tasan_ozel_kural_parcasi_maskelenir(rules):
    narrow = {
        "entity_type": "DAR",
        "patterns": [{"name": "d", "regex": r"^(?P<musteri>[^|\n]+?)[ \t]*\|[ \t]*(?P<kapasite>\d+[MG])\b", "score": 1.0}],
        "fields": [
            {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
            {"group": "kapasite", "type": "BANDWIDTH", "action": "keep"},
        ],
    }
    rules(narrow, PIPE_SEGMENT)
    spans = engine.analyze_spans("ABCDE LTD | 50M yedek hat sorumlu Ahmet Yilmaz | METRO")
    texts = [s["text"] for s in spans]
    assert "50M" not in " ".join(texts)
    assert "yedek hat sorumlu Ahmet Yilmaz" in texts


def test_alan_kaydin_icindeki_eposta_yerel_kismini_acikta_birakmaz(rules):
    domain = {
        "entity_type": "ALAN_ADI",
        "patterns": [{"name": "a", "regex": r"@(?P<alan>[a-z]+)\.com\.tr", "score": 1.0}],
        "fields": [{"group": "alan", "type": "CUSTOMER", "action": "mask"}],
    }
    rules(domain)
    masked = engine.mask("iletisim: ahmet.yilmaz@abcde.com.tr")
    assert "ahmet.yilmaz" not in masked and "abcde" not in masked


def test_satir_asan_kayit_kurali_bloklara_bolmeden_bagimsizdir(rules):
    # multiline demeyen kural satır sınırını aşmaz; aşsaydı akışla (bloklar) ve tek
    # parça maskeleme farklı sonuç verirdi.
    cross = {
        "entity_type": "IKI_SATIR",
        "patterns": [{"name": "c", "regex": r"^Musteri:[ \t]*(?P<musteri>[^\n]+?)[ \t]*\nKapasite:[ \t]*(?P<k>\d+M)", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "k", "type": "BANDWIDTH", "action": "keep"}],
    }
    rules(cross)
    text = "Musteri: ABCDE LTD\nKapasite: 50M"
    assert engine.extract_records(text) == []
    cross["multiline"] = True
    rules(cross)
    (record,) = engine.extract_records(text)
    assert record["fields"][0]["value"] == "ABCDE LTD"
    assert engine.can_stream() is False


def test_yapilandirilmis_kuralin_deny_listesi_calismaya_devam_eder(rules):
    devre = {**DEVRE, "deny_list": ["Gizli Firma"]}
    rules(devre)
    masked = engine.mask("Bugun Gizli Firma aradi\nABCDE LTD | 50M | MPLS")
    assert "Gizli Firma" not in masked
    assert "msk-cust-" in masked


def test_deny_listesi_acik_alanda_da_maskelenir(rules):
    keep_all = {
        "entity_type": "NOTLAR",
        "patterns": [{"name": "n", "regex": r"^not: (?P<not>[^\n]+)$", "score": 1.0}],
        "fields": [{"group": "not", "type": "TEXT", "action": "keep"}],
    }
    rules(keep_all, {"entity_type": "MUSTERI_ADI", "deny_list": ["Gizli Firma"]})
    assert "Gizli Firma" not in engine.mask("not: Gizli Firma aradi")


def test_rakamla_bitisik_alanin_tokeni_baska_uyeye_donusmez(rules):
    glued = {
        "entity_type": "BITISIK",
        "patterns": [{"name": "b", "regex": r"\b(?P<musteri>[A-Z]+)(?P<no>\d)\b", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "no", "type": "NUMBER", "action": "keep"}],
    }
    rules(glued)
    text = "ABCDE5 ve ABCDE15"
    masked = engine.mask(text)
    assert engine.unmask(masked) == text
    assert store.unmask_with_spans(masked)[2] == 0


def test_elle_isaretleme_rakamla_bitisikse_geri_donusum_bozulmaz():
    text = "kod ABC123 hazir"
    masked = engine.mask(text, include=["ABC"])
    assert engine.unmask(masked) == text


def test_yeniden_adlandirma_baska_kuralin_uzerine_yazamaz(rules):
    rules({"entity_type": "SUNUCU", "patterns": [{"name": "s", "regex": r"srv-\d{4}", "score": 0.8}]},
          {"entity_type": "DEVRE", "patterns": [{"name": "d", "regex": r"DV\d{6}", "score": 0.8}]})
    with pytest.raises(ValueError, match="err.nameTaken"):
        recognizers.upsert_rule_definition(
            {"entity_type": "DEVRE", "patterns": [{"name": "s", "regex": r"srv-\d{4}", "score": 0.8}]},
            replaces="SUNUCU",
        )
    assert [d["entity_type"] for d in recognizers.load_rule_definitions()] == ["SUNUCU", "DEVRE"]


def test_cakisma_cozumu_buyuk_girdide_dogrusal_olcelenir(rules):
    import time

    rules(PIPE_SEGMENT)
    line = "kayıt 4821 | ABCDE LTD | 10.0.{i}.1 | ali{i}@ornek.com | serbest metin"
    text = "\n".join(line.format(i=i % 250) + f" {i}" for i in range(20000))
    started = time.perf_counter()
    spans = engine.detect(text)
    elapsed = time.perf_counter() - started
    assert len(spans) >= 80000
    assert elapsed < 30  # eskiden karesel: ortadan ekleme alan sayısıyla büyüyordu


def test_karsilastirma_listeleri_sinirlanir_ozet_tam_kalir(rules):
    rules(DEVRE)
    a = "\n".join(f"Musteri{i} LTD | 50M | MPLS" for i in range(30))
    b = "\n".join(f"Musteri{i} LTD | 100M | MPLS" for i in range(30))
    result = engine.compare_texts(a, b, limit=5)
    assert result["summary"]["matched"] == 30
    assert len(result["pairs"]) == 5


def test_ayni_adli_ozel_desen_yerlesik_telefonu_acik_alandaki_yutmaz(rules):
    notlu = {
        "entity_type": "NOTLU",
        "patterns": [{"name": "n", "regex": r"^(?P<musteri>[^|\n]+?) \| (?P<not>[^\n]+)$", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "not", "type": "TEXT", "action": "keep"}],
    }
    phone_rule = {"entity_type": "PHONE_NUMBER",
                  "patterns": [{"name": "t", "regex": r"\+90 ?5\d{2} ?\d{3} ?\d{2} ?\d{2}", "score": 0.8}]}
    rules(notlu, phone_rule)
    masked = engine.mask("ABCDE LTD | yetkili +90 532 123 45 67")
    assert "532" not in _acik(masked) and "msk-tel-" in masked


def test_deny_listesini_kapsayan_ayni_kuralin_deseni_onu_yutmaz(rules):
    keep_all = {
        "entity_type": "NOTLAR",
        "patterns": [{"name": "n", "regex": r"^not: (?P<not>[^\n]+)$", "score": 1.0}],
        "fields": [{"group": "not", "type": "TEXT", "action": "keep"}],
    }
    customer = {"entity_type": "MUSTERI_ADI", "deny_list": ["Gizli Firma"],
                "patterns": [{"name": "m", "regex": r"musteri \w+ \w+", "score": 1.0}]}
    rules(keep_all, customer)
    assert "Gizli Firma" not in engine.mask("not: musteri Gizli Firma aradi")


def test_kayit_no_kazaninca_telefonun_geri_kalani_da_maskelenir(rules):
    rules({"entity_type": "RECORD_ID",
           "patterns": [{"name": "r", "regex": r"(?P<value>\d+)[ \t]*(?=\|)", "score": 1.0}]})
    text = "tel +90 532 123 45 67 | x\nsrc 10.0.0.1| y"
    masked = engine.mask(text)
    assert "532" not in _acik(masked) and "10.0.0" not in masked
    assert engine.unmask(masked) == text


def test_cakisan_elle_isaretlemelerin_hicbiri_acikta_kalmaz():
    text = "Ahmet Yilmaz Insaat A.S. aradi"
    masked = engine.mask(text, include=["Ahmet Yilmaz", "Yilmaz Insaat A.S."])
    assert "Ahmet" not in masked and "Yilmaz" not in masked
    assert engine.unmask(masked) == text


def test_acik_alandaki_ic_ice_kaydin_maske_alani_maskelenir(rules):
    notlu = {
        "entity_type": "NOTLU",
        "patterns": [{"name": "n", "regex": r"^not (?P<musteri>[^|\n]+?) \| (?P<k>\d+M) \| (?P<not>[^\n]+)$",
                      "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "k", "type": "BANDWIDTH", "action": "keep"},
                   {"group": "not", "type": "TEXT", "action": "keep"}],
    }
    rules(notlu, ALARM)
    masked = engine.mask("not ABCDE LTD | 20M | alarm musteri=Gizli Holding; kontrol")
    assert "Gizli Holding" not in masked and "| 20M |" in masked


@pytest.mark.parametrize("spelling", ["Şahin İnşaat", "ŞAHİN İNŞAAT", "SAHIN INSAAT", "Sahin Insaat",
                                      "ŞAHIN INŞAAT", "şahin inşaat"])
def test_deny_listesi_turkce_harf_yazimlarina_duyarsizdir(rules, spelling):
    rules({"entity_type": "MUSTERI_ADI", "deny_list": ["Şahin İnşaat"]})
    assert spelling not in engine.mask(f"bugun {spelling} aradi")
    assert "Şahinler" in engine.mask("Şahinler aradi")


def test_satiri_asabilen_desen_buyuk_metinde_dogrusal_kalir(rules):
    import time

    loose = {
        "entity_type": "GEVSEK",
        "patterns": [{"name": "g", "regex": r"^(?P<musteri>[^|]+)\|(?P<k>[^|]+)\|(?P<t>.+)$", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "k", "type": "BANDWIDTH", "action": "keep"},
                   {"group": "t", "type": "SERVICE_TYPE", "action": "keep"}],
    }
    rules(loose)
    text = "ABCDE|50M|MPLS\n" + "\n".join(f"log satiri {i} sorunsuz" for i in range(8000))
    started = time.perf_counter()
    records = engine.extract_records(text)
    assert time.perf_counter() - started < 2
    assert [r["fields"][0]["value"] for r in records] == ["ABCDE"]


def test_karsilastirma_kayda_yaslanan_serbest_degeri_kaybetmez(rules):
    ist = {
        "entity_type": "IST",
        "patterns": [{"name": "i", "regex": r"^IST-(?P<no>\d{6}) \| (?P<musteri>[^|\n]+?) \|", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"}],
    }
    rules(ist, PIPE_SEGMENT)
    text = "IST-000001 | Kuzey Telekom | Ahmet Yilmaz | 10M\n"
    values = [v["a"] for v in engine.compare_texts(text, text)["values"]]
    assert "Ahmet Yilmaz" in values


def test_karsilastirmada_acik_alan_girdideki_tokenlariyla_doner(rules):
    rules({
        "entity_type": "NOTLU",
        "patterns": [{"name": "n", "regex": r"^(?P<musteri>[^|\n]+?)\|(?P<notu>[^\n]+)$", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "notu", "type": "DESCRIPTION", "action": "keep"}],
    })
    masked = engine.mask("ACME LTD|arayın veli@acme.com")
    assert "veli@acme.com" not in masked
    pair = engine.compare_texts(masked, masked)["pairs"][0]
    (field,) = [f for f in pair["fields"] if f["name"] == "notu"]
    assert field["a"] == "arayın veli@acme.com"
    assert field["a_shown"] == field["b_shown"] == masked.split("|", 1)[1]
    assert [f["shown"] for f in pair["a"]["fields"]] == [None, masked.split("|", 1)[1]]


# ── kayıt doğruluğu ──────────────────────────────────────────────────

# Pipe'lı devre kaydı; hizmet türü ile kapasite açık kalır, sondaki "_M" alan değildir.
HAT = {
    "entity_type": "HAT",
    "patterns": [{
        "name": "hat",
        "regex": r"^[ \t]*(?P<id>[^|\s]+)[ \t]*\|[ \t]*(?P<musteri>[^|\n]*[^|\s])[ \t]*\|"
                 r"[ \t]*(?P<site>[^|\n]*[^|\s])[ \t]*\|[ \t]*(?P<tur>[A-Z]+(?:_[A-Z]+)*?)_"
                 r"(?P<kap>\d+[ \t]*[KMGT])[ \t]*_[A-Z]+[ \t]*$",
        "score": 1.0,
    }],
    "fields": [
        {"group": "id", "type": "IMT_ID", "action": "mask"},
        {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
        {"group": "site", "type": "SITE", "action": "mask"},
        {"group": "tur", "type": "SERVICE_TYPE", "action": "keep"},
        {"group": "kap", "type": "BANDWIDTH", "action": "keep"},
    ],
    "examples": ["100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK|ME_20M_M"],
}

# Sihirbazın eski sürümünün kaydettiği türden sabit genişlikli kural: ayraçları
# "herhangi bir karakter" sayar, 71 karakterden uzun her satırla eşleşir.
SABIT = {
    "entity_type": "SABIT",
    "patterns": [{
        "name": "sabit",
        "regex": r"^(?P<imt_id>[^\n]{12})[^\n]{1}(?P<musteri>[^\n]{28})[^\n]{1}(?P<lokasyon>[^\n]{20})"
                 r"[^\n]{1}(?P<tur>[^\n]{2})[^\n]{1}(?P<kapasite>[^\n]{3})[^\n]*$",
        "score": 1.0,
    }],
    "fields": [
        {"group": "imt_id", "type": "IMT_ID", "action": "mask"},
        {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
        {"group": "lokasyon", "type": "SITE", "action": "mask"},
        {"group": "tur", "type": "SERVICE_TYPE", "action": "keep"},
        {"group": "kapasite", "type": "BANDWIDTH", "action": "keep"},
    ],
    "examples": [
        "100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK     |ME_20M_M",
        "642615794270|LİMAN DEPOLAMA HİZMETLERİ|KOCASİNAN|INTERNET_ACCESS_100M_M",
    ],
}


def _spans(text, **kwargs):
    return [(s["text"], s["entity_type"]) for s in engine.analyze_spans(text, **kwargs)]


def test_eslesen_kaydin_icinde_ozel_kurala_artik_parca_kalmaz(rules):
    # "ME_20M_M" pipe parçası açık alanlara dokunuyor; kaydın içinde kalan "_M"
    # ayrı bir token olmamalı.
    rules(HAT, PIPE_SEGMENT)
    assert _spans("100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK|ME_20M_M") == [
        ("100007731204", "IMT_ID"), ("02-KUZEY LOJISTIK DEPOLAMA A", "CUSTOMER"), ("KADIKOY-MODA SK", "SITE"),
    ]


def test_kaydin_isaretlenmemis_hucresi_yine_taranir(rules):
    cell = {
        "entity_type": "HUCRE",
        "patterns": [{"name": "c", "regex": r"^(?P<id>\d{12})\|(?P<musteri>[^|\n]+)\|[^|\n]*\|(?P<tur>[A-Z_]+)$",
                      "score": 1.0}],
        "fields": [{"group": "id", "type": "IMT_ID", "action": "mask"},
                   {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "tur", "type": "SERVICE_TYPE", "action": "keep"}],
    }
    rules(cell, PIPE_SEGMENT)
    assert _spans("100007731204|KUZEY LOJISTIK|Ali Veli|METRO_ETHERNET") == [
        ("100007731204", "IMT_ID"), ("KUZEY LOJISTIK", "CUSTOMER"), ("Ali Veli", "DESCRIPTION"),
    ]


# Zaman damgalı, sonunda işaretlenmemiş bir not hücresi olan kayıt; örneği pipe taşır.
DAMGALI = {
    "entity_type": "DAMGALI",
    "patterns": [{
        "name": "damgali",
        "regex": r"^(?:[^|\n]*?\s)?(?P<id>\d{12})\|(?P<musteri>[^|\n]+)\|"
                 r"(?P<tur>[A-Z]+(?:_[A-Z]+)*?)_(?P<kap>\d+[KMGT])_[A-Z]+\|[^|\n]*$",
        "score": 1.0,
    }],
    "fields": [
        {"group": "id", "type": "IMT_ID", "action": "mask"},
        {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
        {"group": "tur", "type": "SERVICE_TYPE", "action": "keep"},
        {"group": "kap", "type": "BANDWIDTH", "action": "keep"},
    ],
    "examples": ["2026-10-21 09:14:07 100007731204|KUZEY LOJISTIK|METRO_ETHERNET_2M_M|Ali Veli"],
}
HER_SAYI = {"entity_type": "SAYI", "patterns": [{"name": "s", "regex": r"\b\d+\b", "score": 0.8}]}


def test_alan_tasiyan_hucre_ozel_kurallardan_butunuyle_korunur(rules):
    # Zaman damgası kimlikle, "_M" hizmet türüyle aynı hücrede: her sayıyı ya da her
    # pipe parçasını yakalayan kural onları ayrı token yapmaz. Alansız not hücresi taranır.
    rules(DAMGALI, HER_SAYI, PIPE_SEGMENT)
    text = "2026-10-21 09:14:07 100007731204|KUZEY LOJISTIK|METRO_ETHERNET_2M_M|Ali Veli"
    assert _spans(text) == [
        ("100007731204", "IMT_ID"), ("KUZEY LOJISTIK", "CUSTOMER"), ("Ali Veli", "DESCRIPTION"),
    ]
    # Ayracı bilinmeyen (örneksiz) kuralda yalnızca alana dokunan tespit kırpılır.
    rules({**DAMGALI, "examples": []}, HER_SAYI, PIPE_SEGMENT)
    assert ("2026", "SAYI") in _spans(text)


def test_cozumde_olusan_parca_haric_tutulabilir(rules):
    # E-posta alanla kesişince "musteri=" parçası e-posta olarak kalıyor; önizlemede
    # bu parçanın işareti kaldırılınca geri gelmemeli.
    domain = {
        "entity_type": "ALAN_ADI",
        "patterns": [{"name": "a", "regex": r"musteri=(?P<c>[a-z]+)\b", "score": 1.0}],
        "fields": [{"group": "c", "type": "CUSTOMER", "action": "mask"}],
    }
    rules(domain)
    text = "musteri=acme@x.com.tr ulasildi"
    assert ("musteri=", "EMAIL_ADDRESS") in _spans(text)
    assert _spans(text, exclude=["musteri="]) == [("acme", "CUSTOMER"), ("@x.com.tr", "EMAIL_ADDRESS")]


def test_ayraca_oturmayan_sabit_genislikli_kayit_reddedilir(rules):
    rules(SABIT)
    aligned = "100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK     |ME_20M_M"
    (record,) = engine.extract_records(aligned)
    assert [f["value"] for f in record["fields"]] == [
        "100007731204", "02-KUZEY LOJISTIK DEPOLAMA A", "KADIKOY-MODA SK", "ME", "20M",
    ]
    # Hücreleri kayan satır: sabit sütunlar müşteriyi "...|KO" diye bölerdi.
    misaligned = "642615794270|LİMAN DEPOLAMA HİZMETLERİ|KOCASİNAN|INTERNET_ACCESS_100M_M"
    prose = "Musteri KUZEY LOJISTIK aradi, devre 100007731204 kesik, irtibat ops@ornek.com.tr"
    assert len(prose) > 71
    assert engine.extract_records(misaligned) == engine.extract_records(prose) == []
    assert ("ops@ornek.com.tr", "EMAIL_ADDRESS") in _spans(prose)
    # Ayraç örneklerden gelir; örneği olmayan kural eskisi gibi her eşleşmeyi kabul eder.
    rules({**SABIT, "examples": []})
    assert len(engine.extract_records(misaligned)) == 1


def test_kayitta_maskelenen_deger_ayni_metnin_serbest_satirinda_da_maskelenir(rules):
    rules(HAT)
    text = (
        "100007731204|KUZEY LOJISTIK A.S.|KADIKOY-MODA SK|ME_20M_M\n"
        "N/A|YAPRAK AMBALAJ SAN. TİC.|MURATPAŞA|METRO_ETHERNET_2M_M\n"
        "Bugun KUZEY LOJISTIK A.S. aradi, N/A kayitli METRO_ETHERNET hatti; 100007731204 ve 9100007731204"
    )
    masked = engine.mask(text)
    record, _, prose = masked.split("\n")
    customer = record.split("|")[1]
    assert prose.startswith(f"Bugun {customer} aradi")
    assert "100007731204 " not in prose
    # Kısa değerler ("N/A"), açık alanlar (hizmet türü) ve daha uzun bir rakam
    # dizisinin içindeki geçiş yayılmaz.
    assert "N/A kayitli METRO_ETHERNET hatti" in prose
    assert prose.endswith(" ve 9100007731204")
    assert engine.unmask(masked) == text


def test_yayilan_deger_alt_cizgiyle_baglanan_sozcugun_icinde_maskelenmez(rules):
    # Lokasyon "METRO" serbest satırda maskelenir ama "METRO_ETHERNET" hizmet türünün
    # (kayıttaki açık alanın da) içinde değil.
    rules(HAT)
    text = "100007731204|KUZEY LOJISTIK A.S.|METRO|METRO_ETHERNET_2M_M\nMETRO sahasinda METRO_ETHERNET arizasi"
    record, prose = engine.mask(text).split("\n")
    site = record.split("|")[2]
    assert site.startswith("msk-")
    assert record.endswith(f"|{site}|METRO_ETHERNET_2M_M")
    assert prose == f"{site} sahasinda METRO_ETHERNET arizasi"


def test_yayilan_deger_elle_isaretlemeyi_ezmez(rules):
    rules(HAT)
    text = "100007731204|KUZEY LOJISTIK A.S.|KADIKOY-MODA SK|ME_20M_M\nnot: KUZEY LOJISTIK A.S. aradi"
    spans = _spans(text, include=[{"text": "KUZEY", "entity_type": "MANUAL"}])
    # Kayıt alanı elle işaretlenen parçayı yutar (mevcut kural); serbest satırdaki
    # geçiş ise onu yutamaz, kalan kısmı alanın tipiyle maskelenir.
    assert spans[1] == ("KUZEY LOJISTIK A.S.", "CUSTOMER")
    assert spans[-2:] == [("KUZEY", "MANUAL"), ("LOJISTIK A.S.", "CUSTOMER")]


def test_yayilma_buyuk_kayit_dokumunde_dogrusal_kalir(rules):
    import time

    rules(HAT)
    # Binlerce değer aynı sözcükle başlar ("MUSTERI ..."); her biri tek tek aranmamalı.
    text = "\n".join(
        f"{100000000000 + i}|MUSTERI {i} LOJISTIK A|SITE{i % 500} MAH|ME_20M_M" for i in range(20000)
    )
    fields, _ = engine._structured_spans(text, set())
    started = time.perf_counter()
    spans = engine._propagated_spans(text, fields)
    assert time.perf_counter() - started < 3
    assert len(spans) == len(fields)


def test_ic_ice_acik_alanlardaki_kaydin_maske_alani_maskelenir(rules):
    outer = {
        "entity_type": "DIS",
        "patterns": [{"name": "o", "regex": r"^ref (?P<all>x (?P<inner>[a-z]+) [^\n]*)$", "score": 1.0}],
        "fields": [{"group": "all", "type": "TEXT", "action": "keep"},
                   {"group": "inner", "type": "TEXT", "action": "keep"}],
    }
    rules(outer, ALARM)
    assert _spans("ref x abc alarm musteri=Gizli Holding; son") == [("Gizli Holding", "CUSTOMER")]


def test_bozuk_kayitli_kural_tespiti_dusurmez(rules):
    # Dosya elle ya da başka bir sürümle düzenlenmiş olabilir; kayıt doğrulamasından
    # geçmemiş kurallar atlanır, sağlam olanlar çalışmaya devam eder.
    rules(
        {"entity_type": "BOZUK", "patterns": [{"name": "b", "regex": "([a-", "score": 0.8}]},
        {"entity_type": "BOS", "patterns": [{"name": "b", "regex": r"\d*", "score": 0.8}]},
        {**ALARM, "entity_type": "BOZUK_KAYIT", "patterns": [{"name": "k", "regex": "(?P<musteri>[", "score": 1.0}]},
        {**ALARM, "entity_type": "GRUPSUZ", "patterns": [{"name": "g", "regex": r"musteri:(?P<x>\w+)", "score": 1.0}]},
        DEVRE,
    )
    assert _spans("ABCDE LTD | 50M | MPLS\nsunucu 10.0.0.1") == [
        ("ABCDE LTD", "CUSTOMER"), ("10.0.0.1", "IP_ADDRESS"),
    ]
    # Bozuk desenlerin eşleşeceği satırlar: atlanmasalar GRUPSUZ olmayan grubu arar
    # (IndexError), BOS her sayıyı maskelerdi.
    assert _spans("musteri:abc kayit 7") == []
    assert _spans("port 7 vlan 120") == []


def test_hucreyi_bolen_kayit_ornegi_kaydedilmez():
    with pytest.raises(ValueError, match="err.exampleSplit"):
        recognizers.validate_rule_definition(SABIT)
    # Hizalı örnekler hücreleri bölmez; aynı desen onlarla kaydedilebilir.
    recognizers.validate_rule_definition({**SABIT, "examples": SABIT["examples"][:1]})
    recognizers.validate_rule_definition(HAT)


def test_eski_bolen_kural_ac_kapa_ve_yeniden_adlandirmayla_kaydedilir(rules):
    # Bu denetimden önce kaydedilmiş kural kilitlenmemeli: arayüzün aç/kapa anahtarı
    # kuralın tamamını yeniden gönderir.
    rules(SABIT)
    recognizers.upsert_rule_definition({**SABIT, "enabled": False})
    recognizers.upsert_rule_definition({**SABIT, "entity_type": "SABIT_ESKI"}, replaces="SABIT")
    assert [d["entity_type"] for d in recognizers.load_rule_definitions()] == ["SABIT_ESKI"]
    # Deseni değişen kural ise yeni kayıt sayılır ve denetlenir.
    changed = {**SABIT, "entity_type": "SABIT_ESKI",
               "patterns": [{**SABIT["patterns"][0], "regex": SABIT["patterns"][0]["regex"].replace("*$", "*?$")}]}
    with pytest.raises(ValueError, match="err.exampleSplit"):
        recognizers.upsert_rule_definition(changed)


# ── ikinci inceleme: ayraç denetimi, hücre sahiplenme, yayılma ───────

def test_satirin_bir_kismini_eslesen_kural_kendi_orneklerini_maskeler(rules):
    # Örnekler satırın tamamı, desen yalnızca müşteri ve devre hücrelerini kapsar. Ayraç
    # sayısı örnek satırından ölçülseydi (5 sekme) eşleşme (1 sekme) hiç kayıt sayılmazdı.
    rules({
        "entity_type": "SEKMELI",
        "patterns": [{"name": "s", "regex": r"(?P<musteri>[A-Z][^\t\n]+)\t(?P<devre>\d{12})", "score": 1.0}],
        "fields": [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
                   {"group": "devre", "type": "IMT_ID", "action": "mask"}],
        "examples": ["21.10.2026\tIST\tKUZEY LOJISTIK DEPOLAMA A\t100007731204\tME_20M_M\tacik"],
    })
    for line, customer, circuit in [
        ("21.10.2026\tIST\tKUZEY LOJISTIK DEPOLAMA A\t100007731204\tME_20M_M\tacik",
         "KUZEY LOJISTIK DEPOLAMA A", "100007731204"),
        ("22.10.2026\tANK\tGUNEY TEKSTIL\t100007731299\tME_10M_M\tkapali", "GUNEY TEKSTIL", "100007731299"),
    ]:
        assert (customer, "CUSTOMER") in _spans(line) and (circuit, "IMT_ID") in _spans(line)


NOTLU_KAYIT = {
    "entity_type": "KAYIT_NOT",
    "patterns": [{"name": "k", "regex": r"^(?P<id>\d+)\|(?P<musteri>[^|\n]+)\|(?P<notu>[^\n]*)$", "score": 1.0}],
    "fields": [{"group": "id", "type": "IMT_ID", "action": "mask"},
               {"group": "musteri", "type": "CUSTOMER", "action": "mask"},
               {"group": "notu", "type": "TEXT", "action": "keep"}],
    "examples": ["100007731204|KUZEY LOJISTIK|ariza giderildi"],
}
HOSTNAME = {"entity_type": "HOSTNAME", "patterns": [{"name": "h", "regex": r"\b[A-Z]{3}-[A-Z]{3}-PE\d{2}\b",
                                                      "score": 0.8}]}
TICKET = {"entity_type": "TICKET", "patterns": [{"name": "t", "regex": r"\bTT-\d{6}\b", "score": 0.8}]}


def test_acik_alanin_ayrac_tasimasi_maskelenecek_alanlari_acikta_birakmaz(rules):
    # Serbest not hücreler arasına taşsa da hizalı kimlik ve müşteri maskelenir; taşan not
    # ise sahiplenilmez, özel kurallar onu yine tarar.
    rules(NOTLU_KAYIT, HOSTNAME)
    assert _spans("100007731205|GUNEY TEKSTIL|ariza | tekrar acildi") == [
        ("100007731205", "IMT_ID"), ("GUNEY TEKSTIL", "CUSTOMER"),
    ]
    assert ("IST-KDK-PE01", "HOSTNAME") in _spans("100007731205|GUNEY TEKSTIL|IST-KDK-PE01 | tekrar acildi")


def test_sabit_genislikli_kuralda_ayraci_tasiyan_acik_alan_kaydi_reddeder(rules):
    # Sabit genişlikli desende ayraç geçmez; açık sütuna "|" düşmesi satırın kaydığıdır.
    # Kabul edilseydi 20 karakterlik lokasyon penceresinden taşan "PE01 X" ya da " 1"
    # açıkta kalırdı; reddedilince genel kural lokasyon hücresini bütün maskeler.
    rules(SABIT, PIPE_SEGMENT)
    for row, site in [
        ("100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY CAD IST-KDK-PE01 X|ME_10M_M",
         "KADIKOY CAD IST-KDK-PE01 X"),
        ("100007731204|GAMA ENERJI URETIM VE TICARE|BESIKTAS-ABBASAGA CD 1|ME_10M_M", "BESIKTAS-ABBASAGA CD 1"),
    ]:
        assert engine.extract_records(row) == []
        assert (site, "DESCRIPTION") in _spans(row)


@pytest.mark.parametrize("regex, delimiter, literal", [
    (r"^(?P<id>\d+)[ \t]*\|(?P<musteri>[^|\n]+)", "|", True),
    (r"^(?P<id>[^\n]{12})[^\n]{1}(?P<musteri>[^|\n]+)", "|", False),  # yalnızca sınıfın içinde
    (r"(?P<id>\d+)\\|x", "|", False),  # kaçışlı ters bölü, ardından seçenek
    (r"(?P<musteri>[^\t\n]+)\t(?P<id>\d+)", "\t", True),
    ("(?P<musteri>\\w+)\t(?P<id>\\d+)", "\t", True),  # harfiyen sekme
    (r"(?P<musteri>[^\t\n]+)", "\t", False),
])
def test_ayrac_desende_harfiyen_geciyorsa_kural_ayracli_sayilir(regex, delimiter, literal):
    assert recognizers.delimiter_in_source(regex, delimiter) is literal


# HAT'ın başına serbest bir önek alabilen hâli (sihirbazın zaman damgası öneki gibi).
ONEKLI = {**HAT, "entity_type": "ONEKLI",
          "patterns": [{**HAT["patterns"][0], "regex": HAT["patterns"][0]["regex"].replace(
              r"^[ \t]*", r"^(?:[^|\n]*?\s)?", 1)}]}


def test_alan_hucresindeki_yapisal_olmayan_kalan_ozel_kurallarca_taranir(rules):
    record = "100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK|ME_20M_M"
    # Kimlikle aynı hücredeki telefon ve cihaz adı yapısal değildir: her sayıyı ya da cihaz
    # adını yakalayan kural onları maskeler.
    rules(ONEKLI, HER_SAYI, HOSTNAME)
    for prefix in ("+90 532 123 45 67 ", "2026-10-21 09:14:07 +90 532 123 45 67 ", "0532 555 12 34 "):
        masked = engine.mask(prefix + record)
        assert "532" not in _acik(masked) and "555" not in _acik(masked), masked
    assert ("IST-KDK-PE01", "HOSTNAME") in _spans("2026-10-21 09:14:07 IST-KDK-PE01 " + record)
    # Yalnızca zaman damgası ve kısa kuyruklar ("_M") yapısaldır, sahiplenilir.
    assert _spans("2026-10-21 09:14:07 " + record) == [
        ("100007731204", "IMT_ID"), ("02-KUZEY LOJISTIK DEPOLAMA A", "CUSTOMER"), ("KADIKOY-MODA SK", "SITE"),
    ]
    kuyruk = {**HAT, "entity_type": "KUYRUK", "patterns": [{"name": "k", "score": 1.0, "regex":
              r"^(?P<id>\d{12})\|(?P<musteri>[^|\n]+)\|(?P<site>[^|\n]+)\|(?P<tur>[A-Z]+)_(?P<kap>\d+[KMGT])[^|\n]*$"}]}
    rules(kuyruk, HOSTNAME)
    assert ("IST-KDK-PE01", "HOSTNAME") in _spans(record + "/IST-KDK-PE01")
    rules(kuyruk, PIPE_SEGMENT)
    assert _spans(record) == [
        ("100007731204", "IMT_ID"), ("02-KUZEY LOJISTIK DEPOLAMA A", "CUSTOMER"), ("KADIKOY-MODA SK", "SITE"),
    ]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_cok_satirli_kaydin_sahiplenmesi_satir_sonunu_asmaz(rules, newline):
    blok = {
        "entity_type": "BLOK", "multiline": True,
        "patterns": [{"name": "b", "score": 1.0,
                      "regex": r"DEVRE: (?P<devre>\d+) \| MUSTERI: (?P<musteri>[^\r\n]+)\r?\nNOT: [^\r\n]*"}],
        "fields": [{"group": "devre", "type": "IMT_ID", "action": "mask"},
                   {"group": "musteri", "type": "CUSTOMER", "action": "mask"}],
        "examples": ["DEVRE: 100007731204 | MUSTERI: KUZEY LOJISTIK\nNOT: tamam"],
    }
    rules(blok, HOSTNAME, TICKET)
    spans = _spans(f"DEVRE: 100007731205 | MUSTERI: GUNEY TEKSTIL{newline}NOT: IST-KDK-PE01 uzerinde TT-448812 acildi")
    assert ("IST-KDK-PE01", "HOSTNAME") in spans and ("TT-448812", "TICKET") in spans
    assert ("GUNEY TEKSTIL", "CUSTOMER") in spans


def test_yayilan_deger_yerlesik_eposta_ve_adresi_bolmez(rules):
    # Müşteri "KUZEY" e-postanın alan adında geçer; e-posta bütün kalmalı, yoksa kısa
    # yerel kısım ("ALI@") kırpılıp açıkta kalırdı.
    rules(HAT)
    text = ("100007731204|KUZEY|KADIKOY|ME_20M_M\n"
            "Iletisim: ALI@KUZEY.COM.TR ve bt@KUZEY.com.tr, kayit https://crm.ornek.com/m/KUZEY/x?id=7")
    spans = _spans(text)
    assert ("ALI@KUZEY.COM.TR", "EMAIL_ADDRESS") in spans and ("bt@KUZEY.com.tr", "EMAIL_ADDRESS") in spans
    assert ("https://crm.ornek.com/m/KUZEY/x?id=7", "URL") in spans
    assert "ALI@" not in engine.mask(text)


def test_adsiz_ya_da_metin_skorlu_ice_aktarilan_desen_tespiti_dusurmez(rules):
    rules()
    recognizers.import_rule_definitions([
        {"entity_type": "ADSIZ", "patterns": [{"regex": r"\bX\d+\b", "score": 0.8}]},
        {"entity_type": "METIN_SKOR", "patterns": [{"name": "m", "regex": r"\bY\d+\b", "score": "0.9"}]},
    ])
    assert _spans("kod X12 ve Y34") == [("X12", "ADSIZ"), ("Y34", "METIN_SKOR")]


def test_orneksiz_kaydedilen_ayni_kural_kayitli_orneklerini_korur(rules):
    # Arayüz kuralı yalnızca açıklamasını değiştirmek için açıp örneksiz kaydedebilir;
    # örnekler gitse ayraç denetimi de giderdi.
    rules(HAT)
    recognizers.upsert_rule_definition({**HAT, "description": "yeni", "examples": []})
    (saved,) = recognizers.load_rule_definitions()
    assert saved["description"] == "yeni" and saved["examples"] == HAT["examples"]
    recognizers.upsert_rule_definition({k: v for k, v in HAT.items() if k != "examples"}, replaces="HAT")
    assert recognizers.load_rule_definitions()[0]["examples"] == HAT["examples"]
    # Deseni değişen kural yeni kayıttır: eski örnekler ona taşınmaz.
    changed = {**HAT, "examples": [], "patterns": [{**HAT["patterns"][0], "regex": HAT["patterns"][0]["regex"].replace("^", r"^\s*", 1)}]}
    recognizers.upsert_rule_definition(changed)
    assert not recognizers.load_rule_definitions()[0].get("examples")


# ── dallar: her biri bir mutasyonu yakalar ───────────────────────────

def test_ayraci_bilinmeyen_kayitta_alana_dokunan_tespit_butun_kaydin_disina_kirpilir(rules):
    rules({**HAT, "examples": []}, PIPE_SEGMENT)
    assert _spans("100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK|ME_20M_M") == [
        ("100007731204", "IMT_ID"), ("02-KUZEY LOJISTIK DEPOLAMA A", "CUSTOMER"), ("KADIKOY-MODA SK", "SITE"),
    ]


def test_az_rakamli_alan_degeri_serbest_satira_yayilmaz(rules):
    rules(HAT)
    text = "1234|KUZEY LOJISTIK|MODA|ME_20M_M\nport 1234 down"
    assert engine.mask(text).endswith("\nport 1234 down")


def test_yayilan_deger_alt_cizgiyle_baslayan_sozcugun_sonunda_maskelenmez(rules):
    rules(HAT)
    text = "100007731204|KUZEY LOJISTIK A.S.|METRO|ME_20M_M\nX_METRO arizasi"
    assert engine.mask(text).endswith("\nX_METRO arizasi")


def test_ayrac_sayisi_orneklerin_en_azindan_olculur(rules):
    assert recognizers.hard_delimiter(["a|b|c|d", "a|b|c|d|e"]) == ("|", 3)
