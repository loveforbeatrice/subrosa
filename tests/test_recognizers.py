"""Örneklerden kural türetme testleri.

Türetilen kural her zaman kendi örneklerini yakalamalı; bu, aracın kullanıcıya
"kaydet" dedirttiği şeyin gerçekten çalıştığının asgari garantisidir.
"""

import json
import re

import pytest

from masking.recognizers import (
    import_rule_definitions,
    infer_pattern_from_examples,
    load_rule_definitions,
    infer_pattern_from_examples as infer,
)


def _matches_all(regex, examples):
    compiled = re.compile(regex)
    return all(compiled.search(example) for example in examples)


@pytest.mark.parametrize(
    "examples",
    [
        ["10.20.30.40:8080", "192.168.1.55:9090", "172.16.4.2:5432"],
        ["CUST-100234", "CUST-998812", "CUST-450019"],
        ["AC-12345", "AC-67890"],
        ["00:1A:2B:3C:4D:5E", "A4:BB:6D:11:22:33", "F0:9F:C2:AA:BB:CC"],
        ["SRV-IST-01", "SRV-ANK-02"],
    ],
)
def test_turetilen_kural_kendi_orneklerini_yakalar(examples):
    assert _matches_all(infer(examples), examples)


def test_ip_port_kurali_beklenen_deseni_uretir():
    regex = infer(["10.20.30.40:8080", "192.168.1.55:9090", "172.16.4.2:5432"])
    assert regex == r"\b\d+\.\d+\.\d+\.\d+:\d+\b"


def test_sabit_onek_korunur():
    regex = infer(["CUST-100234", "CUST-998812"])
    assert "CUST" in regex
    assert re.search(regex, "CUST-777777")
    assert not re.search(regex, "USER-777777")


def test_harf_rakam_karisimi_alanlar_joker_yerine_sinifa_dusurulur():
    """MAC baytları örnekten örneğe harf/rakam sırası değiştirir; kural yine de dar kalmalı."""
    regex = infer(["00:1A:2B:3C:4D:5E", "A4:BB:6D:11:22:33"])
    assert ".+?" not in regex
    assert "[A-Za-z0-9]" in regex


def test_tek_ornek_de_kabul_edilir():
    assert _matches_all(infer(["TEST-1"]), ["TEST-1"])


def test_ornek_verilmezse_hata():
    with pytest.raises(ValueError):
        infer([])


def test_ayni_ornekler_sabit_kabul_edilir():
    regex = infer(["SABIT", "SABIT"])
    assert re.search(regex, "SABIT")


# ── içe aktarma ──────────────────────────────────────────────────────

def _rule(entity_type):
    return {
        "entity_type": entity_type,
        "description": "",
        "patterns": [{"name": "p", "regex": r"\bX\d+\b", "score": 0.8}],
        "context": [],
    }


def test_birlestirme_mevcut_kurallari_korur(tmp_path):
    config = tmp_path / "patterns.json"
    config.write_text(json.dumps([_rule("A")]), encoding="utf-8")

    import_rule_definitions([_rule("B")], mode="merge", config_path=config)
    types = {rule["entity_type"] for rule in load_rule_definitions(config)}
    assert types == {"A", "B"}


def test_uzerine_yazma_hepsini_degistirir(tmp_path):
    config = tmp_path / "patterns.json"
    config.write_text(json.dumps([_rule("A")]), encoding="utf-8")

    import_rule_definitions([_rule("B")], mode="replace", config_path=config)
    types = {rule["entity_type"] for rule in load_rule_definitions(config)}
    assert types == {"B"}


def test_ayni_isimli_kural_guncellenir(tmp_path):
    config = tmp_path / "patterns.json"
    config.write_text(json.dumps([_rule("A")]), encoding="utf-8")

    updated = _rule("A")
    updated["patterns"][0]["regex"] = r"\bY\d+\b"
    import_rule_definitions([updated], mode="merge", config_path=config)

    rules = load_rule_definitions(config)
    assert len(rules) == 1
    assert rules[0]["patterns"][0]["regex"] == r"\bY\d+\b"


def test_gecersiz_kural_dosyasi_reddedilir(tmp_path):
    config = tmp_path / "patterns.json"
    with pytest.raises(ValueError):
        import_rule_definitions([{"eksik": "alan"}], mode="merge", config_path=config)
