"""Maskeleme türü oluşturucusu testleri.

Oluşturucu kullanıcı yazarken canlı çağrılır: kötü girdide istisna atmamalı,
ürettiği örnek kendi regex'iyle eşleşmeli ve kurduğu regex alanları boşluksuz
yakalamalı.
"""

import re
import time

import pytest

from masking import builder

FLAGS = re.IGNORECASE | re.MULTILINE
DEVRE = "ABCDE LTD ŞTİ | 50M | METRO_ETHERNET"


def _texts(check):
    return {g["name"]: g["text"] for g in check["groups"]}


# ── regex_error / regex_groups ───────────────────────────────────────


def test_gecerli_regex_hata_vermez():
    assert builder.regex_error(r"\d+") is None


def test_bozuk_regex_kod_mesaj_ve_konum_doner():
    error = builder.regex_error("(abc")
    assert error["code"] == "err.badRegex"
    assert error["message"]
    assert error["pos"] == 0


def test_bos_eslesen_regex_reddedilir():
    assert builder.regex_error(r"\d*")["code"] == "err.regexMatchesEmpty"


def test_cok_uzun_regex_reddedilir():
    assert builder.regex_error("a" * 8001)["code"] == "err.regexTooLong"
    assert builder.regex_error("a" * 8000) is None


def test_asiri_tekrar_sayisi_istisna_atmaz():
    assert builder.regex_error("a{99999999999}")["code"] == "err.badRegex"


def test_adli_gruplar_gorunus_sirasiyla_doner():
    assert builder.regex_groups(r"(?P<b>x)(y)(?P<a>z)") == ["b", "a"]
    assert builder.regex_groups("(bozuk") == []


# ── sample_from_regex ────────────────────────────────────────────────


@pytest.mark.parametrize("regex", [
    r"[A-Z]{3}-\d{4}",
    r"(?P<musteri>[^|\n]+)\|(?P<kapasite>\d+M)",
    r"(?=\w*\d)\w+",
    r"(?<=Devre: )\d+",
    r"(?P<x>ab|cd)(?P=x)",
    r"^\s*(?:IST|ANK)-\d{3}$",
    r"[^\W\d_]+ (?:LTD|A\.Ş\.)",
    r"(a)?(?(1)b|c)",
    r"\bfoo(?!bar)\w+",
    r"\d{1,3}(?:\.\d{1,3}){3}",
    r"(?i)abc[^a]",
    r"[Ѐ-ӿ]+",
    r"a++b",
    r"(?>ab)c",
    r"(?i:x)Y",
    r"[a-z]+@[a-z]+\.com",
    r"\S+\s\S+",
    r"[^\s|]+",
])
def test_uretilen_ornek_regexle_eslesir(regex):
    result = builder.sample_from_regex(regex, FLAGS)
    assert result["error"] is None
    assert result["matched"], result
    assert re.search(regex, result["sample"], FLAGS)


def test_ornek_okunur_karakterlerden_olusur():
    assert builder.sample_from_regex(r"[a-z]+")["sample"] == "ornek"
    assert builder.sample_from_regex(r"[A-Z]{3}-\d{4}")["sample"].startswith("ABC-")
    assert builder.sample_from_regex(r"\d+")["sample"] == "50"


def test_ornekte_adli_grup_konumlari_dogru():
    result = builder.sample_from_regex(r"(?P<musteri>[a-z]+) \| (?P<kapasite>\d+M)")
    sample = result["sample"]
    for group in result["groups"]:
        assert sample[group["start"]:group["end"]] == group["text"]
    assert [g["name"] for g in result["groups"]] == ["musteri", "kapasite"]


def test_katilmayan_grup_raporlanmaz():
    result = builder.sample_from_regex(r"(?P<a>x)|(?P<b>y)")
    assert [g["name"] for g in result["groups"]] == ["a"]


def test_dislanan_sinif_izin_verilen_karakter_secer():
    result = builder.sample_from_regex(r"[^ornek|\n]{3}")
    assert result["matched"]
    assert not set(result["sample"]) & set("ornek|")


def test_bozuk_regexte_ornek_bos_ve_hata_dolu():
    result = builder.sample_from_regex("(abc")
    assert result == {"sample": "", "matched": False, "groups": [],
                      "error": result["error"]}
    assert result["error"]["code"] == "err.badRegex"


def test_bos_eslesen_regex_icin_de_ornek_uretilir():
    result = builder.sample_from_regex(r"\d*")
    assert result["error"]["code"] == "err.regexMatchesEmpty"
    assert result["matched"]


def test_imkansiz_sinif_takilmadan_eslesmedi_der():
    start = time.perf_counter()
    result = builder.sample_from_regex(r"[^\s\S]")
    assert not result["matched"]
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("regex", [
    r"((((((((((x?)*)*)*)*)*)*)*)*)*)*y",
    r"(?:(?:(?:\b)*)*)*z",
    r"(?:a{1000}){1000}",
    r".{20000}",
])
def test_ic_ice_tekrarlar_sinirli_surer(regex):
    start = time.perf_counter()
    builder.sample_from_regex(regex)
    assert time.perf_counter() - start < 1


def test_bilesik_regexin_ornegi_kirpilmis_ve_eslesir():
    regex = builder.compose_regex(DEVRE, builder.segment_example(DEVRE)["parts"])["regex"]
    result = builder.sample_from_regex(regex, FLAGS)
    assert result["matched"]
    assert result["sample"] == result["sample"].strip()
    assert [g["name"] for g in result["groups"]] == ["musteri", "kapasite", "tur"]


# ── segment_example / guess_type ─────────────────────────────────────


def test_pipe_ile_ayrilmis_ornek_alanlara_bolunur():
    result = builder.segment_example(DEVRE)
    assert result["delimiter"] == "|"
    parts = result["parts"]
    assert [(p["text"], p["type"], p["action"], p["name"]) for p in parts] == [
        ("ABCDE LTD ŞTİ", "CUSTOMER", "mask", "musteri"),
        ("50M", "BANDWIDTH", "keep", "kapasite"),
        ("METRO_ETHERNET", "SERVICE_TYPE", "keep", "tur"),
    ]
    for part in parts:
        assert DEVRE[part["start"]:part["end"]] == part["text"]


def test_kompakt_kod_tire_ile_bolunur_ve_adlar_tekillesir():
    result = builder.segment_example("IST-ANK-50M-MPLS-00123")
    assert result["delimiter"] == "-"
    assert [p["text"] for p in result["parts"]] == ["IST", "ANK", "50M", "MPLS", "00123"]
    names = [p["name"] for p in result["parts"]]
    assert len(set(names)) == len(names)
    assert names[1] == names[0] + "_2"
    assert result["parts"][-1]["type"] == "RECORD_ID"


