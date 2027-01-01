#!/data/data/com.termux/files/usr/bin/bash
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
VENV="$HOME/.local/share/dwline/gallery-venv"

echo "========== DWLINE INSTALLER =========="

for f in bin/menu bin/dwweb bin/spd bin/net-monitor \
         dwline-web/app.py dwline-web/index.html \
         assets/speedtest/speedtest.py assets/dwline-logo.png; do
    [ -f "$ROOT/$f" ] || { echo "Missing file: $f"; exit 1; }
done

pkg update -y
pkg install -y python python-pip python-yt-dlp ffmpeg deno curl git termux-tools

echo
echo "Requesting Android storage permission..."
termux-setup-storage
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
cp -f "$ROOT/assets/dwline-logo.png" "$HOME/dwline-logo.png"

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
