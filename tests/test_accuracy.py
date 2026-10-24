"""Uçtan uca tespit doğruluğu: devre kayıtları, serbest NOC satırları ve kayıt olmayan
pipe'lı satırlar bir arada.

Derlem tests/fixtures/accuracy_corpus.json'dadır; değerler kurgusaldır. Üç kural kümesi
sınanır: sihirbazla kurulan kayıt kuralı tek başına, aynı kural kullanıcının genel
kurallarıyla (RECORD_ID, DESCRIPTION, her sayıyı yakalayan A) birlikte ve sihirbazın eski
sürümünün kaydettiği sabit genişlikli DEVRE_DESC genel kurallarla birlikte.

Kural dosyası 'rules' fixture'ıyla geçici klasöre yazılır; config/ dosyalarına dokunulmaz.
"""

import json
from pathlib import Path

import pytest

from masking import builder, engine, recognizers

DERLEM = json.loads((Path(__file__).parent / "fixtures" / "accuracy_corpus.json").read_text(encoding="utf-8"))
KAYITLAR, SERBEST, DIGER = DERLEM["records"], DERLEM["prose"], DERLEM["other"]
SATIRLAR = KAYITLAR + SERBEST + DIGER

# Kullanıcının DEVRE_DESC alanları: kimlik, müşteri ve lokasyon maskelenir; tür ve kapasite açık.
ALANLAR = {
    "imt_id": ("IMT_ID", "mask"),
    "musteri": ("CUSTOMER", "mask"),
    "lokasyon": ("SITE", "mask"),
    "tur": ("SERVICE_TYPE", "keep"),
    "kapasite": ("BANDWIDTH", "keep"),
}
FIELDS = [{"group": group, "type": kind, "action": action} for group, (kind, action) in ALANLAR.items()]


def _kural(entity_type, regex, score=1.0, **extra):
    return {"entity_type": entity_type, "description": "",
            "patterns": [{"name": f"{entity_type.lower()}_pattern", "regex": regex, "score": score}],
            "context": [], **extra}


IP_PORT = _kural("IP_PORT", r"\b\d+\.\d+\.\d+\.\d+:\d+\b", 0.8)
# Kullanıcının kayıt kuralından önce kurduğu, biçime değil şekle bakan genel kurallar.
GENEL = [
    _kural("RECORD_ID", r"(?P<value>\d+)[ \t]*(?=\|)"),
    _kural("DESCRIPTION", r"\|[ \t]*(?P<value>[^|\s][^|\n]*?)[ \t]*(?=\||$)"),
    _kural("A", r"\b\d+\b", 0.8, examples=["1234"]),
]
OZEL_TIPLER = {"IP_PORT", *(r["entity_type"] for r in GENEL)}

# Sihirbazın eski sürümünün kaydettiği kural: ayraç sütunları "herhangi bir karakter",
# alanlar ilk örneğin genişliğinde. Örnekler kullanıcınınkilerle aynı dizilimde.
ESKI = _kural(
    "DEVRE_DESC",
    r"^(?P<imt_id>[^\n]{12})[^\n]{1}(?P<musteri>[^\n]{28})[^\n]{1}(?P<lokasyon>[^\n]{20})[^\n]{1}"
    r"(?P<tur>[^\n]{2})[^\n]{1}(?P<kapasite>[^\n]{3})[^\n]*$",
    fields=FIELDS,
    examples=[
        "100007731204|02-KUZEY LOJISTIK DEPOLAMA A|1204 KUZEY YILDIZI S|ME_20M_M",
        "642600011111|LİMAN DEPOLAMA HİZMETLERİ|KOCASİNAN|INTERNET_ACCESS_100M_M",
        "2026-10-21 09:14:07 525700044444|YAPRAK AMBALAJ SAN. TİC.|ÜMRANİYE|METRO_ETHERNET_2M_M",
        "777200022222  |  LİMAN DEPOLAMA HİZMETLERİ  |  ÜMRANİYE  |  SD_WAN_10M_M",
        "279900033333|ÇINAR MÜHENDİSLİK           |MURATPAŞA           |ME_2M _M",
        "800700066666|YAPRAK AMBALAJ SAN. TİC.    |MURATPAŞA           |ME_10M_M",
        "382600077777|ÇINAR MÜHENDİSLİK           |BAYRAKLI            |ME_50M_M",
        "578200088888|LİMAN DEPOLAMA HİZMETLERİ   |MURATPAŞA           |ME_2M _M",
        "N/A         |DORUK SAĞLIK HİZMETLERİ A.Ş.|ÜMRANİYE            |ME_10M_M",
    ],
)


