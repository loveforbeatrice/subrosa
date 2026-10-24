from __future__ import annotations

import bisect
import itertools
import multiprocessing
import os
import re
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import phonenumbers
from phonenumbers import PhoneMetadata
from phonenumbers.phonenumberutil import NumberParseException, country_code_for_region
from presidio_analyzer import AnalyzerEngine, EntityRecognizer, Pattern, RecognizerResult
from presidio_analyzer.context_aware_enhancers import LemmaContextAwareEnhancer
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import PhoneRecognizer, UrlRecognizer

from masking import recognizers, semantics, store
from masking.nlp import RegexNlpEngine
from masking.recognizers import (
    CUSTOM_RECOGNIZER_SUFFIX,
    DENY_LIST_SUFFIX,
    RULE_ENTITY_MARK,
    is_structured,
    load_custom_recognizers,
    load_rule_definitions,
    load_structured_rules,
    rules_span_lines,
    rules_stamp,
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

    def analyze(self, text, entities, nlp_artifacts=None):
        # Presidio'nun döngüsüyle aynı; yalnızca eşleyici kısa adayları erken eler.
        results = []
        for region in self.supported_regions:
            for match in _PhoneMatcher(text, region, leniency=self.leniency):
                try:
                    region = phonenumbers.region_code_for_number(
                        phonenumbers.parse(text[match.start : match.end])
                    )
                except NumberParseException:
                    pass
                results.append(self._get_recognizer_result(match, text, region, nlp_artifacts))
        return EntityRecognizer.remove_duplicates(results)


def _min_national_length(metadata) -> int:
    lengths = [n for n in (metadata.general_desc.possible_length if metadata and metadata.general_desc else ()) if n > 0]
    return min(lengths) if lengths else 1


# Bir adayın geçerli numara olabilmesi için taşıması gereken en az rakam sayısı.
# Uluslararası biçimde (+ ya da çıkış kodu) numara herhangi bir ülkeye çözülebilir:
# ülke kodu + o ülkenin en kısa ulusal numarası. Ulusal biçimde bölgenin kendi en
# kısa numarası. Sınır numara planı meta verisinden hesaplandığı için kesindir.
_INTERNATIONAL_MIN_DIGITS = min(
    [_min_national_length(PhoneMetadata.metadata_for_region(r)) + len(str(country_code_for_region(r)))
     for r in phonenumbers.SUPPORTED_REGIONS]
    + [_min_national_length(PhoneMetadata.metadata_for_nongeo_region(cc)) + len(str(cc))
       for cc in phonenumbers.COUNTRY_CODES_FOR_NON_GEO_REGIONS]
)
_MIN_DIGITS = {
    region: min(_min_national_length(PhoneMetadata.metadata_for_region(region)), _INTERNATIONAL_MIN_DIGITS)
    for region in PHONE_REGIONS
}


class _PhoneMatcher(phonenumbers.PhoneNumberMatcher):
    """Hiçbir numara planında geçerli olamayacak kadar kısa adayları ayrıştırmadan eler.

    Eşleyici metindeki her rakam öbeğini ("33", "192", "1111") aday sayıp her bölge
    için ayrıştırıyor; telefon tanıyıcısının süresinin yarısı buna gidiyordu.
    is_valid_number ulusal numaranın uzunluğunu olası uzunluklarla sınadığından,
    bu sınırın altındaki aday zaten reddedilirdi — sonuç birebir aynı kalır.
    """

    def _parse_and_verify(self, candidate, offset):
        if sum(ch.isdigit() for ch in candidate) < _MIN_DIGITS.get(getattr(self, "preferred_region", None), 1):
            return None
        return super()._parse_and_verify(candidate, offset)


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


class _Shared(list):
    def __deepcopy__(self, memo):
        return self


class InPlaceContextEnhancer(LemmaContextAwareEnhancer):
    """Presidio'nun bağlam güçlendiricisi, sonuçları kopyalamadan.

    Güçlendirici aldığı listeyi açıklamalarıyla birlikte derin kopyalıyor; oysa
    analizör ham sonuçları bundan sonra hiç kullanmıyor. Bu kopya tespit süresinin
    dörtte biri kadardı. Liste kendi kopyası gibi davranınca sonuçlar yerinde
    güncellenir; skorlar aynı kalır.
    """

    def enhance_using_context(self, text, raw_results, *args, **kwargs):
        return super().enhance_using_context(text, _Shared(raw_results), *args, **kwargs)


def _build_analyzer(with_ner: bool) -> AnalyzerEngine:
    """NER kapalıyken spaCy yerine regex tabanlı NLP motoru kullanılır (bkz. masking/nlp.py)."""
    nlp_engine = (
        NlpEngineProvider(nlp_configuration=_NLP_CONFIGURATION).create_engine()
        if with_ner
        else RegexNlpEngine()
    )
    analyzer = AnalyzerEngine(
        nlp_engine=nlp_engine, supported_languages=["en"],
        context_aware_enhancer=InPlaceContextEnhancer(),
    )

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
#
# Anahtar kural dosyasının damgasını da içerir: dosya dışarıdan (elle, başka bir
# süreçten) değişirse çalışan sunucu eski tanıyıcılarla devam etmez.
_analyzers: dict[tuple, AnalyzerEngine] = {}


def _get_analyzer(with_ner: bool) -> AnalyzerEngine:
    key = (with_ner, rules_stamp())
    analyzer = _analyzers.get(key)
    if analyzer is None:
        for stale in [k for k in _analyzers if k[0] == with_ner]:
            del _analyzers[stale]
        analyzer = _analyzers[key] = _build_analyzer(with_ner)
    return analyzer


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
    # Yapılandırılmış kuralların deseni Presidio'dan geçmez (bkz. _structured_matches),
    # deny_list'leri geçer.
    return [
        d["entity_type"]
        for d in load_rule_definitions()
        if d.get("enabled", True) and (not is_structured(d) or d.get("deny_list"))
    ]


def _analysis_entities(entities: list[str]) -> list[str]:
    """Presidio'ya istenecek tipler: özel desenlerin iç tipleri de (bkz. RULE_ENTITY_MARK)."""
    custom = set(_custom_entity_types())
    return entities + [e + RULE_ENTITY_MARK for e in entities if e in custom]


def _base_type(entity_type: str) -> str:
    return entity_type.removesuffix(RULE_ENTITY_MARK)


Hit = tuple  # (entity_type, start, end, score, recognizer); süreçler arası taşınabilir sonuç

_NAME_KEY = RecognizerResult.RECOGNIZER_NAME_KEY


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
        results = analyzer.analyze(
            text=text, language=language, entities=entities, score_threshold=score_threshold
        )
        for result in results:
            result.entity_type = _base_type(result.entity_type)
        return results

    lines = text.splitlines(keepends=True)
    # Satırlar birbirinden bağımsız analiz edildiği için aynı satır her yerde aynı
    # sonucu verir; her farklı satır bir kez analiz edilir. Kayıt dökümlerinde ve
    # loglarda tekrar eden satırlar azımsanmayacak kadar çok.
    unique = list(dict.fromkeys(line for line in lines if line.strip()))
    hits = None
    if _worker_count() > 1 and len(unique) >= (
        PARALLEL_MIN_LINES if _pool is not None else COLD_POOL_MIN_LINES
    ):
        hits = _analyze_parallel(unique, language, entities, score_threshold)
    if hits is None:
        hits = _analyze_lines(analyzer, unique, language, entities, score_threshold)
    by_line = dict(zip(unique, hits))

    results: list[RecognizerResult] = []
    offset = 0
    for line in lines:
        for entity_type, start, end, score, name in by_line.get(line, ()):
            results.append(RecognizerResult(
                entity_type, start + offset, end + offset, score,
                recognition_metadata={_NAME_KEY: name},
            ))
        offset += len(line)
    return results


def _analyze_lines(
    analyzer: AnalyzerEngine, lines: list[str], language: str, entities: list[str],
    score_threshold: float,
) -> list[list[Hit]]:
    return [
        [
            (_base_type(r.entity_type), r.start, r.end, r.score,
             (r.recognition_metadata or {}).get(_NAME_KEY))
            for r in analyzer.analyze(
                text=line, language=language, entities=entities, score_threshold=score_threshold
            )
        ]
        for line in lines
    ]


# ── çok süreçli analiz ───────────────────────────────────────────────
#
# Satır satır analizde satırlar birbirinden bağımsız olduğundan büyük bir metin
# süreçlere bölünebilir; sonuç tek süreçte çalışmakla birebir aynıdır. Süre
# neredeyse tümüyle Presidio'nun tanıyıcılarında geçtiği ve bunlar GIL altında
# çalıştığı için iş parçacıkları değil süreçler kullanılır.

# Bu kadar farklı satırın altında havuzu beslemenin maliyeti kazancı geçer. Havuz
# henüz açık değilse süreçleri başlatmak (~2.5 sn) da hesaba girer; o zaman eşik
# daha yüksek. Sunucuda havuz bir kez açılınca bir süre sıcak kalır.
PARALLEL_MIN_LINES = 4000
COLD_POOL_MIN_LINES = 12000

_pool: ProcessPoolExecutor | None = None
_pool_size = 0
_pool_lock = threading.Lock()
# Her süreç ~120 MB tutar; uzun süre açık kalan sunucu boştayken bunu taşımasın.
POOL_IDLE_SECONDS = 120
_idle_timer: threading.Timer | None = None


def _worker_count() -> int:
    """SUBROSA_WORKERS ile ayarlanır; 1 paralel analizi kapatır."""
    try:
        configured = int(os.environ.get("SUBROSA_WORKERS", "0"))
    except ValueError:
        configured = 0
    if configured > 0:
        return configured
    # Her süreç kendi analizörünü (~150 MB) taşır; yerel bir araç için 6 yeterli.
    return max(1, min(6, (os.cpu_count() or 2) - 1))


def _get_pool() -> ProcessPoolExecutor:
    global _pool, _pool_size
    workers = _worker_count()
    with _pool_lock:
        if _pool is None or _pool_size != workers:
            if _pool is not None:
                _pool.shutdown(wait=False, cancel_futures=True)
            # fork, uvicorn'un iş parçacıklarıyla birlikte güvenli değil; spawn her
            # platformda aynı davranır.
            _pool = ProcessPoolExecutor(
                max_workers=workers,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_init_worker,
            )
            _pool_size = workers
        return _pool


def _release_pool() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            # Gönderilmiş işler tamamlanır; bu arada havuzu almış bir istek yeni iş
            # gönderemezse tek süreçte devam eder (bkz. _analyze_parallel).
            _pool.shutdown(wait=False)
            _pool = None


def _release_pool_when_idle() -> None:
    global _idle_timer
    if _idle_timer is not None:
        _idle_timer.cancel()
    _idle_timer = threading.Timer(POOL_IDLE_SECONDS, _release_pool)
    _idle_timer.daemon = True
    _idle_timer.start()


def _init_worker() -> None:
    # Havuz süreci kendi içinde yeniden havuz kurmasın.
    os.environ["SUBROSA_WORKERS"] = "1"


def _analyze_batch(
    lines: list[str], language: str, entities: list[str], score_threshold: float, config_path: str
) -> list[list[Hit]]:
    """Havuz sürecinde çalışır; kurallar ana süreçle aynı dosyadan okunur."""
    recognizers.CONFIG_PATH = Path(config_path)
    return _analyze_lines(_get_analyzer(False), lines, language, entities, score_threshold)


def _analyze_parallel(
    lines: list[str], language: str, entities: list[str], score_threshold: float
) -> list[list[Hit]] | None:
    """Satırları süreçlere dağıtır; havuz kullanılamazsa None (tek süreçte devam edilir)."""
    global _pool
    # İşçi başına birkaç parti: satırların maliyeti eşit değil, yük dengelensin.
    size = -(-len(lines) // (_worker_count() * 4))
    try:
        pool = _get_pool()
        futures = [
            pool.submit(
                _analyze_batch, lines[start : start + size], language, entities,
                score_threshold, str(recognizers.CONFIG_PATH),
            )
            for start in range(0, len(lines), size)
        ]
        hits = [hits for future in futures for hits in future.result()]
        _release_pool_when_idle()
        return hits
    except (BrokenProcessPool, OSError, RuntimeError):
        # Süreç açılamadıysa (kısıtlı ortam, kapanan havuz) tek süreçte devam et.
        with _pool_lock:
            _pool = None
        return None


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


def _clusters(items: list, start=lambda r: r.start, end=lambda r: r.end):
    """Birbiriyle (zincirleme) çakışan öğe kümeleri, başlangıç sırasıyla.

    Çakışma çözümünde bir öğenin kaderini yalnızca kendi kümesindekiler belirler;
    kümeleri ayrı ayrı çözmek sonucu değiştirmez. Tek bir sıralı listenin ortasına
    eklemek ise alan sayısıyla karesel büyüyordu (600 bin alanda 36 sn).
    """
    group: list = []
    reach = -1
    for item in sorted(items, key=start):
        if group and start(item) >= reach:
            yield group
            group = []
        group.append(item)
        reach = max(reach, end(item)) if len(group) > 1 else end(item)
    if group:
        yield group


def _outside(text: str, result: RecognizerResult, blocks) -> list[RecognizerResult]:
    """Sonucun `blocks` (sıralı aralıklar) dışında kalan, harf ya da rakam içeren parçaları."""
    pieces = []
    cursor = result.start
    for start, end in blocks:
        if start > cursor:
            pieces.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < result.end:
        pieces.append((cursor, result.end))

    kept = []
    for start, end in pieces:
        start, end = _trim(text, start, end)
        if any(ch.isalnum() for ch in text[start:end]):
            kept.append(RecognizerResult(
                result.entity_type, start, end, result.score,
                recognition_metadata=result.recognition_metadata,
            ))
    return kept


def _resolve_overlaps(
    candidates: list[RecognizerResult],
    seeded: list[RecognizerResult] | None = None,
    deprioritized: frozenset[str] = frozenset(),
    absorbable: list[RecognizerResult] | None = None,
    text: str = "",
):
    """Çakışan tespitlerden birini seçer: önce uzunluk, sonra skor kazanır.

    `seeded` önceden yerleştirilmiş alanlardır (elle işaretlenenler, kayıt
    alanları); adaylardan önce gelirler:
    - tohumun tamamen içinde kalan aday atılır (o kısım zaten maskeleniyor);
    - yalnızca `absorbable` tohumları (elle işaretlenenler) tamamen içine alan
      aday onları yutar: değer yine maskelenir, üstelik bütün hâlde;
    - tohumla kısmen çakışan aday atılmaz, tohumların dışında kalan parçaları
      aynı tiple maskelenir — atılsaydı değerin geri kalanı açıkta kalırdı.
    Adaylar kendi aralarında çakışırsa öncelikli olan aralığını alır; diğerinin
    dışarıda kalan parçaları yine maskelenir. Yerleşik bir tespitin (telefon, IP)
    parçası ise en az 4 harf/rakam taşıyorsa kalır: bir kayıt alanı "+90 532 123
    45 67"nin "67"sini alsa "+90 532 123 45" yine telefon olarak maskelenir, ama
    "07 525700044444"ün geri kalanı alan olunca "07" artık bir telefon değildir
    (saatin saniyesidir) ve atılır. Özel kuralların ve deny_list'lerin parçaları
    her uzunlukta kalır. Uzunluğun skordan önce gelmesi
    içerenin içerileni yenmesi demek: her sayıyı yakalayan genel bir özel kural
    (0.8) doğrulanmış bir IP'yi ya da telefonu (0.6) "10", "20", "30" diye
    parçalamasın; pipe'tan önceki "67" kayıt no'su da telefonun içinde kalır.

    Uzunluğu ve skoru eşit kalan çakışmalarda sıralama kararlı olmak zorunda:
    aksi hâlde aynı değer, metnin tek parça mı satır satır mı analiz edildiğine
    göre farklı tipte token alıyor. `deprioritized` tipler (özel kurallar,
    genellikle yapısal yakalayıcılar) yerleşik tiplerin ardına düşer — böylece
    bir e-posta 'desc' değil 'mail' etiketiyle maskelenir; sonrasında ad sırası
    sonucu belirler.
    """
    seeds = list(seeded or [])
    seed_ids = {id(r) for r in seeds}
    absorb_ids = {id(r) for r in absorbable or ()}

    def priority(r):
        return (-(r.end - r.start), -r.score, r.start, r.entity_type in deprioritized, r.entity_type)

    accepted: list[RecognizerResult] = []
    for group in _clusters(seeds + list(candidates)):
        if len(group) == 1:
            accepted.extend(group)
            continue
        # Küme içinde kabul edilenler başlangıca göre sıralı ve çakışmasız tutulur;
        # bir adayın komşularını ikili aramayla bulmak yeterli.
        kept = [r for r in group if id(r) in seed_ids]
        starts = [r.start for r in kept]
        ends = [r.end for r in kept]
        for candidate in sorted((r for r in group if id(r) not in seed_ids), key=priority):
            index = bisect.bisect_right(starts, candidate.start)
            low = index - 1 if index > 0 and ends[index - 1] > candidate.start else index
            high = index
            while high < len(starts) and starts[high] < candidate.end:
                high += 1
            if low == high:
                kept.insert(index, candidate)
                starts.insert(index, candidate.start)
                ends.insert(index, candidate.end)
                continue

            hit = kept[low:high]
            if any(r.start <= candidate.start and candidate.end <= r.end for r in hit):
                continue
            if all(
                id(r) in absorb_ids and candidate.start <= r.start and r.end <= candidate.end
                for r in hit
            ):
                kept[low:high] = [candidate]
                starts[low:high] = [candidate.start]
                ends[low:high] = [candidate.end]
                continue
            pieces = _outside(text, candidate, [(r.start, r.end) for r in hit])
            if _from_builtin(candidate):
                pieces = [p for p in pieces if sum(ch.isalnum() for ch in text[p.start : p.end]) >= 4]
            if pieces:
                kept = sorted(kept + pieces, key=lambda r: r.start)
                starts = [r.start for r in kept]
                ends = [r.end for r in kept]
        accepted.extend(kept)
    return accepted


# ── yapılandırılmış kayıtlar ─────────────────────────────────────────


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    # Alan değerinin etrafındaki boşluk değerin parçası değildir: "ABCDE " ile
    # "ABCDE" aynı token'ı almalı, boşluk da metinde yerinde kalmalı.
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _line_matches(regex, text: str):
    """Satır sınırını aşamayan bir kuralın eşleşmeleri; her satır ayrı denenir."""
    start, length = 0, len(text)
    while start < length:
        end = text.find("\n", start)
        if end == -1:
            end = length
        if end > start:
            yield from regex.finditer(text, start, end)
        start = end + 1


def _structured_records(text: str) -> tuple[list[tuple], list[tuple]]:
    """Yapılandırılmış kuralların (kazanan, kaybeden) kayıtları; bkz. _structured_matches."""
    candidates = []
    for rule in load_structured_rules():
        for regex in rule.regexes:
            # "multiline" demeyen kural, diğer kurallar gibi satır sınırını aşmaz (bkz.
            # recognizers._rule_flags). Tüm metinde aramak, satırı aşabilen bir desende
            # ([^|], \\s) her satır başından metnin sonuna kadar denediği için karesel
            # büyüyordu; sonuç da metnin bloklara bölünüp bölünmediğine göre değişirdi.
            matches = regex.finditer(text) if rule.multiline else _line_matches(regex, text)
            for match in matches:
                if match.end() <= match.start():
                    continue
                fields = []
                for group, entity_type, action in rule.fields:
                    start, end = match.span(group)
                    if start < 0:
                        continue  # grup bu eşleşmede yer almadı
                    start, end = _trim(text, start, end)
                    if end > start:
                        fields.append((group, entity_type, action, start, end))
                if rule.delimiter and (
                    text.count(rule.delimiter, match.start(), match.end()) < rule.min_delimiters
                    or any(text.find(rule.delimiter, s, e) != -1 for _, _, action, s, e in fields
                           if action != "keep" or not rule.literal_delimiter)
                ):
                    # Kayıt, örneklerindeki hücre ayracına oturmuyor: sabit genişlikli bir
                    # desen hücreyi bölmüş ya da serbest bir satıra (alarm, log) denk gelmiş.
                    # Ayraçlı desende ayracı taşıyan açık alan (serbest not) kaydı düşürmez;
                    # hizalı maskelenecek alanlar maskelenir, taşan not sahiplenilmez (bkz.
                    # _structured_spans). Sabit genişlikli desende ise açık alan da düşürür:
                    # orada ayraç taşıması satırın kaydığıdır ve taşan lokasyon açıkta kalırdı.
                    continue
                candidates.append((rule, match.start(), match.end(), fields))

    if len(candidates) < 2:
        return candidates, []
    kept, dropped = [], []
    for group in _clusters(candidates, start=lambda c: c[1], end=lambda c: c[2]):
        if len(group) == 1:
            kept.extend(group)
            continue
        group.sort(key=lambda c: (-c[0].score, c[1] - c[2], c[1], c[0].order))
        starts: list[int] = []
        ends: list[int] = []
        accepted = []
        for candidate in group:
            _, start, end, _ = candidate
            index = bisect.bisect_right(starts, start)
            if (index > 0 and ends[index - 1] > start) or (index < len(starts) and starts[index] < end):
                dropped.append(candidate)
                continue
            starts.insert(index, start)
            ends.insert(index, end)
            accepted.insert(index, candidate)
        kept.extend(accepted)
    return kept, dropped


def _structured_matches(text: str) -> list[tuple]:
    """Yapılandırılmış kuralların çakışmasız kayıtları.

    Her öğe (kural, başlangıç, bitiş, [(grup, tip, eylem, alan_başı, alan_sonu)]).
    Çakışan kayıtlardan önce skoru, sonra uzunluğu yüksek olan, eşitlikte
    tanım sırası önde olan kazanır.
    """
    return _structured_records(text)[0]


def _merged(regions) -> list[list[int]]:
    """Çakışan ya da bitişik aralıklar birleşmiş, başlangıca göre sıralı."""
    merged: list[list[int]] = []
    for start, end in sorted(regions):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


_DATE = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{4})"
_TIME = r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
_STAMP_TOKEN = rf"(?:{_DATE}(?:T{_TIME})?|{_TIME})"
_STAMP = re.compile(rf"\s*{_STAMP_TOKEN}(?:\s+{_STAMP_TOKEN})*\s*")


def _structural(piece: str) -> bool:
    """Alan taşıyan hücrenin alan dışı kalanı yapısal mı: noktalama/boşluk, en çok 3
    harf/rakam ("_M", " _M", "-P") ya da yalnızca tarih/saat ("2026-10-21 09:14:07").

    Telefon, cihaz adı, bilet no, etiket sözcüğü yapısal değildir; özel kurallar onları
    tarar. Sınır harf/rakam toplamıdır, tek tek dizilerin uzunluğu değil: "+90 532 123
    45 67"nin her dizisi kısadır ama kendisi bir telefondur.
    """
    return sum(ch.isalnum() for ch in piece) <= 3 or _STAMP.fullmatch(piece) is not None


def _claimed_cells(text: str, delimiter: str, start: int, end: int, fields: list[tuple[int, int]]):
    """Kaydın [başı, sonu) aralığında sahiplenilen bölgeler: alanlar ve alan taşıyan
    hücrelerin yapısal kalanları (bkz. _structural).

    Hücre ayraçta ve satır sonunda biter; çok satırlı kaydın son hücresi sonraki satırı
    sahiplenmez. Yapısal olmayan kalan (önekteki telefon, kuyruktaki cihaz adı) taranır.
    """
    fields = sorted(fields)
    rest = []
    cell_start = start
    breaks = re.compile(f"[{re.escape(delimiter)}\n]")
    for cell_end in [m.start() for m in breaks.finditer(text, start, end)] + [end]:
        cursor, touched = cell_start, False
        for field_start, field_end in fields:
            if field_start < cell_end and cell_start < field_end:
                touched = True
                if field_start > cursor:
                    rest.append((cursor, field_start))
                cursor = max(cursor, field_end)
        if touched and cursor < cell_end:
            rest.append((cursor, cell_end))
        cell_start = cell_end + 1
    return _merged(fields + [(s, e) for s, e in rest if _structural(text[s:e])])


def _structured_spans(
    text: str, excluded: set[str]
) -> tuple[list[RecognizerResult], list[tuple[int, int, list[tuple[int, int]], bool]]]:
    """(maskelenecek alanlar, kazanan kayıtlar: (başı, sonu, sahiplenilen bölgeler, bütün mü)).

    Hücre ayracı bilinen kuralda (bkz. StructuredRule.delimiter) sahiplenilen bölgeler
    alanlar ve alan taşıyan hücrelerin yapısal kalanlarıdır (bkz. _claimed_cells);
    ayracı bilinmeyen kuralda alanların kendisi ve bunlardan birine dokunan tespit
    bütün kaydın dışına kırpılır (bkz. _drop_inside).

    Başka bir kaydın açık bırakılan alanının içinde kalan bir kayıt (serbest not
    alanındaki bir alarm satırı) kayıt olarak kaybeder ama maskelenecek alanları
    yine maskelenir: bir kuralın "koru" demesi diğerinin "maskele" dediği değeri
    açığa çıkarmasın. İç içe açık alanlar (dış grup ve içindeki grup) birleşik
    sınanır; açık alanın dışına taşan kaybeden kayıt ise eskisi gibi atılır.
    """
    kept, dropped = _structured_records(text)
    keep_regions = _merged(
        (start, end) for _, _, _, fields in kept
        for _, _, action, start, end in fields if action == "keep"
    )
    keep_starts = [start for start, _ in keep_regions]

    def nested_in_keep(start: int, end: int) -> bool:
        index = bisect.bisect_right(keep_starts, start) - 1
        return index >= 0 and keep_regions[index][1] >= end

    masks: list[RecognizerResult] = []
    for records, nested in ((kept, False), (dropped, True)):
        for _, start, end, fields in records:
            if nested and not nested_in_keep(start, end):
                continue
            for _, entity_type, action, field_start, field_end in fields:
                if action != "keep" and text[field_start:field_end] not in excluded:
                    masks.append(RecognizerResult(entity_type, field_start, field_end, 1.0))
    records = []
    for rule, start, end, fields in kept:
        # Ayracı taşıyan açık alan hücreleri aşmış demektir; sahiplenilirse komşu
        # hücredeki değer de özel kurallardan saklanırdı.
        spans = [(s, e) for _, _, action, s, e in fields
                 if not (action == "keep" and rule.delimiter and text.find(rule.delimiter, s, e) != -1)]
        if not spans:
            continue
        if rule.delimiter:
            records.append((start, end, _claimed_cells(text, rule.delimiter, start, end, spans), False))
        else:
            records.append((start, end, spans, True))
    records.sort(key=lambda r: r[0])
    return masks, records


def _from_custom_rule(result: RecognizerResult) -> bool:
    # Tip adı yetmez: kullanıcı yerleşik bir tipin adıyla (PHONE_NUMBER) kural
    # tanımlayabilir; o zaman yerleşik tespitler de engellenmiş olurdu.
    name = (result.recognition_metadata or {}).get(_NAME_KEY) or ""
    return name.endswith(CUSTOM_RECOGNIZER_SUFFIX)


def _from_builtin(result: RecognizerResult) -> bool:
    # Kayıt alanları, elle işaretlenenler ve yayılan geçişler tanıyıcı adı taşımaz.
    name = (result.recognition_metadata or {}).get(_NAME_KEY) or ""
    return bool(name) and not name.endswith((CUSTOM_RECOGNIZER_SUFFIX, DENY_LIST_SUFFIX))


def _drop_inside(
    text: str, results: list[RecognizerResult], records: list[tuple[int, int, list[tuple[int, int]], bool]]
) -> list[RecognizerResult]:
    """Kaydın sahiplendiği bölgelere dokunan özel kural tespitlerini kırpar.

    `records` çakışmasız, sıralı (başı, sonu, sahiplenilen bölgeler, bütün mü)
    kayıtlardır (bkz. _structured_spans). Kayıt satırı zaten alanlarına ayrılmıştır:
    "her pipe parçası" ya da "her sayı" gibi bir yakalayıcının kayıt içinde kalan
    artığı ("_M" son eki, alanla aynı hücredeki zaman damgası) ayrı bir token olmasın.
    Hücre ayracı bilinen kayıtta alanlar ve alan taşıyan hücrelerin yapısal kalanları
    sahiplenilir, tespit yalnızca onların dışına kırpılır; alansız hücredeki
    (işaretlenmemiş "|Ali Veli|") ya da yapısal olmayan kalandaki parçası kalır. Ayracı bilinmeyen kayıtta bir alana dokunan tespit bütün kaydın dışına
    kırpılır; hiçbir alana dokunmayan olduğu gibi kalır.

    Yalnızca özel kurallar engellenir; e-posta, IP, kart gibi yerleşik tespitler ve
    kullanıcının adını verdiği değerler (deny_list) kaydın, açık bırakılan alanları
    dahil, içinde de çalışmaya devam eder — yanlış kurulmuş bir desen yüzünden
    kişisel veri sızmasın. Kayıttan taşan kısım ise normal maskelenir.
    """
    starts = [record[0] for record in records]

    kept = []
    for result in results:
        if _from_custom_rule(result):
            index = bisect.bisect_right(starts, result.start)
            low = index - 1 if index > 0 and records[index - 1][1] > result.start else index
            high = index
            while high < len(records) and records[high][0] < result.end:
                high += 1
            claimed = []
            for start, end, regions, whole in records[low:high]:
                touched = [(s, e) for s, e in regions if s < result.end and result.start < e]
                if touched:
                    claimed += [(start, end)] if whole else touched
            if claimed:
                kept.extend(_outside(text, result, claimed))
                continue
        kept.append(result)
    return kept


_ALNUM_RUN = re.compile(r"[^\W_]+")  # str.isalnum ile aynı karakterler


def _word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _propagated_spans(text: str, fields: list[RecognizerResult]) -> list[RecognizerResult]:
    """Kayıt alanında maskelenen değerlerin metindeki diğer geçişleri, alanın tipiyle.

    Kayıt satırında maskelenen müşteri adı aynı metnin serbest bir cümlesinde
    ("... KUZEY LOJISTIK aradı") açıkta kalmasın. Kısa ya da genel değerler ("ME",
    "N/A") yayılmaz: değer en az 4 karakter olmalı, harf ya da en az 6 rakam
    taşımalı; daha uzun bir sözcüğün (harf, rakam ya da '_') içindeki geçiş
    sayılmaz: lokasyon "METRO", "METRO_ETHERNET" hizmet türünün içinde maskelenmez.

    Her değeri metinde ayrı ayrı aramak kayıt sayısıyla karesel büyürdü: metin
    harf/rakam dizilerine bir kez bölünür; bir dizi, onunla başlayan değerlerin
    (konum, uzunluk) biçimleri kadar sözlük araması yapar. "01-..." gibi ortak
    başlangıçlı binlerce değer de böylece tek tek denenmez.
    """
    types: dict[str, str] = {}
    shapes: dict[str, set[tuple[int, int]]] = {}
    for field in fields:
        value = text[field.start : field.end]
        if len(value) < 4 or value in types:
            continue
        if any(ch.isalpha() for ch in value) or sum(ch.isdigit() for ch in value) >= 6:
            types[value] = field.entity_type
            run = _ALNUM_RUN.search(value)
            shapes.setdefault(run.group(), set()).add((run.start(), len(value)))

    spans: list[RecognizerResult] = []
    for run in _ALNUM_RUN.finditer(text) if shapes else ():
        for offset, length in shapes.get(run.group(), ()):
            start = run.start() - offset
            end = start + length
            value = text[start:end] if 0 <= start and end <= len(text) else ""
            if (
                value in types
                and not (_word(value[0]) and start > 0 and _word(text[start - 1]))
                and not (_word(value[-1]) and end < len(text) and _word(text[end]))
            ):
                spans.append(RecognizerResult(types[value], start, end, 1.0))
    return spans


def _not_inside_builtin(spans: list[RecognizerResult], results: list[RecognizerResult]) -> list[RecognizerResult]:
    """Yerleşik bir tespitin (e-posta, URL) kesin içinde kalmayan `spans`.

    "KUZEY" müşterisi "ALI@KUZEY.COM.TR"nin içinde yayılırsa e-postayı böler; kısa
    yerel kısım ("ALI@") da yerleşik parça sınırının altında kalıp açıkta kalırdı.
    """
    builtin = sorted((r.start, r.end) for r in results if _from_builtin(r))
    starts = [start for start, _ in builtin]
    reach = list(itertools.accumulate((end for _, end in builtin), max))

    def inside(span):
        before = bisect.bisect_left(starts, span.start)  # daha önce başlayanlar
        at = bisect.bisect_right(starts, span.start)  # aynı yerde başlayanlar dahil
        return (before and reach[before - 1] >= span.end) or (at and reach[at - 1] > span.end)

    return [span for span in spans if not inside(span)]


def _clear_of_digits(text: str, spans: list[RecognizerResult]) -> list[RecognizerResult]:
    """Hemen ardından rakam gelen alanı o rakamlarla birlikte maskeler.

    Token rakamla biter; "ABCDE" + "5" maskelenince "msk-cust-6041264-1" + "5"
    okunurken "-15" üyesine dönüşür ve geri dönüştürme yanlış değeri getirirdi.
    Rakamlar bir sonraki alana kadar bu alana katılır.
    """
    for index, result in enumerate(spans):
        end = result.end
        limit = spans[index + 1].start if index + 1 < len(spans) else len(text)
        while end < limit and text[end].isdecimal():
            end += 1
        if end != result.end:
            spans[index] = RecognizerResult(
                result.entity_type, result.start, end, result.score,
                recognition_metadata=result.recognition_metadata,
            )
    return spans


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
    # Tipleri açıkça sınırlayan çağrı yalnızca onları ister; kayıt kuralları da
    # varsayılan taramanın parçasıdır.
    structured = entities is None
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
        entities=_analysis_entities(entities),
        score_threshold=score_threshold,
        chunked=chunked,
    )

    skipped = set(exclude or ())
    if skipped:
        results = [r for r in results if text[r.start : r.end] not in skipped]

    custom = frozenset(_custom_entity_types())
    # Öncelik: elle işaretlenenler > yapılandırılmış kayıt alanları > alan
    # değerlerinin metindeki diğer geçişleri > diğer tespitler.
    manual = _resolve_overlaps(_manual_spans(text, include), text=text)
    seeded = manual
    if structured:
        fields, records = _structured_spans(text, skipped)
        if records:
            results = _drop_inside(text, results, records)
        if fields:
            seeded = _resolve_overlaps(fields, seeded=manual, absorbable=manual, text=text)
            # Geçişler de tohumdur: değerin kayıttaki token'ını almalı, onu içeren ya da
            # kesen genel bir özel kural parçası onu bölmemeli. Elle işaretlenenleri ve
            # kayıt alanlarını yutamazlar (absorbable verilmez); onlarla kesişirse
            # yalnızca dışarıda kalan parçası maskelenir. Yerleşik tespitin içindeki geçiş
            # tohum olmaz; e-posta ya da adres bütün maskelenir.
            propagated = _not_inside_builtin(_propagated_spans(text, fields), results)
            seeded = _resolve_overlaps(propagated, seeded=seeded, text=text)
    spans = _resolve_overlaps(
        results, seeded=seeded, deprioritized=custom, absorbable=manual, text=text
    )
    if skipped:
        # Çözüm sırasında oluşan parçalar ("ME_20M_M" kırpılınca kalan "_M") da hariç
        # tutulabilsin; elle işaretlenen değer kullanıcının açık isteğidir, kalır.
        manual_ids = {id(r) for r in manual}
        spans = [r for r in spans if id(r) in manual_ids or text[r.start : r.end] not in skipped]
    return _clear_of_digits(text, spans)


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


