"""Değerler arasında yerel benzerlik: eşit, aynı, aile, benzer, farklı.

Karşılaştırma yalnızca bu makinede, orijinal değerler üzerinde yapılır; dışarıya
token çifti + ilişki + skor çıkar. Büyük listelerde her çift denenmez: önce
anahtar kovaları (eşdeğerlik, aile) ve seyrek trigramlardan aday üretilir, tam
skor yalnızca adaylara hesaplanır.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from math import inf, isqrt

from . import semantics

SIMILAR_THRESHOLD = 0.6
SAME_SCORE = 0.97
FAMILY_SCORE = 0.92
PREFIX_SCORE = 0.85
_RELATED = ("same", "family", "similar")
_ID_TYPES = {"CIRCUIT_ID", "RECORD_ID", "NUMBER"}
# Sayısal yakınlığı anlamsız tipler: bir hane farkı da başka kayıttır.
_IDENTIFIER_TYPES = {"CIRCUIT_ID", "RECORD_ID", "PHONE_NUMBER", "CREDIT_CARD"}
# shortcut: çok uzun değerlerde trigramlar yalnızca ilk 256 karakterden çıkar; yeterince ayırt edici.
_MAX_GRAM_TEXT = 256
_MIN_DF_CAP = 64
_MAX_PREFIX_WORDS = 4
# semantics "number"/"digits" anahtarı: işaretli, ondalıklı; uzun rakam dizileri sayıya çevrilmez.
_NUMBER_KEY = re.compile(r"-?\d{1,30}(?:\.\d{1,30})?")


class _Kind:
    """Tipin karşılaştırma ayarları; kayıt defteri her değer için yeniden okunmasın."""

    __slots__ = ("normalize", "group", "numeric", "company", "identifier")

    def __init__(self, entity_type: str):
        config = semantics.type_config(entity_type)
        self.normalize = config.get("normalize") or "exact"
        self.group = config.get("group") or ""
        self.numeric = self.normalize if self.normalize in ("bandwidth", "number", "digits") else None
        self.company = "company" in (self.group, self.normalize)
        self.identifier = self.normalize == "digits" or entity_type in _IDENTIFIER_TYPES


def _normalize(name: str, value: str) -> str:
    try:
        return semantics.normalize(name, value)
    except ValueError:  # int() 4300 haneden uzun sayıları reddeder
        return value.strip()


def _number(kind: str, value: str) -> int | float | Decimal | None:
    if kind == "bandwidth":
        return semantics.bandwidth_kbps(value)
    key = _normalize(kind, value)
    if not _NUMBER_KEY.fullmatch(key):
        return None
    return Decimal(key) if "." in key else int(key)


class _Profile:
    __slots__ = ("kind", "value", "eq", "fam", "core", "wordset", "grams", "num")

    def __init__(self, kind: _Kind, value: str):
        self.kind = kind
        self.value = value
        self.core = tuple(semantics.company_core(value) if kind.company else semantics.words(value))
        self.eq = self._key(kind, kind.normalize, value)
        # semantics.family_key ile aynı kural, tip ayarı tekrar okunmadan.
        self.fam = (self._key(kind, kind.group, value) or value.strip()) if kind.group else None
        self.wordset = frozenset(self.core)
        text = f" {' '.join(self.core)[:_MAX_GRAM_TEXT]} "
        self.grams = frozenset(text[i:i + 3] for i in range(len(text) - 2))
        self.num = _number(kind.numeric, value) if kind.numeric else None

    def _key(self, kind: _Kind, name: str, value: str) -> str:
        # Kök zaten hesaplandı; aynı normalleştirmeyi ikinci kez yapmaya gerek yok.
        if name == ("company" if kind.company else "text"):
            return " ".join(self.core)
        return _normalize(name, value)

    def _prefixes(self) -> list[tuple]:
        return [self.core[:i] for i in range(1, min(len(self.core), _MAX_PREFIX_WORDS + 1))]

    def index_keys(self) -> list:
        """Dizine kayıt anahtarları. ("pre", önek): kelime dizisi bu önekle başlayanlar."""
        keys = [k for k in (("eq", self.eq), ("fam", self.fam), ("core", self.core)) if k[1]]
        return keys + [("pre", p) for p in self._prefixes()]

    def query_keys(self) -> list:
        """Sorgu anahtarları: eşdeğer, aile, sonra önek kuralı adayları (iki yönde)."""
        keys = [k for k in (("eq", self.eq), ("fam", self.fam)) if k[1]]
        keys += [("core", p) for p in self._prefixes()]
        return keys + ([("pre", self.core)] if 0 < len(self.core) <= _MAX_PREFIX_WORDS else [])


def _is_prefix(a: tuple, b: tuple) -> bool:
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    return bool(short) and long[:len(short)] == short


def _fuzzy(pa: _Profile, pb: _Profile) -> float:
    if not pa.grams or not pb.grams:
        return 0.0
    dice = 2 * len(pa.grams & pb.grams) / (len(pa.grams) + len(pb.grams))
    union = len(pa.wordset | pb.wordset)
    jaccard = len(pa.wordset & pb.wordset) / union if union else 0.0
    # Tek kelimelik köklerde Jaccard yazım hatasını cezalandırır; Dice'ın altına inmesin.
    score = max(dice, (dice + jaccard) / 2)
    if _is_prefix(pa.core, pb.core):
        score = max(score, PREFIX_SCORE)
    return score


def _relate(pa: _Profile, pb: _Profile, threshold: float) -> tuple[str, float]:
    if pa.value == pb.value:
        return "equal", 1.0
    if pa.eq and pa.eq == pb.eq:
        return "same", SAME_SCORE
    if pa.fam and pa.fam == pb.fam:
        return "family", FAMILY_SCORE
    if pa.num is not None and pb.num is not None:
        # Kimlikte bir hane farkı da başka kayıttır ve kayıt skoruna katkı vermemeli (yoksa
        # hizalama yanlış kaydı eşler). Adet ve kapasitede min/max oranı; işaret farklıysa 0.
        if pa.kind.identifier or pa.num * pb.num <= 0:
            return "different", 0.0
        low, high = sorted((abs(pa.num), abs(pb.num)))
        return "different", round(float(low / high), 2)
    # 1.0 yalnızca birebir aynı değere ait; kırpılmış uzun değerler de altında kalır.
    score = min(round(_fuzzy(pa, pb), 2), 0.99)
    return ("similar" if score >= threshold else "different"), score


def _ratio(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _delta(kind: _Kind, pa: _Profile, pb: _Profile) -> str | None:
    a, b = pa.num, pb.num
    if a is None or b is None:
        return None
    if kind.numeric == "bandwidth":
        text = f"{semantics.format_kbps(a)} → {semantics.format_kbps(b)}"
        return f"{text} (×{_ratio(b / a)})" if a else text
    return f"{a} → {b} ({b - a:+})"


def _result(kind: _Kind, pa: _Profile, pb: _Profile, relation: str, score: float) -> dict:
    return {
        "relation": relation,
        "score": score,
        "shared": [w for w in dict.fromkeys(pa.core) if w in pb.wordset],
        "delta": _delta(kind, pa, pb) if relation == "different" else None,
    }


def compare_values(entity_type: str, a: str, b: str, threshold: float = SIMILAR_THRESHOLD) -> dict:
    kind = _Kind(entity_type)
    pa, pb = _Profile(kind, a or ""), _Profile(kind, b or "")
    return _result(kind, pa, pb, *_relate(pa, pb, threshold))


# ── aday üretimi ─────────────────────────────────────────────────────


class _Index:
    """Anahtar kovaları + trigram dizini. Çok yaygın trigramlar dizine girmez:
    herkesle paylaşılan bir gram aday ayırt etmez, yalnızca işi patlatır."""

    def __init__(self, keys: list[list], grams: list[frozenset]):
        self.buckets: dict = defaultdict(list)
        for i, item_keys in enumerate(keys):
            for key in item_keys:
                self.buckets[key].append(i)
        postings: dict = defaultdict(list)
        for i, item_grams in enumerate(grams):
            for gram in item_grams:
                postings[gram].append(i)
        cap = max(_MIN_DF_CAP, 2 * isqrt(len(grams)))
        self.postings = {g: ids for g, ids in postings.items() if len(ids) <= cap}
        self.common = {g for g, ids in postings.items() if len(ids) > cap}
        self.turn: Counter = Counter()

    def _window(self, key, limit: int, after: int) -> list[int]:
        bucket = self.buckets.get(key)
        if not bucket:
            return []
        if after >= 0:
            start = bisect_right(bucket, after)
            return bucket[start:start + limit]
        # Aynı kovayı soran k. sorgu k. üyeden başlar: yinelenen kayıtlar bire bir eşleşebilsin.
        start = self.turn[key] % len(bucket)
        self.turn[key] += 1
        return (bucket[start:start + limit] + bucket[:max(0, start + limit - len(bucket))])[:limit]

    def candidates(self, keys: list, grams: frozenset, limit: int, after: int = -1,
                   threshold: float = SIMILAR_THRESHOLD) -> list[int]:
        """Önce kovalar (öncelik sırasıyla), yer kalırsa trigram adayları.

        after >= 0: öz-birleştirme, yalnızca daha büyük indeksler (her çift bir kez);
        kova başına en fazla `limit` üye alınır, büyük kovalar zincir gibi bağlanır.
        """
        found: dict[int, None] = {}
        for key in keys:
            if len(found) >= limit:
                return list(found)
            found.update(dict.fromkeys(self._window(key, limit, after)))
        hits: list[int] = []
        for gram in self._probe(grams, threshold):
            ids = self.postings.get(gram)
            if ids:
                hits += ids[bisect_right(ids, after):] if after >= 0 else ids
        if hits:
            found.update(dict.fromkeys(j for j, _ in Counter(hits).most_common(limit)))
        return list(found)[:2 * limit]

    def _probe(self, grams: frozenset, threshold: float) -> list[str]:
        """Önek süzgeci: Dice >= t olan bir eş en az ~t/(2-t)·|A| gram paylaşır; o hâlde
        en seyrek |A| - c + 1 gramdan birini mutlaka paylaşır. Yaygın gramlar hiç sorulmaz."""
        need = max(1, int(threshold / (2 - threshold) * len(grams)))
        rare = sorted(grams, key=lambda g: inf if g in self.common else len(self.postings.get(g, ())))
        return rare[:len(grams) - need + 1]


def _limit(top_k: int) -> int:
    return max(2 * top_k, 4)


def similar_pairs(entity_type: str, values: list[str], threshold: float = SIMILAR_THRESHOLD,
                  top_k: int = 3) -> list[tuple[int, int, dict]]:
    """Birbirine benzeyen değer çiftleri (i < j), skora göre azalan.

    Her değer en iyi top_k eşini getirir; bir çift uçlarından birinin listesindeyse
    raporlanır. Yinelenen değerler ilk geçtikleri indeksle temsil edilir; birebir
    aynı değerler ("equal") hiç raporlanmaz.
    """
    if top_k <= 0:
        return []
    kind = _Kind(entity_type)
    first: dict[str, int] = {}
    for i, value in enumerate(values):
        first.setdefault(value or "", i)
    distinct = list(first)
    profiles = [_Profile(kind, v) for v in distinct]
    index = _Index([p.index_keys() for p in profiles], [p.grams for p in profiles])
    limit = _limit(top_k)
    scored = []
    for u, profile in enumerate(profiles):
        for v in index.candidates(profile.query_keys(), profile.grams, limit, u, threshold):
            relation, score = _relate(profile, profiles[v], threshold)
            if relation in _RELATED:
                scored.append((-score, first[distinct[u]], first[distinct[v]], u, v, relation))
    scored.sort()
    # Çift, uçlarından birinin en iyi top_k eşi arasındaysa raporlanır. İki uçtan da
    # sınırlamak popüler köklerin (ör. tek kelimelik "ABCDE") herkesi dışarıda bırakmasına yol açar.
    rank: Counter = Counter()
    pairs = []
    for neg_score, i, j, u, v, relation in scored:
        if rank[u] < top_k or rank[v] < top_k:
            pairs.append((i, j, _result(kind, profiles[u], profiles[v], relation, -neg_score)))
        rank[u] += 1
        rank[v] += 1
    return pairs


def cross_values(values_a: dict[str, list[str]], values_b: dict[str, list[str]],
                 threshold: float = SIMILAR_THRESHOLD) -> list[dict]:
    """Her tipte A'daki her değerin B'deki en iyi (farklı olmayan) eşi."""
    out = []
    for entity_type in sorted(set(values_a) & set(values_b)):
        kind = _Kind(entity_type)
        b_values = list(dict.fromkeys(v for v in values_b[entity_type] if v))
        position = {v: j for j, v in enumerate(b_values)}
        b_profiles = [_Profile(kind, v) for v in b_values]
        index = _Index([p.index_keys() for p in b_profiles], [p.grams for p in b_profiles])
        for a in dict.fromkeys(v for v in values_a[entity_type] if v):
            if a in position:
                out.append({"type": entity_type, "relation": "equal", "score": 1.0, "a": a, "b": a})
                continue
            pa = _Profile(kind, a)
            best = None
            for j in index.candidates(pa.query_keys(), pa.grams, _limit(3), -1, threshold):
                relation, score = _relate(pa, b_profiles[j], threshold)
                if relation != "different" and (best is None or score > best[0]):
                    best = (score, relation, b_values[j])
            if best:
                out.append({"type": entity_type, "relation": best[1], "score": best[0],
                            "a": a, "b": best[2]})
    out.sort(key=lambda r: (r["type"], -r["score"], r["a"], r["b"]))
    return out


# ── kayıt hizalama ───────────────────────────────────────────────────


class _Profiles:
    """(tip, değer) -> profil önbelleği; aynı müşteri binlerce kayıtta tekrar eder."""

    def __init__(self):
        self.kinds: dict[str, _Kind] = {}
        self.cache: dict[tuple[str, str], _Profile] = {}

    def kind(self, entity_type: str) -> _Kind:
        if entity_type not in self.kinds:
            self.kinds[entity_type] = _Kind(entity_type)
        return self.kinds[entity_type]

    def get(self, entity_type: str, value: str) -> _Profile:
        key = (entity_type, value)
        if key not in self.cache:
            self.cache[key] = _Profile(self.kind(entity_type), value)
        return self.cache[key]


def _fields(record: dict) -> dict[str, dict]:
    return {f.get("name"): f for f in record.get("fields") or []}


def _unique_names(records: list[dict[str, dict]], names: list[str]) -> set[str]:
    """Kayıtların neredeyse hepsinde farklı değer alan alanlar kimlik gibidir."""
    if len(records) < 10:
        return set()
    unique = set()
    for name in names:
        values = [r[name].get("value") for r in records if name in r]
        if len(values) >= 10 and len(set(values)) >= 0.95 * len(values):
            unique.add(name)
    return unique


def _record_keys(fields: dict[str, dict], key_names: list[str], id_names: list[str],
                 profiles: _Profiles, query: bool) -> tuple[list, frozenset]:
    """Öncelik sırasıyla kova anahtarları: tüm kayıt, kimlik alanları, sonra tek tek alanlar."""
    def profile(name):
        field = fields.get(name) or {}
        return profiles.get(field.get("type") or "TEXT", field.get("value") or "")

    keyed = {name: profile(name) for name in dict.fromkeys(key_names + id_names)}
    everything = tuple((n, profile(n).eq) for n in sorted(fields, key=str))
    keys = [("*", everything), ("key", tuple((n, keyed[n].eq) for n in key_names))]
    keys += [(n, "eq", keyed[n].eq) for n in id_names if keyed[n].eq]
    for name in key_names:
        if name not in id_names:
            p = keyed[name]
            keys += [(name, *k) for k in (p.query_keys() if query else p.index_keys())]
    grams = frozenset(f"{n}\0{g}" for n in key_names if keyed[n].num is None for g in keyed[n].grams)
    return keys, grams


def _compare_fields(fa: dict, fb: dict, names: list[str], key_names: set[str], profiles: _Profiles,
                    threshold: float):
    """(skor, kimlik alanlarından biri tuttu mu, alan karşılaştırmaları)."""
    rows, total, key_hit = [], 0.0, False
    for name in names:
        a, b = fa.get(name, {}), fb.get(name, {})
        entity_type = a.get("type") or b.get("type") or "TEXT"
        pa = profiles.get(entity_type, a.get("value") or "")
        pb = profiles.get(entity_type, b.get("value") or "")
        relation, score = _relate(pa, pb, threshold)
        total += score
        key_hit = key_hit or (name in key_names and relation != "different")
        rows.append((name, entity_type, a.get("action") or b.get("action"), pa, pb, relation, score))
    return (round(total / len(names), 2) if names else 0.0), key_hit, rows


def _field_rows(rows, profiles: _Profiles) -> list[dict]:
    return [{"name": name, "type": entity_type, "action": action, "a": pa.value, "b": pb.value,
             "relation": relation, "score": score,
             "delta": _delta(profiles.kind(entity_type), pa, pb) if relation == "different" else None}
            for name, entity_type, action, pa, pb, relation, score in rows]


def _rule_pairs(ids_a: list[int], ids_b: list[int], fields_a: list, fields_b: list,
                profiles: _Profiles, threshold: float) -> list[tuple]:
    rule_a = [fields_a[i] for i in ids_a]
    rule_b = [fields_b[j] for j in ids_b]
    names = list(dict.fromkeys(n for fields in rule_a + rule_b for n in fields))
    types = {n: f[n].get("type") for f in rule_a + rule_b for n in f}
    # Kimlik alanları: maskelenen ya da kimlik tipli alanlar; hiç yoksa hepsi.
    key_names = [n for n in names
                 if any(f.get(n, {}).get("action") == "mask" for f in rule_a[:50] + rule_b[:50])
                 or types.get(n) in _ID_TYPES] or names
    unique = _unique_names(rule_a, names) & _unique_names(rule_b, names)
    id_names = [n for n in names if types.get(n) in _ID_TYPES or n in unique]

    b_keys = [_record_keys(f, key_names, id_names, profiles, False) for f in rule_b]
    index = _Index([k for k, _ in b_keys], [g for _, g in b_keys])
    gate = set(key_names)
    found = []
    for local_a, fa in enumerate(rule_a):
        keys, grams = _record_keys(fa, key_names, id_names, profiles, True)
        for local_b in index.candidates(keys, grams, _limit(3), -1, threshold):
            score, key_hit, rows = _compare_fields(fa, rule_b[local_b], names, gate, profiles,
                                                   threshold)
            if score >= threshold and key_hit:
                found.append((-score, ids_a[local_a], ids_b[local_b], rows))
    return found


def align_records(records_a: list[dict], records_b: list[dict],
                  threshold: float = SIMILAR_THRESHOLD) -> dict:
    """İki kaynaktaki kayıtları bire bir eşler (aynı kural, en iyi skor önce)."""
    profiles = _Profiles()
    fields_a = [_fields(r) for r in records_a]
    fields_b = [_fields(r) for r in records_b]
    rules_a: dict[str, list[int]] = defaultdict(list)
    rules_b: dict[str, list[int]] = defaultdict(list)
    for i, record in enumerate(records_a):
        rules_a[record.get("rule") or ""].append(i)
    for j, record in enumerate(records_b):
        rules_b[record.get("rule") or ""].append(j)

    candidates = []
    for rule in sorted(set(rules_a) & set(rules_b)):
        candidates += _rule_pairs(rules_a[rule], rules_b[rule], fields_a, fields_b, profiles,
                                  threshold)
    candidates.sort(key=lambda c: c[:3])
    used_a, used_b, pairs = set(), set(), []
    for neg_score, i, j, rows in candidates:
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            pairs.append({"a": i, "b": j, "score": -neg_score, "fields": _field_rows(rows, profiles)})
    pairs.sort(key=lambda p: p["a"])
    return {
        "pairs": pairs,
        "only_a": [i for i in range(len(records_a)) if i not in used_a],
        "only_b": [j for j in range(len(records_b)) if j not in used_b],
    }
