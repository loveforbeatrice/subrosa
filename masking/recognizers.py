from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from presidio_analyzer import Pattern, PatternRecognizer

from masking import semantics
from masking.builder import MAX_REGEX

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "patterns.json"

_log = logging.getLogger(__name__)

# Kural deseninde bu adla bir grup varsa maskelenecek alan, eşleşmenin tamamı
# yerine yalnızca o gruptur. Böylece bir kural bağlamı şart koşup ("önünde pipe
# olsun") yalnızca değeri maskeleyebilir; bağlam karakterleri yerinde kalır.
VALUE_GROUP = "value"


class RulePatternRecognizer(PatternRecognizer):
    """Presidio'nun desen tanıyıcısı; (?P<value>...) grubunu maskeleme sınırı olarak tanır.

    Presidio her zaman eşleşmenin tamamını (match.span()) alır. Bu sınıf, önce
    Presidio'nun sonuçlarını olduğu gibi üretir (bağlam kelimeleriyle puan artırma
    dahil), ardından değer grubu tanımlı desenler için sınırları o gruba daraltır.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._compiled: dict[int, list] = {}

    def _value_patterns(self, flags: int) -> list:
        """Değer grubu tanımlı desenleri derlenmiş hâlde verir.

        Derleme analyze() içinde yapılırsa satır satır analizde desen sayısı ×
        satır sayısı kadar tekrarlanır; sonuç derlendiği gibi saklanıyor.
        """
        cached = self._compiled.get(flags)
        if cached is None:
            cached = [
                compiled
                for compiled in (re.compile(p.regex, flags=flags) for p in self.patterns)
                if VALUE_GROUP in compiled.groupindex
            ]
            self._compiled[flags] = cached
        return cached

    def analyze(self, text, entities, nlp_artifacts=None, regex_flags=None):
        results = super().analyze(text, entities, nlp_artifacts, regex_flags)

        flags = regex_flags if regex_flags else self.global_regex_flags
        narrowed: dict[tuple[int, int], tuple[int, int]] = {}
        for compiled in self._value_patterns(flags):
            for match in compiled.finditer(text):
                if match.group(VALUE_GROUP):
                    narrowed[match.span()] = match.span(VALUE_GROUP)

        for result in results:
            if (result.start, result.end) in narrowed:
                result.start, result.end = narrowed[(result.start, result.end)]
            # Değerin etrafındaki boşluk değerin parçası değildir: CRLF satırında
            # '\r' token'a girerse aynı değer LF satırındakinden farklı token alır.
            while result.start < result.end and text[result.start].isspace():
                result.start += 1
            while result.end > result.start and text[result.end - 1].isspace():
                result.end -= 1
        return [result for result in results if result.end > result.start]


# Tanımlar her detect() çağrısında okunduğu için dosya zaman damgasına göre
# önbelleklenir; dosya dışarıdan değişirse (elle düzenleme, başka bir süreç)
# damga değiştiği an kendiliğinden tazelenir.
_definitions_cache: tuple[tuple[str, int, int], list[dict]] | None = None


def _path(config_path: Path | None) -> Path:
    # Varsayılan yol çağrı anında okunur (tanım anında değil); testler ve paralel
    # analiz süreçleri modül düzeyindeki CONFIG_PATH'i değiştirebilsin.
    return config_path or CONFIG_PATH


def rules_stamp(config_path: Path | None = None) -> tuple:
    """Kural dosyasının sürüm damgası; değiştiğinde ondan kurulan her şey yenilenir."""
    config_path = _path(config_path)
    try:
        stat = config_path.stat()
    except OSError:
        return (str(config_path), 0, 0)
    return (str(config_path), stat.st_mtime_ns, stat.st_size)


def load_rule_definitions(config_path: Path | None = None) -> list[dict]:
    global _definitions_cache

    config_path = _path(config_path)
    stamp = rules_stamp(config_path)
    if stamp[1:] == (0, 0):  # dosya yok
        return []
    if _definitions_cache is not None and _definitions_cache[0] == stamp:
        return _definitions_cache[1]

    with open(config_path, encoding="utf-8") as f:
        definitions = json.load(f)
    _definitions_cache = (stamp, definitions)
    return definitions


def save_rule_definitions(definitions: list[dict], config_path: Path | None = None) -> None:
    global _definitions_cache

    config_path = _path(config_path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    # Sondaki satır sonu korunur: kuralların arayüzden kaydedilmesi dosyayı
    # yalnızca bu yüzden "değişmiş" göstermesin.
    config_path.write_text(
        json.dumps(definitions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _definitions_cache = None


# Hücre ayracı sayılan karakterler. Boşluk, '-' ya da '_' değerin içinde de geçer;
# bunlar geçmez.
HARD_DELIMITERS = ("|", "\t")


def hard_delimiter(examples) -> tuple[str, int] | None:
    """Kayıt örneklerinin hepsinde geçen hücre ayracı ve en az kaç kez geçtiği.

    Böyle bir ayraç varsa kayıt alanı onu taşıyamaz ve bir kayıt eşleşmesi onu en
    az bu kadar içermelidir. Örneği olmayan kural için None.
    """
    examples = examples or []
    for delimiter in HARD_DELIMITERS:
        if examples and all(delimiter in example for example in examples):
            return delimiter, min(example.count(delimiter) for example in examples)
    return None


# Desen kaynağının parçaları: kaçışlı karakter, karakter sınıfı ya da tek karakter.
_REGEX_TOKEN = re.compile(r"\\.|\[\^?\]?(?:\\.|[^\]\\])*\]|.", re.S)


def delimiter_in_source(source: str, delimiter: str) -> bool:
    """Ayraç desende karakter sınıfının dışında harfiyen geçiyor mu ("\\|", "\\t", sekme)?

    Geçiyorsa kural ayraçlı bir kayıttır; geçmiyorsa ([^\\n]{1} gibi "herhangi bir
    karakter" sütunları) sabit genişliklidir. Sezgiseldir: "[|]", "\\x7c" ya da
    "\\u0009" ayraç sayılmaz, kural sabit genişlikli gibi (daha sıkı) denetlenir.
    """
    literal = {"\\|"} if delimiter == "|" else {"\t", "\\t", "\\\t"}  # re.escape sekmeyi "\\\t" yapar
    return not literal.isdisjoint(_REGEX_TOKEN.findall(source))


def validate_rule_definition(definition: dict, check_split: bool = True) -> None:
    """Kuralı kaydetmeden önce denetler; hatalıysa ValueError atar.

    Geçersiz bir desen dosyaya yazılırsa motor bir daha kurulamaz ve maskeleme
    tümüyle durur — bu yüzden denetim kaydetmenin önünde duruyor, sonrasında değil.

    `check_split`: kayıt kuralının alanları örneklerin ortak hücre ayracını
    taşımamalı (bkz. hard_delimiter); bu denetimden önce kaydedilmiş bir kural
    açılıp kapatılabilsin diye kapatılabilir (bkz. upsert_rule_definition).
    """
    if not definition.get("entity_type"):
        raise ValueError("err.needName")

    patterns = definition.get("patterns") or []
    deny_list = definition.get("deny_list") or []
    if not patterns and not deny_list:
        raise ValueError("err.needPatternOrDenyList")

    compiled_patterns = []
    for pattern in patterns:
        regex = pattern.get("regex")
        if not regex:
            raise ValueError("err.needRegex")
        # Deneme ve örnek uç noktalarının reddedeceği desen içe aktarmayla da kaydedilmesin;
        # yalnızca kaydederken: dosyadaki eski uzun kural yine yüklenir (bkz. _usable_patterns).
        if len(regex) > MAX_REGEX:
            raise ValueError("err.regexTooLong")
        try:
            compiled = re.compile(regex, _rule_flags(definition))
        except re.error as exc:
            raise ValueError(f"err.badRegex: {exc}") from exc
        # Boş dizgeyle eşleşen bir desen metindeki her konumda tetiklenir ve
        # maskelemeyi kullanılamaz hâle getirir.
        if compiled.match("") is not None:
            raise ValueError("err.regexMatchesEmpty")
        compiled_patterns.append(compiled)

    score = definition.get("patterns", [{}])[0].get("score", 0.8) if patterns else 1.0
    if not 0 < float(score) <= 1:
        raise ValueError("err.badScore")

    fields = definition.get("fields") or []
    if fields:
        if not compiled_patterns:
            raise ValueError("err.needRegex")
        for field in fields:
            if field.get("action") not in FIELD_ACTIONS:
                raise ValueError("err.badFieldAction")
            if not semantics.TYPE_NAME.match(field.get("type") or ""):
                raise ValueError("err.badTypeName")
            # Her desen alanın grubunu taşımalı; yoksa o desenle bulunan kayıtta
            # alan sessizce maskelenmeden kalırdı.
            if any(field.get("group") not in c.groupindex for c in compiled_patterns):
                raise ValueError("err.fieldGroupMissing")

    # "Örnek bir yerde eşleşiyor" yetmez: sabit genişlikli bir desen pipe'lı satırı
    # da eşler ama müşteri hücresini "LİMAN DEPOLAMA|KO" diye böler.
    split = hard_delimiter(definition.get("examples")) if fields and check_split else None
    for example in definition.get("examples") or []:
        matches = [m for m in (c.search(example) for c in compiled_patterns) if m]
        if compiled_patterns and not matches:
            raise ValueError("err.exampleNoMatch")
        if split and any(split[0] in (m.group(f["group"]) or "").strip() for m in matches for f in fields):
            raise ValueError("err.exampleSplit")


def _shape(definition: dict | None) -> tuple:
    """Kuralın eşleşmesini belirleyen kısım: desenler ve alanlar."""
    definition = definition or {}
    return (
        [p.get("regex") for p in definition.get("patterns") or []],
        [(f.get("group"), f.get("type"), f.get("action", "mask")) for f in definition.get("fields") or []],
    )


def upsert_rule_definition(
    definition: dict, config_path: Path | None = None, replaces: str = ""
) -> None:
    """Aynı entity_type varsa günceller, yoksa ekler.

    `replaces`: düzenlenirken adı değişen kuralın eski adı; eskisi yerinde yenilenir
    (sırası korunur, çünkü eşit skorlu çakışmalarda sıra sonucu etkiler).
    """
    definitions = load_rule_definitions(config_path)
    target = replaces or definition.get("entity_type")
    previous = next((d for d in definitions if d.get("entity_type") == target), None)
    # Arayüzün aç/kapa anahtarı ve yeniden adlandırma kuralın tamamını yeniden
    # gönderir; deseni ve alanları değişmemiş eski bir kural kilitlenmesin.
    same_shape = previous is not None and _shape(previous) == _shape(definition)
    validate_rule_definition(definition, check_split=not same_shape)
    if same_shape and not definition.get("examples") and previous.get("examples"):
        # Deseni değişmeyen kural örneksiz gelirse (arayüzde yalnızca açıklaması değişti)
        # kayıtlı örnekler kalır: motorun ayraç denetimi onlardan çıkar (bkz. StructuredRule).
        definition = {**definition, "examples": previous["examples"]}
    names = {definition["entity_type"], replaces} - {""}
    if replaces and replaces != definition["entity_type"] and any(
        d["entity_type"] == definition["entity_type"] for d in definitions
    ):
        # Yeniden adlandırma başka bir kuralın üzerine yazıp onu silmesin.
        raise ValueError("err.nameTaken")
    position = next((i for i, d in enumerate(definitions) if d["entity_type"] in names), None)
    definitions = [d for d in definitions if d["entity_type"] not in names]
    definitions.insert(len(definitions) if position is None else position, definition)
    save_rule_definitions(definitions, config_path)


def is_structured(definition: dict) -> bool:
    return bool(definition.get("fields"))


def rules_span_lines(config_path: Path | None = None) -> bool:
    """Presidio'nun çalıştırdığı etkin kurallardan biri satır sınırını aşabiliyor mu?

    Aşabiliyorsa motor metni satır satır bölemez; bkz. engine.CHUNK_MIN_LINES.
    Yapılandırılmış kurallar motorun kendisi tarafından tüm metin üzerinde
    çalıştırıldığından bölmeyi engellemez.
    """
    return any(
        d.get("multiline")
        for d in load_rule_definitions(config_path)
        if d.get("enabled", True) and not is_structured(d)
    )


def delete_rule_definition(entity_type: str, config_path: Path | None = None) -> None:
    definitions = load_rule_definitions(config_path)
    definitions = [d for d in definitions if d["entity_type"] != entity_type]
    save_rule_definitions(definitions, config_path)


def import_rule_definitions(new_definitions: list[dict], mode: str = "merge", config_path: Path | None = None) -> int:
    """Dışarıdan (ör. bir takım arkadaşının export ettiği dosyadan) kuralları içe aktarır.

    mode="merge": mevcut kuralları korur, aynı entity_type'a sahip olanları günceller.
    mode="replace": mevcut tüm kuralların üzerine yazar.
    Döndürülen değer: içe aktarılan kural sayısı.
    """
    for d in new_definitions:
        if "entity_type" not in d or ("patterns" not in d and "deny_list" not in d):
            raise ValueError("err.badRuleFile")
        # İçe aktarılan dosya başka birinden geliyor; tek bir bozuk desen motoru
        # kurulamaz hâle getireceği için hepsi yazmadan önce denetlenir. Hücre bölme
        # denetimi yok: kişinin kendi dışa aktarımındaki eski bir kural da geri
        # yüklenebilsin; tespitte ayraç denetimi (StructuredRule.delimiter) yine korur.
        validate_rule_definition(d, check_split=False)

    if mode == "replace":
        save_rule_definitions(new_definitions, config_path)
        return len(new_definitions)

    existing = load_rule_definitions(config_path)
    by_type = {d["entity_type"]: d for d in existing}
    for d in new_definitions:
        by_type[d["entity_type"]] = d
    save_rule_definitions(list(by_type.values()), config_path)
    return len(new_definitions)


def _rule_flags(definition: dict) -> int:
    """Kuralın regex bayrakları.

    Presidio varsayılanı DOTALL içerir; bu da '.' karakterinin satır sonlarını
    aşması demektir. Tablo/kayıt verisinde istenen bu değil (bir alan satırda
    biter) ve satır satır analizi de imkânsız kılar. Bu yüzden DOTALL yalnızca
    kural "multiline": true dediğinde açılır.
    """
    flags = re.MULTILINE
    if definition.get("ignorecase", True):
        flags |= re.IGNORECASE
    if definition.get("multiline"):
        flags |= re.DOTALL
    return flags


# Desen tanıyıcılarının adı bu ekle biter; motor eşleşen bir kaydın alanlarına
# dokunan tespitlerden yalnızca bunları engeller. Adı verilmiş değerler (deny_list)
# ayrı bir tanıyıcıdır: kullanıcı onları açıkça gizli saydığı için her yerde maskelenir.
CUSTOM_RECOGNIZER_SUFFIX = "_custom_recognizer"
DENY_LIST_SUFFIX = "_deny_list"
# Özel desenler Presidio'da kendi iç tipleriyle ("PHONE_NUMBER#rule") çalışır, motor
# tipi analizden hemen sonra geri çevirir. Presidio aynı tipteki iç içe sonuçları
# kendi içinde eler; aynı adı taşıyan bir özel desen yerleşik telefon ya da deny_list
# sonucunu yutarsa, açık bırakılan alanda o desen kırpılınca değer açıkta kalırdı.
RULE_ENTITY_MARK = "#rule"

# Türkçe harflerin büyük/küçük ve ASCII yazımları ("Şahin İnşaat", "SAHIN INSAAT",
# "ŞAHIN INŞAAT") aynı değerdir; IGNORECASE bunları birbirine eşlemez.
_TR_LETTERS = {
    "c": "cçC\u00c7", "g": "gğG\u011e", "i": "iıIİîÎ", "o": "oöO\u00d6",
    "s": "sşS\u015e", "u": "uüU\u00dcûÛ", "a": "aâA\u00c2",
}


def _deny_list_regex(terms: list[str]) -> str:
    """Presidio'nun deny_list deseni, Türkçe harflere duyarsız hâlde."""
    def term_regex(term: str) -> str:
        parts = []
        for ch in term:
            letters = _TR_LETTERS.get(semantics.fold_chars(ch))
            parts.append(f"[{letters}]" if letters else re.escape(ch))
        return "".join(parts)

    alternatives = "|".join(term_regex(t) for t in sorted(set(terms), key=len, reverse=True))
    return rf"(?:^|(?<=\W))(?:{alternatives})(?:(?=\W)|$)"


def _usable_patterns(definition: dict) -> list[tuple[dict, re.Pattern]]:
    """Kuralın kullanılabilir desenleri, derlenmiş hâlde; bozuk olanlar uyarıyla atlanır.

    Kural dosyası elle, başka bir sürümle ya da eski bir içe aktarmayla da
    değişebilir. Derlenmeyen, boş dizgeyle eşleşen ya da alan grubunu taşımayan
    tek bir desen her detect() çağrısını düşürmesin; kaydetme yine
    validate_rule_definition'dan geçer.
    """
    groups = [f.get("group") for f in definition.get("fields") or []]
    usable = []
    for pattern in definition.get("patterns") or []:
        try:
            compiled = re.compile(pattern["regex"], _rule_flags(definition))
            # Presidio deseni ayrıca 'regex' kütüphanesiyle derler; orada da geçmeli.
            Pattern("denetim", pattern["regex"], float(pattern.get("score", 0.8)))
            problem = (
                "boş dizgeyle eşleşiyor" if compiled.match("") is not None
                else "alan grubu eksik" if any(g not in compiled.groupindex for g in groups)
                else ""
            )
        except (KeyError, TypeError, ValueError, re.error) as exc:
            problem = str(exc)
        if problem:
            _log.warning("%s kuralının deseni atlandı: %s", definition.get("entity_type"), problem)
        else:
            usable.append((pattern, compiled))
    return usable


def load_custom_recognizers(config_path: Path | None = None) -> list[PatternRecognizer]:
    definitions = load_rule_definitions(config_path)

    recognizers = []
    for definition in definitions:
        if not definition.get("enabled", True):
            continue
        entity_type = definition["entity_type"]

        # Yapılandırılmış kuralın deseni motorda çalışır (alanlara bölünür); deny_list'i
        # ise burada, diğer kurallarınki gibi.
        # Ad ve skor _usable_patterns'ın denetlediği biçimde verilir: dışarıdan gelen
        # adsız ya da metin skorlu bir desen Presidio'da her detect()'i düşürürdü.
        patterns = [] if is_structured(definition) else [
            Pattern(name=p.get("name") or f"{entity_type.lower()}_pattern", regex=p["regex"],
                    score=float(p.get("score", 0.8)))
            for p, _ in _usable_patterns(definition)
        ]
        if patterns:
            recognizers.append(
                RulePatternRecognizer(
                    supported_entity=f"{entity_type}{RULE_ENTITY_MARK}",
                    patterns=patterns,
                    context=definition.get("context", []),
                    global_regex_flags=_rule_flags(definition),
                    name=f"{entity_type}{CUSTOM_RECOGNIZER_SUFFIX}",
                )
            )
        # deny_list: regex yazmadan, düz değer listesiyle maskeleme (müşteri adları,
        # proje kod adları, cihaz etiketleri). Presidio listeyi kendisi regex'e çevirir.
        deny_list = [term for term in definition.get("deny_list") or [] if term.strip()]
        if deny_list:
            recognizers.append(
                PatternRecognizer(
                    supported_entity=entity_type,
                    patterns=[Pattern(
                        name="deny_list", regex=_deny_list_regex(deny_list),
                        score=definition.get("deny_list_score", 1.0),
                    )],
                    context=definition.get("context", []),
                    global_regex_flags=_rule_flags(definition),
                    name=f"{entity_type}{DENY_LIST_SUFFIX}",
                )
            )
    return recognizers


FIELD_ACTIONS = ("mask", "keep")


class StructuredRule:
    """Alanlara bölünmüş bir kayıt kuralı; motor tarafından doğrudan çalıştırılır.

    Presidio eşleşmenin tamamını tek bir tipe bağlar; burada ise her adlandırılmış
    grup kendi tipini ve eylemini taşır (müşteri maskelenir, kapasite açık kalır).
    """

    __slots__ = (
        "entity_type", "score", "regexes", "fields", "order", "multiline", "delimiter", "min_delimiters",
        "literal_delimiter",
    )

    def __init__(self, definition: dict, order: int):
        self.entity_type = definition["entity_type"]
        self.order = order
        self.multiline = bool(definition.get("multiline"))
        patterns = definition.get("patterns") or []
        self.score = float(patterns[0].get("score", 1.0)) if patterns else 1.0
        self.regexes = [compiled for _, compiled in _usable_patterns(definition)]
        # (grup, tip, eylem) — grup sırası metindeki konuma göre değil tanım sırasına göre.
        self.fields = [
            (f["group"], f["type"], f.get("action", "mask")) for f in definition.get("fields", [])
        ]
        # Örneklerin hepsi aynı hücre ayracını taşıyorsa motor bu ayraca oturmayan
        # eşleşmeyi kayıt saymaz; böylece daha önce kaydedilmiş sabit genişlikli bir
        # desen hücreleri bölemez, serbest metin satırlarını da kayıt sanamaz. En az
        # ayraç sayısı örneğin eşleşen kısmından ölçülür: örnek satırın tamamı, desen
        # yalnızca birkaç hücresi olabilir.
        examples = definition.get("examples") or []
        self.delimiter = (hard_delimiter(examples) or ("",))[0]
        self.min_delimiters = 0
        if self.delimiter:
            self.min_delimiters = min(
                max((m.group(0).count(self.delimiter) for m in (r.search(ex) for r in self.regexes) if m), default=0)
                for ex in examples
            )
        # Ayraç desenin her kaynağında harfiyen geçiyorsa hücreler desene göre ayrılır ve
        # ayracı taşıyan açık alan (serbest not) kaydı düşürmez. Sabit genişlikli desende
        # ise ayracı taşıyan her alan kaydın kaydığını gösterir (bkz. engine._structured_records).
        self.literal_delimiter = bool(self.delimiter) and all(
            delimiter_in_source(r.pattern, self.delimiter) for r in self.regexes
        )


_structured_cache: tuple[tuple, list[StructuredRule]] | None = None


def load_structured_rules(config_path: Path | None = None) -> list[StructuredRule]:
    """Etkin yapılandırılmış kurallar, derlenmiş hâlde; kural dosyası değişince yenilenir."""
    global _structured_cache

    stamp = rules_stamp(config_path)
    if _structured_cache is not None and _structured_cache[0] == stamp:
        return _structured_cache[1]

    rules = [
        rule
        for rule in (
            StructuredRule(d, order)
            for order, d in enumerate(load_rule_definitions(config_path))
            if d.get("enabled", True) and is_structured(d)
        )
        if rule.regexes  # deseni bozuk kural atlandı (bkz. _usable_patterns)
    ]
    _structured_cache = (stamp, rules)
    return rules


def _group_runs(token: str):
    """Token'ı ardışık rakam/harf/diğer karakter bloklarına ayırır.
    'other' (ayraç, noktalama) karakterler asla birleştirilmez, her biri ayrı bir bloktur."""
    runs = []
    for ch in token:
        cls = "digit" if ch.isdigit() else ("alpha" if ch.isalpha() else "other")
        if runs and runs[-1][0] == cls and cls != "other":
            runs[-1] = (cls, runs[-1][1] + ch)
        else:
            runs.append((cls, ch))
    return runs


def _find_stable_delimiter(strings: list[str]) -> str | None:
    """Tüm örneklerde AYNI sayıda geçen, alfasayısal olmayan bir karakter arar
    (ör. her satırda tam 2 kere geçen '|'). Böyle bir karakter yapısal bir ayraçtır;
    sayısı örnekten örneğe değişiyorsa (ör. serbest metindeki boşluklar) ayraç sayılmaz."""
    counts_by_char: dict[str, list[int]] = {}
    for s in strings:
        seen_here = {ch for ch in s if not ch.isalnum()}
        for ch in seen_here:
            counts_by_char.setdefault(ch, []).append(s.count(ch))

    candidates = [
        ch for ch, counts in counts_by_char.items()
        if len(counts) == len(strings) and len(set(counts)) == 1 and counts[0] >= 1
    ]
    if not candidates:
        return None
    # En çok parçaya bölen (en fazla tekrar eden) ayracı tercih et -> en yapısal olan
    return max(candidates, key=lambda ch: counts_by_char[ch][0])


def _generalize_group(strings: list[str]) -> str:
    """Aynı rolü oynayan bir alan/alt-alanın örneklerinden genelleştirilmiş bir regex parçası üretir."""
    if len(strings) > 1 and len(set(strings)) == 1:
        # Birden fazla örnek var ve hepsi birebir aynı -> gerçekten sabit bir değer
        return re.escape(strings[0])

    delimiter = _find_stable_delimiter(strings)
    if delimiter:
        split_per_example = [s.split(delimiter) for s in strings]
        if len({len(parts) for parts in split_per_example}) == 1:
            n_parts = len(split_per_example[0])
            sub_regexes = [
                _generalize_group([parts[i] for parts in split_per_example])
                for i in range(n_parts)
            ]
            return re.escape(delimiter).join(sub_regexes)

    # Ayraçla bölünemiyorsa: rakam/harf blok iskeleti aynı mı diye bak (uzunluk değil, TİP sırası)
    run_lists = [_group_runs(s) for s in strings]
    skeletons = {tuple((cls, val if cls == "other" else None) for cls, val in runs) for runs in run_lists}
    if len(skeletons) == 1:
        n_runs = len(run_lists[0])
        parts = []
        for i in range(n_runs):
            cls, _ = run_lists[0][i]
            if cls == "digit":
                parts.append(r"\d+")
            elif cls == "alpha":
                # ASCII sınıfı "İST", "ŞTİ" gibi Türkçe harfli değerleri kaçırırdı.
                parts.append(r"[^\W\d_]+")
            else:
                parts.append(re.escape(run_lists[0][i][1]))
        return "".join(parts)

    # Rakam/harf sırası tutmuyor ama alan yine de sabit uzunlukta alfasayısal olabilir
    # (ör. MAC adresi baytları: "00", "A4", "F0"). Bu durumda joker yerine daha dar bir
    # sınıf üret: [A-Za-z0-9]{n}.
    coarse = {
        tuple(("alnum", len(val)) if cls != "other" else (cls, val) for cls, val in _merge_alnum(runs))
        for runs in run_lists
    }
    if len(coarse) == 1:
        key = next(iter(coarse))
        parts = []
        for cls, val in key:
            parts.append(rf"[A-Za-z0-9]{{{val}}}" if cls == "alnum" else re.escape(val))
        return "".join(parts)

    # Hiçbir ortak yapı bulunamadı: serbest metin olarak kabul et (ör. değişken kelime sayılı isimler)
    return r".+?"


def _merge_alnum(runs):
    """Ardışık rakam/harf bloklarını tek bir 'alnum' bloğunda birleştirir."""
    merged = []
    for cls, val in runs:
        if cls == "other":
            merged.append((cls, val))
        elif merged and merged[-1][0] == "alnum":
            merged[-1] = ("alnum", merged[-1][1] + val)
        else:
            merged.append(("alnum", val))
    return merged


def infer_pattern_from_examples(examples: list[str]) -> str:
    """Kullanıcının verdiği örnek değerlerden genelleştirilmiş bir regex üretir.

    Önce örnekler arasında sayısı hep aynı olan ayraçları (|, -, _, ... ) bulup
    alanlara böler; her alanı özyinelemeli olarak tekrar genelleştirir. Rakam/harf
    blokları sabit uzunluk yerine \\d+ / [A-Za-z]+ gibi değişken-uzunluklu hale getirilir.
    Bir alanda ortak yapı bulunamazsa (ör. kelime sayısı değişen bir şirket adı) o alan
    serbest metin joker karakteriyle (.+?) genelleştirilir.
    """
    if not examples:
        raise ValueError("err.needExample")

    # \b yalnızca örneklerin hepsi o uçta kelime karakteriyle bitiyorsa sınırdır;
    # "A.Ş." ya da "+90..." gibi noktalamalı uçta değeri kendi örneğinde bile kaçırırdı.
    head = r"\b" if all(_word_char(e[:1]) for e in examples) else r"(?<!\w)"
    tail = r"\b" if all(_word_char(e[-1:]) for e in examples) else r"(?!\w)"
    return head + _generalize_group(examples) + tail


def _word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"
