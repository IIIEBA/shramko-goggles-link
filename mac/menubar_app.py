#!/usr/bin/env python3
"""Goggles: the macOS app of Shramko Goggles Link (Goggles 3, 2 and Integra).

One window: a large preview of what the goggles will show, a grid with a small picture of every
display and open window to pick from, zoom, and one Start / Stop button. The real work lives in
mac/goggles_link_mac.py, started as its own process; the pictures and the single-window capture come
from the native helper macos-native/sgl-capture.

Run from Goggles.app (double-click), or: .venv-gui/bin/python mac/menubar_app.py
Needs a framework Python (.venv-gui), see mac/setup.sh.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

import objc
from AppKit import (NSAlert, NSAlertFirstButtonReturn, NSApplication, NSApplicationActivationPolicyRegular,
                    NSAppearance, NSBackingStoreBuffered, NSBezierPath, NSColor, NSCompositingOperationSourceOver,
                    NSFont, NSFontAttributeName, NSForegroundColorAttributeName, NSGraphicsContext, NSImage,
                    NSMakeRect, NSMutableParagraphStyle, NSParagraphStyleAttributeName, NSScrollView,
                    NSTextAlignmentCenter, NSView, NSWindow, NSWorkspace, NSZeroRect)
from Foundation import NSURL, NSObject, NSString, NSTimer
from PyObjCTools import AppHelper
from stream_messages import failure_message, stream_status

ROOT = Path(__file__).resolve().parent.parent
PYTHON = str(ROOT / '.venv' / 'bin' / 'python')        # uv venv runs the actual streamer
LAUNCHER = str(ROOT / 'mac' / 'goggles_link_mac.py')
HELPER = str(ROOT / 'macos-native' / 'sgl-capture')    # native capture: lists, pictures, single windows
STREAM_LOG = '/tmp/goggles-stream.log'                  # what the streamer printed in its last run
SETTINGS_URL = 'x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture'
_DELEGATE = None

# ---- look ------------------------------------------------------------------------------------------
# Night-flight palette: deep blue-grey, with the amber of an on-screen flight display as the one accent.
W, H = 880, 716
PAD = 28
VIEW = (PAD, PAD, 520, 292)                 # the 16:9 viewfinder
SIDE_X, SIDE_W = 576, 276                   # column right of the viewfinder
GRID_Y = 372
TILE_W, TILE_H, TILE_IMG_H, GAP = 194, 152, 109, 16
ZOOMS = (1.0, 1.5, 2.0)


def rgb(hexa, alpha=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(((hexa >> 16) & 255) / 255.0, ((hexa >> 8) & 255) / 255.0,
                                                      (hexa & 255) / 255.0, alpha)


BASE, PANEL, PANEL_HI = 0x161B26, 0x222A3A, 0x2C364A
TEXT, MUTED, AMBER, AMBER_INK, RED, GREEN = 0xEEF1F6, 0x8D98AB, 0xFFB224, 0x221600, 0xFF6B5E, 0x4CD08A
REGULAR, MEDIUM, SEMIBOLD, BOLD = 0.0, 0.23, 0.3, 0.4


def font(size, weight=REGULAR, rounded=False):
    f = NSFont.systemFontOfSize_weight_(size, weight)
    if rounded:
        d = f.fontDescriptor().fontDescriptorWithDesign_('NSCTFontUIFontDesignRounded')
        f = (NSFont.fontWithDescriptor_size_(d, size) if d is not None else None) or f
    return f


def draw_text(s, rect, f, color, centre=False, lines=1):
    """Text in a flipped view; one line is cut with an ellipsis, more lines wrap and the last is cut."""
    ps = NSMutableParagraphStyle.alloc().init()
    ps.setAlignment_(NSTextAlignmentCenter if centre else 0)
    ps.setLineBreakMode_(4 if lines == 1 else 0)         # truncating tail / word wrap
    attrs = {NSFontAttributeName: f, NSForegroundColorAttributeName: rgb(color) if isinstance(color, int) else color,
             NSParagraphStyleAttributeName: ps}
    NSString.stringWithString_(s).drawWithRect_options_attributes_(rect, 1 | 32, attrs)   # line fragment origin, truncate last


def rounded(rect, r):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, r, r)


def fit(iw, ih, x, y, w, h, scale=1.0):
    """The rectangle a picture of iw x ih takes when fitted into (x, y, w, h), then enlarged by scale."""
    if iw <= 0 or ih <= 0:
        return NSMakeRect(x, y, w, h)
    k = min(w / iw, h / ih) * scale
    return NSMakeRect(x + (w - iw * k) / 2, y + (h - ih * k) / 2, iw * k, ih * k)


def draw_image(img, rect):
    img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        rect, NSZeroRect, NSCompositingOperationSourceOver, 1.0, True, None)


def test_pattern(w=640, h=360):
    """Colour bars for the 'Test pattern' source (the goggles show ffmpeg's testsrc2; this is its stand-in)."""
    img = NSImage.alloc().initWithSize_((w, h))
    img.lockFocus()
    bars = (0xEEF1F6, 0xFFD23F, 0x3FD6E0, 0x4CD08A, 0xD85FD0, 0xFF6B5E, 0x4C7DFF, 0x8D98AB)
    bw = w / len(bars)
    for i, c in enumerate(bars):
        rgb(c).setFill()
        NSBezierPath.fillRect_(NSMakeRect(i * bw, h * 0.28, bw + 1, h * 0.72))
    for i in range(16):
        rgb(0xFFFFFF, i / 15.0).setFill()
        NSBezierPath.fillRect_(NSMakeRect(i * w / 16, 0, w / 16 + 1, h * 0.28))
    img.unlockFocus()
    return img


def _log(*a):
    print('[goggles]', *a, flush=True)


# ---- what can be streamed --------------------------------------------------------------------------
def read_status(path=None):
    try:
        with open(path or STREAM_LOG, 'r', errors='replace') as f:
            return stream_status(deque(f, maxlen=400))
    except OSError:
        return stream_status([])


def usb_connected(registry_text):
    """IORegistry prints DJI's VID as decimal on some Macs, including generic e3t products."""
    return bool('goggles' in registry_text.lower() or
                re.search(r'"idVendor"\s*=\s*(?:11427\b|0x2ca3\b)', registry_text, re.I))


def goggles_on_usb(run=subprocess.run):
    # -l includes idVendor for products named just 'e3t'. Limit the query to
    # USB device nodes instead of collecting the entire IORegistry root.
    result = run(['/usr/sbin/ioreg', '-p', 'IOUSB', '-r', '-c', 'IOUSBHostDevice', '-l', '-w0'],
                 capture_output=True, text=True, timeout=5)
    return result.returncode == 0 and usb_connected(result.stdout)


def build_sources(listing):
    """Everything that can be sent to the goggles, in the order of the grid: displays, windows, test pattern.

    Each is a dict: key (stable between refreshes), kind ('display' / 'window' / 'test'), title, sub,
    args (extra streamer arguments), thumb (picture file or None)."""
    out = []
    for d in listing.get('displays', []):
        # The main display stays on the sender's default grabber (ffmpeg + avfoundation), the path proven in
        # the goggles; the helper serves the other displays and the windows.
        out.append(dict(key='display:%d' % d['index'], kind='display', title='Display %d' % (d['index'] + 1),
                        sub='%d × %d' % (d['width'], d['height']), thumb=d.get('thumb'),
                        args=['--capture', 'sck', '--display', str(d['index'])] if d['index'] else []))
    if not out:
        # no list from the helper (not built, no permission yet): the whole main screen through ffmpeg
        out.append(dict(key='screen', kind='display', title='My screen', sub='the main display', thumb=None,
                        args=[]))
    for w in listing.get('windows', []):
        out.append(dict(key='window:%d' % w['id'], kind='window', title=w['app'],
                        sub=w.get('title') or '%d × %d' % (w['width'], w['height']), thumb=w.get('thumb'),
                        args=['--window', str(w['id'])]))
    out.append(dict(key='test', kind='test', title='Test pattern', sub='checks the link, needs no screen',
                    thumb=None, args=[]))
    return out


def list_targets(helper=HELPER, run=subprocess.run, thumbs=None):
    """(sources, error text): what the native helper can capture right now, with pictures in `thumbs`."""
    if not os.path.exists(helper):
        return build_sources({}), ('Windows cannot be listed: the capture helper is not built. '
                                   'Run once in Terminal: bash macos-native/build.sh')
    try:
        cmd = [helper, '--list'] + (['--thumbs', thumbs] if thumbs else [])
        r = run(cmd, capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            err = (r.stderr or '').strip()[-300:] or 'the capture helper failed (exit code %d)' % r.returncode
            if 'TCC' in err or 'Screen Recording' in err:
                err = ('Windows cannot be listed until Goggles may record the screen. Allow it in System '
                       'Settings, then quit and reopen this app.')
            return build_sources({}), err
        return build_sources(json.loads(r.stdout)), ''
    except Exception as e:  # noqa: BLE001
        return build_sources({}), 'Could not list displays and windows (%s).' % e


# ---- views ---------------------------------------------------------------------------------------------
class Canvas(NSView):
    """The window's content: background, viewfinder, texts. All coordinates are top-left based."""

    def isFlipped(self):
        return True

    def acceptsFirstResponder(self):
        return True

    def keyDown_(self, event):
        if event.charactersIgnoringModifiers() in (' ', '\r'):
            self.app.toggle()
        else:
            objc.super(Canvas, self).keyDown_(event)

    def drawRect_(self, _rect):
        app = self.app
        rgb(BASE).setFill()
        NSBezierPath.fillRect_(self.bounds())

        # viewfinder: exactly the 16:9 picture the goggles get, black where the source does not reach
        x, y, w, h = VIEW
        frame = rounded(NSMakeRect(x, y, w, h), 14)
        rgb(0x000000).setFill()
        frame.fill()
        src = app.selected_source()
        img = app.image_for(src) if src else None
        NSGraphicsContext.saveGraphicsState()
        frame.addClip()
        if img is not None:
            size = img.size()
            zoom = app.zoom if src and src['kind'] == 'display' else 1.0
            draw_image(img, fit(size.width, size.height, x, y, w, h, zoom))
        elif src:
            draw_text(src['title'], NSMakeRect(x + 20, y + h / 2 - 26, w - 40, 30), font(20, SEMIBOLD, True), MUTED, True)
            draw_text('No preview picture yet', NSMakeRect(x + 20, y + h / 2 + 6, w - 40, 20), font(12), MUTED, True)
        NSGraphicsContext.restoreGraphicsState()
        if app.streaming():
            live = app.live
            pill = NSMakeRect(x + 14, y + 14, 62 if live else 88, 24)
            rgb(0x000000, 0.62).setFill()
            rounded(pill, 12).fill()
            rgb(RED if live else AMBER).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x + 24, y + 22, 8, 8)).fill()
            draw_text('Live' if live else 'Starting', NSMakeRect(x + 38, y + 18, 60, 18), font(12, SEMIBOLD), TEXT)

        # right column
        sx = SIDE_X
        draw_text('Goggles', NSMakeRect(sx, PAD - 4, SIDE_W, 34), font(28, BOLD, True), TEXT)
        dot = GREEN if app.connected else MUTED
        if app.streaming():
            dot = GREEN if app.live else AMBER
        rgb(dot).setFill()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(sx + 1, PAD + 44, 9, 9)).fill()
        draw_text(app.status_text(), NSMakeRect(sx + 18, PAD + 38, SIDE_W - 18, 70), font(13), TEXT, lines=4)
        if src:
            draw_text(src['title'], NSMakeRect(sx, PAD + 110, SIDE_W, 22), font(16, SEMIBOLD), TEXT)
            draw_text(src['sub'], NSMakeRect(sx, PAD + 134, SIDE_W, 18), font(12), MUTED)
        if app.zoom_shown():                               # a window always fills the view: no zoom to offer
            draw_text('Stop to change zoom' if app.settings_locked() else 'Zoom',
                      NSMakeRect(sx, PAD + 176, SIDE_W, 16), font(12, MEDIUM), MUTED)

        # grid heading, or why there is no list
        if app.list_error and not app.settings_locked():
            draw_text(app.list_error, NSMakeRect(PAD, GRID_Y - 38, W - 2 * PAD - 240, 32), font(12), RED, lines=2)
        else:
            heading = 'Stop to change screen or window' if app.settings_locked() else 'Pick what the goggles show'
            draw_text(heading, NSMakeRect(PAD, GRID_Y - 29, 400, 18), font(13, SEMIBOLD), MUTED)


