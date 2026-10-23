"""Regex tabanlı NLP motorunun spaCy ile eşdeğerliği.

Bu dosya motorun hızını değil doğruluğunu korur: regex motoru spaCy modelinin
yerine geçtiği için, regex/format tabanlı tespitlerde ikisi aynı alanları aynı
skorla bulmalı. Eşdeğerlik bozulursa maskeleme sessizce zayıflar.
"""

import pytest

from masking.engine import (
    PHONE_REGIONS,
    RELIABLE_ENTITIES,
    LocalPhoneRecognizer,
    _custom_entity_types,
)

CASES = [
    "1234 | Ahmet Yilmaz | ahmet@firma.com | 5321234567 | 192.168.1.5:8080 | Aciklama",
    "IBAN TR330006100519786457841326 ve kart 4111111111111111",
    "Sunucu http://example.com/a?b=1 adresinde, ip 10.0.0.1",
    "Kripto 1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2 ve mail a.b+c@x.co.uk",
    "Tel: +90 532 123 45 67",
    "credit card number 4111-1111-1111-1111 expires soon",
    "my email address is john@doe.org and phone 5551234567",
]


def _analyzer(nlp_engine):
    from presidio_analyzer import AnalyzerEngine

    from masking.recognizers import load_custom_recognizers

    analyzer = AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])
    analyzer.registry.remove_recognizer("PhoneRecognizer")
    analyzer.registry.add_recognizer(LocalPhoneRecognizer(supported_regions=PHONE_REGIONS))
    for recognizer in load_custom_recognizers():
        analyzer.registry.add_recognizer(recognizer)
    return analyzer


def _findings(analyzer, text, entities):
    return sorted(
        (r.start, r.end, r.entity_type, round(r.score, 3))
        for r in analyzer.analyze(
            text=text, language="en", entities=entities, score_threshold=0.5
        )
    )


@pytest.mark.parametrize("text", CASES)
def test_regex_motoru_spacy_ile_ayni_sonucu_verir(text):
    spacy = pytest.importorskip("spacy")
    if not spacy.util.is_package("en_core_web_sm"):
        pytest.skip("en_core_web_sm kurulu değil")

    from presidio_analyzer.nlp_engine import NlpEngineProvider

    from masking.engine import _NLP_CONFIGURATION
    from masking.nlp import RegexNlpEngine

    entities = RELIABLE_ENTITIES + _custom_entity_types()
    with_spacy = _analyzer(NlpEngineProvider(nlp_configuration=_NLP_CONFIGURATION).create_engine())
    with_regex = _analyzer(RegexNlpEngine())

    assert _findings(with_regex, text, entities) == _findings(with_spacy, text, entities)


def test_baglam_kelimesi_skoru_yine_yukseltir():
    """IP'nin yanındaki 'ip' kelimesi skoru artırmalı — puan artırma spaCy'ye bağlı değil."""
    from masking.nlp import RegexNlpEngine

    analyzer = _analyzer(RegexNlpEngine())
    (bare,) = analyzer.analyze(text="10.0.0.1", language="en", entities=["IP_ADDRESS"])
    (in_context,) = analyzer.analyze(text="ip 10.0.0.1", language="en", entities=["IP_ADDRESS"])
    assert in_context.score > bare.score


def test_tokenlar_metindeki_konumlariyla_birlikte_cikar():
    from masking.nlp import RegexNlpEngine

    artifacts = RegexNlpEngine().process_text("ip 10.0.0.1 son", "en")
    assert artifacts.tokens
    for token, index in zip(artifacts.tokens, artifacts.tokens_indices):
        assert "ip 10.0.0.1 son"[index : index + len(token)] == token
