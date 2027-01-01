#!/data/data/com.termux/files/usr/bin/bash
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
VENV="$HOME/.local/share/dwline/gallery-venv"

echo "========== DWLINE INSTALLER =========="

for f in bin/menu bin/dwweb bin/spd bin/net-monitor bin/dwmedia-scan \
         dwline-web/app.py dwline-web/index.html \
         assets/speedtest/speedtest.py assets/dwline-logo.webp; do
    [ -f "$ROOT/$f" ] || { echo "Missing file: $f"; exit 1; }
done

pkg update -y
pkg install -y python python-pip ffmpeg deno curl git termux-tools termux-api figlet

echo
echo "Installing DWLINE welcome screen..."

if ! grep -Fq '# >>> DWLINE WELCOME >>>' "$HOME/.bashrc" 2>/dev/null; then
    cat >> "$HOME/.bashrc" <<'DWLINE_BASHRC'

# >>> DWLINE WELCOME >>>
printf '\n'
printf '\033[1;35m'
figlet -f slant DWLINE
printf '\033[0m'
printf '\033[1;36m'
echo "       ═══════════════════════════"
printf '\033[1;32m'
echo "          CYBER DOWNLOAD SYSTEM"
printf '\033[1;36m'
echo "       ═══════════════════════════"
printf '\033[1;33m'
echo "          SYSTEM ONLINE  •  READY"
printf '\033[0m'
printf '\n'
# <<< DWLINE WELCOME <<<
DWLINE_BASHRC
else
    echo "DWLINE welcome screen already installed."
fi


echo
echo "Installing/updating yt-dlp using pip..."
python -m pip install --upgrade "yt-dlp[default]"

echo
echo "Requesting Android storage permission..."
termux-setup-storage

echo
if pm list packages 2>/dev/null | grep -q '^package:com.termux.api$'; then
    echo "[OK] Termux:API Android app detected."
else
    echo "[NOTICE] Termux:API Android app is not installed."
    echo "Media scanning may not work until you install the companion app."
    echo "Install it from the same source as your Termux app:"
    echo "https://f-droid.org/packages/com.termux.api/"
fi

mkdir -p "$HOME/storage/shared/Download/DWLINE"

echo "Preparing gallery-dl isolated environment..."
mkdir -p "$(dirname "$VENV")"
python -m venv "$VENV"
"$VENV/bin/pip" install --upgrade gallery-dl

mkdir -p "$HOME/bin" "$HOME/dwline-web" \
         "$HOME/.config/dwline/lib"

cp -f "$ROOT"/bin/* "$HOME/bin/"
cp -f "$ROOT"/dwline-web/* "$HOME/dwline-web/"
cp -f "$ROOT/assets/speedtest/speedtest.py" \
      "$HOME/.config/dwline/lib/speedtest.py"
cp -f "$ROOT/assets/dwline-logo.webp" "$HOME/dwline-logo.webp"

chmod 755 "$HOME/bin/"*

ln -sf "$VENV/bin/gallery-dl" "$PREFIX/bin/gallery-dl"

for cmd in menu dwweb spd; do
    if [ ! -e "$PREFIX/bin/$cmd" ] || [ -L "$PREFIX/bin/$cmd" ]; then
        ln -sf "$HOME/bin/$cmd" "$PREFIX/bin/$cmd"
    fi
done

ln -sf "$HOME/bin/dwupdate" "$PREFIX/bin/dwupdate"

echo
echo "========== INSTALLATION CHECK =========="
for cmd in yt-dlp ffmpeg deno gallery-dl menu dwweb spd; do
    command -v "$cmd" >/dev/null 2>&1 \
      && echo "[OK] $cmd" || echo "[MISSING] $cmd"
done

echo
echo "DWLINE installation finished."
echo "Commands: menu | dwweb | spd | dwupdate"
echo "Download folder: Download/DWLINE"