def test_ayracsiz_ornek_tek_parca_kalir():
    result = builder.segment_example("  Devre: 12345 Müşteri: ABCDE Ltd  ")
    assert result["delimiter"] is None
    (part,) = result["parts"]
    assert part["text"] == "Devre: 12345 Müşteri: ABCDE Ltd"
    assert part["start"] == 2


@pytest.mark.parametrize("value", ["10.20.30.40", "METRO_ETHERNET", "ali@ornek.com", "1.5G"])
def test_tek_parca_degerler_kompakt_ayracla_bolunmez(value):
    result = builder.segment_example(value)
    assert result["delimiter"] is None
    assert len(result["parts"]) == 1


def test_bos_parcalar_atlanir_ve_sekme_ayracdir():
    result = builder.segment_example("a\t\t b \t")
    assert result["delimiter"] == "\t"
    assert [p["text"] for p in result["parts"]] == ["a", "b"]


def test_bos_ornek_parca_uretmez():
    assert builder.segment_example("   ")["parts"] == []


@pytest.mark.parametrize("text, expected", [
    ("50M", ("BANDWIDTH", "keep")),
    ("100 Mbps", ("BANDWIDTH", "keep")),
    ("1G", ("BANDWIDTH", "keep")),
    ("Mavi Bilişim A.Ş.", ("CUSTOMER", "mask")),
    ("kuzey telekom", ("CUSTOMER", "mask")),
    ("ABCDE AŞ", ("CUSTOMER", "mask")),
    ("10.0.0.1", ("IP_ADDRESS", "mask")),
    ("ali.veli@ornek.com.tr", ("EMAIL_ADDRESS", "mask")),
    ("00123", ("RECORD_ID", "mask")),
    ("IST-ANK-00123", ("CIRCUIT_ID", "mask")),
    ("MPLS", ("SERVICE_TYPE", "keep")),
    ("METRO_ETHERNET", ("SERVICE_TYPE", "keep")),
    ("ME", ("SERVICE_TYPE", "keep")),
    ("SD_WAN", ("SERVICE_TYPE", "keep")),
    ("ME_20M_M", ("SERVICE_TYPE", "keep")),
    ("INTERNET_ACCESS", ("SERVICE_TYPE", "keep")),
    # Büyük harfli yer adı hizmet sanılıp açık bırakılmaz.
    ("KADIKOY", ("TEXT", "mask")),
    ("ÜMRANİYE", ("TEXT", "mask")),
    # Alt çizgi tek başına hizmet adı yapmaz: kişi, yer, cihaz adı ve kimlik maskelenir.
    ("AHMET_YILMAZ", ("TEXT", "mask")),
    ("KADIKOY_MODA", ("TEXT", "mask")),
    ("CUST_KUZEY", ("TEXT", "mask")),
    ("IST_KDK_PE01", ("CIRCUIT_ID", "mask")),
    ("TC_12345678901", ("CIRCUIT_ID", "mask")),
    ("serbest metin", ("TEXT", "mask")),
])
def test_tip_tahmini(text, expected):
    assert builder.guess_type(text) == expected


# ── compose_regex ────────────────────────────────────────────────────


def _devre_fields():
    return builder.segment_example(DEVRE)["parts"]


def test_devre_kurali_diger_satirlari_alanlariyla_yakalar():
    result = builder.compose_regex(DEVRE, _devre_fields(), [
        "Mavi Bilişim A.Ş. | 1G | MPLS",
        "Kuzey Telekom|100 Mbps|METRO_ETHERNET",
        "abc | def",
    ])
    assert result["groups"] == ["musteri", "kapasite", "tur"]
    own, mavi, kuzey, short = result["checks"]
    assert _texts(own) == {"musteri": "ABCDE LTD ŞTİ", "kapasite": "50M", "tur": "METRO_ETHERNET"}
    assert _texts(mavi) == {"musteri": "Mavi Bilişim A.Ş.", "kapasite": "1G", "tur": "MPLS"}
    assert _texts(kuzey) == {"musteri": "Kuzey Telekom", "kapasite": "100 Mbps",
                             "tur": "METRO_ETHERNET"}
    assert not short["matched"] and short["groups"] == []


def test_alanlar_cevre_bosluk_olmadan_yakalanir():
    regex = builder.compose_regex(DEVRE, _devre_fields())["regex"]
    match = re.search(regex, "   X  Y   |  10   |  Z Q   ", FLAGS)
    assert match.groupdict() == {"musteri": "X  Y", "kapasite": "10", "tur": "Z Q"}


def test_cok_satirli_metinde_satir_satir_eslesir():
    regex = builder.compose_regex(DEVRE, _devre_fields())["regex"]
    text = "baslik\nABCDE | 50M | MPLS\nMavi | 1G | VPN\n"
    assert [m.group("musteri") for m in re.finditer(regex, text, FLAGS)] == ["ABCDE", "Mavi"]


def test_kompakt_devre_kodu_genellesir():
    example = "IST-ANK-50M-MPLS-00123"
    result = builder.compose_regex(example, builder.segment_example(example)["parts"],
                                   ["ANK-IZM-100M-METRO-00456", "IST-ANK-50M"])
    assert [c["matched"] for c in result["checks"]] == [True, True, False]
    assert [g["text"] for g in result["checks"][1]["groups"]] == [
        "ANK", "IZM", "100M", "METRO", "00456"]


def test_etiketler_sabit_baglam_olarak_kalir():
    example = "Devre: 12345 Müşteri: ABCDE Ltd"
    fields = [{"start": 7, "end": 12, "type": "RECORD_ID", "name": "devre"},
              {"start": 22, "end": 31, "type": "CUSTOMER", "name": "musteri"}]
    result = builder.compose_regex(example, fields, [
        "Devre: 999 Müşteri: Mavi Bilişim A.Ş.", "Hat: 999 Müşteri: X", "devre:7 müşteri:Kuzey"])
    assert "Devre:" in result["regex"] and "Müşteri:" in result["regex"]
    assert [c["matched"] for c in result["checks"]] == [True, True, False, True]
    assert _texts(result["checks"][1]) == {"devre": "999", "musteri": "Mavi Bilişim A.Ş."}


