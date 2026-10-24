"""Yeni maskeleme türü oluşturucusu: regex doğrulama, örnek üretme, alan önerme.

Arayüz kullanıcı yazarken bu fonksiyonları canlı çağırır; hepsi sınırlı iş yapar
ve kötü girdide istisna atmak yerine hata sözlüğü döner (compose_regex hariç).
"""

from __future__ import annotations

import re

try:
    import re._parser as _sre_parse
    import re._constants as _sre
except ImportError:  # Python < 3.11
    import sre_parse as _sre_parse
    import sre_constants as _sre

from . import semantics

# Kurulan, denenen, örneklenen ve kaydedilen regex için tek sınır: ~130 hücreli bir kayıt
# kuralı da sığar; sınırı aşan bileşik kural daha kurulurken err.regexTooLong alır.
MAX_REGEX = 8000
MAX_LINES = 500
MAX_LINE_CHARS = 4000
CHECK_FLAGS = re.IGNORECASE | re.MULTILINE

# ── regex doğrulama ──────────────────────────────────────────────────


def _compile(regex: str, flags: int = 0) -> re.Pattern:
    try:
        return re.compile(regex, flags)
    except (OverflowError, RecursionError, ValueError) as exc:
        # Çok büyük tekrar sayısı, çok derin iç içe grup, çelişen bayraklar.
        raise re.error(str(exc)) from exc


def regex_error(regex: str, flags: int = 0) -> dict | None:
    if len(regex) > MAX_REGEX:
        return {"code": "err.regexTooLong", "message": f"> {MAX_REGEX}", "pos": None}
    try:
        compiled = _compile(regex, flags)
    except re.error as exc:
        return {"code": "err.badRegex", "message": exc.msg, "pos": exc.pos}
    if compiled.match("") is not None:
        return {"code": "err.regexMatchesEmpty", "message": "", "pos": None}
    return None


def regex_groups(regex: str) -> list[str]:
    """Adlı gruplar, regex'te göründükleri sırayla."""
    try:
        compiled = _compile(regex)
    except re.error:
        return []
    return sorted(compiled.groupindex, key=compiled.groupindex.get)


def _group_spans(compiled: re.Pattern, match: re.Match) -> list[dict]:
    spans = []
    for name in sorted(compiled.groupindex, key=compiled.groupindex.get):
        start, end = match.span(name)
        if start == -1:
            continue
        # Motor alanı kenar boşluklarından kırparak maskeler (sabit genişlikli sütunun
        # dolgusu); önizleme de aynı aralığı göstersin.
        text = match.group(name)
        start += len(text) - len(text.lstrip())
        end -= len(text) - len(text.rstrip())
        if end > start:
            spans.append({"name": name, "start": start, "end": end, "text": text.strip()})
    return spans


# ── regex'ten örnek üretme ───────────────────────────────────────────

_POOLS = {"lower": "ornekmetinsatir", "upper": "ABCDEFGHIJ", "digit": "5012345678", "space": " "}
_FALLBACK = (
    "ornekABCDE0123456789 -_.:/@#,;|+=()[]{}<>!?*&%$'\"~^`\\"
    "çğıöşüÇĞİÖŞÜ"
)
_MAX_SAMPLE = 10000
_MAX_STEPS = 20000


class _Abort(Exception):
    """Bu varyant örnek üretemedi (bütçe aşıldı)."""


class _Impossible(_Abort):
    """Hiçbir karakter kabul etmeyen sınıf: başka varyant denemek boşuna."""


def _category_hit(ch: str, category, ascii_only: bool) -> bool:
    name = getattr(category, "name", str(category))
    if ascii_only and not ch.isascii():
        hit = False
    elif "DIGIT" in name:
        hit = ch.isdecimal()
    elif "SPACE" in name:
        hit = ch.isspace()
    elif "WORD" in name:
        hit = ch.isalnum() or ch == "_"
    else:  # LINEBREAK
        hit = ch == "\n"
    return not hit if "NOT" in name else hit


def _class_hit(ch: str, items, ignorecase: bool, ascii_only: bool) -> bool:
    variants = {ch, ch.lower(), ch.upper()} if ignorecase else {ch}
    negate = False
    hit = False
    for op, av in items:
        if op is _sre.NEGATE:
            negate = True
        elif op is _sre.LITERAL:
            hit = hit or chr(av) in variants
        elif op is _sre.RANGE:
            hit = hit or any(len(v) == 1 and av[0] <= ord(v) <= av[1] for v in variants)
        elif op is _sre.CATEGORY:
            hit = hit or _category_hit(ch, av, ascii_only)
    return hit != negate


_CATEGORY_POOLS = {"CATEGORY_DIGIT": "digit", "CATEGORY_NOT_DIGIT": "lower",
                   "CATEGORY_SPACE": "space", "CATEGORY_NOT_SPACE": "lower",
                   "CATEGORY_WORD": "lower", "CATEGORY_NOT_WORD": "space"}


def _class_pools(items) -> list[str]:
    """Sınıfın "neye benzediğine" göre tercih edilen karakter havuzları, sırayla."""
    pools: list[str] = []
    for op, av in items:
        if op is _sre.NEGATE:
            pools += ["lower", "upper", "digit"]
        elif op is _sre.RANGE:
            lo, hi = av
            pools += [pool for pool, (a, z) in (("lower", "az"), ("upper", "AZ"), ("digit", "09"))
                      if lo <= ord(z) and hi >= ord(a)]
        elif op is _sre.CATEGORY:
            pool = _CATEGORY_POOLS.get(getattr(av, "name", str(av)))
            pools += [pool] if pool else []
    return pools


