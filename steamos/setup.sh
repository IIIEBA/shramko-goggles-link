#!/bin/bash
# One-time setup of Shramko Goggles Link on SteamOS (Steam Machine, Steam Deck) or another Linux PC.
# Run it in Desktop Mode, in Konsole:   bash steamos/setup.sh
#
# Nothing is installed into the system image (SteamOS keeps it read-only and replaces it on updates):
#   .venv/                      Python environment with pyusb                         (this folder)
#   platform-tools/             adb from Google, when the system has none             (this folder)
#   ~/.local/share/shramko-goggles-link/ffmpeg-kms    copy of the system's ffmpeg that may read the screen
#   ~/.local/share/applications/shramko-goggles-link.desktop    the "Shramko Goggles Link" app entry
#   /etc/udev/rules.d/70-shramko-goggles.rules        lets the logged-in user open the goggles on USB  (sudo)
# The two steps that need sudo are asked for first; --yes skips the question, --no-sudo skips both steps.
# After a SteamOS update that changes ffmpeg or Python, run this script again.
set -e
cd "$(dirname "$0")/.."
REPO="$PWD"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/shramko-goggles-link"
RULE=/etc/udev/rules.d/70-shramko-goggles.rules
YES=0; SUDO=1
for a in "$@"; do
  case "$a" in
    --yes) YES=1 ;;
    --no-sudo) SUDO=0 ;;
    *) echo "unknown option $a (known: --yes, --no-sudo)"; exit 2 ;;
  esac
done
say() { printf '\n== %s\n' "$*"; }

say "Tools of the system"
for t in python3 ffmpeg; do
  command -v "$t" >/dev/null || { echo "$t not found. SteamOS has it; on another Linux install it with the package manager."; exit 1; }
done
command -v zenity >/dev/null || echo "NOTE: zenity not found: the dialog app will not start; the command line works."
ffmpeg -version | head -1
for need in h264_vaapi libx264; do
  ffmpeg -hide_banner -encoders 2>/dev/null | grep -q " $need " || echo "NOTE: this ffmpeg has no $need encoder."
done
ffmpeg -hide_banner -devices 2>/dev/null | grep -q kmsgrab || echo "NOTE: this ffmpeg has no kmsgrab (screen grab in Game Mode)."

say "Python environment (.venv with pyusb and PySide6)"
python3 -m venv .venv
./.venv/bin/python -m pip install -q --disable-pip-version-check pyusb
# the app window (Qt, about 90 MB); without it the app falls back to plain dialogs
./.venv/bin/python -m pip install -q --disable-pip-version-check PySide6-Essentials \
  || echo "NOTE: PySide6 could not be installed: the app will use plain dialogs (zenity) instead of its window."
./.venv/bin/python -c "import usb.backend.libusb1 as b; assert b.get_backend() is not None, 'libusb-1.0 not found on this system'; print('pyusb + libusb-1.0 ok')"

say "adb"
if command -v adb >/dev/null; then
  echo "using the system's $(command -v adb)"
elif [ -x platform-tools/adb ]; then
  echo "already here: platform-tools/adb"
else
  [ "$(uname -m)" = x86_64 ] || { echo "Google ships adb for x86_64 only; install adb (android-tools) yourself."; exit 1; }
  echo "downloading Android platform-tools from dl.google.com (Apache-2.0, see packaging/licenses/)"
  TMP="$(mktemp -d)"
  curl -fL --progress-bar -o "$TMP/pt.zip" https://dl.google.com/android/repository/platform-tools-latest-linux.zip
  python3 -m zipfile -e "$TMP/pt.zip" "$REPO"
  rm -rf "$TMP"
  chmod +x platform-tools/adb
  platform-tools/adb version | head -1
fi

if [ "$SUDO" = 1 ]; then
  say "Two steps need sudo"
  echo "  1. $RULE : lets the user at this PC open DJI devices on USB (vendor 2ca3)."
  echo "  2. a copy of ffmpeg in $DATA gets the capability CAP_SYS_ADMIN, which ffmpeg's kmsgrab needs to"
  echo "     read the picture on the display (the only way that works in Game Mode). Any program of this"
  echo "     user can run that copy and so read the screen."
  echo "On SteamOS sudo needs a password: set one first with 'passwd' if you never did."
  if [ "$YES" != 1 ]; then
    read -r -p "Do both now? [Y/n] " ans
    case "$ans" in n*|N*) SUDO=0 ;; esac
  fi
fi
if [ "$SUDO" = 1 ]; then
  echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="2ca3", MODE="0666", TAG+="uaccess"' | sudo tee "$RULE" >/dev/null
  sudo udevadm control --reload-rules
  sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=2ca3 || true
  echo "udev rule written. If the goggles are plugged in now, unplug them and plug them in again."
  mkdir -p "$DATA"
  install -m 755 "$(command -v ffmpeg)" "$DATA/ffmpeg-kms"
  if sudo setcap cap_sys_admin+ep "$DATA/ffmpeg-kms"; then
    echo "ffmpeg copy ready: $DATA/ffmpeg-kms"
  else
    rm -f "$DATA/ffmpeg-kms"
    echo "NOTE: setcap failed; the screen grab falls back to x11grab (Desktop Mode on X11 only)."
  fi
else
  echo
  echo "Skipped the sudo steps: without the udev rule the goggles cannot be opened; without the ffmpeg"
  echo "copy only an X11 desktop can be grabbed."
fi

say "App entry"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
cat > "$APPS/shramko-goggles-link.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Shramko Goggles Link
Comment=Mirror this screen into DJI Goggles 3, Goggles 2 or Integra over USB
Exec="$REPO/steamos/goggles.sh"
Icon=$REPO/packaging/icon/shramko-goggles-link.png
Terminal=false
Categories=Game;Utility;
EOF
chmod +x steamos/goggles.sh
echo "$APPS/shramko-goggles-link.desktop"

say "Which screen grab and encoder work right now (no goggles needed)"
./.venv/bin/python steamos/check_capture.py || true

cat <<EOF

Done.
  Desktop Mode: open "Shramko Goggles Link" from the application menu.
  Game Mode:    in Desktop Mode right-click that entry > "Add to Steam"
                (or: steamos-add-to-steam "$APPS/shramko-goggles-link.desktop"), then start it from
                the Library > Non-Steam tab.
  Command line: .venv/bin/python steamos/goggles_link_steamos.py --detect    (read-only check)
EOF
