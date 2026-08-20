from __future__ import annotations

from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import PhoneRecognizer
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import OperatorConfig

from masking import store
from masking.operators import MaskTokenOperator
from masking.recognizers import load_custom_recognizers

# Presidio varsayılan olarak buyuk "en_core_web_lg" modelini (500MB+) indirmeye
# calisir. Biz kucuk "en_core_web_sm" modelini acikca belirtiyoruz.
_NLP_CONFIGURATION = {
    "nlp_engine_name": "spacy",
    "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
}


# Presidio'nun telefon tanıyıcısı varsayılan olarak yalnızca
# ("US","UK","DE","FE","IL","IN","CA","BR") bölgelerini tanır — TR listede yoktur,
# bu yüzden Türkiye numaraları hiç yakalanmazdı.
PHONE_REGIONS = ("TR", "US", "GB", "DE")


class LocalPhoneRecognizer(PhoneRecognizer):
    """Bölgesi tanıtılmış telefon tanıyıcı.

    Presidio'nun varsayılan skoru 0.4'tür ve bizim 0.5 eşiğimizin altında kaldığı için
    numaralar tespit edilse bile eleniyordu. Eşleşmeyi 'phonenumbers' kütüphanesi
    ülkenin gerçek numara planına karşı doğruladığından (mobil 5 ile başlar, hane
    sayısı tutar) bu sinyal gevşek bir regex'ten çok daha güçlü; skoru eşiğin üstüne
    çıkarıyoruz. Rastgele rakam dizileri yine yakalanmaz.
    """

    SCORE = 0.6


def _build_analyzer() -> AnalyzerEngine:
    nlp_engine = NlpEngineProvider(nlp_configuration=_NLP_CONFIGURATION).create_engine()
    analyzer = AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])

    analyzer.registry.remove_recognizer("PhoneRecognizer")
    analyzer.registry.add_recognizer(LocalPhoneRecognizer(supported_regions=PHONE_REGIONS))

    for recognizer in load_custom_recognizers():
        analyzer.registry.add_recognizer(recognizer)
    return analyzer


_analyzer = _build_analyzer()

_anonymizer = AnonymizerEngine()
_anonymizer.add_anonymizer(MaskTokenOperator)

# Regex/format tabanlı, dilden bağımsız güvenilir tespitler (varsayılan olarak açık)
RELIABLE_ENTITIES = [
    "CREDIT_CARD",
    "CRYPTO",
    "EMAIL_ADDRESS",
    "IBAN_CODE",
    "IP_ADDRESS",
    "PHONE_NUMBER",
    "URL",
]

# spaCy NER tabanlı, İngilizce metin için eğitilmiş - Türkçe metinde yanlış pozitif üretebilir.
# Varsayılan olarak KAPALI, kullanıcı isteyerek açabilir (include_ner=True).
NER_ENTITIES = ["PERSON", "ORGANIZATION", "LOCATION"]


def _custom_entity_types() -> list[str]:
    return [r.supported_entities[0] for r in load_custom_recognizers()]


def analyze_spans(
    text: str,
    language: str = "en",
    entities: list[str] | None = None,
    score_threshold: float = 0.5,
    include_ner: bool = False,
) -> list[dict]:
    """Metni yalnızca analiz eder; token üretmez, kasaya hiçbir şey yazmaz.

    Önizleme için kullanılır: kullanıcı 'Maskele'ye basmadan önce neyin
    yakalandığını görebilsin. Çakışan tespitler (ör. e-posta içindeki alan adının
    ayrıca URL sanılması) maskeleme sonucuyla aynı görünsün diye burada da
    ayıklanır: yüksek skorlu ve uzun olan kazanır.
    """
    if entities is None:
        entities = RELIABLE_ENTITIES + _custom_entity_types()
        if include_ner:
            entities = entities + NER_ENTITIES

    results = _analyzer.analyze(
        text=text,
        language=language,
        entities=entities,
        score_threshold=score_threshold,
    )

    ordered = sorted(results, key=lambda r: (-r.score, -(r.end - r.start), r.start))
    kept: list = []
    for candidate in ordered:
        if any(candidate.start < k.end and k.start < candidate.end for k in kept):
            continue
        kept.append(candidate)

    kept.sort(key=lambda r: r.start)
    return [
        {"start": r.start, "end": r.end, "entity_type": r.entity_type, "score": round(r.score, 2)}
        for r in kept
    ]


def mask_with_stats(
    text: str,
    language: str = "en",
    entities: list[str] | None = None,
    score_threshold: float = 0.5,
    include_ner: bool = False,
) -> tuple[str, dict[str, int]]:
    if entities is None:
        entities = RELIABLE_ENTITIES + _custom_entity_types()
        if include_ner:
            entities = entities + NER_ENTITIES

    results = _analyzer.analyze(
        text=text,
        language=language,
        entities=entities,
        score_threshold=score_threshold,
    )
    anonymized = _anonymizer.anonymize(
        text=text,
        analyzer_results=results,
        operators={"DEFAULT": OperatorConfig("mask_token", {})},
    )

    # İstatistikleri ham tespitlerden değil, gerçekten değiştirilen alanlardan say:
    # Presidio çakışan tespitleri (ör. e-posta içindeki alan adını URL sanması) birleştirir,
    # bu yüzden ham sonuç sayısı çıktıdaki token sayısından fazla olabilir.
    stats: dict[str, int] = {}
    for item in anonymized.items:
        stats[item.entity_type] = stats.get(item.entity_type, 0) + 1

    return anonymized.text, stats


def mask(
    text: str,
    language: str = "en",
    entities: list[str] | None = None,
    score_threshold: float = 0.5,
    include_ner: bool = False,
) -> str:
    masked_text, _ = mask_with_stats(
        text, language=language, entities=entities, score_threshold=score_threshold, include_ner=include_ner
    )
    return masked_text


def unmask(text: str) -> str:
    return store.unmask_text(text)


def reload_custom_recognizers():
    """config/patterns.json değiştiğinde recognizer registry'sini yeniden yükler."""
    global _analyzer
    _analyzer = _build_analyzer()