def test_tek_ayrac_bosluksa_en_az_bir_bosluk_gerekir():
    example = "ABCDE 50M MPLS"
    fields = [{"start": 0, "end": 5, "type": "CUSTOMER"}, {"start": 6, "end": 9, "type": "BANDWIDTH"},
              {"start": 10, "end": 14, "type": "SERVICE_TYPE"}]
    result = builder.compose_regex(example, fields, ["Mavi 1 Gbps VPN", "Mavi50MVPN"])
    assert [c["matched"] for c in result["checks"]] == [True, True, False]
    assert _texts(result["checks"][1])["kapasite"] == "1 Gbps"


def test_turkce_harfli_kod_iskeleti_genellesir():
    example = "Kayıt ŞB12"
    result = builder.compose_regex(example, [{"start": 6, "end": 10, "type": "CIRCUIT_ID"}],
                                   ["Kayıt ÇĞ7"])
    assert result["checks"][1]["matched"]
    assert _texts(result["checks"][1]) == {"devre": "ÇĞ7"}


@pytest.mark.parametrize("example, texts, row, expected", [
    ("devre=TT00412; musteri=Kuzey Lojistik", ("TT00412", "Kuzey Lojistik"),
     "Ariza: devre=TT00977; musteri=Yaprak Ambalaj Sanayi", "Yaprak Ambalaj Sanayi"),
    ("Müşteri: KUZEY LOJ | Lokasyon: KADIKOY", ("KUZEY LOJ", "KADIKOY"),
     "Müşteri: DORUK SAGLIK | Lokasyon: USKUDAR MERKEZ", "USKUDAR MERKEZ"),
    # Son alanın ardında boş olabilen kuyruk var ama satır sonu çapası yok: hücre sonu sınırlar.
    ("100007731204|KUZEY LOJ|ME_KADIKOY_M", ("100007731204", "KUZEY LOJ", "ME", "KADIKOY"),
     "kayit 100007731299|DORUK|ME_USKUDAR-MERKEZ_P|AKTIF", "USKUDAR-MERKEZ"),
    ("100007731204|KUZEY LOJ|ME_KADIKOY_M", ("100007731204", "KUZEY LOJ", "ME", "KADIKOY"),
     "kayit 100007731299|DORUK|ME_BAKIRKOY.ATAKOY", "BAKIRKOY.ATAKOY"),
])
def test_capasiz_kuralin_son_alani_degerin_tamamini_alir(example, texts, row, expected):
    result = builder.compose_regex(example, _select(example, *texts), [row], anchor_line=False)
    own, other = result["checks"]
    assert own["groups"][-1]["text"] == texts[-1]
    assert other["groups"][-1]["text"] == expected


def test_capasiz_regex_satir_ortasinda_da_bulur():
    result = builder.compose_regex("no: 42", [{"start": 4, "end": 6, "type": "NUMBER"}],
                                   ["kayit no: 7 tamam"], anchor_line=False)
    assert not result["regex"].startswith("^")
    assert _texts(result["checks"][1]) == {"number": "7"}


def test_secim_kenarindaki_bosluk_alana_dahil_edilmez():
    result = builder.compose_regex("a |  50M  | b", [{"start": 3, "end": 10, "type": "BANDWIDTH"}])
    assert _texts(result["checks"][0]) == {"kapasite": "50M"}


def test_alan_adlari_temizlenir_ve_bos_adlar_tipten_turetilir():
    fields = [{"start": 0, "end": 13, "name": "Müşteri Adı", "type": "CUSTOMER"},
              {"start": 16, "end": 19, "name": "", "type": "BANDWIDTH"},
              {"start": 22, "end": 36, "name": "9tur", "type": "SERVICE_TYPE"}]
    assert builder.compose_regex(DEVRE, fields)["groups"] == ["musteri_adi", "kapasite", "_9tur"]


@pytest.mark.parametrize("fields", [
    [],
    [{"start": 5, "end": 2}],
    [{"start": 0, "end": 999}],
    [{"start": 13, "end": 14}],  # yalnızca boşluk: kırpınca boş kalır
    [{"start": 0, "end": 5}, {"start": 3, "end": 9}],
    [{"start": 0, "end": 5, "name": "a"}, {"start": 16, "end": 19, "name": "A"}],
    [{"start": "x", "end": 3}],
    ["bozuk"],
])
def test_hatali_alan_secimi_reddedilir(fields):
    with pytest.raises(ValueError, match="err.badFields"):
        builder.compose_regex(DEVRE, fields)


def test_crlf_satirlari_da_eslesir():
    regex = builder.compose_regex(DEVRE, _devre_fields())["regex"]
    text = "ABCDE LTD ŞTİ | 50M | METRO_ETHERNET\r\nMavi | 1G | VPN\r\n"
    assert [m.group("musteri", "tur") for m in re.finditer(regex, text, FLAGS)] == [
        ("ABCDE LTD ŞTİ", "METRO_ETHERNET"), ("Mavi", "VPN")]


def test_sekmeyle_ayrilmis_kayitta_cok_kelimeli_degerler_bolunmez():
    example = "Ahmet Yılmaz İnşaat\tKadıköy Şube\t50M"
    result = builder.compose_regex(example, builder.segment_example(example)["parts"], [
        "Mavi Holding A.Ş.\tAnkara Merkez\t100M", "Mavi Holding A.Ş. Ankara Merkez 100M"])
    assert "\t" not in result["regex"]  # sekme regex metninde \t olarak görünür
    own, mavi, spaces = result["checks"]
    assert _texts(own) == {"text": "Ahmet Yılmaz İnşaat", "text_2": "Kadıköy Şube", "kapasite": "50M"}
    assert _texts(mavi) == {"text": "Mavi Holding A.Ş.", "text_2": "Ankara Merkez", "kapasite": "100M"}
    assert not spaces["matched"]


@pytest.mark.parametrize("delimiter", ["|", "\t"])
def test_ornekte_bos_sutun_dolu_satirla_da_eslesir(delimiter):
    example = delimiter.join(["ABCDE LTD ŞTİ", "50M", "", "Kadıköy"])
    result = builder.compose_regex(example, builder.segment_example(example)["parts"], [
        delimiter.join(["Mavi Holding", "100M", "IPVPN", "Ankara"])])
    assert [c["matched"] for c in result["checks"]] == [True, True]
    assert _texts(result["checks"][1]) == {"musteri": "Mavi Holding", "kapasite": "100M",
                                           "text": "Ankara"}


def _select(example, *texts):
    return [{"start": example.index(t), "end": example.index(t) + len(t),
             "type": builder.guess_type(t)[0]} for t in texts]


