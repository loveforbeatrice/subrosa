"""Veri tiplerinin anlamı: token etiketi, normalleştirme ve aile (kök) gruplaması.

Bir tip yalnızca "ne maskelendiğini" değil, maskelenmiş değerlerin birbiriyle
nasıl karşılaştırılacağını da söyler. İki ayrı kavram var:

  normalize  eşdeğerlik: "50M" ile "50 Mbps" aynı şeyin farklı yazımıdır.
  group      aile: "ABCDE LTD ŞTİ" ile "ABCDE Telekom" farklı değerlerdir ama
             aynı köke aittir. Boş bırakılırsa tip gruplanmaz.

Aynı değer her zaman aynı token'ı alır; gruplanan bir tipte aynı aile anahtarına
sahip farklı değerler aynı token gövdesini paylaşır:

    ABCDE LTD ŞTİ   -> msk-cust-4821930-1
    ABCDE Telekom   -> msk-cust-4821930-2      (kök: "abcde")
    Mavi Holding    -> msk-cust-7710042-1

Böylece maskeli veriyi okuyan (insan ya da yapay zekâ) iki kaydın aynı müşteri
ailesine ait olduğunu orijinal değeri görmeden anlayabilir.

Yerleşik tipler kodda tanımlıdır; kullanıcı config/types.json ile yeni tip
ekleyebilir ya da yerleşik bir tipin davranışını değiştirebilir.
"""

from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from fractions import Fraction
from pathlib import Path

TYPES_PATH = Path(__file__).resolve().parent.parent / "config" / "types.json"

# ── normalleştirme ───────────────────────────────────────────────────

# Türkçe harfler önce ASCII karşılığına indirilir: "ŞTİ", "Şti", "STI" aynı kelime
# sayılmalı. str.lower() 'İ'yi "i̇" (noktalı) yaptığı için çeviri lower'dan önce.
_FOLD = str.maketrans({
    "ç": "c", "Ç": "c", "ğ": "g", "Ğ": "g", "ı": "i", "I": "i", "İ": "i",
    "ö": "o", "Ö": "o", "ş": "s", "Ş": "s", "ü": "u", "Ü": "u",
    "â": "a", "Â": "a", "î": "i", "Î": "i", "û": "u", "Û": "u",
})
_SEPARATORS = re.compile(r"[\W_]+")
# "A.Ş." ve "Ltd.Şti." gibi kısaltmalar noktaları atılınca tek kelime olur.
_ABBREVIATION_MARKS = re.compile(r"[.'’`]")


def fold_chars(value: str) -> str:
    """Türkçe harfleri ASCII'ye indirir ve küçültür; ayraçlara dokunmaz."""
    if value.isascii():
        return value.lower()
    decomposed = unicodedata.normalize("NFKD", value.translate(_FOLD))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def fold(value: str) -> str:
    """Büyük/küçük harf, Türkçe karakter ve noktalama farklarını siler."""
    return " ".join(_SEPARATORS.split(fold_chars(value))).strip()


def words(value: str) -> list[str]:
    return [w for w in _SEPARATORS.split(_ABBREVIATION_MARKS.sub("", fold_chars(value))) if w]


# Şirket türü ekleri: kökün parçası değildir.
LEGAL_FORMS = frozenset("""
    ltd limited sti ltdsti sirketi sirket as anonim inc incorporated llc gmbh co
    corp corporation company plc sa ag bv nv srl spa kg san sanayi tic ticaret ve
    and ith ihr ithalat ihracat paz pazarlama hiz hizmet hizmetleri ins insaat the of
""".split())

# Sektör/genel kelimeler: "ABCDE Telekom" ile "ABCDE Bilişim" aynı köke sahiptir.
GENERIC_WORDS = frozenset("""
    holding grup group telekom telekomunikasyon telecom telecommunications iletisim
    communication communications bilisim bilgi teknoloji teknolojileri technology
    technologies tech yazilim software elektronik electronics enerji energy network
    networks internet data veri sistem sistemleri systems solutions cozum cozumleri
    medya media lojistik logistics danismanlik consulting muhendislik engineering
    banka bankasi bank sigorta insurance otomotiv gida tekstil turizm saglik egitim
    yatirim finans services service international uluslararasi global turkiye turkey
""".split())