class _Generator:
    def __init__(self, variant: tuple[int, int, bool]):
        self.branch, self.repeat_mode, self.emit_asserts = variant
        self.out: list[str] = []
        self.size = 0
        self.steps = 0
        self.groups: dict[int, str] = {}
        self.cursor = dict.fromkeys(_POOLS, 0)

    def text(self) -> str:
        return "".join(self.out)

    def _put(self, piece: str) -> None:
        self.size += len(piece)
        if self.size > _MAX_SAMPLE:
            # shortcut: başka bir dal kısa olabilirdi; böyle desenler pratikte yok.
            raise _Impossible
        self.out.append(piece)

    def _tick(self) -> None:
        self.steps += 1
        if self.steps > _MAX_STEPS:
            raise _Abort

    def _from_pools(self, pools, accept) -> str:
        for pool in pools:
            chars = _POOLS[pool]
            start = self.cursor[pool]
            for offset in range(len(chars)):
                ch = chars[(start + offset) % len(chars)]
                if accept(ch):
                    self.cursor[pool] = start + offset + 1
                    return ch
        for ch in _FALLBACK:
            if accept(ch):
                return ch
        for code in range(0xA0, 0x3000):
            if accept(chr(code)):
                return chr(code)
        raise _Impossible

    def _char(self, op, av, flags: int) -> str:
        ignorecase = bool(flags & re.IGNORECASE)
        if op is _sre.LITERAL:
            return chr(av)
        if op is _sre.NOT_LITERAL:
            banned = {chr(av).lower(), chr(av).upper(), chr(av)} if ignorecase else {chr(av)}
            return self._from_pools(["lower"], lambda ch: ch not in banned)
        if op is _sre.ANY:
            return self._from_pools(["lower"], lambda ch: ch != "\n")
        items = av if op is _sre.IN else [(_sre.CATEGORY, av)]
        literals = [chr(v) for o, v in items if o is _sre.LITERAL]
        negated = items and items[0][0] is _sre.NEGATE
        pools = _class_pools(items)
        ascii_only = bool(flags & re.ASCII)
        accept = lambda ch: _class_hit(ch, items, ignorecase, ascii_only)  # noqa: E731
        if literals and not negated and not pools:
            return literals[0]
        return self._from_pools(pools, accept)

    def _count(self, low: int, high: int, item) -> int:
        single = len(item) == 1 and item[0][0] in _SINGLE_CHAR
        natural = _natural_len(item[0]) if single else 1
        if self.repeat_mode == 1:
            count = low
        elif self.repeat_mode == 2:
            count = max(low, 8) if single else low + 3
        else:
            count = max(low, natural) if single else max(low, 1)
        return min(count, high)

    def emit(self, pattern, flags: int) -> None:
        for op, av in pattern:
            self._tick()
            if op in _SINGLE_CHAR:
                self._put(self._char(op, av, flags))
            elif op is _sre.BRANCH:
                options = av[1]
                self.emit(options[self.branch % len(options)], flags)
            elif op is _sre.SUBPATTERN:
                group, add_flags, del_flags, sub = av
                start = self.size
                self.emit(sub, (flags | add_flags) & ~del_flags)
                if group:
                    self.groups[group] = self.text()[start:]
            elif op in _REPEATS:
                low, high, sub = av
                for _ in range(self._count(low, high, sub)):
                    self.emit(sub, flags)
            elif op is _sre.ATOMIC_GROUP:
                self.emit(av, flags)
            elif op is _sre.GROUPREF:
                self._put(self.groups.get(av, ""))
            elif op is _sre.GROUPREF_EXISTS:
                group, yes, no = av
                branch = yes if group in self.groups else no
                if branch is not None:
                    self.emit(branch, flags)
            elif op is _sre.ASSERT:
                # Olumlu bakış: içeriği yerinde üretmek ardındaki deseni çoğu zaman
                # bozmaz ve koşulu sağlar; tutmazsa varyant onsuz denenir.
                if self.emit_asserts:
                    self.emit(av[1], flags)
            # AT (çapalar) ve ASSERT_NOT hiçbir karakter üretmez.


_SINGLE_CHAR = (_sre.LITERAL, _sre.NOT_LITERAL, _sre.ANY, _sre.IN, _sre.CATEGORY)
_REPEATS = (_sre.MAX_REPEAT, _sre.MIN_REPEAT) + (
    (_sre.POSSESSIVE_REPEAT,) if hasattr(_sre, "POSSESSIVE_REPEAT") else ()
)


def _natural_len(node) -> int:
    """Okunur uzunluk: harf sınıfı 5 ("ornek"), rakam 2 ("50"), boşluk ve sabit 1."""
    op, av = node
    if op is _sre.LITERAL:
        return 1
    if op is _sre.IN:
        pools = _class_pools(av)
    elif op is _sre.CATEGORY:
        pools = _class_pools([(op, av)])
    else:
        pools = ["lower"]
    if not pools or pools[0] == "space":
        return 1
    return 2 if pools[0] == "digit" else 5


# Sıra: önce doğal uzunluk + bakış içeriği, sonra dal seçenekleri, sonra uzunluklar.
_VARIANTS = [(b, r, a) for r in (0, 1, 2) for a in (True, False) for b in range(4)]