@pytest.mark.parametrize("example, texts", [
    ("ABCDE LTD ŞTİ Istanbul Merkez Ahmet Yilmaz 50M METRO_ETHERNET",
     ["ABCDE LTD ŞTİ", "Istanbul Merkez", "Ahmet Yilmaz", "50M", "METRO_ETHERNET"]),
    ("Mavi Holding\tKadıköy Şube\tMETRO ETHERNET\t50M",
     ["Mavi Holding", "Kadıköy Şube", "METRO ETHERNET", "50M"]),
])
def test_bitisik_serbest_metin_alanlari_uzun_satirda_takilmaz(example, texts):
    result = builder.compose_regex(example, _select(example, *texts))
    assert [g["text"] for g in result["checks"][0]["groups"]] == texts
    line = " ".join(f"kelime{i}" for i in range(300)) + " son"
    start = time.perf_counter()
    assert re.search(result["regex"], line, FLAGS) is None
    assert time.perf_counter() - start < 0.2


def test_bosluk_dizisinde_degisken_kalan_alan_maskelenen_alandir():
    example = "Istanbul Merkez ABCDE LTD 50M"
    fields = _select(example, "Istanbul Merkez", "ABCDE LTD", "50M")
    for field, action in zip(fields, ("keep", "mask", "keep")):
        field["action"] = action
    result = builder.compose_regex(example, fields, ["Istanbul Merkez Kara Yazılım Ticaret 1G"])
    own, longer = result["checks"]
    assert _texts(own) == {"text": "Istanbul Merkez", "musteri": "ABCDE LTD", "kapasite": "50M"}
    # Uzun müşteri adının ilk kelimesi açık bırakılan alana kaymaz.
    assert _texts(longer) == {"text": "Istanbul Merkez", "musteri": "Kara Yazılım Ticaret",
                              "kapasite": "1G"}
    line = " ".join(f"kelime{i}" for i in range(300)) + " son"
    start = time.perf_counter()
    assert re.search(result["regex"], line, FLAGS) is None
    assert time.perf_counter() - start < 0.2


@pytest.mark.parametrize("row", ["Kara Yazılım Ticaret \tAnkara Merkez\t1G",
                                 "Kara Yazılım Ticaret\t Ankara Merkez \t1G"])
def test_sekme_yanindaki_dolgu_boslugu_eslesmeyi_bozmaz(row):
    example = "Mavi Holding A.Ş.\tKadıköy Şube\t50M"
    result = builder.compose_regex(example, builder.segment_example(example)["parts"], [row])
    assert _texts(result["checks"][1]) == {"musteri": "Kara Yazılım Ticaret",
                                           "text": "Ankara Merkez", "kapasite": "1G"}


@pytest.mark.parametrize("example, rows, expected", [
    ("\tMavi Holding A.Ş.\t50M", ["17\tKara Yazılım Ticaret\t1G", "\tKara Yazılım Ticaret\t1G",
                                  "Kara Yazılım Ticaret\t1G"],
     {"musteri": "Kara Yazılım Ticaret", "kapasite": "1G"}),
    ("Mavi Holding A.Ş.\t50M\t", ["Kara Yazılım Ticaret\t1G\tX", "Kara Yazılım Ticaret\t1G"],
     {"musteri": "Kara Yazılım Ticaret", "kapasite": "1G"}),
    # "ABCDE" hizmet adı değil: büyük harfli düz kelime TEXT/mask tahmin edilir (ad "text").
    ("|ABCDE|50M", ["17|Kara Yazılım|1G", "|Kara Yazılım|1G"], {"text": "Kara Yazılım", "kapasite": "1G"}),
    ("Mavi Holding A.Ş.|50M|", ["Kara Yazılım Ticaret|1G|X", "Kara Yazılım Ticaret|1G"],
     {"musteri": "Kara Yazılım Ticaret", "kapasite": "1G"}),
])
def test_bastaki_ve_sondaki_bos_sutun_dolu_satirla_da_eslesir(example, rows, expected):
    result = builder.compose_regex(example, builder.segment_example(example)["parts"], rows)
    assert all(c["matched"] for c in result["checks"])
    assert [_texts(c) for c in result["checks"][1:]] == [expected] * len(rows)


def test_sekme_dolgulu_pipe_bosluklu_satirla_da_eslesir():
    example = "Mavi Holding A.Ş. |\t50M"
    result = builder.compose_regex(example, builder.segment_example(example)["parts"],
                                   ["ABCDE LTD | 1G"])
    assert _texts(result["checks"][1]) == {"musteri": "ABCDE LTD", "kapasite": "1G"}


def test_bilesik_regex_hizli_kurulur():
    fields = _devre_fields()
    lines = [f"Musteri {i} Ltd | {i}M | MPLS" for i in range(200)]
    start = time.perf_counter()
    result = builder.compose_regex(DEVRE, fields, lines)
    assert time.perf_counter() - start < 0.2
    assert all(c["matched"] for c in result["checks"])


# ── test_rule ────────────────────────────────────────────────────────


def test_kural_denemesi_alan_tipleriyle_konum_doner():
    regex = builder.compose_regex(DEVRE, _devre_fields())["regex"]
    fields = [{"group": "musteri", "type": "CUSTOMER", "action": "mask"},
              {"group": "kapasite", "type": "BANDWIDTH", "action": "keep"}]
    result = builder.test_rule(regex, fields, ["Mavi | 1G | VPN", "eslesmez"], FLAGS)
    assert result["error"] is None
    assert result["groups"] == ["musteri", "kapasite", "tur"]
    hit, miss = result["results"]
    assert hit["matched"] and not miss["matched"] and miss["spans"] == []
    spans = {s["name"]: s for s in hit["spans"]}
    assert spans["musteri"]["type"] == "CUSTOMER" and spans["musteri"]["action"] == "mask"
    assert spans["kapasite"]["text"] == "1G"
    # Alana bağlanmamış grup da görünür ki arayüz işaretleyebilsin.
    assert spans["tur"]["type"] is None and spans["tur"]["action"] is None
    assert hit["line"][spans["tur"]["start"]:spans["tur"]["end"]] == "VPN"


def test_kural_denemesi_bozuk_regexte_istisna_atmaz():
    result = builder.test_rule("(abc", [], ["x"], FLAGS)
    assert result["error"]["code"] == "err.badRegex"
    assert result["results"] == [] and result["groups"] == []


def test_kural_denemesi_satir_ve_uzunluk_sinirli():
    result = builder.test_rule("x", [], ["x" * 10000] * 600, FLAGS)
    assert len(result["results"]) == builder.MAX_LINES
    assert len(result["results"][0]["line"]) == builder.MAX_LINE_CHARS


