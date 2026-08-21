from __future__ import annotations

from presidio_analyzer import AnalyzerEngine, RecognizerResult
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


MANUAL_ENTITY = "MANUAL"


def _custom_entity_types() -> list[str]:
    return [r.supported_entities[0] for r in load_custom_recognizers()]


def _manual_spans(text: str, include: list | None) -> list[RecognizerResult]:
    """Kullanıcının elle 'bunu da maskele' dediği değerlerin metindeki tüm geçişleri.

    Bir değer birden çok yerde geçiyorsa hepsi işaretlenir; aynı değer aynı token'ı
    alacağı için metnin tutarlılığı korunur.
    """
    spans: list[RecognizerResult] = []
    for item in include or []:
        if isinstance(item, dict):
            needle = (item.get("text") or "").strip()
            entity_type = (item.get("entity_type") or MANUAL_ENTITY).upper()
        else:
            needle, entity_type = str(item).strip(), MANUAL_ENTITY
        if not needle:
            continue

        start = 0
        while (index := text.find(needle, start)) != -1:
            spans.append(RecognizerResult(entity_type, index, index + len(needle), 1.0))
            start = index + len(needle)
    return spans


def _resolve_overlaps(candidates: list[RecognizerResult], seeded: list[RecognizerResult] | None = None):
    """Çakışan tespitlerden birini seçer: önce skor, sonra uzunluk kazanır.

    `seeded` önceden yerleştirilmiş (manuel) alanlardır; onlarla çakışan hiçbir
    otomatik tespit kabul edilmez.
    """
    kept: list[RecognizerResult] = list(seeded or [])
    ordered = sorted(candidates, key=lambda r: (-r.score, -(r.end - r.start), r.start))
    for candidate in ordered:
        if any(candidate.start < k.end and k.start < candidate.end for k in kept):
            continue
        kept.append(candidate)
    kept.sort(key=lambda r: r.start)
    return kept


def detect(
    text: str,
    language: str = "en",
    entities: list[str] | None = None,
    score_threshold: float = 0.5,
    include_ner: bool = False,
    exclude: list[str] | None = None,
    include: list | None = None,
) -> list[RecognizerResult]:
    """Metindeki maskelenecek alanları belirler; çakışmalar çözülmüş hâlde döner.

    Önizleme ile maskeleme aynı bu fonksiyonu kullanır — kullanıcının önizlemede
    gördüğü ile maskelenen alanların birebir aynı olmasını bu garanti eder.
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

    if exclude:
        skipped = set(exclude)
        results = [r for r in results if text[r.start : r.end] not in skipped]

    # Manuel alanlar önce yerleşir ve çakıştıkları otomatik tespitleri geçersiz kılar.
    manual = _resolve_overlaps(_manual_spans(text, include))
    return _resolve_overlaps(results, seeded=manual)


def analyze_spans(text: str, **kwargs) -> list[dict]:
    """Metni yalnızca analiz eder; token üretmez, kasaya hiçbir şey yazmaz."""
    return [
        {
            "start": r.start,
            "end": r.end,
            "entity_type": r.entity_type,
            "score": round(r.score, 2),
            "text": text[r.start : r.end],
        }
        for r in detect(text, **kwargs)
    ]


def mask_with_stats(text: str, **kwargs) -> tuple[str, dict[str, int]]:
    results = detect(text, **kwargs)
    anonymized = _anonymizer.anonymize(
        text=text,
        analyzer_results=results,
        operators={"DEFAULT": OperatorConfig("mask_token", {})},
    )

    stats: dict[str, int] = {}
    for item in anonymized.items:
        stats[item.entity_type] = stats.get(item.entity_type, 0) + 1

    return anonymized.text, stats


def mask(text: str, **kwargs) -> str:
    masked_text, _ = mask_with_stats(text, **kwargs)
    return masked_text


def unmask(text: str) -> str:
    return store.unmask_text(text)


def reload_custom_recognizers():
    """config/patterns.json değiştiğinde recognizer registry'sini yeniden yükler."""
    global _analyzer
    _analyzer = _build_analyzer()
