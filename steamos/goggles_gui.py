#!/usr/bin/env python3
"""Goggles: the SteamOS / Linux app of Shramko Goggles Link (Goggles 3, 2 and Integra).

One window made for a TV and a controller: pick what to send (this screen or a test pattern), zoom,
Start / Stop. D-pad or arrow keys move, A or Enter chooses, B or Esc stops. The real work is done by
steamos/goggles_link_steamos.py in its own process, as in the macOS app.

The class Model holds everything that is not drawing (state, the streamer process, moving the focus)
and needs no Qt; the window at the end of the file needs PySide6 (steamos/setup.sh installs it into
.venv). Without PySide6 steamos/goggles.sh falls back to the dialog app, steamos/goggles_app.py.

UNTESTED ON A STEAM MACHINE / STEAM DECK so far: see steamos/README.md.
Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import os
import signal
import struct
import subprocess
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (Path(__file__).resolve().parent, ROOT / 'mac'):
    sys.path.insert(0, str(_p))
import goggles_link_steamos as launcher  # noqa: E402
from goggles_app import death_hint  # noqa: E402
from stream_messages import failure_message, stream_status  # noqa: E402

PYTHON = str(ROOT / '.venv' / 'bin' / 'python')
LAUNCHER = str(ROOT / 'steamos' / 'goggles_link_steamos.py')
STREAM_LOG = '/tmp/goggles-stream.log'      # what the streamer printed in its last run
ZOOMS = (1.0, 1.5, 2.0)
SOURCES = (('desktop', 'This screen', 'what the display shows now'),
           ('test', 'Test pattern', 'checks the link, needs no screen'))

# The window is drawn on a 1280 x 800 design and scaled to the real size.
W, H = 1280, 800
RECTS = {                                    # id: (x, y, w, h)
    'desktop': (64, 250, 372, 236), 'test': (460, 250, 372, 236),
    'zoom1.0': (880, 286, 104, 56), 'zoom1.5': (996, 286, 104, 56), 'zoom2.0': (1112, 286, 104, 56),
    'main': (880, 378, 336, 108), 'quit': (880, 510, 336, 60),
    'again': (330, 520, 300, 68), 'close': (650, 520, 300, 68),
}


def _log(*a):
    print('[goggles]', *a, flush=True)


class Model:
    """State and actions of the app; the window only draws it and passes on what was pressed."""

    def __init__(self, popen=subprocess.Popen, usb_nodes=None, access=None, stream_log=STREAM_LOG):
        self.popen = popen
        self.usb_nodes = usb_nodes or launcher.dji_usb_nodes
        self.access = access or launcher.no_access
        self.stream_log = stream_log
        self.source, self.zoom = 'desktop', 1.0
        self.proc, self.stopping = None, False
        self.connected, self.denied = False, False
        self.status, self.live = '', False
        self.failure = None                  # (title, message) while the "stopped by itself" panel is up
        self.focus = 'main'

    # ---- what is on screen ---------------------------------------------------------------------
    def streaming(self):
        return self.proc is not None

    def items(self):
        """The ids that can take the focus now, in drawing order."""
        if self.failure:
            return ['again', 'close']
        if self.streaming():
            return ['main', 'quit']
        zoom = ['zoom%.1f' % z for z in ZOOMS] if self.source == 'desktop' else []
        return ['desktop', 'test'] + zoom + ['main', 'quit']

    def main_label(self):
        if self.stopping:
            return 'Stopping…'
        return 'Stop' if self.streaming() else 'Start'

    def status_text(self):
        if self.streaming():
            return self.status or 'Starting…'
        if self.denied:
            return ('The goggles are on USB, but this user may not open them. In Desktop Mode run '
                    '"bash steamos/setup.sh" once, then unplug the goggles and plug them in again.')
        if not self.connected:
            return 'Connect Goggles 3, Goggles 2 or Integra with a data cable, then switch them on.'
        return self.status or ('Goggles connected. Pick what to send, then Start. '
                               'Goggles 2 / Integra: open More > DJI Virtual Flight.')

    # ---- moving the focus ----------------------------------------------------------------------
    def move(self, dx, dy):
        """Focus to the nearest item in that direction (dx, dy are -1, 0 or 1)."""
        ids = self.items()
        if self.focus not in ids:
            self.focus = ids[0]
            return
        x, y, w, h = RECTS[self.focus]
        cx, cy = x + w / 2, y + h / 2
        best, best_d = None, None
        for i in ids:
            if i == self.focus:
                continue
            ix, iy, iw, ih = RECTS[i]
            ox, oy = ix + iw / 2 - cx, iy + ih / 2 - cy
            along, across = (ox * dx, abs(oy)) if dx else (oy * dy, abs(ox))
            if along <= 1:
                continue
            d = along + 3 * across
            if best_d is None or d < best_d:
                best, best_d = i, d
        if best:
            self.focus = best

    def fix_focus(self):
        if self.focus not in self.items():
            self.focus = 'again' if self.failure else 'main'

    # ---- actions -------------------------------------------------------------------------------
    def activate(self, item=None):
        """A / Enter / click. Returns 'quit' when the app should close."""
        item = item or self.focus
        if item not in self.items():
            return None
        self.focus = item
        if item in ('desktop', 'test'):
            self.source = item
        elif item.startswith('zoom'):
            self.zoom = float(item[4:])
        elif item == 'main':
            self.stop() if self.streaming() else self.start()
        elif item == 'again':
            self.failure = None
            self.start()
        elif item == 'close':
            self.failure = None
        elif item == 'quit':
            return 'quit'
        self.fix_focus()
        return None

    def back(self):
        """B / Esc: close the panel, or stop the stream."""
        if self.failure:
            self.failure = None
        elif self.streaming():
            self.stop()
        self.fix_focus()

    def command(self):
        cmd = [PYTHON, LAUNCHER, '--source', self.source]
        if self.source == 'desktop' and self.zoom > 1.0:
            cmd += ['--zoom', str(self.zoom)]
        return cmd

    def start(self):
        if self.streaming():
            return
        _log('starting', self.source, 'zoom', self.zoom)
        self.status, self.live, self.stopping = 'Starting…', False, False
        # the streamer's output goes to its own file: the status line and the failure panel read it
        with open(self.stream_log, 'wb') as out:
            self.proc = self.popen(self.command(), cwd=str(ROOT), start_new_session=True, stdout=out,
                                   stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONUNBUFFERED='1'))

    def stop(self):
        """Ask the streamer to end; it returns the goggles to their normal view itself. tick() sees it go."""
        p = self.proc
        if p is None or self.stopping:
            return
        self.stopping, self.live = True, False
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

    def shutdown(self, wait_s=8):
        """The app closes: stop the stream and wait for its cleanup."""
        p = self.proc
        self.stop()
        if p is not None:
            try:
                p.wait(timeout=wait_s)
            except subprocess.TimeoutExpired:
                _log('the streamer did not end in %d s' % wait_s)
        self.proc = None

    def read_lines(self, last=400):
        try:
            with open(self.stream_log, 'r', errors='replace') as f:
                return [ln.rstrip() for ln in deque(f, maxlen=last) if ln.strip()]
        except OSError:
            return []

    def tick(self):
        """Twice a second: follow the streamer and the USB port."""
        if self.proc is not None:
            code = self.proc.poll()
            if code is None:
                if not self.stopping:
                    self.status = stream_status(self.read_lines())
                    self.live = self.status.startswith(('The picture is in', 'Video is being sent'))
            else:
                self.proc, self.live = None, False
                if self.stopping:
                    self.stopping = False
                    self.status = 'Stopped. Goggles 2 / Integra: leave Virtual Flight; reopen it before the next Start.'
                else:
                    lines = self.read_lines()
                    _log('streamer ended by itself, exit code', code)
                    for ln in lines[-15:]:
                        _log('  |', ln)
                    title, message = failure_message(lines, code)
                    hint = death_hint(lines)
                    self.failure = (title, hint or message)
                    self.status = ''
                self.fix_focus()
        else:
            nodes = self.usb_nodes()
            was = self.connected
            self.connected, self.denied = bool(nodes), bool(nodes) and bool(self.access(nodes))
            if self.connected != was:
                self.status = ''


# ---- controller: the kernel's joystick interface, no extra library -------------------------------
JS_EVENT = struct.Struct('IhBB')            # time, value, type, number
JS_BUTTON, JS_AXIS, JS_INIT = 1, 2, 0x80


class Pad:
    """Turns joystick events into 'left' 'right' 'up' 'down' 'a' 'b'. Layout of an Xbox-style pad, which is
    what Steam Input presents: buttons 0 = A, 1 = B; axes 0 / 1 = left stick, 6 / 7 = D-pad."""

    def __init__(self):
        self.held = {}

    def feed(self, data):
        out = []
        for off in range(0, len(data) - JS_EVENT.size + 1, JS_EVENT.size):
            _t, value, kind, number = JS_EVENT.unpack_from(data, off)
            if kind & JS_INIT:
                continue
            if kind == JS_BUTTON and value and number in (0, 1):
                out.append('a' if number == 0 else 'b')
            elif kind == JS_AXIS and number in (0, 1, 6, 7):
                horizontal = number in (0, 6)
                state = -1 if value < -16000 else 1 if value > 16000 else 0
                if state != self.held.get(number, 0):
                    self.held[number] = state
                    if state:
                        out.append((('left', 'right') if horizontal else ('up', 'down'))[state > 0])
        return out


def open_pads(pattern='/dev/input/js*'):
    import glob
    fds = []
    for path in sorted(glob.glob(pattern)):
        try:
            fds.append(os.open(path, os.O_RDONLY | os.O_NONBLOCK))
        except OSError:
            pass
    return fds


# ---- the window ------------------------------------------------------------------------------------
BASE, PANEL, PANEL_HI = '#161B26', '#222A3A', '#2C364A'
TEXT, MUTED, AMBER, AMBER_INK, RED, GREEN = '#EEF1F6', '#8D98AB', '#FFB224', '#221600', '#FF6B5E', '#4CD08A'


def run_window(model, argv=None, shot=None):
    """Open the window. shot=PATH draws it once into a PNG and returns (for checks without a screen)."""
    from PySide6.QtCore import QRectF, QSocketNotifier, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication(argv or sys.argv[:1])

    def font(px, weight=QFont.Weight.Normal):
        f = QFont()
        f.setPixelSize(px)
        f.setWeight(weight)
        return f

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle('Shramko Goggles Link')
            self.resize(W, H)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        def scale(self):
            k = min(self.width() / W, self.height() / H)
            return k, (self.width() - W * k) / 2, (self.height() - H * k) / 2

        # -- input --
        def do(self, what):
            if what in ('left', 'right', 'up', 'down'):
                model.move({'left': -1, 'right': 1}.get(what, 0), {'up': -1, 'down': 1}.get(what, 0))
            elif what == 'a':
                if model.activate() == 'quit':
                    self.close()
            elif what == 'b':
                model.back()
            self.update()

        def keyPressEvent(self, e):
            keys = {Qt.Key.Key_Left: 'left', Qt.Key.Key_Right: 'right', Qt.Key.Key_Up: 'up', Qt.Key.Key_Down: 'down',
                    Qt.Key.Key_Return: 'a', Qt.Key.Key_Enter: 'a', Qt.Key.Key_Space: 'a', Qt.Key.Key_Escape: 'b'}
            if e.key() in keys:
                self.do(keys[e.key()])

        def mousePressEvent(self, e):
            k, ox, oy = self.scale()
            x, y = (e.position().x() - ox) / k, (e.position().y() - oy) / k
            for i in model.items():
                rx, ry, rw, rh = RECTS[i]
                if rx <= x <= rx + rw and ry <= y <= ry + rh:
                    if model.activate(i) == 'quit':
                        self.close()
                    break
            self.update()

        def closeEvent(self, e):
            model.shutdown()
            e.accept()

        # -- drawing --
        def paintEvent(self, _e):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.fillRect(self.rect(), QColor(BASE))
            k, ox, oy = self.scale()
            p.translate(ox, oy)
            p.scale(k, k)
            self.paint(p)
            p.end()

        def box(self, p, rect, radius, fill, ring=None):
            path = QPainterPath()
            path.addRoundedRect(QRectF(*rect), radius, radius)
            p.fillPath(path, QColor(fill))
            if ring:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(ring), 4))
                p.drawPath(path)

        def text(self, p, s, rect, f, color, flags=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop):
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(QRectF(*rect), int(flags | Qt.TextFlag.TextWordWrap), s)

        def button(self, p, item, label, style='quiet', size=24):
            active = item in model.items()
            fill = {'main': RED if model.streaming() else AMBER, 'quiet': PANEL, 'deep': BASE,
                    'on': PANEL_HI}[style]
            ink = {'main': TEXT if model.streaming() else AMBER_INK, 'quiet': TEXT, 'deep': TEXT, 'on': AMBER}[style]
            p.setOpacity(1.0 if active else 0.35)
            self.box(p, RECTS[item], 14, fill, TEXT if active and model.focus == item else None)
            self.text(p, label, RECTS[item], font(size, QFont.Weight.DemiBold), ink, Qt.AlignmentFlag.AlignCenter)
            p.setOpacity(1.0)

        def paint(self, p):
            bold, semi = QFont.Weight.Bold, QFont.Weight.DemiBold
            self.text(p, 'Goggles', (64, 52, 600, 64), font(52, bold), TEXT)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(GREEN if model.live or (model.connected and not model.denied) else
                              AMBER if model.denied else MUTED))
            p.drawEllipse(QRectF(66, 141, 16, 16))
            self.text(p, model.status_text(), (98, 132, 1100, 96), font(24), TEXT)

            locked = model.streaming() or bool(model.failure)
            self.text(p, 'Send to the goggles', (64, 210, 400, 30), font(20, semi), MUTED)
            for key, title, sub in SOURCES:
                x, y, w, h = RECTS[key]
                chosen, focused = model.source == key, model.focus == key and not locked
                p.setOpacity(0.35 if locked and not chosen else 1.0)
                self.box(p, (x, y, w, h), 18, PANEL_HI if chosen else PANEL, TEXT if focused else AMBER if chosen else None)
                self.picture(p, key, (x + 18, y + 18, w - 36, 124))
                self.text(p, title, (x + 20, y + 152, w - 40, 32), font(25, semi), AMBER if chosen else TEXT)
                self.text(p, sub, (x + 20, y + 190, w - 40, 26), font(18), MUTED)
                p.setOpacity(1.0)

            if model.source == 'desktop':
                self.text(p, 'Zoom', (880, 250, 200, 30), font(20, semi), MUTED)
                for z in ZOOMS:
                    label = 'Whole' if z == 1.0 else '%gx' % z
                    self.button(p, 'zoom%.1f' % z, label, 'on' if model.zoom == z else 'quiet', 22)
            self.button(p, 'main', model.main_label(), 'main', 36)
            self.button(p, 'quit', 'Quit', 'quiet')
            self.text(p, 'D-pad or arrows: move.   A or Enter: choose.   B or Esc: stop.',
                      (64, 728, 1152, 30), font(19), MUTED)
            self.text(p, 'Head tracking goes to UDP 4242 (opentrack). Log: %s' % model.stream_log,
                      (64, 690, 1152, 30), font(18), MUTED)

            if model.failure:
                p.fillRect(QRectF(0, 0, W, H), QColor(10, 13, 20, 200))
                self.box(p, (250, 190, 780, 440), 22, PANEL)
                self.text(p, model.failure[0], (290, 222, 700, 44), font(32, bold), TEXT)
                self.text(p, model.failure[1], (290, 282, 700, 220), font(22), TEXT)
                self.button(p, 'again', 'Try again', 'main')
                self.button(p, 'close', 'Close', 'deep')

        def picture(self, p, key, rect):
            x, y, w, h = rect
            path = QPainterPath()
            path.addRoundedRect(QRectF(x, y, w, h), 10, 10)
            p.save()
            p.setClipPath(path)
            if key == 'test':
                bars = ('#F2F2F2', '#F2D94A', '#6FD0D9', '#7BCF7B', '#C96BD1', '#E8735C', '#5C7BF2', '#8E97AB')
                bw = w / len(bars)
                for i, c in enumerate(bars):
                    p.fillRect(QRectF(x + i * bw, y, bw + 1, h * 0.72), QColor(c))
                for i in range(12):
                    g = 30 + i * 19
                    p.fillRect(QRectF(x + i * w / 12, y + h * 0.72, w / 12 + 1, h * 0.28), QColor(g, g, g))
            else:
                p.fillRect(QRectF(x, y, w, h), QColor('#27406B'))
                p.fillRect(QRectF(x, y + h * 0.62, w, h * 0.38), QColor('#1F5C4A'))
                p.fillRect(QRectF(x + w * 0.08, y + h * 0.16, w * 0.42, h * 0.07), QColor(255, 255, 255, 215))
                for i in range(3):
                    p.fillRect(QRectF(x + w * 0.08, y + h * (0.34 + i * 0.13), w * (0.7 - i * 0.12), h * 0.045),
                               QColor(255, 255, 255, 90))
            p.restore()

    win = Window()
    if shot:
        from PySide6.QtGui import QPixmap
        pix = QPixmap(W, H)
        win.resize(W, H)
        win.render(pix)
        pix.save(shot)
        return 0

    pad, notifiers = Pad(), []

    def on_pad(fd):
        try:
            data = os.read(fd, JS_EVENT.size * 64)
        except OSError:
            return
        for what in pad.feed(data):
            win.do(what)

    for fd in open_pads():
        n = QSocketNotifier(fd, QSocketNotifier.Type.Read, win)
        n.activated.connect(lambda *_a, fd=fd: on_pad(fd))
        notifiers.append(n)

    def tick():
        model.tick()
        win.update()

    timer = QTimer(win)
    timer.timeout.connect(tick)       # also lets Python see SIGTERM (Steam's "Exit game")
    timer.start(500)
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, lambda *_: win.close())
    model.tick()
    # Game Mode gives every app the whole screen; on a desktop a window is kinder
    if os.environ.get('SteamDeck') or os.environ.get('GAMESCOPE_WAYLAND_DISPLAY') or os.environ.get('SteamGamepadUI'):
        win.showFullScreen()
    else:
        win.show()
    code = app.exec()
    model.shutdown()
    return code


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    launcher.prepare_env()
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print('PySide6 not found: run bash steamos/setup.sh, or use the dialog app steamos/goggles_app.py')
        return 3
    shot = argv[argv.index('--shot') + 1] if '--shot' in argv else None
    return run_window(Model(), shot=shot)


if __name__ == '__main__':
    sys.exit(main())