def mask_document(text: str, relations: bool = False, **kwargs) -> dict:
    """Bulunan alanları token'larıyla değiştirir.

    Döner: masked, stats (tip başına sayı), tokens (çıktıdaki token -> tip),
    relations ve legend (istenirse; bkz. find_relations).

    Değiştirmeyi Presidio'nun AnonymizerEngine'i yerine kendimiz yapıyoruz: o
    motor aldığı alanların çakışabileceğini varsayıp her alanı diğerleriyle
    karşılaştırıyor ve alan sayısına göre karesel ölçekleniyordu (3000 satırlık
    bir dökümde maskelemenin 100 saniyesi buna gidiyordu). detect() zaten
    çakışmasız ve başlangıca göre sıralı alanlar döndürdüğü için bu iş gereksiz.
    Token'lar da tek bir toplu kasa işlemiyle alınır (bkz. store.tokens_for).
    """
    spans = [r for r in detect(text, **kwargs) if r.end > r.start]
    tokens = store.tokens_for((r.entity_type, text[r.start : r.end]) for r in spans)

    stats: dict[str, int] = {}
    used: dict[str, str] = {}
    pieces: list[str] = []
    cursor = 0
    for result in spans:
        if result.start < cursor:
            continue  # detect() bunu üretmemeli; üretirse metni bozmak yerine atla
        token = tokens[(result.entity_type, text[result.start : result.end])]
        pieces.append(text[cursor : result.start])
        pieces.append(token)
        used[token] = result.entity_type
        stats[result.entity_type] = stats.get(result.entity_type, 0) + 1
        cursor = result.end
    pieces.append(text[cursor:])

    found = find_relations(used) if relations else []
    return {
        "masked": "".join(pieces),
        "stats": stats,
        "tokens": used,
        "relations": found,
        "legend": format_legend(found),
    }