def _sihirbaz_kurali():
    """DEVRE_DESC'i sihirbazın kuracağı gibi kurar (bkz. /api/rules/compose ve POST /api/rules).

    İlk kayıtta beş alan işaretlenir, sondaki "_M" işaretsiz kalır; derlemin diğer
    kayıtları deneme satırıdır. Kaydetme denetiminden geçmeyen kural kaydedilemezdi.
    """
    example, fields = KAYITLAR[0]["text"], []
    position = 0
    for name, value in KAYITLAR[0]["fields"].items():
        start = example.index(value, position)
        position = start + len(value)
        kind, action = ALANLAR[name]
        fields.append({"start": start, "end": position, "name": name, "type": kind, "action": action})
    composed = builder.compose_regex(example, fields, [k["text"] for k in KAYITLAR[1:]])
    rule = _kural("DEVRE_DESC", composed["regex"], deny_list=[], enabled=True, multiline=False, fields=FIELDS,
                  examples=[k["text"] for k in KAYITLAR[:9]])
    recognizers.validate_rule_definition(rule)
    return rule, composed


@pytest.fixture(scope="module")
def sihirbaz():
    """(kural, bileşim). Toplama anında değil burada kurulur: oluşturucudaki bir gerileme
    tüm test oturumunu durdurmasın, yalnızca bu kurala dayanan testler düşsün."""
    return _sihirbaz_kurali()


# "sihirbaz" adı senaryo kurulurken yukarıdaki fixture'ın kuralıyla değiştirilir.
SENARYOLAR = {
    "kayit": [IP_PORT, "sihirbaz"],
    "kayit_genel": [IP_PORT, *GENEL, "sihirbaz"],
    "eski_genel": [IP_PORT, *GENEL, ESKI],
}


@pytest.fixture
def senaryo(request, rules):
    rules(*(request.getfixturevalue(r)[0] if r == "sihirbaz" else r for r in SENARYOLAR[request.param]))
    return request.param


def _hizali(text):
    """Pipe'lar eski kuralın sabit sütunlarına (12, 41, 62) denk geliyor."""
    return len(text) > 62 and text[12] == text[41] == text[62] == "|"


def _beklenen_kayitlar(senaryo):
    """Bu senaryoda alanlarıyla birlikte doğru ayrılması gereken kayıtlar."""
    return [k for k in KAYITLAR if senaryo != "eski_genel" or k.get("fixed")]


def _sahiplenilmemeli(senaryo):
    """Kayıt kuralının sahiplenmemesi gereken satırlar: kayıt olmayanlar ve eski kuralda
    sütunlara oturmayan kayıtlar (eski kural bunları bölerek sahiplenirdi)."""
    kayan = [k for k in KAYITLAR if senaryo == "eski_genel" and not _hizali(k["text"])]
    return kayan + SERBEST + DIGER


def _gt(case):
    """[(başı, sonu, etiket, eylem)]; kayıtta alanlardan ve zaman damgasından türetilir."""
    if "fields" in case:
        items = [[case["prefix"], "TIMESTAMP", "keep"]] if "prefix" in case else []
        items += [[value, ALANLAR[name][0], "dontcare" if value == "N/A" else ALANLAR[name][1]]
                  for name, value in case["fields"].items() if value]
    else:
        items = case["gt"]
    out, position = [], 0
    for value, label, action in items:
        start = case["text"].index(value, position)
        position = start + len(value)
        out.append((start, position, label, action))
    return out


def _olc(case, spans):
    """(tam maskelenmeyen değerler, maskelenen açık değerler, hiçbir değere ait olmayan
    maskelenmiş parçalar: ayraç, dolgu, "_M" kuyruğu, etiket)."""
    text, gt = case["text"], _gt(case)
    masked = {p for r in spans for p in range(r.start, r.end)}
    eksik = [text[s:e] for s, e, _, action in gt
             if action == "mask" and any(p not in masked for p in range(s, e) if not text[p].isspace())]
    sizan = [text[s:e] for s, e, _, action in gt
             if action == "keep" and any(r.start < e and s < r.end for r in spans)]
    owned = {p for s, e, *_ in gt for p in range(s, e)}
    parcalar = [piece.strip() for r in spans
                for piece in "".join("\0" if p in owned else text[p] for p in range(r.start, r.end)).split("\0")
                if piece.strip()]
    return eksik, sizan, parcalar


