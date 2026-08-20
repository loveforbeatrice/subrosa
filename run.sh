#!/usr/bin/env bash
# Sub Rosa — sunucuyu başlatır ve arayüzü tarayıcıda açar.
set -euo pipefail

cd "$(dirname "$0")"

PORT="${SUBROSA_PORT:-8600}"
URL="http://127.0.0.1:${PORT}"

BOLD=$'\033[1m'; DIM=$'\033[2m'; RED=$'\033[31m'; OFF=$'\033[0m'

if [ ! -x venv/bin/uvicorn ]; then
  printf "%sKurulum bulunamadı.%s Önce şunu çalıştırın:\n\n    ./setup.sh\n\n" "$RED" "$OFF" >&2
  exit 1
fi

# Port doluysa: zaten Sub Rosa çalışıyorsa sadece tarayıcıyı aç, değilse uyar.
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  if curl -fsS --max-time 2 "$URL/api/rules" >/dev/null 2>&1; then
    printf "Sub Rosa zaten çalışıyor — tarayıcı açılıyor.\n"
    open_browser() { :; }
  else
    printf "%s%s portu başka bir uygulama tarafından kullanılıyor.%s\n" "$RED" "$PORT" "$OFF" >&2
    printf "Farklı bir port için: SUBROSA_PORT=8700 ./run.sh\n" >&2
    exit 1
  fi
fi

open_url() {
  case "$(uname -s)" in
    Darwin)
      # Önce Chrome, yoksa varsayılan tarayıcı.
      if open -Ga "Google Chrome" >/dev/null 2>&1; then
        open -a "Google Chrome" "$URL"
      else
        open "$URL"
      fi
      ;;
    Linux)  command -v google-chrome >/dev/null 2>&1 && google-chrome "$URL" >/dev/null 2>&1 || xdg-open "$URL" >/dev/null 2>&1 ;;
    *)      printf "Tarayıcıda açın: %s\n" "$URL" ;;
  esac
}

# Sunucu ayağa kalkınca tarayıcıyı aç.
(
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 1 "$URL/api/rules" >/dev/null 2>&1; then open_url; exit 0; fi
    sleep 0.5
  done
) &

printf "\n%sSub Rosa%s  %s%s%s\n" "$BOLD" "$OFF" "$DIM" "$URL" "$OFF"
printf "%sDurdurmak için Ctrl+C%s\n\n" "$DIM" "$OFF"

exec ./venv/bin/uvicorn server:app --host 127.0.0.1 --port "$PORT"
