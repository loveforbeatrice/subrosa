"""HTTP katmanı testleri.

Hata gövdelerinin sabit kod döndürmesi önemlidir: arayüz çeviriyi bu koda göre
yapar, dolayısıyla kodun değişmesi kullanıcıya çevrilmemiş metin gösterir.
"""

import pytest
from fastapi.testclient import TestClient

import server
from masking import builder, store


@pytest.fixture
def client():
    return TestClient(server.app)


def test_maskele_ve_geri_donustur(client):
    original = "sunucu 10.10.10.10 ve mail a@b.com"

    response = client.post("/api/mask", json={"text": original})
    assert response.status_code == 200
    masked = response.json()["masked"]
    assert "10.10.10.10" not in masked

    restored = client.post("/api/unmask", json={"text": masked})
    assert restored.json()["text"] == original


def test_onizleme_kasaya_yazmaz(client):
    store.clear_all()
    response = client.post("/api/preview", json={"text": "sunucu 10.10.10.10"})
    assert response.status_code == 200
    assert len(response.json()["spans"]) == 1
    assert store.list_all() == []


def test_onizleme_ve_maskeleme_ayni_sayida_alan_bulur(client):
    text = "10.10.10.10 ve mail a@b.com"
    spans = client.post("/api/preview", json={"text": text}).json()["spans"]
    stats = client.post("/api/mask", json={"text": text}).json()["stats"]
    assert len(spans) == sum(stats.values())


def test_haric_tutma_api_uzerinden_calisir(client):
    text = "sunucu 10.10.10.10"
    masked = client.post("/api/mask", json={"text": text, "exclude": ["10.10.10.10"]}).json()["masked"]
    assert masked == text


def test_elle_ekleme_api_uzerinden_calisir(client):
    response = client.post(
        "/api/mask",
        json={"text": "kod ABC-999", "include": [{"text": "ABC-999", "entity_type": "ORDER_ID"}]},
    )
    assert "ABC-999" not in response.json()["masked"]
    assert response.json()["stats"] == {"ORDER_ID": 1}


@pytest.mark.parametrize(
    "method,path,payload,expected_code",
    [
        ("post", "/api/mask", {"text": "   "}, "err.emptyText"),
        ("post", "/api/unmask", {"text": "   "}, "err.emptyText"),
        ("post", "/api/rules/infer", {"examples": []}, "err.needExample"),
        ("post", "/api/rules", {"entity_type": "  ", "regex": "x"}, "err.needName"),
        ("post", "/api/rules/import", {"definitions": [], "mode": "zzz"}, "err.badMode"),
    ],
)
def test_hatalar_sabit_kod_dondurur(client, method, path, payload, expected_code):
    response = getattr(client, method)(path, json=payload)
    assert response.status_code >= 400
    assert response.json()["detail"] == expected_code


def test_olmayan_token_silinemez(client):
    response = client.delete("/api/lookup/entry/msk-ip-0000000")
    assert response.status_code == 404
    assert response.json()["detail"] == "err.tokenNotFound"


def test_kasa_listesi_ve_temizleme(client):
    store.clear_all()
    client.post("/api/mask", json={"text": "sunucu 10.10.10.10"})
    assert len(client.get("/api/lookup").json()["rows"]) == 1

    client.delete("/api/lookup")
    assert client.get("/api/lookup").json()["rows"] == []


def test_kasa_disa_aktarma_bicimleri(client):
    store.clear_all()
    client.post("/api/mask", json={"text": "sunucu 10.10.10.10"})

    csv_response = client.get("/api/lookup/export", params={"format": "csv"})
    assert "text/csv" in csv_response.headers["content-type"]
    assert "10.10.10.10" in csv_response.text

    json_response = client.get("/api/lookup/export", params={"format": "json"})
    assert json_response.json()[0]["original_value"] == "10.10.10.10"


