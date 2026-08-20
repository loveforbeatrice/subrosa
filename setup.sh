#!/usr/bin/env bash
# Sub Rosa — sıfırdan kurulum. sudo gerektirmez, her şey proje içindeki venv'e kurulur.
set -euo pipefail

cd "$(dirname "$0")"

BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; RED=$'\033[31m'; OFF=$'\033[0m'
step() { printf "%s==>%s %s\n" "$BOLD" "$OFF" "$1"; }
ok()   { printf "%s  ✓%s %s\n" "$GREEN" "$OFF" "$1"; }
die()  { printf "%s  ✗%s %s\n" "$RED" "$OFF" "$1" >&2; exit 1; }

step "Python sürümü kontrol ediliyor"
PY=""
for candidate in python3.12 python3.11 python3.10 python3.9 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    version=$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
    major=${version%%.*}; minor=${version##*.}
    if [ "$major" -eq 3 ] && [ "$minor" -ge 9 ]; then PY="$candidate"; break; fi
  fi
done
[ -n "$PY" ] || die "Python 3.9+ bulunamadı. https://www.python.org/downloads/ adresinden kurun."
ok "$($PY --version) — $(command -v "$PY")"

step "Sanal ortam hazırlanıyor (venv/)"
[ -d venv ] || "$PY" -m venv venv
ok "venv hazır"

step "Bağımlılıklar kuruluyor"
./venv/bin/pip install --upgrade pip --quiet
./venv/bin/pip install -r requirements.txt --quiet
ok "paketler kuruldu"

step "Dil modeli indiriliyor (en_core_web_sm, ~12 MB)"
if ./venv/bin/python -c "import en_core_web_sm" >/dev/null 2>&1; then
  ok "model zaten kurulu"
else
  # Presidio varsayılanı 500 MB'lık en_core_web_lg'dir; biz küçük modeli açıkça kuruyoruz.
  ./venv/bin/python -m spacy download en_core_web_sm --quiet
  ok "model indirildi"
fi

step "Kurulum doğrulanıyor"
./venv/bin/python - <<'PY' || die "Doğrulama başarısız."
from masking.engine import mask_with_stats
from masking import store
metin = "Sunucu 10.10.10.10 yanit vermiyor, mail admin@sirket.com"
masked, stats = mask_with_stats(metin)
assert "10.10.10.10" not in masked, "IP maskelenmedi"
assert store.unmask_text(masked) == metin, "geri donusum bozuk"
print("  maskeleme + geri dönüşüm çalışıyor:", stats)
PY
ok "her şey çalışıyor"

printf "\n%sKurulum tamamlandı.%s Başlatmak için:\n\n    ./run.sh\n\n" "$BOLD" "$OFF"
printf "%sMasaüstü kısayolu için:%s ./install-shortcut.sh\n\n" "$DIM" "$OFF"
