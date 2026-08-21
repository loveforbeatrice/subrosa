"""HTTP katmanı testleri.

Hata gövdelerinin sabit kod döndürmesi önemlidir: arayüz çeviriyi bu koda göre
yapar, dolayısıyla kodun değişmesi kullanıcıya çevrilmemiş metin gösterir.
"""

import pytest
from fastapi.testclient import TestClient

import server
from masking import store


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