def company_core(value: str) -> list[str]:
    """Kurum adının ayırt edici kelimeleri; ekler ve sektör kelimeleri atılır.

    Her şey atılıyorsa ("Telekom A.Ş.") önce yalnızca ekler, o da boşsa tüm
    kelimeler döner — boş kök farklı kurumları tek aileye toplardı.
    """
    tokens = words(value)
    core = [w for w in tokens if w not in LEGAL_FORMS and w not in GENERIC_WORDS]
    if core:
        return core
    return [w for w in tokens if w not in LEGAL_FORMS] or tokens


# Hane sınırı: yüzlerce haneli "hız" kapasite değildir, float'a çevrilirken taşardı.
# Binlik gruplama yalnızca "000" grupları: "1.000 Mbps" (Türkçe) = "1,000 Mbps" = 1 Gbps,
# "1.000.000 Kbps" = 1 Gbps. "2.048 Mbps" (E1), "1.544 Mbps" (T1) ondalıktır.
_GROUPED = re.compile(r"[1-9]\d{0,2}(?:\.000){1,4}|[1-9]\d{0,2}(?:,000){1,4}")
_BANDWIDTH = re.compile(
    rf"^\s*({_GROUPED.pattern}|\d{{1,15}}(?:[.,]\d{{1,15}})?)\s*([kmgt]?)\s*(?:b(?:ps|its?(?:/?s)?|/s)?|bps)?\s*$",
    re.IGNORECASE,
)
_UNIT_KBPS = {"": None, "k": 1, "m": 1_000, "g": 1_000_000, "t": 1_000_000_000}


def bandwidth_kbps(value: str) -> int | float | None:
    """'50M', '50 Mbps', '1G', '1.5 Gbit/s', '1.000 Mbps' -> kbps. Birimsiz ya da çözülemezse None.

    Tam sayı kbps int, kbps altı kesir float döner: '2.5K' 2'ye yuvarlanıp '2K' ile eşleşmesin.
    """
    # Kapasite kısa bir değerdir; uzun boşluk dizisinde desen polinom geri izler.
    match = _BANDWIDTH.match(value) if len(value) <= 64 else None
    if not match:
        return None
    unit = _UNIT_KBPS[match.group(2).lower()]
    if unit is None:
        return None
    number = match.group(1)
    number = re.sub(r"[.,]", "", number) if _GROUPED.fullmatch(number) else number.replace(",", ".")
    # Fraction: float çarpımı "1.1M"yi 1100.0000000000002 yapardı.
    kbps = Fraction(number) * unit
    return int(kbps) if kbps.denominator == 1 else float(kbps)


def format_kbps(kbps: int | float) -> str:
    for suffix, size in (("T", 1_000_000_000), ("G", 1_000_000), ("M", 1_000)):
        if kbps >= size and kbps % size == 0:
            return f"{kbps // size}{suffix}"
    return f"{kbps}K"


def _bandwidth(value: str) -> str:
    kbps = bandwidth_kbps(value)
    return format_kbps(kbps) if kbps is not None else fold(value)


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value).upper()


def _digits(value: str) -> str:
    """Kimlikler (kart, telefon, kayıt no): yalnızca rakamlar; "2023.10" ile "2023.1" ayrı kalır."""
    digits = re.sub(r"\D", "", value)
    # int() 4300 haneden uzun dizgelerde hata verir; baştaki sıfırları atmak yeterli.
    return (digits.lstrip("0") or "0") if digits else fold(value)


# İşaret, binlik gruplama ("1.250", "1,250") ve ondalık ("12,5", "1.250,00"); grup ayracı
# ondalık ayracı olamaz. Kalıba uymayan yazımlar yalnızca rakamlarıyla karşılaştırılır.
_DECIMAL = re.compile(r"([+-]?)([1-9]\d{0,2}([.,])\d{3}(?:\3\d{3})*|\d+)(?:(?!\3)[.,](\d+))?")


def _number(value: str) -> str:
    # int() 4300 haneden uzun dizgelerde hata verir; dizge üzerinde çalışmak yeterli.
    match = _DECIMAL.fullmatch(value.strip())
    if match:
        sign, whole, _, fraction = match.groups()
        number = re.sub(r"\D", "", whole).lstrip("0") or "0"
        fraction = (fraction or "").rstrip("0")
        number += f".{fraction}" if fraction else ""
        return f"-{number}" if sign == "-" and number != "0" else number
    return _digits(value)