def sample_from_regex(regex: str, flags: int = 0) -> dict:
    error = regex_error(regex, flags)
    result = {"sample": "", "matched": False, "groups": [], "error": error}
    if error and error["code"] != "err.regexMatchesEmpty":
        return result
    compiled = _compile(regex, flags)
    try:
        tree = _sre_parse.parse(regex, flags)
    except (re.error, RecursionError):
        return result
    base_flags = tree.state.flags | flags
    best = None
    for variant in _VARIANTS:
        generator = _Generator(variant)
        try:
            generator.emit(tree, base_flags)
        except _Impossible:
            break
        except (_Abort, RecursionError):
            continue
        raw = generator.text()
        best = raw if best is None else best
        # Çapa kenarındaki isteğe bağlı boşluklar örneği çirkinleştirir; önce kırpılmışı dene.
        for sample in dict.fromkeys((raw.strip(), raw)):
            match = compiled.search(sample)
            if match:
                return {**result, "sample": sample, "matched": True,
                        "groups": _group_spans(compiled, match)}
    result["sample"] = best or ""
    return result


# ── örnekten alan önerme ─────────────────────────────────────────────

_DELIMITERS = ("|", "\t", ";", ",")
_COMPACT_DELIMITERS = ("-", "_", "/", ":", ".")
_COMPANY_MARKERS = frozenset("""
    ltd limited sti ltdsti sirketi as anonim inc llc gmbh corp corporation plc ag bv nv
    srl spa holding grup group telekom telecom bilisim teknoloji teknolojileri yazilim
    enerji lojistik danismanlik muhendislik bankasi sigorta sanayi ticaret
""".split())
_IPV4 = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_SERVICE = re.compile(r"[A-ZÇĞİÖŞÜ]{2,}(?:_[A-ZÇĞİÖŞÜ0-9]+)*")
# Alt çizgisiz büyük harfli kelime yalnızca bilinen bir hizmet adıysa açık kalır;
# "KADIKOY" gibi yer adları varsayılan olarak maskelensin.
_SERVICE_WORDS = frozenset("""
    mpls vpn ipvpn vpls me metro ethernet internet dia sdwan wan lan adsl vdsl xdsl shdsl
    ftth fttb fttx gpon lte voip sip pri iptv sdh tdm dwdm wdm iplc
""".split())
_CODE = re.compile(r"[^\W_]+(?:[-_/.:][^\W_]+)*")
_TYPE_NAMES = {"CUSTOMER": "musteri", "BANDWIDTH": "kapasite", "SERVICE_TYPE": "tur",
               "CIRCUIT_ID": "devre", "RECORD_ID": "kayit"}
# Tek parça kalması gereken değerler kompakt ayraçla bölünmez ("10.0.0.1", "METRO_ETHERNET").
_ATOMIC_TYPES = {"IP_ADDRESS", "EMAIL_ADDRESS", "BANDWIDTH", "SERVICE_TYPE", "RECORD_ID"}


def guess_type(text: str) -> tuple[str, str]:
    text = text.strip()
    if semantics.bandwidth_kbps(text) is not None:
        return "BANDWIDTH", "keep"
    if _IPV4.fullmatch(text):
        return "IP_ADDRESS", "mask"
    if _EMAIL.fullmatch(text):
        return "EMAIL_ADDRESS", "mask"
    if text.isdigit():
        return "RECORD_ID", "mask"
    if _COMPANY_MARKERS.intersection(semantics.words(text)):
        return "CUSTOMER", "mask"
    # Alt çizgili değer de ancak bir parçası hizmet adı ya da kapasiteyse açık kalır
    # ("ME_20M_M", "SD_WAN"); "AHMET_YILMAZ", "KADIKOY_MODA" maskelenir.
    if _SERVICE.fullmatch(text) and any(w.lower() in _SERVICE_WORDS or semantics.bandwidth_kbps(w) is not None
                                        for w in text.split("_")):
        return "SERVICE_TYPE", "keep"
    if _CODE.fullmatch(text) and re.search(r"\d", text) and re.search(r"[^\W\d_]", text):
        return "CIRCUIT_ID", "mask"
    return "TEXT", "mask"


def _safe_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_]", "", "_".join(semantics.words(name or "")))[:32]
    return "_" + slug if slug[:1].isdigit() else slug


def _unique_name(base: str, used: set[str]) -> str:
    name, n = base, 2
    while name in used:
        name, n = f"{base}_{n}", n + 1
    used.add(name)
    return name


def _type_name(entity_type: str) -> str:
    return _TYPE_NAMES.get(entity_type) or _safe_name(entity_type) or "alan"


def _pick_delimiter(example: str) -> str | None:
    for delimiter in _DELIMITERS:
        if delimiter in example:
            return delimiter
    stripped = example.strip()
    if re.search(r"\s", stripped) or guess_type(stripped)[0] in _ATOMIC_TYPES:
        return None
    return next((d for d in _COMPACT_DELIMITERS if d in stripped), None)


def segment_example(example: str) -> dict:
    delimiter = _pick_delimiter(example)
    pieces, start = [], 0
    for raw in (example.split(delimiter) if delimiter else [example]):
        lead = len(raw) - len(raw.lstrip())
        text = raw.strip()
        if text:
            pieces.append((start + lead, text))
        start += len(raw) + (len(delimiter) if delimiter else 0)
    used: set[str] = set()
    parts = []
    for begin, text in pieces:
        entity_type, action = guess_type(text)
        parts.append({"start": begin, "end": begin + len(text), "text": text, "type": entity_type,
                      "action": action, "name": _unique_name(_type_name(entity_type), used)})
    return {"delimiter": delimiter, "parts": parts}


# ── seçili alanlardan regex kurma ────────────────────────────────────