def test_kural_denemesi_pytest_testi_sayilmaz():
    assert builder.test_rule.__test__ is False


@pytest.mark.parametrize("example, actions, row, expected", [
    # Tek kelimelik örnekli müşteri yine değişken alandır; açık bırakılan şube değil.
    ("Kadıköy Şube Turkcell 50M", ("keep", "mask", "keep"), "Kadıköy Şube Mavi Holding A.Ş. 1G",
     ["Kadıköy Şube", "Mavi Holding A.Ş.", "1G"]),
    # Birden çok maskelenen alanda ilki değişir; kısa müşteri adı satırı eşleşmeden bırakmaz.
    ("ABCDE LTD ŞTİ Istanbul Merkez Ahmet Yilmaz 50M", ("mask", "keep", "mask", "keep"),
     "Turkcell Ankara Merkez Ayse Kaya 1G", ["Turkcell", "Ankara Merkez", "Ayse Kaya", "1G"]),
])
def test_bosluk_dizisinde_maskelenen_ilk_alan_degisken_kalir(example, actions, row, expected):
    parts = example.split()
    if len(actions) == 3:
        values = [" ".join(parts[:2]), parts[2], parts[3]]
    else:
        values = [" ".join(parts[:3]), " ".join(parts[3:5]), " ".join(parts[5:7]), parts[7]]
    fields = _select(example, *values)
    for field, action in zip(fields, actions):
        field["action"] = action
    own, other = builder.compose_regex(example, fields, [row])["checks"]
    assert list(_texts(own).values()) == values
    assert list(_texts(other).values()) == expected


@pytest.mark.parametrize("example", ["|Mavi Holding A.Ş.|50M", "| Mavi Holding A.Ş. | 50M |", ",,Mavi,50M"])
def test_capasiz_ayracla_baslayan_kural_uzun_bosluklu_satirda_takilmaz(example):
    result = builder.compose_regex(example, builder.segment_example(example)["parts"], anchor_line=False)
    assert result["checks"][0]["matched"]
    for line in ("\t" * 20000, " " * 20000):
        start = time.perf_counter()
        re.search(result["regex"], line, FLAGS)
        assert time.perf_counter() - start < 0.05


# ── sabit genişlik ve alan esnekliği ─────────────────────────────────

SABIT = "TT00412  Kuzey Lojistik      100M  IST"


def test_sabit_genislikli_kayit_sutun_konumuyla_eslesir():
    fields = _select(SABIT, "TT00412", "Kuzey Lojistik", "100M", "IST")
    result = builder.compose_regex(SABIT, fields, [
        "KT99001  Ardic Enerji        1G    ANK",
        "KT99001 Ardic Enerji         1G    ANK",  # sütun bir karakter kaymış
        "KT99001  Ardic Enerji        1G    ANKARA MERKEZ",
    ], fixed_width=True)
    own, other, shifted, long_tail = result["checks"]
    # "IST" yer kodudur, hizmet değil: TEXT/mask tahmin edilir (ad "text").
    assert _texts(own) == {"devre": "TT00412", "musteri": "Kuzey Lojistik", "kapasite": "100M", "text": "IST"}
    assert _texts(other) == {"devre": "KT99001", "musteri": "Ardic Enerji", "kapasite": "1G", "text": "ANK"}
    # Konum belirleyicidir: kaymış satır içerikten bağımsız olarak sütunlarından okunur.
    assert _texts(shifted)["devre"] == "KT99001 A"
    # Satır sonuna uzanan son alan serbest uzunluktadır.
    assert _texts(long_tail)["text"] == "ANKARA MERKEZ"


def test_sabit_genislikte_isaretlenmemis_sutun_atlanir():
    example = "20261021 TT00412 X Kuzey"
    fields = _select(example, "TT00412", "Kuzey")
    result = builder.compose_regex(example, fields, ["20991231 KT99001 Y Ardic Enerji"], fixed_width=True)
    assert list(_texts(result["checks"][1]).values()) == ["KT99001", "Ardic Enerji"]


@pytest.mark.parametrize("shape, row, matched", [
    ("auto", "Mavi | 1G | VPN", True),
    ("strict", "Mavi | 1G | VPN", True),
    ("strict", "Mavi | bilinmiyor | VPN", False),
    ("loose", "Mavi | bilinmiyor | VPN", True),
])
def test_alan_esnekligi_degerin_bicimini_belirler(shape, row, matched):
    fields = _devre_fields()
    fields[1]["shape"] = shape
    fields[1]["type"] = "TEXT"
    result = builder.compose_regex(DEVRE, fields, [row])
    assert result["checks"][1]["matched"] is matched


# ── ayraçlı kayıt: ana ve alt ayraç, boş hücre, ön ek, kuyruk ────────

KAYIT = "100007731204|02-KUZEY LOJISTIK DEPOLAMA A|KADIKOY-MODA SK|ME_20M_M"
ALANLAR = ("imt_id", "musteri", "lokasyon", "tur", "kapasite")


def _kayit_alanlari():
    """İlk üç hücre, son hücrede tür ve kapasite işaretli; "_M" kuyruğu işaretsiz."""
    son = KAYIT.rindex("|") + 1
    spans = [(0, 12), (13, 41), (42, son - 1), (son, son + 2), (son + 3, son + 6)]
    kinds = [("IMT_ID", "mask"), ("CUSTOMER", "mask"), ("SITE", "mask"),
             ("SERVICE_TYPE", "keep"), ("BANDWIDTH", "keep")]
    return [{"start": a, "end": b, "name": name, "type": kind, "action": action}
            for (a, b), name, (kind, action) in zip(spans, ALANLAR, kinds)]


