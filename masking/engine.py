from __future__ import annotations

import bisect

from presidio_analyzer import AnalyzerEngine, Pattern, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import PhoneRecognizer, UrlRecognizer

from masking import store
from masking.nlp import RegexNlpEngine
from masking.recognizers import (
    load_custom_recognizers,
    load_rule_definitions,
    rules_span_lines,
)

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


class StrictUrlRecognizer(UrlRecognizer):
    """Şemasız URL tespitini eşiğin altına indirir.

    Presidio'nun şemasız deseni, nokta içeren her sözcüğü ülke uzantıları
    listesine karşı sınıyor — ve o listede 'py' (Paraguay), 'md' (Moldova),
    'sh' (Saint Helena), 'rs', 'pl', 'so' da var. Sonuç: 'engine.py',
    'README.md', 'run.sh' birer alan adı sayılıp URL olarak maskeleniyordu.
    Kod, dosya listesi ya da log içeren her metinde bu bir yanlış pozitif seli
    demek; hem metni kullanılamaz hâle getiriyor hem de kasayı dosya adlarıyla
    dolduruyordu.

    Şemalı (http://, https://) ve 'www.' ile başlayan adresler eşiğin üstünde
    kalır. Çıplak bir alan adı ('ornek.com') artık URL sayılmaz; kuruma ait
    alan adları maskelenecekse bunun doğru yeri kendi kuralı (deny_list).
    """

    BELOW_THRESHOLD = 0.4

    PATTERNS = [
        Pattern("Standard Url", "(?i)(?:https?://)" + UrlRecognizer.BASE_URL_REGEX, 0.6),
        Pattern(
            "Quoted URL",
            r'(?i)["\'](https?://' + UrlRecognizer.BASE_URL_REGEX + r')["\']',
            0.6,
        ),
        Pattern("WWW Url", r"(?i)www\d{0,3}\." + UrlRecognizer.BASE_URL_REGEX, 0.6),
        # Korunur ama varsayılan eşiğin (0.5) altında: eşik düşürülürse yine çalışır.
        Pattern("Non schema URL", "(?i)" + UrlRecognizer.BASE_URL_REGEX, BELOW_THRESHOLD),
    ]


def _build_analyzer(with_ner: bool) -> AnalyzerEngine:
    """NER kapalıyken spaCy yerine regex tabanlı NLP motoru kullanılır (bkz. masking/nlp.py)."""
    nlp_engine = (
        NlpEngineProvider(nlp_configuration=_NLP_CONFIGURATION).create_engine()
        if with_ner
        else RegexNlpEngine()
    )
    analyzer = AnalyzerEngine(nlp_engine=nlp_engine, supported_languages=["en"])

    analyzer.registry.remove_recognizer("PhoneRecognizer")
    analyzer.registry.add_recognizer(LocalPhoneRecognizer(supported_regions=PHONE_REGIONS))

    analyzer.registry.remove_recognizer("UrlRecognizer")
    analyzer.registry.add_recognizer(StrictUrlRecognizer())

    for recognizer in load_custom_recognizers():
        analyzer.registry.add_recognizer(recognizer)
    return analyzer


# Analizörler ilk kullanımda kurulur ve NER'li/NER'siz olmak üzere ayrı tutulur:
# böylece varsayılan (NER kapalı) yolda spaCy modeli hiç yüklenmez ve 'unmask' ile
# 'vault' komutları motoru hiç ayağa kaldırmaz.
_analyzers: dict[bool, AnalyzerEngine] = {}


def _get_analyzer(with_ner: bool) -> AnalyzerEngine:
    if with_ner not in _analyzers:
        _analyzers[with_ner] = _build_analyzer(with_ner)
    return _analyzers[with_ner]


# Metin bu satır sayısını aştığında satır satır analiz edilir. Presidio'nun tespit
# tekilleştirmesi de anonimleştiricinin çakışma çözümü de bulunan alan sayısına göre
# karesel ölçekleniyor: 300 satırlık bir kayıt dökümünde tek parça analiz 3.4s,
# satır satır 0.3s sürüyor. Satırlar bağımsız analiz edildiğinden satır sınırını
# aşan eşleşmeler bulunamaz; "multiline" işaretli bir kural varken bölme yapılmaz.
CHUNK_MIN_LINES = 16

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
    # Tanımlar dosya zaman damgasına göre önbelleklendiği için bu her detect()
    # çağrısında diske gitmez; recognizer nesnelerini yeniden kurmaktan da kaçınır.
    return [d["entity_type"] for d in load_rule_definitions() if d.get("enabled", True)]


def _analyze(
    analyzer: AnalyzerEngine,
    text: str,
    language: str,
    entities: list[str],
    score_threshold: float,
    chunked: bool,
) -> list[RecognizerResult]:
    """Analizi tek parça ya da satır satır yürütür; satır ofsetlerini metne geri taşır."""
    if not chunked:
        return analyzer.analyze(
            text=text, language=language, entities=entities, score_threshold=score_threshold
        )

    results: list[RecognizerResult] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.strip():
            for result in analyzer.analyze(
                text=line, language=language, entities=entities, score_threshold=score_threshold
            ):
                result.start += offset
                result.end += offset
                results.append(result)
        offset += len(line)
    return results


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


