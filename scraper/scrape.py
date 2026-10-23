"""Komut satırından çalıştırma (web arayüzü için: ./scraper/run.sh).

    venv/bin/python scraper/scrape.py --start 2026-08-01 --end 2026-09-01
    venv/bin/python scraper/scrape.py --start 2026-08-01 --end 2026-09-01 --no-patterns

Kullanıcı adı ve şifre terminalden sorulur; hiçbir yere yazılmaz.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from datetime import date

from sightline import Config, Progress, Scraper, new_run_dir


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=date.fromisoformat, required=True, help="başlangıç YYYY-AA-GG")
    ap.add_argument("--end", type=date.fromisoformat, required=True, help="bitiş YYYY-AA-GG")
    ap.add_argument("--search", default="1111111", help="arama terimi (vars. 1111111)")
    ap.add_argument("--severity", default="high", choices=["high", "medium", "low", ""], help="vars. high")
    ap.add_argument("--no-patterns", action="store_true", help="pattern CSV'lerini indirme")
    args = ap.parse_args()

    user = input("Kullanıcı adı: ").strip()
    pw = getpass.getpass("Şifre: ")
    if not user or not pw:
        sys.exit("Kullanıcı adı ve şifre boş olamaz.")

    cfg = Config(username=user, password=pw, start=args.start, end=args.end,
                 search=args.search, severity=args.severity, with_patterns=not args.no_patterns)
    run_dir = new_run_dir(cfg)

    def on_progress(p: Progress) -> None:
        if p.total:
            print(f"\r[{p.phase}] {p.current}/{p.total} {p.message}", end="", file=sys.stderr)

    s = Scraper(cfg, run_dir, log=lambda m: print(f"[scrape] {m}", file=sys.stderr), on_progress=on_progress)
    summary = s.run()
    print(file=sys.stderr)
    for k, v in summary.items():
        print(f"{k}: {v}")
    print(f"\nÇıktılar: {run_dir}")
    sys.exit(0 if summary.get("status") == "done" else 1)


if __name__ == "__main__":
    main()
