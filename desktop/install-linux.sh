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

icon_line=""
if [ -f "$here/icon.png" ]; then
    install -m 644 "$here/icon.png" "$prefix/icon.png"
    icon_line="Icon=$prefix/icon.png"
fi

cat > "$applications/AplusPlayer.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Aplus Player
Comment=Unofficial Aplus Education desktop client
Exec=$prefix/AplusPlayer
TryExec=$prefix/AplusPlayer
Terminal=false
Categories=Utility;Education;Video;
$icon_line
EOF
chmod +x "$applications/AplusPlayer.desktop"

# Also provide a command-line entry point when ~/.local/bin is on PATH.
ln -sf "$prefix/AplusPlayer" "$HOME/.local/bin/AplusPlayer"

echo "Installed to $prefix/AplusPlayer"
echo "Desktop launcher: $applications/AplusPlayer.desktop"
echo "Run AplusPlayer from your applications menu, or with:"
echo "  $HOME/.local/bin/AplusPlayer"