class Grid(NSView):
    def isFlipped(self):
        return True


class Tile(NSView):
    """One source in the grid: its picture, its name; an amber ring when it is the chosen one."""

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True

    def mouseDown_(self, _event):
        self.app.select(self.source['key'])

    def drawRect_(self, _rect):
        s, app = self.source, self.app
        chosen = app.selected == s['key']
        box = NSMakeRect(2, 2, TILE_W - 4, TILE_IMG_H - 4)
        path = rounded(box, 10)
        rgb(PANEL_HI if chosen else PANEL).setFill()
        path.fill()
        img = app.image_for(s)
        NSGraphicsContext.saveGraphicsState()
        path.addClip()
        if img is not None:
            size = img.size()
            draw_image(img, fit(size.width, size.height, box.origin.x, box.origin.y, box.size.width, box.size.height))
        else:
            draw_text(s['title'][:1].upper(), NSMakeRect(2, TILE_IMG_H / 2 - 22, TILE_W - 4, 40),
                      font(30, BOLD, True), rgb(MUTED, 0.6), True)
        NSGraphicsContext.restoreGraphicsState()
        if app.settings_locked() and not chosen:
            rgb(BASE, .5).setFill()
            path.fill()
        if chosen:
            rgb(AMBER).setStroke()
            ring = rounded(NSMakeRect(1.5, 1.5, TILE_W - 3, TILE_IMG_H - 3), 10.5)
            ring.setLineWidth_(3)
            ring.stroke()
        draw_text(s['title'], NSMakeRect(4, TILE_IMG_H + 6, TILE_W - 8, 18), font(13, SEMIBOLD),
                  AMBER if chosen else (MUTED if app.settings_locked() else TEXT))
        draw_text(s['sub'], NSMakeRect(4, TILE_IMG_H + 25, TILE_W - 8, 16), font(11), MUTED)


