#!/usr/bin/env python3
"""No goggles needed: which screen grab + encoder pairs give pictures on this PC right now.

    .venv/bin/python steamos/check_capture.py

Run it where you want to stream from: in Desktop Mode it says what works there; over ssh into a PC
that sits in Game Mode it says what works in Game Mode (kmsgrab reads the display, not a session).
Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent / 'orchestrator', HERE.parent / 'eyepiece-pc'):
    sys.path.insert(0, str(p))

import goggles_link_steamos as launcher  # noqa: E402


def main():
    launcher.prepare_env()
    import eyepiece_pc
    ffmpeg = eyepiece_pc.find_ffmpeg()
    print('ffmpeg: %s' % ffmpeg)
    print('graphics card: %s, render node: %s' % eyepiece_pc.drm_card())
    ok = []
    for capture in eyepiece_pc.CAPTURES:
        for encoder in eyepiece_pc.ENCODERS:
            fps = eyepiece_pc.SOFTWARE_FPS if encoder == 'libx264' else 100
            good, err = eyepiece_pc.probe(ffmpeg, 'desktop', capture, encoder, fps, 0)
            print('  %-8s + %-10s: %s' % (capture, encoder, 'ok' if good else 'no (%s)' % (err[:300] or 'failed')))
            if good:
                ok.append((capture, encoder))
    if ok:
        print('The stream will use: %s + %s' % ok[0])
    else:
        print('Nothing works yet. kmsgrab needs the ffmpeg copy from steamos/setup.sh; x11grab needs an X11 desktop.')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