def _belge():
    """Bütün derlem tek metin: kayıtlardaki değerler serbest satırlarda da geçer."""
    return "\n".join(c["text"] for c in SATIRLAR)


def _artik(case):
    """Kaydın içinde maskelenen alanları dışında maskelenen her şey; yerleşik tespitler
    (e-posta, IP, telefon) kaydın içinde de çalışmaya devam eder, onlar sayılmaz."""
    text, out = case["text"], []
    for record in engine.extract_records(text):
        fields = {(f["start"], f["end"]) for f in record["fields"] if f["action"] == "mask"}
        out += [text[r.start:r.end] for r in engine.detect(text)
                if r.start < record["end"] and record["start"] < r.end
                and (r.start, r.end) not in fields and r.entity_type not in engine.RELIABLE_ENTITIES]
    return out


# Satır başına kontroller; her biri hatalarını döner, boş liste satırın doğru olduğudur.
KONTROLLER = {
    "sahiplenme": lambda case: [r["rule"] for r in engine.extract_records(case["text"])],
    "acik": lambda case: _olc(case, engine.detect(case["text"]))[1],
    "artik": _artik,
}

# Bilinen motor/oluşturucu kusurları {(senaryo, satır, kontrol): neden}. Genel testler bu
# üçlüyü atlar; her biri aşağıda kendi strict xfail testindedir, kusur giderilince XPASS
# olup düşer ve kayıt buradan silinir. Şu an bilinen kusur yok.
BILINEN: dict = {}


def _hatalar(senaryo, kontrol, cases):
    """{satır: hatalar}; bilinen kusurlu satırlar kendi xfail testlerinde sınanır."""
    found = {c["id"]: KONTROLLER[kontrol](c) for c in cases if (senaryo, c["id"], kontrol) not in BILINEN}
    return {k: v for k, v in found.items() if v}


def _olcumler():
    """Senaryonun satır satır özeti: kusursuz satır, tam maskelenmeyen gizli değer (satır
    tek başına analiz edilir; belge içi yayılma sayılmaz), maskelenen açık değer, hiçbir
    değere ait olmayan maskeli parça ve kayıt kuralının sahiplendiği kayıt dışı satır sayısı."""
    kusursuz = acikta = sizinti = fazla = yanlis = 0
    for case in SATIRLAR:
        eksik, sizan, parcalar = _olc(case, engine.detect(case["text"]))
        kusursuz += not (eksik or sizan or parcalar)
        acikta += len(eksik)
        sizinti += len(sizan)
        fazla += len(parcalar)
        yanlis += "fields" not in case and bool(engine.extract_records(case["text"]))
    return {"kusursuz": kusursuz, "acikta": acikta, "sizinti": sizinti, "fazla": fazla, "yanlis": yanlis}


HEPSI = pytest.mark.parametrize("senaryo", list(SENARYOLAR), indirect=True)


# ── kuralın kurulması ────────────────────────────────────────────────

def test_sihirbaz_kurali_derlemdeki_her_kaydi_uyarisiz_eslestirir(sihirbaz):
    _, bilesim = sihirbaz
    assert [c["example"] for c in bilesim["checks"] if not c["matched"]] == []
    assert bilesim["warnings"] == []


# ── kayıtlar ─────────────────────────────────────────────────────────

@HEPSI
def test_kayit_satirlari_alanlarina_dogru_ayrilir(senaryo):
    yanlis = {}
    for case in _beklenen_kayitlar(senaryo):
        records = engine.extract_records(case["text"])
        found = {f["name"]: f["value"] for r in records for f in r["fields"]}
        if len(records) != 1 or found != {k: v for k, v in case["fields"].items() if v}:
            yanlis[case["id"]] = found
    assert yanlis == {}


@HEPSI
def test_kayit_olmayan_satir_sahiplenilmez(senaryo):
    assert _hatalar(senaryo, "sahiplenme", _sahiplenilmemeli(senaryo)) == {}


@HEPSI
def test_acik_alan_degeri_maskelenmez(senaryo):
    # Genel kurallar kayıt dışındaki saati, portu, başlığı da maskeler (kuralın kendisi
    # böyle); onlarla çalışan senaryoda yalnızca kayıtların açık değerleri sınanır.
    cases = SATIRLAR if senaryo == "kayit" else _beklenen_kayitlar(senaryo)
    assert _hatalar(senaryo, "acik", cases) == {}