def _resolve_overlaps(
    candidates: list[RecognizerResult],
    seeded: list[RecognizerResult] | None = None,
    deprioritized: frozenset[str] = frozenset(),
):
    """Çakışan tespitlerden birini seçer: önce skor, sonra uzunluk kazanır.

    `seeded` önceden yerleştirilmiş (manuel) alanlardır; onlarla çakışan hiçbir
    otomatik tespit kabul edilmez.

    Skoru ve uzunluğu eşit kalan çakışmalarda sıralama kararlı olmak zorunda:
    aksi hâlde aynı değer, metnin tek parça mı satır satır mı analiz edildiğine
    göre farklı tipte token alıyor. `deprioritized` tipler (özel kurallar,
    genellikle yapısal yakalayıcılar) yerleşik tiplerin ardına düşer — böylece
    bir e-posta 'desc' değil 'mail' etiketiyle maskelenir; sonrasında ad sırası
    sonucu belirler.
    """
    # Kabul edilenler başlangıca göre sıralı ve çakışmasız tutulur; böylece bir
    # adayı tüm listeyle karşılaştırmak yerine ikili aramayla yalnızca komşu iki
    # aralığa bakmak yeterli olur. Doğrusal tarama, 3000 satırlık bir dökümdeki
    # ~18.000 alanda maskelemenin 20 saniyesini yiyordu.
    kept: list[RecognizerResult] = sorted(seeded or [], key=lambda r: r.start)
    starts = [r.start for r in kept]
    ends = [r.end for r in kept]

    ordered = sorted(
        candidates,
        key=lambda r: (
            -r.score,
            -(r.end - r.start),
            r.start,
            r.entity_type in deprioritized,
            r.entity_type,
        ),
    )
    for candidate in ordered:
        index = bisect.bisect_right(starts, candidate.start)
        if index > 0 and ends[index - 1] > candidate.start:
            continue
        if index < len(starts) and starts[index] < candidate.end:
            continue
        kept.insert(index, candidate)
        starts.insert(index, candidate.start)
        ends.insert(index, candidate.end)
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

    # NER açıkken bölme yapılmaz: spaCy'nin kişi/kurum tespiti cümle bağlamına bakar,
    # satır satır analiz onun doğruluğunu düşürür.
    chunked = (
        not include_ner
        and text.count("\n") + 1 >= CHUNK_MIN_LINES
        and not rules_span_lines()
    )
    results = _analyze(
        _get_analyzer(include_ner),
        text=text,
        language=language,
        entities=entities,
        score_threshold=score_threshold,
        chunked=chunked,
    )

    if exclude:
        skipped = set(exclude)
        results = [r for r in results if text[r.start : r.end] not in skipped]

    # Manuel alanlar önce yerleşir ve çakıştıkları otomatik tespitleri geçersiz kılar.
    manual = _resolve_overlaps(_manual_spans(text, include))
    return _resolve_overlaps(
        results, seeded=manual, deprioritized=frozenset(_custom_entity_types())
    )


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
    """Bulunan alanları token'larıyla değiştirir ve tip başına sayıları döndürür.

    Değiştirmeyi Presidio'nun AnonymizerEngine'i yerine kendimiz yapıyoruz: o
    motor aldığı alanların çakışabileceğini varsayıp her alanı diğerleriyle
    karşılaştırıyor ve alan sayısına göre karesel ölçekleniyordu (3000 satırlık
    bir dökümde maskelemenin 100 saniyesi buna gidiyordu). detect() zaten
    çakışmasız ve başlangıca göre sıralı alanlar döndürdüğü için bu iş gereksiz.
    """
    stats: dict[str, int] = {}
    pieces: list[str] = []
    cursor = 0

    for result in detect(text, **kwargs):
        if result.start < cursor or result.end <= result.start:
            continue  # detect() bunu üretmemeli; üretirse metni bozmak yerine atla
        pieces.append(text[cursor : result.start])
        pieces.append(
            store.get_or_create_token(result.entity_type, text[result.start : result.end])
        )
        stats[result.entity_type] = stats.get(result.entity_type, 0) + 1
        cursor = result.end

    pieces.append(text[cursor:])
    return "".join(pieces), stats


def mask(text: str, **kwargs) -> str:
    masked_text, _ = mask_with_stats(text, **kwargs)
    return masked_text


def unmask(text: str) -> str:
    return store.unmask_text(text)


def reload_custom_recognizers():
    """config/patterns.json değiştiğinde recognizer registry'sini yeniden yükler.

    Analizörler atılır; bir sonraki kullanımda yalnızca gerçekten gereken
    (NER'li ya da NER'siz) olan yeniden kurulur.
    """
    _analyzers.clear()
