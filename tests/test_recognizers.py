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


# ── değer grubu ile sınır daraltma ───────────────────────────────────

def test_deger_grubu_eslesme_sinirini_daraltir():
    """(?P<value>...) grubu varsa yalnızca o kısım maskelenir; bağlam yerinde kalır."""
    from presidio_analyzer import Pattern
    from masking.recognizers import RulePatternRecognizer

    rec = RulePatternRecognizer(
        supported_entity="KEY",
        patterns=[Pattern("k", r"key=(?P<value>\w+)", 0.9)],
    )
    text = "cfg: key=abc123 son"
    (result,) = rec.analyze(text, ["KEY"])
    assert text[result.start:result.end] == "abc123"


def test_deger_grubu_yoksa_tam_eslesme_kullanilir():
    from presidio_analyzer import Pattern
    from masking.recognizers import RulePatternRecognizer

    rec = RulePatternRecognizer(supported_entity="X", patterns=[Pattern("x", r"key=\w+", 0.9)])
    text = "cfg: key=abc123 son"
    (result,) = rec.analyze(text, ["X"])
    assert text[result.start:result.end] == "key=abc123"


# ── pipe ile ayrılmış kayıt kuralları (tests/fixtures/patterns.json) ─

def test_pipe_kaydinda_yalnizca_onek_acikta_kalir():
    from masking import store
    from masking.engine import mask

    masked = mask("a 4821|01-Acme Sirketi AS|MERKEZ-ISTANBUL|ME_150M_P")
    assert masked.startswith("a msk-id-")
    assert masked.count("msk-desc-") == 3
    # Token'ın rastgele rakamları "4821"i içerebilir; yalnızca token dışı metne bakılır.
    for gizli in ("4821", "Acme", "MERKEZ", "ME_150M_P"):
        assert gizli not in store.TOKEN_RE.sub("", masked)


def test_pipe_kaydinda_bosluklar_ve_ayraclar_yerinde_kalir():
    from masking import store
    from masking.engine import mask

    original = "a 12 | bosluklu metin | son |x"
    masked = mask(original)
    assert masked.count("|") == 3
    assert " | " in masked
    assert store.unmask_text(masked) == original


def test_pipe_parcasindaki_eposta_ayri_tokene_bolunmez():
    """Açıklama tek bir birimdir; içindeki e-posta ayrı EMAIL token'ı olmamalı."""
    from masking.engine import mask_with_stats

    _, stats = mask_with_stats("a 5|iletisim ops@sirket.com sunucu 10.0.0.1|kalan")
    assert stats == {"RECORD_ID": 1, "DESCRIPTION": 2}


def test_pipe_kaydi_cok_satirda_tutarli():
    from masking import store
    from masking.engine import mask

    original = "a 1|x|y\na 2|z|w\na 1|x|y"
    masked = mask(original)
    lines = masked.split("\n")
    assert lines[0] == lines[2]          # aynı içerik aynı token'lar
    assert lines[0] != lines[1]
    assert store.unmask_text(masked) == original


def test_crlf_satirindaki_deger_lf_satirindakiyle_ayni_tokeni_alir():
    """Satır sonundaki '\r' değerin parçası değildir; metinde yerinde kalır."""
    from masking import store
    from masking.engine import mask

    original = "ref 12|KUZEY LOJISTIK\r\nref 13|KUZEY LOJISTIK\n"
    masked = mask(original)
    first, second = (line.split("|")[1] for line in masked.splitlines())
    assert first == second and first.startswith("msk-desc-")
    assert "\r\n" in masked
    assert store.unmask_text(masked) == original


# ── kural doğrulama ──────────────────────────────────────────────────

def test_bozuk_regex_kaydedilemez(tmp_path):
    """Geçersiz desen dosyaya yazılırsa motor bir daha kurulamaz; kayıt önce denetlenir."""
    from masking.recognizers import upsert_rule_definition

    config = tmp_path / "patterns.json"
    with pytest.raises(ValueError):
        upsert_rule_definition(
            {"entity_type": "X", "patterns": [{"name": "x", "regex": "([a-z"}]},
            config_path=config,
        )
    assert not config.exists()


def test_bos_dizgeyle_eslesen_regex_reddedilir(tmp_path):
    from masking.recognizers import upsert_rule_definition

    with pytest.raises(ValueError):
        upsert_rule_definition(
            {"entity_type": "X", "patterns": [{"name": "x", "regex": r"\d*"}]},
            config_path=tmp_path / "patterns.json",
        )


def test_desensiz_ve_listesiz_kural_reddedilir(tmp_path):
    from masking.recognizers import upsert_rule_definition

    with pytest.raises(ValueError):
        upsert_rule_definition(
            {"entity_type": "X", "patterns": []}, config_path=tmp_path / "patterns.json"
        )


