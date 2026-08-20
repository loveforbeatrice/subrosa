#!/usr/bin/env bash
# Sub Rosa — masaüstüne çift tıklanabilir bir kısayol koyar (macOS ve Linux).
set -euo pipefail

cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"

GREEN=$'\033[32m'; RED=$'\033[31m'; BOLD=$'\033[1m'; OFF=$'\033[0m'
ok()  { printf "%s  ✓%s %s\n" "$GREEN" "$OFF" "$1"; }
die() { printf "%s  ✗%s %s\n" "$RED" "$OFF" "$1" >&2; exit 1; }

[ -x venv/bin/uvicorn ] || die "Önce ./setup.sh çalıştırın."

# Masaüstü klasörünü bul: XDG ayarı, İngilizce ve Türkçe adlar.
DESKTOP=""
if command -v xdg-user-dir >/dev/null 2>&1; then
  DESKTOP="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
fi
for candidate in "$DESKTOP" "$HOME/Desktop" "$HOME/Masaüstü"; do
  if [ -n "$candidate" ] && [ -d "$candidate" ]; then DESKTOP="$candidate"; break; fi
done
[ -n "$DESKTOP" ] && [ -d "$DESKTOP" ] || die "Masaüstü klasörü bulunamadı."

case "$(uname -s)" in
  Darwin)
    # macOS: .command dosyasına çift tıklanınca Terminal açılıp script çalışır.
    SHORTCUT="$DESKTOP/Sub Rosa.command"
    cat > "$SHORTCUT" <<EOF
#!/usr/bin/env bash
cd "$PROJECT_DIR" || exit 1
exec ./run.sh
EOF
    chmod +x "$SHORTCUT"
    ;;

  Linux)
    # Linux: masaüstü ortamları .desktop dosyası bekler.
    SHORTCUT="$DESKTOP/sub-rosa.desktop"
    cat > "$SHORTCUT" <<EOF
[Desktop Entry]
Type=Application
Name=Sub Rosa
Comment=Yerel veri maskeleme aracı
Exec=$PROJECT_DIR/run.sh
Path=$PROJECT_DIR
Icon=$PROJECT_DIR/web/favicon.png
Terminal=true
Categories=Utility;Security;
EOF
    chmod +x "$SHORTCUT"
    # GNOME imzasız .desktop dosyalarını çalıştırmadan önce güvenilir işaretlenmesini ister.
    if command -v gio >/dev/null 2>&1; then
      gio set "$SHORTCUT" metadata::trusted true 2>/dev/null || true
    fi
    ;;

  *)
    die "Bu script macOS ve Linux içindir. Windows'ta WSL altında ./run.sh kullanın."
    ;;
esac

ok "Kısayol kuruldu: $SHORTCUT"
printf "\n%sMasaüstündeki \"Sub Rosa\" kısayoluna çift tıklayın.%s\n" "$BOLD" "$OFF"
printf "Terminal açılır, sunucu başlar ve arayüz tarayıcıda gelir. Kapatmak için Ctrl+C.\n\n"
