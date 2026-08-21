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
import json
import sys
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


def _fail(message: str) -> int:
    print(f"hata: {message}", file=sys.stderr)
    return 1


# ── mask / unmask ────────────────────────────────────────────────────

def cmd_mask(args) -> int:
    from masking.engine import mask_with_stats

    text = _read(args.file)
    if not text.strip():
        return _fail("girdi boş")

    include = [{"text": value, "entity_type": "MANUAL"} for value in args.include or []]
    masked, stats = mask_with_stats(
        text,
        include_ner=args.include_ner,
        exclude=args.exclude or [],
        include=include,
    )

    if args.json:
        _write(json.dumps({"masked": masked, "stats": stats}, ensure_ascii=False, indent=2), args.output)
    else:
        _write(masked, args.output)
        if args.stats:
            total = sum(stats.values())
            summary = ", ".join(f"{k}={v}" for k, v in sorted(stats.items()))
            print(f"{total} alan maskelendi ({summary})", file=sys.stderr)
    return 0


def cmd_unmask(args) -> int:
    text = _read(args.file)
    if not text.strip():
        return _fail("girdi boş")

    restored = store.unmask_text(text)

    found = store.TOKEN_RE.findall(text)
    unresolved = [tok for tok in set(found) if store.get_original(tok) is None]
    if unresolved and not args.quiet:
        print(
            f"uyarı: {len(unresolved)} token kasada bulunamadı: {', '.join(sorted(unresolved)[:5])}",
            file=sys.stderr,
        )

    _write(restored, args.output)
    return 0


# ── vault ────────────────────────────────────────────────────────────

def cmd_vault(args) -> int:
    if args.vault_command == "clear":
        rows = store.list_all()
        if not args.yes:
            return _fail(f"{len(rows)} eşleme silinecek; onaylamak için --yes ekleyin")
        store.clear_all()
        print(f"{len(rows)} eşleme silindi", file=sys.stderr)
        return 0

    rows = store.list_all()
    if args.format == "json":
        _write(json.dumps(rows, ensure_ascii=False, indent=2), args.output)
    elif args.format == "csv":
        target = open(args.output, "w", newline="", encoding="utf-8") if args.output else sys.stdout
        try:
            writer = csv.DictWriter(target, fieldnames=["token", "entity_type", "original_value", "created_at"])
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
    from masking.recognizers import (
        CONFIG_PATH,
        import_rule_definitions,
        infer_pattern_from_examples,
        load_rule_definitions,
    )

    if args.rules_command == "list":
        rules = load_rule_definitions()
        if args.format == "json":
            _write(json.dumps(rules, ensure_ascii=False, indent=2), args.output)
        else:
            if not rules:
                print("tanımlı kural yok", file=sys.stderr)
                return 0
            lines = [f"{r['entity_type']:<20}  {r['patterns'][0]['regex']}" for r in rules]
            _write("\n".join(lines) + "\n", args.output)
        return 0

    if args.rules_command == "export":
        content = CONFIG_PATH.read_text(encoding="utf-8") if CONFIG_PATH.exists() else "[]"
        _write(content, args.output)
        return 0

    if args.rules_command == "import":
        try:
            definitions = json.loads(Path(args.file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return _fail(f"dosya okunamadı: {exc}")
        if not isinstance(definitions, list):
            return _fail("dosya bir kural listesi içermeli")
        try:
            count = import_rule_definitions(definitions, mode="replace" if args.replace else "merge")
        except ValueError as exc:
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
