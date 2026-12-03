#!/bin/bash
# Starts the app. This is what the desktop entry and Steam run.
# The window (steamos/goggles_gui.py) needs PySide6 in .venv; when it is missing or cannot open a
# window, the dialog app (steamos/goggles_app.py, needs only zenity) takes over.
REPO="$(cd "$(dirname "$0")/.." && pwd)"
# Started from Steam, the process inherits the Steam runtime's libraries and overlay; the system's
# python, Qt, zenity, ffmpeg and adb must load the system's own.
unset LD_PRELOAD LD_LIBRARY_PATH
VENV_PY="$REPO/.venv/bin/python"
if [ -x "$VENV_PY" ] && "$VENV_PY" -c "import PySide6" 2>/dev/null; then
  "$VENV_PY" "$REPO/steamos/goggles_gui.py" >> /tmp/goggles-app.log 2>&1 && exit 0
  echo "[goggles] the window ended with an error; starting the dialog app" >> /tmp/goggles-app.log
fi
PY=/usr/bin/python3; [ -x "$PY" ] || PY=python3
exec "$PY" "$REPO/steamos/goggles_app.py" >> /tmp/goggles-app.log 2>&1