def test_bozuk_kural_ice_aktarmada_da_reddedilir(tmp_path):
    from masking.recognizers import import_rule_definitions

    config = tmp_path / "patterns.json"
    with pytest.raises(ValueError):
        import_rule_definitions(
            [{"entity_type": "X", "patterns": [{"name": "x", "regex": "(("}]}],
            mode="merge",
            config_path=config,
        )


def test_cok_uzun_regex_ice_aktarilamaz_ama_kayitli_olani_yuklenir(tmp_path):
    from masking.builder import MAX_REGEX
    from masking.recognizers import load_custom_recognizers, save_rule_definitions

    config = tmp_path / "patterns.json"
    uzun = {"entity_type": "UZUN", "patterns": [{"name": "u", "regex": "a" * (MAX_REGEX + 1), "score": 0.8}]}
    # Deneme ve örnek uç noktalarının reddedeceği desen içe aktarmayla da kaydedilmesin.
    with pytest.raises(ValueError, match="err.regexTooLong"):
        import_rule_definitions([uzun], mode="merge", config_path=config)
    assert not config.exists()
    # Bu denetimden önce dosyaya yazılmış uzun kural yine yüklenir.
    save_rule_definitions([uzun], config_path=config)
    assert len(load_custom_recognizers(config_path=config)) == 1


# ── deny_list / enabled / multiline ──────────────────────────────────

def test_deny_list_regex_yazmadan_maskeler(tmp_path):
    from masking.recognizers import load_custom_recognizers, save_rule_definitions

    config = tmp_path / "patterns.json"
    save_rule_definitions(
        [{"entity_type": "MUSTERI", "deny_list": ["Acme Holding", "Beta Ltd"]}],
        config_path=config,
    )
    (recognizer,) = load_custom_recognizers(config_path=config)
    results = recognizer.analyze("Acme Holding ile Beta Ltd görüştü", ["MUSTERI"])
    assert len(results) == 2


def test_kapatilan_kural_yuklenmez(tmp_path):
    from masking.recognizers import load_custom_recognizers, save_rule_definitions

    config = tmp_path / "patterns.json"
    save_rule_definitions(
        [
            {"entity_type": "A", "patterns": [{"name": "a", "regex": r"a\d+"}], "enabled": False},
            {"entity_type": "B", "patterns": [{"name": "b", "regex": r"b\d+"}]},
        ],
        config_path=config,
    )
    types = [r.supported_entities[0] for r in load_custom_recognizers(config_path=config)]
    # Özel desenler Presidio'da iç tipleriyle çalışır; motor tipi geri çevirir.
    assert types == ["B#rule"]


def test_nokta_varsayilan_olarak_satir_sonunu_gecmez(tmp_path):
    """DOTALL yalnızca multiline kurallarında açılır; aksi hâlde alan satırda biter."""
    from masking.recognizers import load_custom_recognizers, save_rule_definitions

    config = tmp_path / "patterns.json"
    rule = {"entity_type": "SEG", "patterns": [{"name": "s", "regex": r"<.+>"}]}
    save_rule_definitions([rule], config_path=config)
    (recognizer,) = load_custom_recognizers(config_path=config)
    text = "<bir\niki>"
    assert recognizer.analyze(text, ["SEG"]) == []

    save_rule_definitions([{**rule, "multiline": True}], config_path=config)
    (multiline,) = load_custom_recognizers(config_path=config)
    assert len(multiline.analyze(text, ["SEG"])) == 1


def test_rules_span_lines_yalnizca_etkin_multiline_kurali_sayar(tmp_path):
    from masking.recognizers import rules_span_lines, save_rule_definitions

    config = tmp_path / "patterns.json"
    rule = {"entity_type": "A", "patterns": [{"name": "a", "regex": r"a.+"}], "multiline": True}

    save_rule_definitions([rule], config_path=config)
    assert rules_span_lines(config_path=config) is True

    save_rule_definitions([{**rule, "enabled": False}], config_path=config)
    assert rules_span_lines(config_path=config) is False


@pytest.mark.parametrize(
    "value, prose",
    [
        ("Kuzey Lojistik A.Ş.", "Müşteri Kuzey Lojistik A.Ş. aradı"),
        ("+905325551234", "arayan +905325551234 hattı"),
        ("#48213", "kayıt #48213 açıldı"),
    ],
)
def test_noktalamayla_baslayan_ya_da_biten_tek_ornek_kendini_yakalar(value, prose):
    # \b noktalamanın yanında kelime sınırı değildir; o tarafta (?<!\w)/(?!\w) kullanılır.
    assert _matches_all(infer([value]), [value, prose])