def mask_with_stats(text: str, **kwargs) -> tuple[str, dict[str, int]]:
    """Bulunan alanları token'larıyla değiştirir ve tip başına sayıları döndürür."""
    document = mask_document(text, **kwargs)
    return document["masked"], document["stats"]


def mask(text: str, **kwargs) -> str:
    masked_text, _ = mask_with_stats(text, **kwargs)
    return masked_text


def unmask(text: str) -> str:
    return store.unmask_text(text)


# ── benzerlik ve karşılaştırma ───────────────────────────────────────

# Yazım benzerliği yalnızca ad gibi tiplerde anlamlıdır; "IST-ANK-00123" ile
# "IST-ANK-00124" harf harf benzer ama iki ayrı devredir.
_NAME_LIKE = ("company", "text")
_CODE_LIKE = re.compile(r"^\S*\d\S*$")


def _name_like(entity_type: str) -> bool:
    config = semantics.type_config(entity_type)
    return config.get("group") == "company" or config.get("normalize") in _NAME_LIKE


def find_relations(tokens: dict[str, str], threshold: float | None = None) -> list[dict]:
    """Maskeli bir metindeki token'lar arasındaki benzerlikler (yalnızca token döner).

    Aynı ailedekiler token gövdesinden zaten okunduğu için listelenmez; burada
    farklı ailelere düşmüş ama yazımı yakın değerler ("ABCDE" / "ABCDEE") ve
    gruplanmayan tiplerde aynı değerin farklı yazımları çıkar.
    """
    from masking import similarity

    by_type: dict[str, list[str]] = {}
    for token, entity_type in tokens.items():
        if _name_like(entity_type):
            by_type.setdefault(entity_type, []).append(token)

    rows = store.rows_for_tokens(t for ts in by_type.values() for t in ts) if by_type else {}
    originals = {t: row["original_value"] for t, row in rows.items()}
    kwargs = {} if threshold is None else {"threshold": threshold}
    relations = []
    for entity_type, typed in sorted(by_type.items()):
        values = [originals[t] for t in typed if originals.get(t) is not None]
        names = [v for v in values if not _CODE_LIKE.match(v)]
        if len(names) < 2:
            continue
        token_of = {originals[t]: t for t in typed if originals.get(t) is not None}
        for i, j, result in similarity.similar_pairs(entity_type, names, **kwargs):
            if result["relation"] == "family":
                continue
            relations.append({
                "a": token_of[names[i]],
                "b": token_of[names[j]],
                "type": entity_type,
                "relation": result["relation"],
                "score": result["score"],
            })
    return relations