def _email_domain(value: str) -> str:
    return value.rsplit("@", 1)[-1].strip().lower() if "@" in value else fold(value)


def _ipv4_24(value: str) -> str:
    parts = value.strip().split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return ".".join(parts[:3])
    return fold(value)


NORMALIZERS = {
    "exact": lambda value: value.strip(),
    "lower": lambda value: value.strip().lower(),
    "compact": _compact,
    # Kısaltma noktaları da atılır: "A.Ş." ile "AŞ" aynı yazılmış sayılır.
    "text": lambda value: " ".join(words(value)),
    "company": lambda value: " ".join(company_core(value)),
    "number": _number,
    "digits": _digits,
    "bandwidth": _bandwidth,
    "email_domain": _email_domain,
    "ipv4_24": _ipv4_24,
}


def normalize(name: str, value: str) -> str:
    return NORMALIZERS.get(name, NORMALIZERS["exact"])(value)


# ── tip kayıt defteri ────────────────────────────────────────────────

# group: aile anahtarını üreten normalleştirici; "" ise tip gruplanmaz.
BUILTIN_TYPES: dict[str, dict] = {
    # Alan anlamları: yapılandırılmış kayıtlardaki alanlara verilir.
    "CUSTOMER": {"slug": "cust", "normalize": "text", "group": "company"},
    "BANDWIDTH": {"slug": "bw", "normalize": "bandwidth", "group": "bandwidth"},
    "SERVICE_TYPE": {"slug": "svc", "normalize": "text", "group": ""},
    "CIRCUIT_ID": {"slug": "circuit", "normalize": "text", "group": ""},
    "SITE": {"slug": "site", "normalize": "text", "group": ""},
    "TEXT": {"slug": "text", "normalize": "text", "group": ""},
    "NUMBER": {"slug": "num", "normalize": "number", "group": ""},
    # Tespit tipleri. Gruplama varsayılan olarak kapalı (mevcut token'lar düz
    # kalsın); kullanıcı açabilir — ör. IP'ler /24 ağına, e-postalar alan adına göre.
    "CREDIT_CARD": {"slug": "card", "normalize": "digits", "group": ""},
    "CRYPTO": {"slug": "crypto", "normalize": "exact", "group": ""},
    "EMAIL_ADDRESS": {"slug": "mail", "normalize": "lower", "group": ""},
    "IBAN_CODE": {"slug": "iban", "normalize": "compact", "group": ""},
    "IP_ADDRESS": {"slug": "ip", "normalize": "exact", "group": ""},
    "LOCATION": {"slug": "loc", "normalize": "text", "group": ""},
    "ORGANIZATION": {"slug": "org", "normalize": "text", "group": ""},
    "PERSON": {"slug": "person", "normalize": "text", "group": ""},
    "PHONE_NUMBER": {"slug": "tel", "normalize": "digits", "group": ""},
    "URL": {"slug": "url", "normalize": "exact", "group": ""},
    "RECORD_ID": {"slug": "id", "normalize": "digits", "group": ""},
    "DESCRIPTION": {"slug": "desc", "normalize": "text", "group": ""},
    "MANUAL": {"slug": "manual", "normalize": "exact", "group": ""},
}

TYPE_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,39}$")
SLUG = re.compile(r"^[a-z][a-z0-9_]{0,15}$")


def default_slug(entity_type: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (entity_type or "").lower()).strip("_")
    return slug[:16] or "data"


_user_cache: tuple[tuple[str, int, int], list[dict]] | None = None
# Her kayıtta artar: kayıttan önce başlamış bir okuma eski sonucu önbelleğe geri yazmasın.
_generation = 0
_cache_lock = threading.Lock()


def load_user_types(path: Path | None = None) -> list[dict]:
    """config/types.json; dosya zaman damgasına göre önbelleklenir."""
    global _user_cache
    path = path or TYPES_PATH
    generation = _generation
    try:
        stat = path.stat()
    except OSError:
        return []
    stamp = (str(path), stat.st_mtime_ns, stat.st_size)
    if _user_cache is not None and _user_cache[0] == stamp:
        return _user_cache[1]
    with open(path, encoding="utf-8") as f:
        definitions = json.load(f)
    with _cache_lock:
        if generation == _generation:
            _user_cache = (stamp, definitions)
    return definitions