class Button(NSView):
    """Flat button drawn in the app's colours. style: 'primary', 'stop', 'segment', 'quiet'."""

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, _event):
        return True

    def mouseDown_(self, _event):
        if self.enabled:
            self.pressed = True
            self.setNeedsDisplay_(True)

    def mouseUp_(self, event):
        was, self.pressed = self.pressed, False
        self.setNeedsDisplay_(True)
        p = self.convertPoint_fromView_(event.locationInWindow(), None)
        if was and self.enabled and self.mouse_inRect_(p, self.bounds()):
            self.handler()

    def drawRect_(self, _rect):
        b = self.bounds()
        r = 8 if self.style in ('segment', 'quiet') else 12
        path = rounded(NSMakeRect(0.5, 0.5, b.size.width - 1, b.size.height - 1), r)
        ink, weight, size = TEXT, SEMIBOLD, 13
        if not self.enabled:
            rgb(PANEL).setFill()
            path.fill()
            ink = rgb(MUTED, 0.55)
        elif self.style == 'primary':
            rgb(0xE09A12 if self.pressed else AMBER).setFill()
            path.fill()
            ink, weight, size = AMBER_INK, BOLD, 15
        elif self.style == 'stop':
            rgb(0x3A2327 if self.pressed else 0x2A1D22).setFill()
            path.fill()
            rgb(RED).setStroke()
            path.setLineWidth_(1.5)
            path.stroke()
            ink, weight, size = RED, BOLD, 15
        elif self.style == 'segment' and self.selected:
            rgb(AMBER, 0.16).setFill()
            path.fill()
            rgb(AMBER).setStroke()
            path.setLineWidth_(1.5)
            path.stroke()
            ink = AMBER
        else:
            rgb(PANEL_HI if self.pressed else PANEL).setFill()
            path.fill()
        f = font(size, weight)
        line = f.ascender() - f.descender()
        draw_text(self.title, NSMakeRect(4, (b.size.height - line) / 2 - 1, b.size.width - 8, line + 2), f, ink, True)


