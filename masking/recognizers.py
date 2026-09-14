from __future__ import annotations

import json
import re
from pathlib import Path

from presidio_analyzer import Pattern, PatternRecognizer

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "patterns.json"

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

    def analyze(self, text, entities, nlp_artifacts=None, regex_flags=None):
        results = super().analyze(text, entities, nlp_artifacts, regex_flags)

        flags = regex_flags if regex_flags else self.global_regex_flags
        narrowed: dict[tuple[int, int], tuple[int, int]] = {}
        for pattern in self.patterns:
            compiled = re.compile(pattern.regex, flags=flags)
            if VALUE_GROUP not in compiled.groupindex:
                continue
            for match in compiled.finditer(text):
                if match.group(VALUE_GROUP):
                    narrowed[match.span()] = match.span(VALUE_GROUP)

        for result in results:
            if (result.start, result.end) in narrowed:
                result.start, result.end = narrowed[(result.start, result.end)]
        return results


def load_rule_definitions(config_path: Path = CONFIG_PATH) -> list[dict]:
    if not config_path.exists():
        return []
    with open(config_path, encoding="utf-8") as f:
        return json.load(f)


def save_rule_definitions(definitions: list[dict], config_path: Path = CONFIG_PATH) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(definitions, ensure_ascii=False, indent=2), encoding="utf-8")


def upsert_rule_definition(definition: dict, config_path: Path = CONFIG_PATH) -> None:
    """Aynı entity_type varsa günceller, yoksa ekler."""
    definitions = load_rule_definitions(config_path)
    definitions = [d for d in definitions if d["entity_type"] != definition["entity_type"]]
    definitions.append(definition)
    save_rule_definitions(definitions, config_path)


def delete_rule_definition(entity_type: str, config_path: Path = CONFIG_PATH) -> None:
    definitions = load_rule_definitions(config_path)
    definitions = [d for d in definitions if d["entity_type"] != entity_type]
    save_rule_definitions(definitions, config_path)


def import_rule_definitions(new_definitions: list[dict], mode: str = "merge", config_path: Path = CONFIG_PATH) -> int:
    """Dışarıdan (ör. bir takım arkadaşının export ettiği dosyadan) kuralları içe aktarır.

    mode="merge": mevcut kuralları korur, aynı entity_type'a sahip olanları günceller.
    mode="replace": mevcut tüm kuralların üzerine yazar.
    Döndürülen değer: içe aktarılan kural sayısı.
    """
    for d in new_definitions:
        if "entity_type" not in d or "patterns" not in d:
            raise ValueError("err.badRuleFile")

    if mode == "replace":
        save_rule_definitions(new_definitions, config_path)
        return len(new_definitions)

    existing = load_rule_definitions(config_path)
    by_type = {d["entity_type"]: d for d in existing}
    for d in new_definitions:
        by_type[d["entity_type"]] = d
    save_rule_definitions(list(by_type.values()), config_path)
    return len(new_definitions)


def load_custom_recognizers(config_path: Path = CONFIG_PATH) -> list[PatternRecognizer]:
    definitions = load_rule_definitions(config_path)

    recognizers = []
    for definition in definitions:
        patterns = [
            Pattern(name=p["name"], regex=p["regex"], score=p.get("score", 0.8))
            for p in definition["patterns"]
        ]
        recognizers.append(
            RulePatternRecognizer(
                supported_entity=definition["entity_type"],
                patterns=patterns,
                context=definition.get("context", []),
                name=f"{definition['entity_type']}_custom_recognizer",
            )
        )
    return recognizers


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
                parts.append(r"[A-Za-z]+")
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

    return r"\b" + _generalize_group(examples) + r"\b"