@HEPSI
def test_kaydin_icinde_alan_disi_parca_maskelenmez(senaryo):
    assert _hatalar(senaryo, "artik", _beklenen_kayitlar(senaryo)) == {}


@pytest.mark.parametrize("senaryo, satir, kontrol", [
    pytest.param(*key, marks=pytest.mark.xfail(strict=True, reason=reason), id="-".join(key))
    for key, reason in BILINEN.items()
], indirect=["senaryo"])
def test_bilinen_kusur_giderilince_satir_dogru_islenir(senaryo, satir, kontrol):
    assert KONTROLLER[kontrol](next(c for c in SATIRLAR if c["id"] == satir)) == []


# ── serbest metin ve belge ───────────────────────────────────────────

@HEPSI
def test_ip_ve_telefon_parcalanmaz(senaryo):
    bolunen = {}
    for case in SERBEST + DIGER:
        spans = engine.detect(case["text"])
        for s, e, label, _ in _gt(case):
            hits = [r for r in spans if r.start < e and s < r.end]
            if label in ("IP_ADDRESS", "IP_PORT", "PHONE_NUMBER") and not (
                len(hits) == 1 and hits[0].start <= s and e <= hits[0].end
            ):
                bolunen[case["text"][s:e]] = [case["text"][r.start:r.end] for r in hits]
    assert bolunen == {}


@HEPSI
def test_kayitta_maskelenen_deger_ayni_belgenin_serbest_satirinda_da_maskelenir(senaryo):
    text = _belge()
    spans = engine.detect(text)
    masked = {f["value"]: f["type"] for r in engine.extract_records(text) for f in r["fields"]
              if f["action"] == "mask"}
    offset, checked, acik = 0, [], []
    for case in SATIRLAR:
        for s, e, _, _ in _gt(case) if "gt" in case else ():
            value = case["text"][s:e]
            if value in masked:
                checked.append(value)
                if not any(r.start <= offset + s and offset + e <= r.end and r.entity_type == masked[value]
                           for r in spans):
                    acik.append((case["id"], value))
        offset += len(case["text"]) + 1
    # Müşteri hem hizalı kayıtlarda (eski kural da ayırır) hem serbest satırda geçer.
    assert "ÇINAR MÜHENDİSLİK" in checked
    assert acik == []


@HEPSI
def test_belge_maskelenip_geri_acilinca_aynen_doner(senaryo):
    text = _belge()
    masked = engine.mask_document(text)["masked"]
    assert masked != text
    assert masked.count("\r") == text.count("\r")  # CRLF satırının \r'si token'a karışmaz
    assert engine.unmask(masked) == text


# ── ölçümler ─────────────────────────────────────────────────────────

# 54 satırda ölçülen değerler; daha kötüsü gerilemedir. "acikta" gizlilik ölçüsüdür:
# satır tek başına analiz edildiğinde açıkta kalan gizli değerler (çoğu yalnızca belge içi
# yayılmanın kapsadığı serbest satır adları), artmamalı. Karşılaştırma için aynı derlem
# değişiklikten önceki motorla: eski_genel 4 kusursuz, 84 sızıntı, 107 parça, 12 yanlış
# sahiplenme; kayit_genel 8 kusursuz, 41 sızıntı, 35 parça, 1 yanlış sahiplenme. eski_genel'de
# hizali_metro'nun yanlış genişlikli açık alanları ("ME", "TRO") hücreyi yapısal olmayan
# "_ETHERNET_100M_M" kalanıyla bırakır; hücrenin tamamı sahiplenilmediği için genel kural onu
# maskeler (1 kusursuz satır, 2 sızıntı, 2 parça) — telefon ve cihaz adı da böyle taranır.
@pytest.mark.parametrize("senaryo, taban", [
    ("kayit", {"kusursuz": 40, "acikta": 24, "sizinti": 0, "fazla": 0, "yanlis": 0}),
    ("kayit_genel", {"kusursuz": 36, "acikta": 9, "sizinti": 39, "fazla": 8, "yanlis": 0}),
    ("eski_genel", {"kusursuz": 16, "acikta": 9, "sizinti": 81, "fazla": 48, "yanlis": 0}),
], indirect=["senaryo"])
def test_dogruluk_olcumleri_gerilemez(senaryo, taban):
    olcum = _olcumler()
    assert olcum["kusursuz"] >= taban["kusursuz"], olcum
    assert all(olcum[k] <= taban[k] for k in ("acikta", "sizinti", "fazla", "yanlis")), olcum