def test_arayuz_sunuluyor(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Sub Rosa" in response.text
    # Güncel arayüz dosyaları eski önbellekle karışmasın.
    assert response.headers["cache-control"] == "no-cache"
    assert client.get("/app.js").headers["cache-control"] == "no-cache"


# ── yapılandırılmış kurallar, anlamlar, karşılaştırma ────────────────

from tests.test_structured import DEVRE  # noqa: E402


def _rule_request(definition, **extra):
    return {
        "entity_type": definition["entity_type"],
        "regex": definition["patterns"][0]["regex"],
        "score": 1.0,
        "fields": definition["fields"],
        "examples": definition.get("examples", []),
        **extra,
    }


def test_yapilandirilmis_kural_kaydedilir_ve_maskelemede_kullanilir(client, rules):
    response = client.post("/api/rules", json=_rule_request(DEVRE))
    assert response.status_code == 200, response.json()
    saved = client.get("/api/rules").json()["rules"][0]
    assert saved["fields"] == DEVRE["fields"] and saved["examples"] == DEVRE["examples"]

    document = client.post("/api/mask", json={"text": "ABCDE LTD ŞTİ | 50M | MPLS"}).json()
    token = document["masked"].split(" | ")[0]
    assert document["tokens"] == {token: "CUSTOMER"}
    assert document["legend"] == "" and document["relations"] == []


def test_kural_duzenlenirken_adi_degisebilir(client, rules):
    client.post("/api/rules", json=_rule_request(DEVRE))
    client.post("/api/rules", json=_rule_request(DEVRE, entity_type="HAT", original_name="DEVRE"))
    assert [r["entity_type"] for r in client.get("/api/rules").json()["rules"]] == ["HAT"]


@pytest.mark.parametrize(
    "change, code",
    [
        ({"fields": [{"group": "yok", "type": "CUSTOMER", "action": "mask"}]}, "err.fieldGroupMissing"),
        ({"examples": ["uymayan"]}, "err.exampleNoMatch"),
        ({"regex": "(?P<musteri>"}, None),
    ],
)
def test_hatali_yapilandirilmis_kural_sabit_kod_doner(client, rules, change, code):
    response = client.post("/api/rules", json={**_rule_request(DEVRE), **change})
    assert response.status_code == 400
    assert response.json()["detail"].startswith(code or "err.badRegex")


def test_kural_olusturucu_uc_noktalari_kasaya_ve_kurallara_yazmaz(client, rules):
    sample = client.post("/api/rules/sample", json={"regex": DEVRE["patterns"][0]["regex"]}).json()
    assert sample["matched"] and {g["name"] for g in sample["groups"]} == {"musteri", "kapasite", "tur"}

    segment = client.post("/api/rules/segment", json={"example": DEVRE["examples"][0]}).json()
    assert segment["delimiter"] == "|" and len(segment["parts"]) == 3

    compose = client.post("/api/rules/compose", json={
        "example": DEVRE["examples"][0],
        "fields": [{k: p[k] for k in ("start", "end", "name", "type", "action")} for p in segment["parts"]],
        "examples": ["Mavi Bilişim A.Ş. | 1G | MPLS"],
    }).json()
    assert all(check["matched"] for check in compose["checks"])

    test = client.post("/api/rules/test", json={
        "regex": compose["regex"],
        "fields": [{"group": p["name"], "type": p["type"], "action": p["action"]} for p in segment["parts"]],
        "lines": ["Kuzey Telekom|100 Mbps|METRO", "eşleşmeyen"],
    }).json()
    assert test["error"] is None
    assert [r["matched"] for r in test["results"]] == [True, False]

    broken = client.post("/api/rules/test", json={"regex": "(", "lines": ["x"]})
    assert broken.status_code == 200 and broken.json()["error"]["code"] == "err.badRegex"

    assert store.list_all() == [] and client.get("/api/rules").json()["rules"] == []


def test_anlamlar_listelenir_eklenir_ve_silinir(client, rules):
    listed = client.get("/api/types").json()
    assert "company" in listed["normalizers"]
    assert any(t["type"] == "CUSTOMER" and t["builtin"] for t in listed["types"])

    created = client.post("/api/types", json={"type": "pop noktasi", "label": "POP", "normalize": "text"})
    assert created.json() == {"ok": True, "type": "POP_NOKTASI"}
    pop = next(t for t in client.get("/api/types").json()["types"] if t["type"] == "POP_NOKTASI")
    assert pop["slug"] == "pop_noktasi" and not pop["builtin"]

    assert client.post("/api/types", json={"type": "X", "normalize": "yok"}).json()["detail"] == "err.badNormalizer"
    assert client.delete("/api/types/POP_NOKTASI").status_code == 200
    assert client.delete("/api/types/POP_NOKTASI").status_code == 404


def test_kurallar_anlamlariyla_disa_ve_ice_aktarilir(client, rules):
    client.post("/api/types", json={"type": "POP", "slug": "pop", "normalize": "text", "group": "text"})
    client.post("/api/rules", json=_rule_request(DEVRE))
    exported = client.get("/api/rules/export").json()
    assert exported["version"] == 2 and exported["types"][0]["type"] == "POP"

    client.delete("/api/rules/DEVRE")
    client.delete("/api/types/POP")
    imported = client.post("/api/rules/import", json={"definitions": exported, "mode": "merge"})
    assert imported.json() == {"ok": True, "count": 1}
    assert any(t["type"] == "POP" for t in client.get("/api/types").json()["types"])

    # Eski biçim (düz liste) hâlâ kabul edilir.
    legacy = client.post("/api/rules/import", json={"definitions": exported["rules"], "mode": "replace"})
    assert legacy.json()["count"] == 1


def test_eski_bolen_kuralin_disa_aktarimi_ice_aktarilabilir(client, rules):
    from tests.test_structured import SABIT

    # Hücreyi bölen kural yeni kayıt olarak reddedilir...
    assert client.post("/api/rules", json=_rule_request(SABIT)).json()["detail"] == "err.exampleSplit"
    # ...ama denetimden önce kaydedilmişse kişinin kendi dışa aktarımıyla geri yüklenir;
    # tespitte ayraç denetimi onu yine sınırlar.
    rules(SABIT)
    exported = client.get("/api/rules/export").json()
    rules()
    imported = client.post("/api/rules/import", json={"definitions": exported, "mode": "replace"})
    assert imported.json() == {"ok": True, "count": 1}


def test_hatali_ice_aktarma_hicbir_seyi_yazmaz(client, rules):
    bad = {"rules": [{**DEVRE, "examples": ["uymayan"]}], "types": [{"type": "POP"}]}
    response = client.post("/api/rules/import", json={"definitions": bad, "mode": "merge"})
    assert response.status_code == 400
    assert not any(t["type"] == "POP" for t in client.get("/api/types").json()["types"])


def test_geri_donusturme_geri_konan_araliklari_dondurur(client):
    masked = client.post("/api/mask", json={"text": "a 10.0.0.1 b"}).json()["masked"]
    payload = client.post("/api/unmask", json={"text": masked + " msk-ip-0000001"}).json()
    assert payload["text"].startswith("a 10.0.0.1 b")
    assert [payload["text"][r["start"]:r["end"]] for r in payload["restored"]] == ["10.0.0.1"]
    assert payload["unresolved"] == 1


def test_kasa_sayfalanir_ve_sayac_ucuzdur(client):
    client.post("/api/mask", json={"text": " ".join(f"10.0.0.{i}" for i in range(12)) + " a@b.com"})
    page = client.get("/api/lookup", params={"type": "IP_ADDRESS", "limit": 5}).json()
    assert page["total"] == 12 and len(page["rows"]) == 5
    assert page["types"] == {"IP_ADDRESS": 12, "EMAIL_ADDRESS": 1}
    assert client.get("/api/lookup", params={"q": "a@b"}).json()["total"] == 1
    assert client.get("/api/stats").json()["vault"] == 13


def test_karsilastirma_uc_noktasi(client, rules):
    client.post("/api/rules", json=_rule_request(DEVRE))
    a = client.post("/api/mask", json={"text": "ABCDE LTD | 50M | MPLS"}).json()["masked"]
    result = client.post("/api/compare", json={"a": a, "b": "ABCDE Telekom | 100M | MPLS"}).json()
    assert result["summary"]["matched"] == 1
    fields = {f["name"]: f for f in result["pairs"][0]["fields"]}
    assert fields["musteri"]["relation"] == "family"
    assert fields["kapasite"]["relation"] == "different" and fields["kapasite"]["delta"]
    assert client.post("/api/compare", json={"a": "", "b": "x"}).json()["detail"] == "err.emptyText"


def test_karsilastirma_yaniti_sinirlanir_sayilar_tam_kalir(client, rules, monkeypatch):
    monkeypatch.setattr(server, "COMPARE_LIMIT", 3)
    client.post("/api/rules", json=_rule_request(DEVRE))
    a = "\n".join(f"Musteri{i} LTD | 50M | MPLS" for i in range(10))
    result = client.post("/api/compare", json={"a": a, "b": a}).json()
    assert result["summary"]["matched"] == 10
    assert len(result["pairs"]) == 3


def test_ac_kapa_ice_aktarilan_kuralin_ek_desenlerini_korur(client, rules):
    from masking.recognizers import load_rule_definitions

    rules({"entity_type": "KOD", "patterns": [
        {"name": "a", "regex": r"\bAA-\d+\b", "score": 0.8},
        {"name": "b", "regex": r"\bBB-\d+\b", "score": 0.8},
    ]})
    body = {"entity_type": "KOD", "regex": r"\bAA-\d+\b", "enabled": False}
    assert client.post("/api/rules", json=body).status_code == 200
    (rule,) = load_rule_definitions()
    assert rule["enabled"] is False
    assert [p["regex"] for p in rule["patterns"]] == [r"\bAA-\d+\b", r"\bBB-\d+\b"]


def test_kasa_disa_aktarimi_akisla_ayni_metni_verir(client, monkeypatch):
    import csv
    import io
    import json

    client.post("/api/mask", json={"text": "sunucu 10.10.10.10 mail a@b.com ve 10.0.0.2"})
    rows = store.list_all()
    expected_csv = io.StringIO()
    writer = csv.DictWriter(expected_csv, fieldnames=store._EXPORT_FIELDS)
    writer.writeheader()
    writer.writerows(rows)

    real = store.iter_all
    monkeypatch.setattr(store, "iter_all", lambda: real(batch=2))  # birden çok parça
    monkeypatch.setattr(store, "list_all", lambda: pytest.fail("kasa belleğe alındı"))
    assert client.get("/api/lookup/export").text == json.dumps(rows, ensure_ascii=False, indent=2)
    assert client.get("/api/lookup/export", params={"format": "csv"}).text == expected_csv.getvalue()

    store.clear_all()
    assert client.get("/api/lookup/export").text == "[]"
    assert client.get("/api/lookup/export", params={"format": "csv"}).text == expected_csv.getvalue().splitlines(True)[0]


def test_kural_olusturucu_uyarilari_doner(client):
    infer = client.post("/api/rules/infer", json={"examples": ["1234"]}).json()
    assert infer["regex"] and infer["warnings"] == builder.breadth_warnings(infer["regex"])

    broad = client.post("/api/rules/test", json={"regex": r"\b\d+\b", "lines": ["7"]}).json()
    assert broad["warnings"] == ["warn.broadRule"]

    example = "ABCDE LTD ŞTİ | 50M | MPLS"
    parts = client.post("/api/rules/segment", json={"example": example}).json()["parts"]
    fields = [{k: p[k] for k in ("start", "end", "name", "type", "action")} for p in parts]
    delimited = client.post("/api/rules/compose", json={"example": example, "fields": fields}).json()
    assert delimited["warnings"] == []
    fixed = client.post("/api/rules/compose", json={"example": example, "fields": fields,
                                                    "fixed_width": True}).json()
    assert "warn.fixedOnDelimited" in fixed["warnings"]


def test_kayit_kurali_on_ekteki_ve_onceki_satirdaki_kodu_acik_birakmaz(client, rules):
    from tests.test_builder import KAYIT, _kayit_alanlari

    rules({"entity_type": "DEVRE_KODU", "patterns": [{"name": "d", "regex": r"\bTT\d{5}\b", "score": 0.8}]})
    alanlar = _kayit_alanlari()
    body = {"entity_type": "KAYIT", "regex": builder.compose_regex(KAYIT, alanlar)["regex"], "score": 1.0,
            "fields": [{"group": f["name"], "type": f["type"], "action": f["action"]} for f in alanlar],
            "examples": [KAYIT]}
    texts = ["srv01 TT55555 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P",
             "Devre TT55555 arizali\n100007731204|02-KUZEY|KADIKOY|ME_20M_M\nDevre TT66666 tamam"]
    # "Satır sınırını aşabilir" seçeneği de önceki satırı kayda katmaz.
    for multiline in (False, True):
        assert client.post("/api/rules", json={**body, "multiline": multiline}).status_code == 200
        for text in texts:
            masked = client.post("/api/mask", json={"text": text}).json()["masked"]
            assert "TT55555" not in masked, (multiline, masked)
        # Zaman damgası ön eki ise kaydı bozmaz: alanlar yine maskelenir.
        stamped = client.post("/api/mask", json={
            "text": "2026-10-21 09:14:07 100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P"}).json()["masked"]
        assert stamped.startswith("2026-10-21 09:14:07 ") and "DORUK" not in stamped and "USKUDAR" not in stamped
        # Başka ön ekli kayıt da kural tarafından sahiplenilir: genel kural yokken de hücreler açık kalmaz.
        for prefix in ("srv01 TT55555 ", "Oct 21 09:14:07 ist-pe-01 ", "[2026-10-21 09:14:07] ",
                       "2026-10-21 09:14:07,123 ", "2026-10-21T09:14:07Z "):
            masked = client.post("/api/mask", json={
                "text": prefix + "100007731299|DORUK SAGLIK|USKUDAR|ME_50M_P"}).json()["masked"]
            assert not any(v in masked for v in ("DORUK", "USKUDAR", "100007731299", "TT55555")), masked
            assert masked.endswith("|ME_50M_P")


def test_genis_kaydin_regexi_denenir_ornek_uretilir_ve_kaydedilir(client, rules):
    example = "|".join(f"DEGER{i} ALAN" for i in range(40))
    parts = client.post("/api/rules/segment", json={"example": example}).json()["parts"]
    fields = [{k: p[k] for k in ("start", "end", "name", "type", "action")} for p in parts]
    composed = client.post("/api/rules/compose", json={"example": example, "fields": fields}).json()
    assert len(composed["regex"]) > 2000 and composed["checks"][0]["matched"]
    test = client.post("/api/rules/test", json={"regex": composed["regex"], "lines": [example]}).json()
    assert test["error"] is None and test["results"][0]["matched"]
    assert client.post("/api/rules/sample", json={"regex": composed["regex"]}).json()["error"] is None

    # Sınırı aşan kural daha kurulurken reddedilir; elle yazılmışı da kaydedilmez.
    wide = "|".join(f"DEGER{i} ALAN" for i in range(200))
    parts = client.post("/api/rules/segment", json={"example": wide}).json()["parts"]
    fields = [{k: p[k] for k in ("start", "end", "name", "type", "action")} for p in parts]
    too_long = client.post("/api/rules/compose", json={"example": wide, "fields": fields})
    assert too_long.status_code == 400 and too_long.json()["detail"] == "err.regexTooLong"
    saved = client.post("/api/rules", json={"entity_type": "UZUN", "regex": "a" * (builder.MAX_REGEX + 1)})
    assert saved.status_code == 400 and saved.json()["detail"] == "err.regexTooLong"