def save_user_types(definitions: list[dict], path: Path | None = None) -> None:
    global _user_cache, _registry_cache, _generation
    path = path or TYPES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(definitions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with _cache_lock:
        _generation += 1
        _user_cache = _registry_cache = None


# Her değer için çağrılır (store, similarity): dosya en fazla saniyede bir yoklanır;
# başka süreçlerin (CLI, sunucu) değişikliği en geç bir saniyede görünür.
_REGISTRY_TTL = 1.0
_registry_cache: tuple[str, float, list[dict], dict[str, dict]] | None = None


def registry(path: Path | None = None) -> dict[str, dict]:
    """Yerleşik + kullanıcı tipleri; kullanıcı tanımı aynı adlı yerleşiği ezer.

    Dönen sözlük önbellekten paylaşılır; çağıran değiştirmemeli.
    """
    global _registry_cache
    path = path or TYPES_PATH
    generation = _generation
    now = time.monotonic()
    cached = _registry_cache
    if cached is not None and cached[0] == str(path) and now - cached[1] < _REGISTRY_TTL:
        return cached[3]
    definitions = load_user_types(path)
    if cached is not None and cached[0] == str(path) and cached[2] is definitions:
        merged = cached[3]  # dosya değişmemiş: load_user_types aynı listeyi döndü
    else:
        merged = {name: {"type": name, "label": "", "builtin": True, **cfg}
                  for name, cfg in BUILTIN_TYPES.items()}
        for definition in definitions:
            name = definition["type"]
            base = merged.get(name, {"type": name, "builtin": False})
            merged[name] = {**base, **definition, "overridden": name in BUILTIN_TYPES}
    with _cache_lock:
        if generation == _generation:
            _registry_cache = (str(path), now, definitions, merged)
    return merged


def type_config(entity_type: str, path: Path | None = None) -> dict:
    known = registry(path).get(entity_type)
    if known:
        return known
    return {"type": entity_type, "label": "", "slug": default_slug(entity_type),
            "normalize": "exact", "group": "", "builtin": False}


def equivalence_key(entity_type: str, value: str, path: Path | None = None) -> str:
    """İki değer bu anahtarda eşitse aynı şeyin farklı yazımıdır."""
    return normalize(type_config(entity_type, path).get("normalize", "exact"), value)


def family_key(entity_type: str, value: str, path: Path | None = None) -> str | None:
    """Gruplanan tiplerde ailenin anahtarı; gruplanmayan tiplerde None."""
    grouper = type_config(entity_type, path).get("group") or ""
    if not grouper:
        return None
    return normalize(grouper, value) or value.strip()


def validate_type(definition: dict) -> None:
    if not TYPE_NAME.match(definition.get("type") or ""):
        raise ValueError("err.badTypeName")
    if not SLUG.match(definition.get("slug") or ""):
        raise ValueError("err.badSlug")
    if definition.get("normalize", "exact") not in NORMALIZERS:
        raise ValueError("err.badNormalizer")
    group = definition.get("group", "")
    if not isinstance(group, str) or (group and group not in NORMALIZERS):
        raise ValueError("err.badGroup")


_TYPE_KEYS = ("type", "label", "slug", "normalize", "group")


def upsert_type(definition: dict, path: Path | None = None) -> dict:
    definition = {k: definition[k] for k in _TYPE_KEYS if k in definition}
    definition.setdefault("slug", default_slug(definition.get("type", "")))
    definition.setdefault("normalize", "exact")
    definition.setdefault("group", "")
    definition.setdefault("label", "")
    validate_type(definition)
    others = [d for d in load_user_types(path) if d["type"] != definition["type"]]
    save_user_types(others + [definition], path)
    return definition


def delete_type(entity_type: str, path: Path | None = None) -> bool:
    """Kullanıcı tipini (ya da yerleşik bir tipin üzerine yazılmış ayarı) kaldırır."""
    current = load_user_types(path)
    remaining = [d for d in current if d["type"] != entity_type]
    if len(remaining) == len(current):
        return False
    save_user_types(remaining, path)
    return True


def import_types(definitions: list[dict], path: Path | None = None) -> int:
    for definition in definitions:
        validate_type({"slug": default_slug(definition.get("type", "")), **definition})
    for definition in definitions:
        upsert_type(definition, path)
    return len(definitions)