@pytest.mark.parametrize("row, values", [
    pytest.param("100007731205|" + "ÇINAR MÜHENDİSLİK".ljust(28) + "|" + "MURATPAŞA".ljust(20) + "|ME_10M_M",
                 ("100007731205", "ÇINAR MÜHENDİSLİK", "MURATPAŞA", "ME", "10M"), id="hizali-dolgulu"),
    pytest.param("100007731206|YAPRAK AMBALAJ SAN. TİC.|ÜSKÜDAR|ME_20M_M",
                 ("100007731206", "YAPRAK AMBALAJ SAN. TİC.", "ÜSKÜDAR", "ME", "20M"), id="dolgusuz"),
    pytest.param("100007731207|03-GUNEY TEKSTIL URETIM LTD|BESIKTAS-ABBASAGA|ME_50M_P",
                 ("100007731207", "03-GUNEY TEKSTIL URETIM LTD", "BESIKTAS-ABBASAGA", "ME", "50M"),
                 id="baska-kuyruk"),
    pytest.param("642600011111|LİMAN DEPOLAMA HİZMETLERİ|KOCAELİ|INTERNET_ACCESS_100M_M",
                 ("642600011111", "LİMAN DEPOLAMA HİZMETLERİ", "KOCAELİ", "INTERNET_ACCESS", "100M"),
                 id="alt-cizgili-tur"),
    pytest.param("525700055555|YAPRAK AMBALAJ SAN. TİC.|ÜMRANİYE|METRO_ETHERNET_2M_M",
                 ("525700055555", "YAPRAK AMBALAJ SAN. TİC.", "ÜMRANİYE", "METRO_ETHERNET", "2M"),
                 id="metro-ethernet"),
    pytest.param("777200022222  |  LİMAN DEPOLAMA HİZMETLERİ  |  ÜMRANİYE  |  SD_WAN_10M_M",
                 ("777200022222", "LİMAN DEPOLAMA HİZMETLERİ", "ÜMRANİYE", "SD_WAN", "10M"),
                 id="bosluklu-ayrac"),
    pytest.param("279900033333|" + "ÇINAR MÜHENDİSLİK".ljust(28) + "|" + "MURATPAŞA".ljust(20) + "|ME_2M _M",
                 ("279900033333", "ÇINAR MÜHENDİSLİK", "MURATPAŞA", "ME", "2M"), id="kuyruk-oncesi-bosluk"),
    pytest.param("N/A".ljust(12) + "|DORUK SAĞLIK HİZMETLERİ A.Ş.|" + "ÜMRANİYE".ljust(20) + "|ME_10M_M",
                 ("N/A", "DORUK SAĞLIK HİZMETLERİ A.Ş.", "ÜMRANİYE", "ME", "10M"), id="yer-tutucu-kimlik"),
    pytest.param("-|DORUK SAĞLIK HİZMETLERİ A.Ş.|ÜMRANİYE|ME_10M_M",
                 ("-", "DORUK SAĞLIK HİZMETLERİ A.Ş.", "ÜMRANİYE", "ME", "10M"), id="tire-kimlik"),
    pytest.param("|YAPRAK AMBALAJ SAN. TİC.|ÜSKÜDAR|ME_20M_M",
                 (None, "YAPRAK AMBALAJ SAN. TİC.", "ÜSKÜDAR", "ME", "20M"), id="bos-kimlik"),
    pytest.param("100007731208||KADIKOY|ME_20M_M",
                 ("100007731208", None, "KADIKOY", "ME", "20M"), id="bos-ara-hucre"),
    pytest.param("2026-10-21 09:14:07 525700044444|YAPRAK AMBALAJ SAN. TİC.|ÜMRANİYE|METRO_ETHERNET_2M_M",
                 ("525700044444", "YAPRAK AMBALAJ SAN. TİC.", "ÜMRANİYE", "METRO_ETHERNET", "2M"),
                 id="zaman-damgali"),
    pytest.param("100007731209|ŞEKERCİ İNŞAAT A.Ş.|ÇİĞLİ|SD_WAN_50M_M\r",
                 ("100007731209", "ŞEKERCİ İNŞAAT A.Ş.", "ÇİĞLİ", "SD_WAN", "50M"), id="crlf"),
    pytest.param("2026-10-21T09:14:07+03:00 100007731210|DORUK SAĞLIK|ÜSKÜDAR|ME_20M_M",
                 ("100007731210", "DORUK SAĞLIK", "ÜSKÜDAR", "ME", "20M"), id="iso-zaman-damgasi"),
    pytest.param("   100007731211|DORUK SAĞLIK|ÜSKÜDAR|ME_20M_M",
                 ("100007731211", "DORUK SAĞLIK", "ÜSKÜDAR", "ME", "20M"), id="bastaki-bosluk"),
    # Boşlukla biten her ön ek kimliğin dışında kalır; motor ön ekteki kodu ayrıca tarar.
    pytest.param("srv01 TT55555 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
                 ("100007731299", "DORUK SAGLIK", "USKUDAR", "ME", "50M"), id="sunucu-on-eki"),
    pytest.param("Devre TT55555 musteri 12345678901 kayit 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
                 ("100007731299", "DORUK SAGLIK", "USKUDAR", "ME", "50M"), id="duzyazi-on-eki"),
    pytest.param("Oct 21 09:14:07 ist-pe-01 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
                 ("100007731299", "DORUK SAGLIK", "USKUDAR", "ME", "50M"), id="syslog-basligi"),
    pytest.param("[2026-10-21 09:14:07] 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
                 ("100007731299", "DORUK SAGLIK", "USKUDAR", "ME", "50M"), id="koseli-zaman"),
    pytest.param("2026-10-21 09:14:07,123 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
                 ("100007731299", "DORUK SAGLIK", "USKUDAR", "ME", "50M"), id="milisaniyeli-zaman"),
    pytest.param("2026-10-21T09:14:07Z 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
                 ("100007731299", "DORUK SAGLIK", "USKUDAR", "ME", "50M"), id="iso-z-zaman"),
])
def test_kayit_kurali_degisken_satirlarda_alanlari_dogru_ayirir(row, values):
    own, other = builder.compose_regex(KAYIT, _kayit_alanlari(), [row])["checks"]
    assert _texts(own) == dict(zip(ALANLAR, ("100007731204", "02-KUZEY LOJISTIK DEPOLAMA A",
                                             "KADIKOY-MODA SK", "ME", "20M")))
    # Boş hücrenin grubu hiç katılmaz; zaman damgası kimliğe karışmaz.
    assert _texts(other) == {name: v for name, v in zip(ALANLAR, values) if v is not None}


