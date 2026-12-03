#!/bin/bash
# Starts the dialog app (steamos/goggles_app.py). This is what the desktop entry and Steam run.
REPO="$(cd "$(dirname "$0")/.." && pwd)"
# Started from Steam, the process inherits the Steam runtime's libraries and overlay; the system's
# python, zenity, ffmpeg and adb must load the system's own.
unset LD_PRELOAD LD_LIBRARY_PATH
PY=/usr/bin/python3; [ -x "$PY" ] || PY=python3
exec "$PY" "$REPO/steamos/goggles_app.py" >> /tmp/goggles-app.log 2>&1
