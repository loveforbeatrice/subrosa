"""Sub Rosa komut satırı arayüzü.

Arayüzle aynı motoru ve aynı kasayı kullanır; arayüzde maskelenmiş bir değer
burada da aynı token'a sahiptir.

    cat app.log | python -m masking mask > masked.log
    python -m masking unmask < ai-cevabi.txt
    python -m masking vault list
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from masking import store


def _read(path: str | None) -> str:
    if path and path != "-":
        return Path(path).read_text(encoding="utf-8")
    return sys.stdin.read()


def _write(content: str, path: str | None) -> None:
    if path and path != "-":
        Path(path).write_text(content, encoding="utf-8")
    else:
        sys.stdout.write(content)


@contextmanager
def _output(path: str | None):
    if path and path != "-":
        with open(path, "w", encoding="utf-8") as f:
            yield f
    else:
        yield sys.stdout


def _fail(message: str) -> int:
    print(f"hata: {message}", file=sys.stderr)
    return 1


# ── mask / unmask ────────────────────────────────────────────────────

# Akış modunda metin bu kadar satırlık bloklar hâlinde okunup maskelenir; bellek
# kullanımı dosya boyutundan bağımsız kalır. Blok paralel analizin eşiğinden büyük
# olmalı ki her blok süreç havuzundan yararlansın.
STREAM_LINES = 20_000


def _blocks(source, size: int = STREAM_LINES):
    while True:
        block = "".join(itertools.islice(source, size))
        if not block:
            return
        yield block


def _mask_stream(source, out, options: dict, relations: bool = False) -> tuple[dict, dict] | None:
    """Girdiyi bloklar hâlinde maskeleyip yazar; girdide hiç içerik yoksa None."""
    from masking.engine import mask_document

    stats: dict[str, int] = {}
    tokens: dict[str, str] = {}
    pending = ""  # içerik gelene kadar bekletilen baştaki boş satırlar
    seen = False
    for block in _blocks(source):
        if not seen and not (pending + block).strip():
            pending += block
            continue
        seen = True
        document = mask_document(pending + block, **options)
        pending = ""
        out.write(document["masked"])
        # Token'lar yalnızca benzerlik notu için gerekir; aksi hâlde bellek girdiyle büyür.
        if relations:
            tokens.update(document["tokens"])
        for entity_type, n in document["stats"].items():
            stats[entity_type] = stats.get(entity_type, 0) + n
    return (stats, tokens) if seen else None


def cmd_mask(args) -> int:
    from masking import engine

    if args.workers:
        os.environ["SUBROSA_WORKERS"] = str(args.workers)
    include = [{"text": value, "entity_type": "MANUAL"} for value in args.include or []]
    options = {"include_ner": args.include_ner, "exclude": args.exclude or [], "include": include}

    if not args.json and engine.can_stream(args.include_ner):
        source = open(args.file, encoding="utf-8") if args.file and args.file != "-" else sys.stdin
        try:
            with _output(args.output) as out:
                result = _mask_stream(source, out, options, args.relations)
                if result is None:
                    return _fail("girdi boş")
                stats, tokens = result
                if args.relations:
                    legend = engine.format_legend(engine.find_relations(tokens))
                    if legend:
                        out.write("\n" + legend)
        finally:
            if source is not sys.stdin:
                source.close()
    else:
        text = _read(args.file)
        if not text.strip():
            return _fail("girdi boş")
        document = engine.mask_document(text, relations=args.relations, **options)
        stats = document["stats"]
        if args.json:
            _write(json.dumps(document, ensure_ascii=False, indent=2), args.output)
        else:
            legend = "\n" + document["legend"] if document["legend"] else ""
            _write(document["masked"] + legend, args.output)

    if args.stats and not args.json:
        total = sum(stats.values())
        summary = ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
        print(f"{total} alan maskelendi ({summary})", file=sys.stderr)
    return 0


def cmd_unmask(args) -> int:
    text = _read(args.file)
    if not text.strip():
        return _fail("girdi boş")

    restored, _, unresolved = store.unmask_with_spans(text)
    if unresolved and not args.quiet:
        # Çözülemeyen token'lar çıktıda olduğu gibi kalır; adları oradan okunur.
        names = sorted(set(store.TOKEN_RE.findall(restored)))[:5]
        print(f"uyarı: {unresolved} token kasada bulunamadı: {', '.join(names)}", file=sys.stderr)

    _write(restored, args.output)
    return 0


# ── vault ────────────────────────────────────────────────────────────

def cmd_vault(args) -> int:
    if args.vault_command == "clear":
        total = store.count()
        if not args.yes:
            return _fail(f"{total} eşleme silinecek; onaylamak için --yes ekleyin")
        store.clear_all()
        print(f"{total} eşleme silindi", file=sys.stderr)
        return 0

    rows = store.list_all()
    if args.format == "json":
        _write(json.dumps(rows, ensure_ascii=False, indent=2), args.output)
    elif args.format == "csv":
        target = open(args.output, "w", newline="", encoding="utf-8") if args.output else sys.stdout
        try:
            writer = csv.DictWriter(target, fieldnames=store._EXPORT_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        finally:
            if args.output:
                target.close()
    else:
        if not rows:
            print("kasa boş", file=sys.stderr)
            return 0
        width = max(len(r["token"]) for r in rows)
        lines = [f"{r['token']:<{width}}  {r['entity_type']:<16}  {r['original_value']}" for r in rows]
        _write("\n".join(lines) + "\n", args.output)
    return 0


# ── rules ────────────────────────────────────────────────────────────

def cmd_rules(args) -> int:
    from masking import semantics
    from masking.recognizers import (
        import_rule_definitions,
        infer_pattern_from_examples,
        load_rule_definitions,
        validate_rule_definition,
    )

    if args.rules_command == "list":
        rules = load_rule_definitions()
        if args.format == "json":
            _write(json.dumps(rules, ensure_ascii=False, indent=2), args.output)
        else:
            if not rules:
                print("tanımlı kural yok", file=sys.stderr)
                return 0
            lines = []
            for r in rules:
                # Yalnızca değer listesiyle çalışan kuralların deseni yoktur.
                summary = r["patterns"][0]["regex"] if r.get("patterns") else f"[{len(r.get('deny_list') or [])} değer]"
                lines.append(f"{r['entity_type']:<20}  {summary}")
                for f in r.get("fields") or []:
                    lines.append(f"{'':<20}    {f['group']} -> {f['type']} ({f.get('action', 'mask')})")
            _write("\n".join(lines) + "\n", args.output)
        return 0

    if args.rules_command == "export":
        content = {"version": 2, "rules": load_rule_definitions(), "types": semantics.load_user_types()}
        _write(json.dumps(content, ensure_ascii=False, indent=2) + "\n", args.output)
        return 0

    if args.rules_command == "import":
        try:
            payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return _fail(f"dosya okunamadı: {exc}")
        # Eski dışa aktarımlar düz kural listesidir; yenileri {rules, types}.
        definitions = payload if isinstance(payload, list) else payload.get("rules") if isinstance(payload, dict) else None
        types = payload.get("types") or [] if isinstance(payload, dict) else []
        if not isinstance(definitions, list) or not isinstance(types, list):
            return _fail("dosya bir kural listesi içermeli")
        try:
            # Eski bir bölen kural da içe aktarılabilsin; bkz. recognizers.import_rule_definitions.
            for definition in definitions:
                validate_rule_definition(definition, check_split=False)
            semantics.import_types(types)
            count = import_rule_definitions(definitions, mode="replace" if args.replace else "merge")
        except (ValueError, AttributeError, TypeError) as exc:
            return _fail(str(exc))
        print(f"{count} kural içe aktarıldı", file=sys.stderr)
        return 0

    if args.rules_command == "infer":
        try:
            regex = infer_pattern_from_examples(args.examples)
        except ValueError as exc:
            return _fail(str(exc))
        _write(regex + "\n", args.output)
        return 0

    return _fail("bilinmeyen alt komut")


# ── argümanlar ───────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="subrosa",
        description="Hassas verileri geri döndürülebilir şekilde maskeler.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("file", nargs="?", help="girdi dosyası (varsayılan: stdin)")
    common.add_argument("-o", "--output", help="çıktı dosyası (varsayılan: stdout)")

    p_mask = sub.add_parser("mask", parents=[common], help="metindeki hassas alanları maskeler")
    p_mask.add_argument("--include-ner", action="store_true", help="kişi ve kurum adlarını da tara")
    p_mask.add_argument("--exclude", action="append", metavar="DEĞER", help="bu değeri maskeleme (birden çok kez verilebilir)")
    p_mask.add_argument("--include", action="append", metavar="DEĞER", help="bu değeri de maskele (birden çok kez verilebilir)")
    p_mask.add_argument("--stats", action="store_true", help="özet bilgiyi stderr'e yaz")
    p_mask.add_argument("--json", action="store_true", help="maskeli metni ve istatistiği JSON olarak ver")
    p_mask.add_argument("--relations", action="store_true", help="benzer değerleri (yalnızca token) sona not olarak ekle")
    p_mask.add_argument("--workers", type=int, metavar="N", help="paralel analiz süreç sayısı (1: kapalı)")
    p_mask.set_defaults(func=cmd_mask)

    p_unmask = sub.add_parser("unmask", parents=[common], help="token'ları orijinal değerlere çevirir")
    p_unmask.add_argument("-q", "--quiet", action="store_true", help="çözülemeyen token uyarısını gösterme")
    p_unmask.set_defaults(func=cmd_unmask)

    p_vault = sub.add_parser("vault", help="kasa işlemleri")
    vault_sub = p_vault.add_subparsers(dest="vault_command", required=True)
    v_list = vault_sub.add_parser("list", help="eşlemeleri listeler")
    v_list.add_argument("-o", "--output")
    v_list.add_argument("--format", choices=["table", "json", "csv"], default="table")
    v_clear = vault_sub.add_parser("clear", help="kasayı temizler")
    v_clear.add_argument("--yes", action="store_true", help="onay sormadan sil")
    p_vault.set_defaults(func=cmd_vault)

    p_rules = sub.add_parser("rules", help="kural işlemleri")
    rules_sub = p_rules.add_subparsers(dest="rules_command", required=True)
    r_list = rules_sub.add_parser("list", help="kuralları listeler")
    r_list.add_argument("-o", "--output")
    r_list.add_argument("--format", choices=["table", "json"], default="table")
    r_export = rules_sub.add_parser("export", help="kuralları JSON olarak verir")
    r_export.add_argument("-o", "--output")
    r_import = rules_sub.add_parser("import", help="kural dosyasını içe aktarır")
    r_import.add_argument("file")
    r_import.add_argument("--replace", action="store_true", help="mevcut kuralların üzerine yaz")
    r_infer = rules_sub.add_parser("infer", help="örneklerden kural türetir")
    r_infer.add_argument("examples", nargs="+")
    r_infer.add_argument("-o", "--output")
    p_rules.set_defaults(func=cmd_rules)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
