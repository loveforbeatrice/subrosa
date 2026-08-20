#!/usr/bin/env bash
# Sub Rosa — arka planda çalışan sunucuyu durdurur.
set -euo pipefail

cd "$(dirname "$0")"
PORT="${SUBROSA_PORT:-8600}"

if [ -f data/server.pid ] && kill -0 "$(cat data/server.pid)" 2>/dev/null; then
  kill "$(cat data/server.pid)"
  rm -f data/server.pid
  echo "Sub Rosa durduruldu."
  exit 0
fi

pid="$(lsof -nP -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -1 || true)"
if [ -n "$pid" ]; then
  kill "$pid" && echo "Sub Rosa durduruldu (port $PORT)."
else
  echo "Sub Rosa zaten çalışmıyor."
fi
