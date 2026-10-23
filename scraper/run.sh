#!/usr/bin/env bash
# Sightline scraper web arayüzünü başlatır ve tarayıcıda açar.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${SCRAPER_PORT:-8610}"
URL="http://127.0.0.1:${PORT}"

if [ ! -x venv/bin/uvicorn ]; then
  echo "venv bulunamadı; önce ./setup.sh çalıştırın." >&2; exit 1
fi
venv/bin/python -c "import bs4, openpyxl" 2>/dev/null || venv/bin/pip install -q -r scraper/requirements.txt

if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "$PORT portu kullanımda. Farklı port için: SCRAPER_PORT=8620 ./scraper/run.sh" >&2; exit 1
fi

( for _ in $(seq 1 60); do
    if curl -fsS --max-time 1 "$URL/api/status" >/dev/null 2>&1; then
      case "$(uname -s)" in Darwin) open "$URL";; Linux) xdg-open "$URL" >/dev/null 2>&1 || true;; esac
      exit 0
    fi; sleep 0.5; done ) &

echo "Sightline Scraper  $URL   (durdurmak için Ctrl+C)"
exec venv/bin/uvicorn app:app --app-dir scraper --host 127.0.0.1 --port "$PORT"