def format_legend(relations: list[dict]) -> str:
    """Yapay zekâya maskeli metinle birlikte verilebilecek düz metin not."""
    if not relations:
        return ""
    lines = ["# subrosa · benzerlikler (yalnızca token, orijinal değer yok)"]
    for r in relations:
        lines.append(f"{r['a']} ~ {r['b']}  {r['relation']} {r['score']:.2f}")
    return "\n".join(lines) + "\n"


def extract_records(text: str) -> list[dict]:
    """Yapılandırılmış kurallarla metindeki kayıtları ve alan değerlerini çıkarır."""
    newlines = [i for i, ch in enumerate(text) if ch == "\n"]
    return [
        {
            "rule": rule.entity_type,
            "start": start,
            "end": end,
            "line": bisect.bisect_right(newlines, start) + 1,
            "fields": [
                {"name": group, "type": entity_type, "action": action,
                 "value": text[s:e], "start": s, "end": e}
                for group, entity_type, action, s, e in fields
            ],
        }
        for rule, start, end, fields in _structured_matches(text)
    ]


_NOT_NEWLINE = re.compile(r"[^\n]")


def compare_texts(a: str, b: str, threshold: float = 0.6, limit: int | None = None) -> dict:
    """İki kaynaktan gelen (maskeli ya da ham) metni kayıt ve değer düzeyinde karşılaştırır.

    Token'lar yerelde çözülür, karşılaştırma orijinaller üzerinde yapılır; yanıt
    her değerin kasadaki token'ını da taşır. Karşılaştırma kasaya hiçbir şey yazmaz.
    `limit` listelerin uzunluğunu sınırlar; summary her zaman tam sayıları verir.
    """
    from masking import similarity

    unmasked = [store.unmask_with_spans(a), store.unmask_with_spans(b)]
    texts = [text for text, _, _ in unmasked]
    restored = [spans for _, spans, _ in unmasked]
    restored_ends = [[s["end"] for s in spans] for spans in restored]
    records = [extract_records(t) for t in texts]
    aligned = similarity.align_records(records[0], records[1], threshold)

    # Kayıtların dışında kalan tespitler: kayıt bölgeleri içindekiler zaten alanlarda.
    # Yalnızca kayıt dışında metni kalan satırlar taranır; her satırı kayıt olan
    # dökümlerde tespit motoru hiç çalışmaz. Satır bütün verilir ki kayda yaslanan bir
    # değer (sonraki pipe'a bakan bir desen, alan adı kayıt alanı olan bir e-posta)
    # bağlamını kaybetmesin. Kayıt kuralları da (extract_records yaptı) tekrar koşmaz.
    entities = RELIABLE_ENTITIES + _custom_entity_types()
    loose: list[dict[str, list[str]]] = []
    for text, recs in zip(texts, records):
        regions = [(r["start"], r["end"]) for r in recs]
        starts = [start for start, _ in regions]
        shadow, cursor = [], 0
        for start, end in regions:
            shadow.append(text[cursor:start])
            shadow.append(_NOT_NEWLINE.sub(" ", text[start:end]))
            cursor = end
        shadow.append(text[cursor:])

        kept_lines, origins, rest_starts, position, rest_position = [], [], [], 0, 0
        for line, outside in zip(text.split("\n"), "".join(shadow).split("\n")):
            if outside.strip():
                kept_lines.append(line)
                origins.append(position)
                rest_starts.append(rest_position)
                rest_position += len(line) + 1
            position += len(line) + 1
        rest = "\n".join(kept_lines)

        values: dict[str, list[str]] = {}
        if rest:
            for span in detect(rest, entities=entities):
                line = bisect.bisect_right(rest_starts, span.start) - 1
                origin = origins[line] + span.start - rest_starts[line]
                index = bisect.bisect_right(starts, origin) - 1
                if index >= 0 and regions[index][1] > origin:
                    continue
                values.setdefault(span.entity_type, []).append(rest[span.start : span.end])
        loose.append({t: list(dict.fromkeys(v)) for t, v in values.items()})
    cross = similarity.cross_values(loose[0], loose[1], threshold)

    pairs = {(f["type"], f["value"]) for recs in records for r in recs for f in r["fields"]}
    pairs |= {(v["type"], v[side]) for v in cross for side in ("a", "b")}
    known = store.existing_tokens(pairs)

    def as_input(side, field):
        """Açık alanın girdideki hâli: içindeki çözülmüş değerler yine token'ıyla yazılır,
        orijinaller kapalıyken arayüz keep alanında kasa değerlerini göstermesin."""
        if field is None or field["action"] != "keep":
            return None
        spans, start, end = restored[side], field["start"], field["end"]
        i = bisect.bisect_right(restored_ends[side], start)
        pieces, cursor = [], start
        while i < len(spans) and spans[i]["start"] < end:
            pieces += [texts[side][cursor : max(cursor, spans[i]["start"])], spans[i]["token"]]
            cursor = spans[i]["end"]
            i += 1
        return "".join(pieces) + texts[side][cursor:end] if pieces else field["value"]

    def record_view(record, side):
        return {
            "rule": record["rule"],
            "line": record["line"],
            "fields": [
                {"name": f["name"], "type": f["type"], "action": f["action"], "value": f["value"],
                 "token": known.get((f["type"], f["value"])) if f["action"] == "mask" else None,
                 "shown": as_input(side, f)}
                for f in record["fields"]
            ],
        }

    summary = {"records_a": len(records[0]), "records_b": len(records[1]),
               "matched": len(aligned["pairs"]), "only_a": len(aligned["only_a"]),
               "only_b": len(aligned["only_b"]), "values": len(cross),
               "equal": 0, "same": 0, "family": 0, "similar": 0, "different": 0}
    for pair in aligned["pairs"]:
        for f in pair["fields"]:
            summary[f["relation"]] = summary.get(f["relation"], 0) + 1

    pair_views = []
    for pair in aligned["pairs"][:limit]:
        record_a, record_b = records[0][pair["a"]], records[1][pair["b"]]
        by_name = [{f["name"]: f for f in record_a["fields"]}, {f["name"]: f for f in record_b["fields"]}]
        fields = []
        for f in pair["fields"]:
            masked = f.get("action") == "mask"
            fields.append({
                **f,
                "a_token": known.get((f["type"], f["a"])) if masked else None,
                "b_token": known.get((f["type"], f["b"])) if masked else None,
                "a_shown": as_input(0, by_name[0].get(f["name"])),
                "b_shown": as_input(1, by_name[1].get(f["name"])),
            })
        pair_views.append({
            "rule": record_a["rule"],
            "score": pair["score"],
            "a": record_view(record_a, 0),
            "b": record_view(record_b, 1),
            "fields": fields,
        })

    return {
        "summary": summary,
        "pairs": pair_views,
        "only_a": [record_view(records[0][i], 0) for i in aligned["only_a"][:limit]],
        "only_b": [record_view(records[1][j], 1) for j in aligned["only_b"][:limit]],
        "values": [
            {**v, "a_token": known.get((v["type"], v["a"])), "b_token": known.get((v["type"], v["b"]))}
            for v in cross[:limit]
        ],
    }


def can_stream(include_ner: bool = False) -> bool:
    """Metin bağımsız bloklar hâlinde maskelenebilir mi (satır sınırını aşan kural yok)?"""
    if include_ner:
        return False
    return not any(
        d.get("multiline") for d in load_rule_definitions() if d.get("enabled", True)
    )


def reload_custom_recognizers():
    """config/patterns.json değiştiğinde recognizer registry'sini yeniden yükler.

    Analizörler atılır; bir sonraki kullanımda yalnızca gerçekten gereken
    (NER'li ya da NER'siz) olan yeniden kurulur.
    """
    _analyzers.clear()
