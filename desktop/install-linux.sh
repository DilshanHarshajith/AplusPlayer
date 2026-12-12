#!/usr/bin/env bash
# Install an extracted AplusPlayer desktop build for the current user.
# Usage: ./install.sh  (run from the folder containing AplusPlayer)
set -euo pipefail

here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bin="$here/AplusPlayer"
if [ ! -x "$bin" ]; then
    echo "AplusPlayer binary not found next to this script." >&2
    exit 1
fi

prefix="${XDG_DATA_HOME:-$HOME/.local/share}/AplusPlayer"
applications="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$prefix" "$applications" "$HOME/.local/bin"
install -m 755 "$bin" "$prefix/AplusPlayer"

icon_path=""
for icon in "$here/AplusPlayer.svg" "$here/icon.png" "$here/AplusPlayer.png"; do
    if [ -f "$icon" ]; then
        install -m 644 "$icon" "$prefix/$(basename "$icon")"
        icon_path="$prefix/$(basename "$icon")"
        break
    fi
done

{
    echo "[Desktop Entry]"
    echo "Type=Application"
    echo "Name=Aplus Player"
    echo "Comment=Unofficial Aplus Education desktop client"
    echo "Exec=$prefix/AplusPlayer"
    echo "TryExec=$prefix/AplusPlayer"
    if [ -n "$icon_path" ]; then echo "Icon=$icon_path"; fi
    echo "Terminal=false"
    echo "Categories=Utility;Education;Video;"
} > "$applications/AplusPlayer.desktop"
chmod +x "$applications/AplusPlayer.desktop"

# Also provide a command-line entry point when ~/.local/bin is on PATH.
ln -sf "$prefix/AplusPlayer" "$HOME/.local/bin/AplusPlayer"

if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "Note: install ffmpeg to save downloads as MP4 (otherwise they are .ts):"
    echo "  sudo apt install ffmpeg"
fi

echo "Installed to $prefix/AplusPlayer"
echo "Desktop launcher: $applications/AplusPlayer.desktop"
echo "Run AplusPlayer from your applications menu, or with:"
echo "  $HOME/.local/bin/AplusPlayer"