@pytest.mark.parametrize("row", [
    "Musteri aradi, hat kopuk, ariza kaydi acildi 20M",
    "2026-10-21 09:14:07 CRITICAL LINK DOWN ge-0/0/1 on IST-PE-01 peer 10.20.30.40",
    "100007731204|02-KUZEY|KADIKOY|ME_20M_M|AKTIF|2026-10-21",  # altı hücre
    "ID|MUSTERI|LOKASYON|HIZMET",
    # Kimlik hücresi rakamlıdır: ana bilgisayar adıyla başlayan satır kayıt değildir;
    # dolgulu biçimde ad ön ek sayılıp kimlik boş geçilmez.
    "IST-KDK-PE01|Gi0/0/1|UP|ME_10M_M",
    "IST-KDK-PE01  |  Gi0/0/1  |  UP  |  ME_10M_M",
    # Ön ek dolu kimliğin önünde durur: kimliksiz ön ek ilk hücre sayılmaz.
    "srv01 TT55555 |DORUK SAGLIK|USKUDAR|ME_50M_P",
    # Kuyruk örnekteki kadar kısadır: hücrede kalan konum adı kuyruk sayılıp açık kalmaz.
    "100007731299|DORUK|USKUDAR|ME_20M_M_KADIKOY-MODA",
    "100007731299|DORUK|USKUDAR|ME_20M_IST.ATASEHIR",
])
def test_kayit_kurali_baska_bicimdeki_satirla_eslesmez(row):
    assert not builder.compose_regex(KAYIT, _kayit_alanlari(), [row])["checks"][1]["matched"]


def test_kayit_kurali_onceki_satiri_on_ek_saymaz():
    regex = builder.compose_regex(KAYIT, _kayit_alanlari())["regex"]
    text = "Devre TT55555 arizali\n100007731204|02-KUZEY|KADIKOY|ME_20M_M\nDevre TT66666 tamam"
    # Kural satır sınırını aşabilir diye kaydedilse de (DOTALL) kayıt kendi satırında başlar.
    for flags in (FLAGS, FLAGS | re.DOTALL):
        assert [m.start() for m in re.finditer(regex, text, flags)] == [text.index("100007731204")]


def test_sekmeli_kayit_fazla_sutunlu_satirla_kayarak_eslesmez():
    example = "TT00412\tKuzey Lojistik\t100M\tIST"
    result = builder.compose_regex(example, builder.segment_example(example)["parts"], [
        "TT00977\tYaprak\tAmbalaj\t50M\tIZM", "TT00977\tYaprak Ambalaj\t50M\tIZM"])
    assert [c["matched"] for c in result["checks"]] == [True, False, True]


def test_kuyruktan_once_gelen_alt_alan_tireli_ve_noktali_degeri_tam_alir():
    example = "100007731204|KUZEY LOJ|ME_KADIKOY_M"
    fields = _select(example, "100007731204", "KUZEY LOJ", "ME", "KADIKOY")
    result = builder.compose_regex(example, fields, [
        "100007731299|DORUK|ME_USKUDAR-MERKEZ_P", "100007731299|DORUK|ME_BAKIRKOY.ATAKOY_M"])
    assert [c["groups"][-1]["text"] for c in result["checks"]] == ["KADIKOY", "USKUDAR-MERKEZ", "BAKIRKOY.ATAKOY"]


def test_acik_alandan_once_gelen_maskeli_alt_alan_fazla_parcayi_alir():
    example = "100007731204|KUZEY LOJ|KADIKOY_ME_M"
    fields = _select(example, "100007731204", "KUZEY LOJ", "KADIKOY", "ME")
    fields[2]["name"], fields[3]["name"] = "site", "tur"
    fields[2]["type"], fields[3]["action"] = "SITE", "keep"
    result = builder.compose_regex(example, fields, [
        "100007731299|DORUK|USKUDAR_MERKEZ_ME_M", "100007731299|DORUK|USKUDAR-MERKEZ_ME_P",
        "100007731299|DORUK|USKUDAR_ME_M"])
    # Fazla parça açık bırakılan türe değil maskelenen yere düşer: MERKEZ açık kalmaz.
    assert [(_texts(c)["site"], _texts(c)["tur"]) for c in result["checks"]] == [
        ("KADIKOY", "ME"), ("USKUDAR_MERKEZ", "ME"), ("USKUDAR-MERKEZ", "ME"), ("USKUDAR", "ME")]


@pytest.mark.parametrize("shape, row, matched", [
    ("strict", "N/A|YAPRAK AMBALAJ|ÜSKÜDAR|ME_20M_M", False),  # yalnızca rakam iskeleti
    ("strict", "|YAPRAK AMBALAJ|ÜSKÜDAR|ME_20M_M", True),  # boş hücre yine eşleşir
    ("loose", "IST-KDK-PE01|Gi0/0/1|UP|ME_10M_M", True),  # ayraca kadar her değer
])
def test_kimlik_hucresinin_esnekligi(shape, row, matched):
    fields = _kayit_alanlari()
    fields[0]["shape"] = shape
    assert builder.compose_regex(KAYIT, fields, [row])["checks"][1]["matched"] is matched


def test_strict_cok_kelimeli_alan_ana_ayraci_asmaz():
    fields = _kayit_alanlari()
    fields[1]["shape"] = "strict"
    result = builder.compose_regex(KAYIT, fields, [
        "100007731204|02-KUZEY|EKSTRA|KADIKOY|ME_20M_M", "100007731206|YAPRAK AMBALAJ|ÜSKÜDAR|ME_20M_M"])
    assert [c["matched"] for c in result["checks"]] == [True, False, True]


def test_kayit_kurali_uzun_satirda_takilmaz():
    regex = builder.compose_regex(KAYIT, _kayit_alanlari())["regex"]
    assert builder.regex_error(regex, FLAGS) is None  # boş hücreler boş dizgeyle eşleştirmez
    for line in ("1|" + " " * 4000 + "|" + " " * 4000 + "|", "1|2|3|" + "A_" * 2000,
                 "2026 " * 800, "1|2|3|ME_" + "_M" * 2000 + "|",
                 # Kapasiteye uyan parçalar: tembel tür her "_1"de durur, kuyruk her seferinde
                 # satırın sonuna kadar taranmaz.
                 "1|2|3|ME" + "_1" * 2000 + "|", "1|2|3|ME" + "_1M" * 2000 + "|",
                 # Uzun ön ek: tembel ön ek her boşlukta bir kez durur, ana ayracı aşmaz.
                 "2026-10-21 " * 400 + "1|2|3|ME_1|", "1 " * 2000 + "|2|3|ME_1|",
                 "srv " * 1000 + "1-2-3-4 " * 100 + "|", " " * 4000 + "1|2|3|", "a\t" * 2000 + "1|2|3|"):
        start = time.perf_counter()
        assert re.search(regex, line, FLAGS) is None
        assert time.perf_counter() - start < 0.05