def make_button(parent, frame, title, style, handler):
    b = Button.alloc().initWithFrame_(NSMakeRect(*frame))
    b.title, b.style, b.handler = title, style, handler
    b.enabled, b.selected, b.pressed = True, False, False
    parent.addSubview_(b)
    return b


# ---- the app ---------------------------------------------------------------------------------------------
class GogglesDelegate(NSObject):
    def applicationDidFinishLaunching_(self, _note):
        self.setup()
        self.window.makeKeyAndOrderFront_(None)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0, self, 'tick:', None, True)
        self.refresh()
        self.check_connected()

    # any quit (Cmd-Q, Dock > Quit, closing the window) cleans up and unfreezes the goggles
    def applicationWillTerminate_(self, _note):
        self.stop_hard()
        shutil.rmtree(self._thumbs, ignore_errors=True)    # it holds a picture of every open window

    def applicationShouldTerminateAfterLastWindowClosed_(self, _app):
        return True

    def applicationShouldHandleReopen_hasVisibleWindows_(self, _app, _flag):
        self.window.makeKeyAndOrderFront_(None)
        return True

    # ---- state ---------------------------------------------------------------------------------------
    @objc.python_method
    def setup(self):
        self.proc = None
        self.zoom = 1.0
        self.sources = build_sources({})
        self.selected = self.sources[0]['key']
        self.list_error = ''
        self.connected = False
        self.live = False
        self.status = ''
        self._ever_started = False
        self._stopping = False
        self._images = {}                  # source key -> (thumb path, mtime, NSImage)
        self._pattern = test_pattern()
        self._pending = None
        self._refreshing = False
        self._ticks = 0
        self._thumbs = tempfile.mkdtemp(prefix='goggles-thumbs-')
        self.tiles = []
        self.build_window()

    @objc.python_method
    def build_window(self):
        mask = 1 | 2 | 4 | (1 << 15)       # titled, closable, miniaturizable, full-size content view
        win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, H), mask, NSBackingStoreBuffered, False)
        win.setTitle_('Goggles')
        win.setTitleVisibility_(1)                         # hidden: the window says it in its own type
        win.setTitlebarAppearsTransparent_(True)
        win.setMovableByWindowBackground_(True)
        win.setAppearance_(NSAppearance.appearanceNamed_('NSAppearanceNameDarkAqua'))
        win.setBackgroundColor_(rgb(BASE))
        win.setReleasedWhenClosed_(False)
        win.center()
        canvas = Canvas.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        canvas.app = self
        win.setContentView_(canvas)
        win.makeFirstResponder_(canvas)
        self.window, self.canvas = win, canvas

        sx = SIDE_X
        seg_w = (SIDE_W - 2 * 10) / 3.0
        self.zoom_buttons = []
        for i, z in enumerate(ZOOMS):
            label = 'Whole' if z == 1.0 else '%g×' % z
            self.zoom_buttons.append(make_button(canvas, (sx + i * (seg_w + 10), PAD + 198, seg_w, 30), label,
                                                 'segment', lambda z=z: self.set_zoom(z)))
        self.main_button = make_button(canvas, (sx, VIEW[1] + VIEW[3] - 46, SIDE_W, 46), 'Start', 'primary',
                                       self.toggle)
        self.refresh_button = make_button(canvas, (W - PAD - 84, GRID_Y - 36, 84, 26), 'Refresh', 'quiet',
                                          self.refresh)
        self.settings_button = make_button(canvas, (W - PAD - 84 - 10 - 120, GRID_Y - 36, 120, 26), 'Open Settings',
                                           'quiet', self.open_settings)

        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(PAD, GRID_Y, W - 2 * PAD, H - GRID_Y - 22))
        scroll.setDrawsBackground_(False)
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        scroll.setBorderType_(0)
        self.grid = Grid.alloc().initWithFrame_(NSMakeRect(0, 0, W - 2 * PAD, 10))
        scroll.setDocumentView_(self.grid)
        canvas.addSubview_(scroll)
        self.scroll = scroll
        self.layout_tiles()
        self.sync()

    @objc.python_method
    def layout_tiles(self):
        for t in self.tiles:
            t.removeFromSuperview()
        self.tiles = []
        cols = 4
        rows = (len(self.sources) + cols - 1) // cols
        self.grid.setFrameSize_((W - 2 * PAD, max(rows * (TILE_H + GAP) - GAP, 10)))
        for i, s in enumerate(self.sources):
            t = Tile.alloc().initWithFrame_(NSMakeRect((i % cols) * (TILE_W + GAP), (i // cols) * (TILE_H + GAP),
                                                       TILE_W, TILE_H))
            t.app, t.source = self, s
            self.grid.addSubview_(t)
            self.tiles.append(t)

    @objc.python_method
    def sync(self):
        """Bring buttons and drawing in line with the state."""
        running = self.streaming()
        locked = self.settings_locked()
        self.main_button.title = 'Stopping…' if self._stopping else ('Stop' if running else 'Start')
        self.main_button.style = 'stop' if running else 'primary'
        self.main_button.enabled = not self._stopping and (running or self.connected)
        self.refresh_button.enabled = not locked
        for b, z in zip(self.zoom_buttons, ZOOMS):
            b.selected = self.zoom == z
            b.enabled = self.zoom_allowed()
            b.setHidden_(not self.zoom_shown())
            b.setToolTip_('Stop the stream to change zoom.' if locked else None)
        for tile in self.tiles:
            tile.setToolTip_('Stop the stream to change its source.' if locked else None)
        self.settings_button.setHidden_('System Settings' not in self.list_error)
        for v in [self.canvas, self.main_button, self.refresh_button, self.settings_button] + self.zoom_buttons + self.tiles:
            v.setNeedsDisplay_(True)

    @objc.python_method
    def streaming(self):
        return self.proc is not None and self.proc.poll() is None

    @objc.python_method
    def settings_locked(self):
        return self.streaming() or self._stopping

    @objc.python_method
    def selected_source(self):
        return next((s for s in self.sources if s['key'] == self.selected), None)

    @objc.python_method
    def zoom_shown(self):
        s = self.selected_source()
        return bool(s) and s['kind'] == 'display'

    @objc.python_method
    def zoom_allowed(self):
        return not self.settings_locked() and self.zoom_shown()

    @objc.python_method
    def status_text(self):
        if self.streaming():
            return self.status or 'Starting…'
        if not self.connected:
            return 'Connect Goggles 3, Goggles 2 or Integra with a data cable, then switch them on.'
        if self.status.startswith('Stopped.'):
            return self.status
        return 'Goggles connected. Pick a screen or window, then Start. Goggles 2 / Integra: open More > DJI Virtual Flight.'

    @objc.python_method
    def image_for(self, source):
        if source['kind'] == 'test':
            return self._pattern
        path = source.get('thumb')
        if not path:
            return None
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        hit = self._images.get(source['key'])
        if hit and hit[0] == path and hit[1] == mtime:
            return hit[2]
        img = NSImage.alloc().initWithContentsOfFile_(path)
        if img is None or not img.isValid():
            return hit[2] if hit else None
        self._images[source['key']] = (path, mtime, img)
        return img

    # ---- actions ---------------------------------------------------------------------------------------
    @objc.python_method
    def select(self, key):
        if self.settings_locked() or key == self.selected:
            return
        self.selected = key
        self.sync()

    @objc.python_method
    def set_zoom(self, z):
        if not self.zoom_allowed() or z == self.zoom:
            return
        self.zoom = z
        self.sync()

    @objc.python_method
    def toggle(self):
        if self.streaming():
            self.stop_hard()
        elif self.connected:
            self.start()
        self.sync()

    @objc.python_method
    def open_settings(self):
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(SETTINGS_URL))

    @objc.python_method
    def command_for(self, source):
        cmd = [PYTHON, LAUNCHER, '--source', 'test' if source['kind'] == 'test' else 'desktop']
        cmd += source['args']
        if source['kind'] == 'display' and self.zoom > 1.0:
            cmd += ['--zoom', str(self.zoom)]
        return cmd

    @objc.python_method
    def start(self):
        source = self.selected_source()
        if source is None or self.settings_locked():
            return
        _log('starting', source['key'], source['title'], 'zoom', self.zoom)
        self._ever_started = True
        self.live, self.status = False, 'Starting…'
        self._spawn(self.command_for(source))

    @objc.python_method
    def _spawn(self, cmd):
        # the streamer's output goes to its own file, so its last lines can be shown if it dies
        with open(STREAM_LOG, 'wb') as out:
            self.proc = subprocess.Popen(cmd, cwd=str(ROOT), start_new_session=True,
                                         stdout=out, stderr=subprocess.STDOUT,
                                         env=dict(os.environ, PYTHONUNBUFFERED='1'))
        threading.Thread(target=self._watch, args=(self.proc,), daemon=True).start()

    @objc.python_method
    def _watch(self, p):
        p.wait()
        self.performSelectorOnMainThread_withObject_waitUntilDone_('streamerDied:', p.pid, False)

    def streamerDied_(self, pid):
        # a streamer we stopped ourselves is no longer self.proc by the time this runs
        if self.proc is None or self.proc.pid != pid:
            return
        if self._stopping:
            self.proc, self.live, self._stopping = None, False, False
            self.status = 'Stopped. Pick a source, then Start. Goggles 2 / Integra: reopen Virtual Flight.'
            self.sync()
            return
        again = self._report_death()
        self.sync()
        if again:
            self.start()
            self.sync()

    @objc.python_method
    def _kill_sender(self):
        p = self.proc
        self._stopping, self.live = False, False
        self.proc = None                                   # first: streamerDied_ must not take it for a crash
        if p and p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                p.wait(timeout=6)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                # Cleanup can outlive the UI's wait budget. Keep ownership of
                # the child: never start a second receiver while it is stopping.
                self.proc, self._stopping = p, True
                self.status = 'Stopping the previous stream…'

    @objc.python_method
    def stop_hard(self):
        # Stop / quit: the launcher cleans up the selected model itself.
        was = self._ever_started
        self._kill_sender()
        self.live = False
        if was:
            self._ever_started = False
            if not self._stopping:
                self.status = 'Stopped. Goggles 2 / Integra: leave Virtual Flight; reopen it before the next Start.'
            _log('stopped (hard)')

    @objc.python_method
    def _alert(self, title, info, buttons):
        a = NSAlert.alloc().init()
        a.setMessageText_(title)
        a.setInformativeText_(info)
        for b in buttons:
            a.addButtonWithTitle_(b)
        return a.runModal() - NSAlertFirstButtonReturn      # 0-based button index

    @objc.python_method
    def _report_death(self):
        """The streamer ended by itself: show why. True = try again."""
        code = self.proc.poll() if self.proc else None
        self.proc, self.live = None, False
        try:
            with open(STREAM_LOG, 'r', errors='replace') as f:
                lines = [ln.rstrip() for ln in f if ln.strip()]
        except OSError:
            lines = []
        _log('streamer ended by itself, exit code', code)
        for ln in lines[-15:]:
            _log('  |', ln)
        title, message = failure_message(lines, code)
        i = self._alert(title, message, ['Try again', 'Close', 'Open log'])
        if i == 2:
            NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(STREAM_LOG))
        return i == 0

    # ---- background work ---------------------------------------------------------------------------------
    def tick_(self, _timer):
        self._ticks += 1
        if self.streaming():
            status = read_status()
            live = status.startswith(('The picture is in', 'Video is being sent'))
            if status != self.status or live != self.live:
                self.status, self.live = status, live
                self.sync()
        if self._ticks % 2 == 0:
            self.check_connected()
        # fresh pictures every 5 s while the app is in front and idle; while streaming the Mac is left alone
        if self._ticks % 5 == 0 and not self.streaming() and NSApplication.sharedApplication().isActive():
            self.refresh()

    @objc.python_method
    def check_connected(self):
        def work():
            try:
                found = goggles_on_usb()
            except Exception:  # noqa: BLE001
                found = False
            self.performSelectorOnMainThread_withObject_waitUntilDone_('setConnected:', found, False)
        threading.Thread(target=work, daemon=True).start()

    def setConnected_(self, found):
        found = bool(found)
        if found != self.connected:
            self.connected = found
            self.sync()

    @objc.python_method
    def refresh(self):
        if self._refreshing or self.settings_locked():
            return
        self._refreshing = True

        def work():
            self._pending = list_targets(thumbs=self._thumbs)
            self.performSelectorOnMainThread_withObject_waitUntilDone_('sourcesLoaded:', None, False)
        threading.Thread(target=work, daemon=True).start()

    def sourcesLoaded_(self, _arg):
        self._refreshing = False
        if self._pending is None:
            return
        sources, err = self._pending
        self._pending = None
        self.apply_sources(sources, err)

    @objc.python_method
    def apply_sources(self, sources, err):
        # A background refresh begun before Start must not replace the active
        # source or its preview while the sender is still using it.
        if self.settings_locked():
            return
        keys = [s['key'] for s in sources]
        changed = [(s['key'], s['title'], s['sub']) for s in sources] != \
            [(s['key'], s['title'], s['sub']) for s in self.sources]
        self.sources, self.list_error = sources, err
        if self.selected not in keys and not self.streaming():
            self.selected = keys[0]
        if changed:
            self.layout_tiles()
        else:
            for t, s in zip(self.tiles, sources):
                t.source = s
        self.sync()


def main():
    global _DELEGATE
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)   # normal app, Dock icon
    _DELEGATE = GogglesDelegate.alloc().init()
    app.setDelegate_(_DELEGATE)
    _log('starting run loop')
    AppHelper.runEventLoop()


if __name__ == '__main__':
    main()
