#!/usr/bin/env python3
"""SteamOS / Linux launcher for Shramko Goggles Link (DJI Goggles 3, Goggles 2 and Integra).

The same flow as mac/goggles_link_mac.py (wait for the goggles on USB, temporary service mode, adb,
deploy the receiver, stream); the launcher itself is shared. What is Linux-only lives here:

  - the tools steamos/setup.sh put in place are picked up (adb in platform-tools/, the copy of ffmpeg
    that may read the screen with kmsgrab);
  - a plain message when the goggles are on USB but this user may not open them (no udev rule yet),
    instead of a libusb "Access denied" traceback.

    .venv/bin/python steamos/goggles_link_steamos.py                # full run
    .venv/bin/python steamos/goggles_link_steamos.py --detect       # read-only: which goggles, which firmware
    .venv/bin/python steamos/goggles_link_steamos.py --source test  # a test pattern instead of the screen

Screen grab and encoder: eyepiece-pc/eyepiece_pc.py (kmsgrab or x11grab; VAAPI or x264).
UNTESTED ON A STEAM MACHINE / STEAM DECK so far: see steamos/README.md.

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DJI_VID = '2ca3'
DATA_DIR = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'shramko-goggles-link'
KMS_FFMPEG = DATA_DIR / 'ffmpeg-kms'          # setup.sh: a copy of ffmpeg with CAP_SYS_ADMIN, for kmsgrab
NO_ACCESS = ('The goggles are on USB, but this user is not allowed to open them (%s).\n'
             'Run once:  bash steamos/setup.sh   (it adds a udev rule), then unplug the goggles and plug them in again.')


def prepare_env(env=None, root=ROOT, kms_ffmpeg=KMS_FFMPEG):
    """Point the shared code at the tools setup.sh installed, unless the user chose their own."""
    env = os.environ if env is None else env
    adb = Path(root) / 'platform-tools' / 'adb'
    if not env.get('SHRAMKO_ADB') and adb.is_file():
        env['SHRAMKO_ADB'] = str(adb)
    if not env.get('SHRAMKO_FFMPEG') and Path(kms_ffmpeg).is_file():
        env['SHRAMKO_FFMPEG'] = str(kms_ffmpeg)
    # Started from Steam, the process inherits the Steam runtime's libraries and overlay; the system's
    # ffmpeg, adb and libusb must load the system's own.
    for name in ('LD_LIBRARY_PATH', 'LD_PRELOAD'):
        env.pop(name, None)
    return env


def dji_usb_nodes(sysfs='/sys/bus/usb/devices', dev_root='/dev/bus/usb'):
    """Device nodes (/dev/bus/usb/BBB/DDD) of every DJI device on USB, read from sysfs (no USB traffic)."""
    nodes = []
    try:
        entries = sorted(Path(sysfs).iterdir())
    except OSError:
        return nodes
    for d in entries:
        try:
            if (d / 'idVendor').read_text().strip().lower() != DJI_VID:
                continue
            bus, dev = int((d / 'busnum').read_text()), int((d / 'devnum').read_text())
        except (OSError, ValueError):
            continue
        nodes.append('%s/%03d/%03d' % (dev_root, bus, dev))
    return nodes


def no_access(nodes, access=os.access):
    """The nodes this user may not read and write."""
    return [n for n in nodes if not access(n, os.R_OK | os.W_OK)]


def main():
    prepare_env()
    denied = no_access(dji_usb_nodes())
    if denied:
        raise SystemExit(NO_ACCESS % ', '.join(denied))
    sys.path.insert(0, str(ROOT / 'mac'))
    import goggles_link_mac            # the launcher is the same on macOS and Linux
    goggles_link_mac.main()


if __name__ == '__main__':
    main()