def _bitisik_alt_alanlar():
    """Bitişik tembel alt alanlar: tür ile kod ("ME_IST_M"), üç parçalı cihaz adı ve açık
    türden önce maskelenen yer ("KADIKOY_ME_IST": dışlayan alan ortada)."""
    hat = "100007731204|KUZEY LOJ|KADIKOY|ME_IST_M"
    cihaz = "100007731204|IST-KDK-PE01|Gi0/0/1"
    gevsek = _kayit_alanlari()
    gevsek[4]["shape"] = "loose"
    yer = "100007731204|KUZEY LOJ|KADIKOY_ME_IST"
    yer_alanlari = _select(yer, "100007731204", "KUZEY LOJ", "KADIKOY", "ME", "IST")
    yer_alanlari[3]["action"] = "keep"
    return [(hat, _select(hat, "100007731204", "KUZEY LOJ", "KADIKOY", "ME", "IST")),
            (cihaz, _select(cihaz, "100007731204", "IST", "KDK", "PE01", "Gi0/0/1")),
            (KAYIT, gevsek), (yer, yer_alanlari)]


@pytest.mark.parametrize("example, fields", _bitisik_alt_alanlar(),
                         ids=["tur-kod", "cihaz-adi", "gevsek-kapasite", "yer-tur-kod"])
def test_bitisik_tembel_alt_alanlar_uzun_satirda_takilmaz(example, fields):
    result = builder.compose_regex(example, fields)
    assert result["checks"][0]["matched"]
    regex = re.compile(result["regex"], FLAGS)
    for line in ("100007731299|DORUK|USKUDAR|ME" + "_M" * 1000 + "|ek",
                 "1|2|3|ME_" + "_M" * 1000 + "|", "100007731299|IST" + "-K" * 1000 + "|x|",
                 "1|2|3|ME" + "_1" * 1000 + "|", "1|2|3|ME" + "_1M" * 700 + "|"):
        start = time.perf_counter()
        regex.search(line)
        assert time.perf_counter() - start < 0.25, line[:40]


def test_sabit_genislikte_ayrac_sutunu_sabit_kalir_ve_uyari_verir():
    example = "100007731204|" + "ÇINAR MÜHENDİSLİK".ljust(28) + "|" + "MURATPAŞA".ljust(20) + "|ME_10M_M"
    result = builder.compose_regex(example, _select(example, "100007731204", "ÇINAR MÜHENDİSLİK", "MURATPAŞA"), [
        "800700066666|" + "YAPRAK AMBALAJ SAN. TİC.".ljust(28) + "|" + "ÜSKÜDAR".ljust(20) + "|ME_20M_M",
        "642600011111|LİMAN DEPOLAMA HİZMETLERİ|KOCAELİ|INTERNET_ACCESS_100M_M",
        "2026-10-21 09:14:07 CRITICAL LINK DOWN ge-0/0/1 on IST-PE-01 peer 10.20.30.40",
    ], fixed_width=True)
    assert result["warnings"] == ["warn.fixedOnDelimited"]
    own, aligned, shifted, alarm = result["checks"]
    assert list(_texts(aligned).values()) == ["800700066666", "YAPRAK AMBALAJ SAN. TİC.", "ÜSKÜDAR"]
    # Kaymış satır da alarm da çöp alanlarla eşleşmez.
    assert not shifted["matched"] and not alarm["matched"]
    # Hücre içi alt ayraçlı aralık ("ME_20M") uyarıyı bozmaz; gerçek sabit genişlikte uyarı yok.
    assert builder.compose_regex(KAYIT, _kayit_alanlari(), fixed_width=True)["warnings"] == [
        "warn.fixedOnDelimited"]
    sabit = builder.compose_regex(SABIT, _select(SABIT, "TT00412", "IST"), fixed_width=True)
    assert "warn.fixedOnDelimited" not in sabit["warnings"]


def test_sabit_genislik_virgullu_csvde_de_uyarir():
    example = "TT00412,Kuzey Lojistik,100M,IST"
    result = builder.compose_regex(example, _select(example, "TT00412", "Kuzey Lojistik", "100M", "IST"),
                                   fixed_width=True)
    assert "warn.fixedOnDelimited" in result["warnings"]
    # Yalnızca uyarı: virgül sütunu konumuyla okunur, kural yine örneği eşler.
    assert result["checks"][0]["matched"] and r"[^\r\n]{1}" in result["regex"]


def test_sabit_genislikte_sutun_satir_sonu_karakterini_almaz():
    example = "AB  CD  X"
    regex = builder.compose_regex(example, _select(example, "AB", "CD"), fixed_width=True)["regex"]
    assert re.search(regex, "KL  MN  Y\r", FLAGS).groups() == ("KL  ", "MN  ")
    assert re.search(regex, "KL  MNO\r", FLAGS) is None  # \r sütunu doldurmaz


# ── geniş kural uyarısı ──────────────────────────────────────────────


@pytest.mark.parametrize("regex, flags, broad", [
    (r"\b\d+\b", FLAGS, True),  # tek örnekten ("1234") çıkarılan kural
    (r"\b[^\W\d_]+\b", FLAGS, True),
    # Elle yazılmış "her sayı / her büyük harfli kelime" kuralları portu, VLAN'ı, bilet
    # numarasını, alarm sözcüğünü de maskeler.
    (r"\b\d{3,}\b", FLAGS, True),
    (r"\b\d{4,}\b", FLAGS, True),
    (r"\b\d{2}\b", FLAGS, True),
    (r"\b[A-Z]{2,}\b", re.MULTILINE, True),
    (r"\b\d{1,3}(?:\.\d{1,3}){3}:\d+\b", FLAGS, False),
    (r"\d{1,3}(?:\.\d{1,3}){3}", FLAGS, False),
    (r"\b[A-Z]{3}-[A-Z]{3}-[A-Z]{2,3}\d{2}\b", FLAGS, False),
    (r"\b\d{2}:\d{2}(?::\d{2})?\b", FLAGS, False),
])
def test_genis_kural_uyarisi(regex, flags, broad):
    assert builder.breadth_warnings(regex, flags) == (["warn.broadRule"] if broad else [])


def test_kayit_kurali_ve_bilesik_regex_uyarisiz():
    assert builder.compose_regex(KAYIT, _kayit_alanlari())["warnings"] == []
    assert builder.compose_regex(DEVRE, _devre_fields())["warnings"] == []


def test_kural_denemesi_genis_kurali_uyarir():
    assert builder.test_rule(r"\b\d+\b", [], ["7"], FLAGS)["warnings"] == ["warn.broadRule"]
    assert builder.test_rule(r"\bIST/ME/\d+\b", [], ["7"], FLAGS)["warnings"] == []
    assert builder.test_rule("(abc", [], ["x"], FLAGS)["warnings"] == []