_UNIT = r"[KMGTkmgt](?:[Bb](?:ps|it(?:/s)?)?)?|[Bb](?:ps|it(?:/s)?)"
# Birim yoksa boşluk da yakalanmasın diye boşluk birimle birlikte isteğe bağlı.
_PRESETS = {
    "BANDWIDTH": rf"\d+(?:[.,]\d+)?(?:[ \t]*(?:{_UNIT}))?",
    "RECORD_ID": r"\d+",
    "NUMBER": r"\d+",
    "IP_ADDRESS": r"\d{1,3}(?:\.\d{1,3}){3}",
    "EMAIL_ADDRESS": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
}
_FREE_TEXT = r"\S+(?:[ \t]+\S+)*?"
# Örneği yalnızca rakam (arada - . / olabilir) olan bütün hücre alanı: kimlik biçiminde
# değer ya da yer tutucu (N/A, NA, -, ---); boş hücreyi alanın isteğe bağlı grubu karşılar.
_DIGIT_CELL = re.compile(r"\d+(?:[-./]\d+)*")
_ID_CELL = r"(?:\d+(?:[-./]\d+)*|N/?A|-+)"


def _clean_fields(example: str, fields: list[dict]) -> list[dict]:
    if not isinstance(fields, list) or not fields:
        raise ValueError("err.badFields")
    cleaned = []
    for field in fields:
        try:
            start, end = int(field["start"]), int(field["end"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("err.badFields") from None
        if not 0 <= start < end <= len(example):
            raise ValueError("err.badFields")
        # Seçimin kenarındaki boşluk alana değil bağlama aittir.
        text = example[start:end]
        start += len(text) - len(text.lstrip())
        end -= len(text) - len(text.rstrip())
        if start >= end:
            raise ValueError("err.badFields")
        cleaned.append({**field, "start": start, "end": end,
                        "type": field.get("type") or "TEXT", "action": field.get("action") or "mask"})
    cleaned.sort(key=lambda f: f["start"])
    if any(a["end"] > b["start"] for a, b in zip(cleaned, cleaned[1:])):
        raise ValueError("err.badFields")
    used: set[str] = set()
    for field in cleaned:
        name = _safe_name(field.get("name") or "")
        if name and name in used:
            raise ValueError("err.badFields")
        if name:
            used.add(name)
        field["name"] = name
    for field in cleaned:
        if not field["name"]:
            field["name"] = _unique_name(_type_name(field["type"]), used)
    return cleaned


# Çevresindeki dolguyla ayraç (| ; , yanındaki sekme de dolgudur), sekmesiz boşluk, sabit metin.
_GAP_TOKEN = re.compile(r"[ \t]*([|;,])[ \t]*|[ ]*(\t)[ ]*|[^\S\t]+|[^\s|;,]+")


def _escape(char: str) -> str:
    # Sekme regex metninde görünmez kalmasın.
    return r"\t" if char == "\t" else re.escape(char)


def _gap_regex(example: str, start: int, end: int, head: bool = False, tail: bool = False) -> str:
    """head/tail: çapalı satırın ilk/son aralığı; oradaki ayraç boş bir uç sütunu sınırlar."""
    gap = example[start:end]
    tokens = list(_GAP_TOKEN.finditer(gap))
    delimiters = [m.group(1) or m.group(2) for m in tokens] + [None]
    out = []
    for k, match in enumerate(tokens):
        delimiter = delimiters[k]
        if delimiter:
            d = _escape(delimiter)
            pad = "[ ]*" if delimiter == "\t" else r"[ \t]*"  # sekme yutulursa sütunlar kayar
            # Örnekte boş kalan sütun başka satırda dolu olabilir; dolgu ona bitişmez ki
            # geri izleme katlanmasın.
            empty = rf"[^{d}\n]*"
            left = "" if k and delimiters[k - 1] else pad
            right = empty if delimiters[k + 1] == delimiter else pad
            if head and k == 0:
                # Uç sütun isteğe bağlı: o sütunu hiç olmayan satırlar da eşleşmeye devam etsin.
                out.append(rf"(?:{empty}{d})?{right}")
            elif tail and k == len(tokens) - 1:
                out.append(rf"(?:{left}{d}{empty})?")
            else:
                out.append(left + d + right)
            continue
        if not match.group().isspace():
            out.append(re.escape(match.group()))
            continue
        # Yalnızca boşluğun aralık içindeki komşuları sayılır; alan karakterleri değil.
        a, b = match.start(), match.end()
        neighbours = (gap[a - 1] if a else "", gap[b] if b < len(gap) else "")
        if "\t" in neighbours:
            out.append("[ ]*")  # sekme yutulursa sütunlar kayar
        elif any(c and not c.isalnum() for c in neighbours):
            # Ayraç yanındaki boşluk isteğe bağlı; tek ayraç boşluksa en az bir boşluk şart.
            out.append(r"[ \t]*")
        else:
            out.append(r"[ \t]+")
    return "".join(out)


def _gap_delimiter(gap: str, first: bool) -> str | None:
    # Sekme boşluk değil sütun ayracıdır (Excel'den yapıştırılan satırlar); | ; , yanındaki
    # sekme ise yalnızca dolgudur.
    gap = re.sub(r"\t*([|;,])\t*", r"\1", re.sub(r"[^\S\t]+", "", gap))
    if not gap:
        return None
    char = gap[0] if first else gap[-1]
    return None if char.isalnum() else char


def _skeleton(text: str) -> str:
    if re.search(r"\s", text):
        return _FREE_TEXT
    parts = []
    for run in re.finditer(r"\d+|[^\W\d_]+|.", text):
        piece = run.group()
        if piece[0].isdigit():
            parts.append(r"\d+")
        elif piece[0].isalpha():
            parts.append(r"[^\W\d_]+")
        else:
            parts.append(re.escape(piece))
    return "".join(parts)


def _value_class(excluded: str, repeat: str = "*") -> str:
    """Ayraçlarını (excluded) içermeyen, kenarı boşluk olmayan ama içinde boşluk olabilen değer."""
    x = "".join(map(_escape, excluded))
    return rf"[^{x}\s](?:[^{x}\n]{repeat}[^{x}\s])?"


def _field_regex(text: str, entity_type: str, left_gap: str, right_gap: str,
                 shape: str = "auto", main: str | None = None, masked_cell: bool = False) -> str:
    """shape: "auto" türe ve ayraca göre seçer; "strict" örneğin karakter iskeletine
    bağlar (harf yerine rakam gelmez); "loose" ayraca kadar her değeri kabul eder.
    main: kaydın ana ayracı (|); ondan farklı aralık ayracı ("ME_20M"deki _) hücre içi
    alt ayraçtır. masked_cell: maskelenen alan bütün hücreyi doldurur. Örneği rakamlıysa
    (kimlik) "auto" rakam biçimini ve yer tutucuları (_ID_CELL) alır ki harfli bir hücre
    (ana bilgisayar adı) kimlik sanılmasın; harfli örnekte (müşteri, lokasyon) değeri hücre
    sınırı belirler, çok kelimeli ve tireli değerler de eşleşir. Bütün hücrede "strict"
    yalnızca iskeleti alır (yer tutucu da eşleşmez, boş hücre eşleşir); "loose" her zaman
    ayraçla sınırlı serbest sınıfa düşer."""
    skeleton = _skeleton(text)
    if shape == "strict" and skeleton != _FREE_TEXT:
        return skeleton
    if masked_cell and shape == "auto" and _DIGIT_CELL.fullmatch(text):
        return _ID_CELL
    preset = _PRESETS.get(entity_type)
    if shape != "loose" and not masked_cell and preset and re.fullmatch(preset, text, re.IGNORECASE):
        return preset
    right = _gap_delimiter(right_gap, first=True)
    delimiter = right or _gap_delimiter(left_gap, first=False)
    # Alt ayracı sağdaki aralık vermeli: soldaki etiket ayracı ("musteri=") alt ayraç değildir.
    if right and main and right != main and main not in right_gap:
        # Alt ayraç değerin içinde de geçebilir ("INTERNET_ACCESS_100M"); yalnızca ana ayraç
        # dışlanır ve tembel eşleşir: nerede biteceğini ardındaki tipli alan ya da hücre sonu
        # belirler (çapasız kuralda kuyruktan sonraki bakış, bkz. compose_regex).
        sub = _value_class(main, _LAZY)
        if re.fullmatch(sub, text):
            return sub
    if delimiter:
        robust = _value_class(delimiter)
        if re.fullmatch(robust, text):
            return robust
    # strict çok kelimeli değerde de buraya düşer: ayraç varsa hücreyi aşan serbest metin olmaz.
    return _FREE_TEXT if shape == "loose" else skeleton


def _compose_fixed(example: str, fields: list[dict]) -> str:
    """Sabit genişlikli kayıt: her alan örnekteki sütununda başlar. Sütun, alanın sağındaki
    dolgu boşluklarını da kapsar (motor alanı kırparak maskeler); işaretlenmemiş sütunlar
    yalnızca genişlikleriyle kalır; aralıktaki ayraç karakteri ise sabit kalır ki kaymış bir
    satır çöp alanlarla eşleşmesin. Satırın sonuna uzanan son alan serbest uzunluktadır.
    Sütunlar \\r almaz: CRLF satırında alanın sonuna yapışmasın."""
    body, cursor = ["^"], 0
    for i, field in enumerate(fields):
        limit = fields[i + 1]["start"] if i + 1 < len(fields) else len(example)
        end = field["end"]
        while end < limit and example[end] == " ":
            end += 1
        for run in re.finditer(r"[|;]|[^|;]+", example[cursor:field["start"]]):
            piece = run.group()
            body.append(re.escape(piece) if piece in "|;" else rf"[^\r\n]{{{len(piece)}}}")
        if i + 1 == len(fields) and not example[end:].strip():
            body.append(rf"(?P<{field['name']}>[^\r\n]*?\S)[ \t]*\r?$")
            return "".join(body)
        body.append(rf"(?P<{field['name']}>[^\r\n]{{{end - field['start']}}})")
        cursor = end
    body.append(r"[^\r\n]*\r?$")
    return "".join(body)


# Hücre içi alt ayraçlar (_COMPACT_DELIMITERS) ve son alandan sonra hücrede kalan
# işaretlenmemiş alt ayraçlı kod ("_M", " _P", "-X").
_SUB_DELIMITER = "[-_/.:]"
_SUB_TAIL = rf"(?:[ \t]*{_SUB_DELIMITER}[^\W_]*)"
# Hücre içi tembel alanın üst sınırı (hizmet adı, kısa kod): eşleşmeyen satırda denenen bölünme
# sayısı sınırlı kalsın. JS'te de geçerli olmalı; atomik grup ya da iyelikli niceleyici yok.
_LAZY = "{0,128}?"
# Genelleşen kuyruk parçasının en az izin verilen uzunluğu ("_M" -> "_P", "_BK").
_TAIL_PIECE = 4
_HARD_DELIMITERS = ("|", "\t", ";", ",")
_PADS = (r"[ \t]*", "[ ]*")


def _fixed_on_delimited(inner_gaps: list[str]) -> bool:
    """Alanlar arasındaki her aralıkta aynı sert ayraç var: veri sabit genişlikli değil,
    ayraçlıdır. Hücre içi alt ayraç aralıkları ("ME_20M"deki _) sayılmaz."""
    cells = [g for g in inner_gaps if not re.fullmatch(_SUB_DELIMITER + "+", g)]
    return bool(cells) and any(all(d in g for g in cells) for d in _HARD_DELIMITERS)


def compose_regex(example: str, fields: list[dict], examples: list[str] = (),
                  anchor_line: bool = True, fixed_width: bool = False) -> dict:
    fields = _clean_fields(example, fields)
    bounds = [0] + [x for f in fields for x in (f["start"], f["end"])] + [len(example)]
    gaps = [example[bounds[i]:bounds[i + 1]] for i in range(0, len(bounds), 2)]
    if fixed_width:
        warnings = ["warn.fixedOnDelimited"] if _fixed_on_delimited(gaps[1:-1]) else []
        return _checked(_compose_fixed(example, fields), fields, example, examples, warnings)
    # Satırın başındaki/sonundaki boşluk bağlam değildir; çapa zaten [ \t]* alır. Çapalı
    # satırda sekme ise ayraçtır (uçtaki sütun boş kalmış), kırpılmaz.
    edge = r"[^\S\t]*" if anchor_line else r"\s*"
    head = re.match(edge, gaps[0]).end()
    tail = len(gaps[-1]) - re.search(edge + r"\Z", gaps[-1]).start()
    gap_spans = [(bounds[i], bounds[i + 1]) for i in range(0, len(bounds), 2)]
    gap_spans[0] = (gap_spans[0][0] + head, gap_spans[0][1])
    gap_spans[-1] = (gap_spans[-1][0], gap_spans[-1][1] - tail)

    texts = [example[f["start"]:f["end"]] for f in fields]
    last = len(fields) - 1
    # Kaydın ana ayracı aralıklarda geçen ilk sert ayraçtır. Bütün bir hücreyi dolduran alan
    # başka satırda boş olabilir; hücre sayısını ana ayraçlar korur.
    main = next((d for d in _DELIMITERS if any(d in g for g in gaps)), None)
    whole = [False] * len(fields)
    if main and any(main in g for g in gaps[1:-1]):
        cells = [g.strip(" " if main == "\t" else " \t") for g in gaps]
        whole = [(cells[i].endswith(main) or (i == 0 and anchor_line and not cells[0]))
                 and (cells[i + 1].startswith(main) or (i == last and anchor_line and not cells[-1]))
                 for i in range(len(fields))]
    patterns = [_field_regex(texts[i], f["type"], gaps[i], gaps[i + 1], f.get("shape") or "auto",
                             main, whole[i] and f["action"] != "keep")
                for i, f in enumerate(fields)]
    # Yalnızca boşlukla ayrılan iki değişken alan, eşleşmeyen satırda her bölünmeyi dener
    # (polinom geri izleme); böyle bir dizide tek alan değişken kalır, diğerleri örnekteki
    # kelime sayısına sabitlenir. Değişken kalan dizideki ilk maskelenen alandır (örneği
    # tek kelime olsa da): sabit alana sığmayan kelime açık alana değil maskelenen alana düşsün.
    runs: list[list[int]] = []
    for i in range(len(fields)):
        if i and not gaps[i].strip(" "):
            runs[-1].append(i)
        else:
            runs.append([i])
    for run in runs:
        loose = [i for i in run if re.fullmatch(patterns[i], "a a")]  # kelime sayısı değişebilir
        masked = [i for i in run if fields[i]["action"] != "keep"]
        free = next((i for i in masked if i in loose), None)
        if free is None and loose and masked:
            free = next((i for i in masked if patterns[i] == _skeleton(texts[i])), None)
            if free is not None:
                patterns[free] = _FREE_TEXT
                loose.append(free)
        # Maskelenen alan değişemiyorsa ilki değişken kalır ki satır yine eşleşsin.
        if free is None:
            free = next(iter(loose), None)
        for i in loose:
            if i != free:
                patterns[i] = r"[ \t]+".join([r"\S+"] * len(texts[i].split()))
    # Tembel alt alanın ardındaki alan da her metni alıyorsa (tipsiz) ikisinden biri alt ayracı
    # dışlar: bölünme tektir, bitişik serbest alanlar eşleşmeyen satırda her bölünmeyi denemez.
    # Fazla parça maskelenen alana kalsın diye maskelenen alandan sonra gelen açık alan dışlar
    # ("USKUDAR_MERKEZ_ME"de MERKEZ açık kalmasın). Ardında tipli alan (kapasite, kimlik) varsa
    # alt ayraç değerde kalabilir.
    for i in range(last):
        d = _gap_delimiter(gaps[i + 1], first=True)
        if main and d and patterns[i] == _value_class(main, _LAZY) and re.fullmatch(patterns[i + 1], "a"):
            j = i + 1 if fields[i]["action"] != "keep" and fields[i + 1]["action"] == "keep" else i
            exclusive = _value_class(main + d)
            if re.fullmatch(patterns[j], f"a{d}a") and re.fullmatch(exclusive, texts[j]):
                patterns[j] = exclusive

    lead_gap = _gap_regex(example, *gap_spans[0], head=anchor_line)
    prefixed = False
    if not anchor_line:
        # Baştaki isteğe bağlı dolgu eşleşmeyi değiştirmez ama search() uzun boşluk dizisini
        # her konumdan yeniden tarar (karesel).
        lead_gap = lead_gap.removeprefix(r"[ \t]*").removeprefix("[ ]*")
    elif whole[0] and not lead_gap and not re.search(r"\s", texts[0]) \
            and fields[0].get("shape") != "loose":
        # Kimlik gibi tek parçalı ilk hücrenin önünde boşlukla biten her metin ön ek olabilir
        # (zaman damgası, syslog başlığı, sunucu adı); kimliğe katılmaz, motor onu özel kurallarla
        # yine tarar. Ana ayracı ve satır sonunu aşmaz ki önceki satır ya da fazladan bir sütun
        # ön ek sayılmasın; tembeldir ve tek bölünmelidir (kimlik boşlukla başlamaz).
        m = _escape(main)
        if (fields[0].get("shape") or "auto") == "auto" and patterns[0] not in (*_PRESETS.values(), _ID_CELL):
            patterns[0] = rf"[^{m}\s]+"
        lead_gap = rf"(?:[^{m}\n]*?[^\S{m}\n])??"
        # Ön ek yalnızca dolu ilk hücrenin önünde durur; yoksa "IST-KDK-PE01 |" gibi bir
        # hücre ön ek sayılıp kimlik boş geçilirdi.
        prefixed = True
    body = [lead_gap]
    for i, field in enumerate(fields):
        a, b = gap_spans[i + 1]
        if i == last and main and main not in example[a:b] and re.fullmatch(_SUB_TAIL + "+", example[a:b]):
            # Hücre içi kuyruk sabit metin değil isteğe bağlı koddur: "_M" de "_P" de "" de olur.
            # Örnekteki kadar kısa parça: uzun bir kuyruk ("_KADIKOY-MODA") hücreyi sahiplenip
            # açık bırakmasın, eşleşmeyen satırda da geri izleme sınırlı kalsın.
            pieces = re.findall(_SUB_DELIMITER + r"([^\W_]*)", example[a:b])
            width = max(_TAIL_PIECE, *map(len, pieces))
            gap = rf"(?:[ \t]*{_SUB_DELIMITER}[^\W_]{{0,{width}}}){{0,{len(pieces)}}}"
            if not anchor_line:
                # Kuyruk boş da olabilir; satır sonu çapası yokken hücre sonu tembel son alanı
                # sınırlar ("ME_KADIKOY_M"de alan "K"de durmasın).
                gap += rf"(?=[ \t]*(?:{_escape(main)}|\r?$))"
        else:
            gap = _gap_regex(example, a, b, tail=anchor_line and i == last)
        if anchor_line and i == last:
            gap += r"[ \t]*"
        group = f"(?P<{field['name']}>{patterns[i]})"
        if whole[i]:
            # Boş hücrede iki dolgu yan yana gelip geri izlemeyi katlamasın: komşu dolgulardan
            # biri isteğe bağlı grubun içine alınır.
            right = next((p for p in _PADS if gap.startswith(p)), "")
            left = "" if right else next((p for p in _PADS if body[-1].endswith(p)), "")
            body[-1] = body[-1][:len(body[-1]) - len(left)]
            inner, gap = f"{left}{group}{right}", gap[len(right):]
            if i == 0 and prefixed:
                group, body[-1] = f"(?:{body[-1]}{inner}|{right})", ""
            else:
                group = f"(?:{inner})?"
        body += [group, gap]
    regex = "".join(body)
    if anchor_line:
        # Baştaki boş sütun (ya da ön ek) satır başındaki boşluğu da alır; ikinci bir [ \t]*
        # geri izlemeyi katlardı. \r?: stdin ve API'den gelen CRLF satırlarında $ \r'nin
        # ardında kalır.
        lead = "" if prefixed or lead_gap.startswith("(?:") else r"[ \t]*"
        regex = rf"^{lead}{regex}\r?$"
    return _checked(regex, fields, example, examples)


def _checked(regex: str, fields: list[dict], example: str, examples, warnings=()) -> dict:
    if len(regex) > MAX_REGEX:
        # Deneme ve örnek uç noktalarının reddedeceği kural daha kurulurken söylensin.
        raise ValueError("err.regexTooLong")
    compiled = _compile(regex, CHECK_FLAGS)
    checks = []
    for line in [example, *map(str, examples or ())]:
        match = compiled.search(line)
        checks.append({"example": line, "matched": bool(match),
                       "groups": _group_spans(compiled, match) if match else []})
    return {"regex": regex, "groups": [f["name"] for f in fields], "checks": checks,
            "warnings": [*warnings, *breadth_warnings(regex)]}


# ── kuralı satırlar üzerinde deneme ──────────────────────────────────


# Kuralın genişliğini ölçmek için kurgusal, karışık NOC satırları: alarm, kayıt, e-posta,
# IP ve başka biçimlerde kayıt satırları. Hedefli bir kural (IP:port, belirli bir kayıt
# biçimi, devre kodu) bunların küçük bir kısmına uyar; "her sayı" ya da "her kelime"
# gibi bir kural neredeyse hepsine.
_NEUTRAL_LINES = (
    "2026-10-21 09:14:07 KRİTİK IST-KDK-PE01 Gi0/0/1 arayüzü kapandı (LOS)",
    "2026-10-21 09:15:12 MAJOR BGP komşusu 192.168.10.1 düştü, AS65001",
    "Arıza kaydı #48213 açıldı: müşteri hattında paket kaybı var",
    "Müşteri ÇINAR MÜHENDİSLİK aradı, Kadıköy lokasyonunda kesinti bildirdi",
    "Saha ekibi yola çıktı, tahmini varış 45 dakika",
    "noc.ekip@ornekisp.com.tr adresine bilgilendirme gönderildi",
    "Ping 10.20.30.40 başarılı, gecikme 12 ms, kayıp %0",
    "Yönetim erişimi 172.16.5.9:830 üzerinden sağlandı",
    "SNMP trap alındı: ANK-CNK-AGG02 CPU kullanımı %91",
    "Devre IST/ME/004521 için bakım çalışması planlandı",
    "Bakım penceresi 23 Ekim 01:00-05:00 arası, kesinti beklenmiyor",
    "Kapasite artışı talebi onaylandı, sipariş no ORD-2026-0042",
    "İrtibat: Ayşe Kara 0532 555 12 34",
    "Lütfen modemi kapatıp açın ve ışıkları kontrol edin",
    "Optik seviye -27.4 dBm, eşik değerin altında",
    "Kayıt kapatıldı, kök neden: fiber kesintisi (belediye kazısı)",
    "SEQ|ZAMAN|SEVİYE|METİN|DÜĞÜM|DEVRE",
    "1|09:14:07|KRİTİK|Sinyal kaybı|IST-KDK-PE01|100007731299",
    "ALARM|MINOR|HIGH_CPU|IZM-BRN-AGG01|CPU %91|2026-10-21",
    "INC0012345|YAPRAK AMBALAJ SAN. TİC.|Paket kaybı|P2",
    "Müşteri: LİMAN DEPOLAMA HİZMETLERİ | Lokasyon: Tuzla | Hizmet: Metro Ethernet",
    "musteri_adi;sehir;kapasite",
    "DORUK SAĞLIK HİZMETLERİ A.Ş.;İzmir;100 Mbps",
    "IST-KDK-PE01#show interfaces Gi0/0/1 | include rate",
    "  5 minute input rate 1234000 bits/sec, 210 packets/sec",
    "Ticket 77812 escalated to tier-2, ETA 2 hours",
    "Customer reports intermittent drops since this morning",
    "VLAN 120 trunk portuna eklendi, değişiklik kaydı CHG-5521",
    "traceroute 8.8.8.8 hop 3 zaman aşımı",
    "DHCP havuzu doldu, 10.0.0.0/24 için yeni blok gerekli",
    "Yedek hat devreye alındı, trafik normale döndü",
    "Mail: ahmet.yilmaz@firma.com.tr, telefon +90 212 555 01 02",
    "Sözleşme yenileme tarihi 2027-01-01, hizmet seviyesi %99.9",
    "LINK_DOWN olayı 3 kez tekrarlandı, flap koruması devrede",
    "Saat 14:30'da müşteri ile ortak test yapılacak",
    "Cihaz yeniden başlatıldı, uptime 0 gün 0 saat 4 dakika",
    "Port 3/1/2 hata sayaçları sıfırlandı",
    "KUZEY LOJİSTİK ile görüşüldü, onay bekleniyor",
    "RADIUS sunucusu 10.1.1.5:1812 yanıt vermiyor",
    "Gece vardiyası devri: açık kayıt yok",
    # Port, VLAN, sayaç ve büyük harfli protokol adları: "her 4+ haneli sayı", "her iki haneli
    # sayı" ya da "her büyük harfli kelime" gibi elle yazılmış kurallar da yakalanır.
    "Gi0/0/24 arayüzünde CRC hatası 1520 adet, son 15 dakikada artış var",
    "VLAN 3015 ve 3016 müşteri trunk'ından kaldırıldı",
    "OSPF komşuluğu 12 saniyede yeniden kuruldu, alan 0",
    "Kuyruk derinliği 2048 paket, düşen 37 paket",
    "MTU 9100 olarak ayarlandı, LACP üyeleri 2/2 aktif",
    "UPS akü seviyesi %64, kalan süre 25 dakika",
    "SFP modülü değiştirildi, seri no FNS21460KXL",
    "Trafik 8500 Mbps eşiğini aştı, QoS politikası devrede",
    "BFD oturumu 50 ms aralıkla 3 kez düştü",
    "Rack 14 kabin B, port 1/0/48 kablosu yenilendi",
)
# Satırların ~üçte birine uyan kural bir değer biçimini değil "herhangi bir sayı/kelime"yi
# tarif ediyordur. Örnekteki en yaygın hedefli biçim (IP adresi) satırların ~%12'sinde geçer;
# eşik ile arasındaki pay meşru kuralları uyarı yağmuruna tutmaz.
BROAD_SHARE = 0.3


def breadth_warnings(regex: str, flags: int = CHECK_FLAGS) -> list[str]:
    r"""Kural ilgisiz satırların büyük bölümüne uyuyorsa "warn.broadRule" (ör. tek örnekten
    çıkarılmış \b\d+\b): her parçayı maskeler, kayıt kurallarının arasına sızar."""
    try:
        compiled = _compile(regex, flags)
    except re.error:
        return []
    hits = sum(1 for line in _NEUTRAL_LINES if compiled.search(line))
    return ["warn.broadRule"] if hits >= BROAD_SHARE * len(_NEUTRAL_LINES) else []


def test_rule(regex: str, fields: list[dict], lines: list[str], flags: int) -> dict:
    error = regex_error(regex, flags)
    if error:
        return {"error": error, "groups": [], "results": [], "warnings": []}
    compiled = _compile(regex, flags)
    mapped = {f.get("group"): f for f in fields or [] if isinstance(f, dict)}
    results = []
    for line in list(lines or [])[:MAX_LINES]:
        line = str(line)[:MAX_LINE_CHARS]
        match = compiled.search(line)
        spans = []
        if match:
            for span in _group_spans(compiled, match):
                field = mapped.get(span["name"], {})
                spans.append({**span, "type": field.get("type"), "action": field.get("action")})
        results.append({"line": line, "matched": bool(match), "spans": spans})
    return {"error": None, "groups": regex_groups(regex), "results": results,
            "warnings": breadth_warnings(regex, flags)}


test_rule.__test__ = False  # pytest bunu test sanmasın
