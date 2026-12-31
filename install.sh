#!/data/data/com.termux/files/usr/bin/bash
set -e
cd "$(dirname "$0")"

pkg update -y
pkg install -y python python-yt-dlp ffmpeg deno curl
python -m pip install --user -U gallery-dl

mkdir -p "$HOME/bin" "$HOME/dwline-web" "$HOME/.config/dwline/lib"

cp -f bin/* "$HOME/bin/"
cp -f dwline-web/* "$HOME/dwline-web/"
cp -f assets/speedtest/speedtest.py "$HOME/.config/dwline/lib/"
cp -f assets/dwline-logo.png "$HOME/dwline-logo.png"

chmod 755 "$HOME/bin/"*
echo "DWLINE installation completed."
echo "Commands: menu, dwweb, spd"
