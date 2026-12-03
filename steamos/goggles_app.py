#!/usr/bin/env python3
"""Goggles: dialog-driven app for SteamOS / Linux, the fallback of steamos/goggles_gui.py when PySide6 is missing.

A few zenity dialogs: it checks for the goggles, starts / stops the stream of this screen into them,
and shows the streamer's last lines when it ends by itself. The real work is done by
steamos/goggles_link_steamos.py in its own process. Works in Desktop Mode and, added to Steam as a
non-Steam game, in Game Mode.

Run: steamos/goggles.sh (what the desktop entry starts), or python3 steamos/goggles_app.py.
Needs only the system's python3 and zenity; the streamer runs in .venv (steamos/setup.sh).

Part of Shramko Goggles Link (AGPL-3.0-or-later).
"""
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import goggles_link_steamos as launcher  # noqa: E402

PYTHON = str(ROOT / '.venv' / 'bin' / 'python')
LAUNCHER = str(ROOT / 'steamos' / 'goggles_link_steamos.py')
STREAM_LOG = '/tmp/goggles-stream.log'      # what the streamer printed in its last run
TITLE = 'Shramko Goggles Link'
ZOOMS = {1.0: 1.5, 1.5: 2.0, 2.0: 1.0}
ZOOM_LABELS = {1.0: 'whole screen', 1.5: '1.5x', 2.0: '2x'}
DIED = 'died'


def _log(*a):
    print('[goggles]', *a, flush=True)


def death_hint(lines):
    """One more paragraph for the 'Streaming stopped' dialog when the cause is a known one."""
    text = '\n'.join(lines)
    if 'adb not found' in text or 'ffmpeg not found' in text or 'No module named' in text:
        return 'The setup is not complete. Run once in a terminal (Desktop Mode):  bash steamos/setup.sh'
    if 'not allowed to open them' in text:
        return ''                                   # the launcher's own message already says what to do
    if 'could not get a picture' in text or 'none worked on this PC' in text:
        if 'kmsgrab' in text and ('not permitted' in text or 'ermission' in text or 'CAP_SYS_ADMIN' in text):
            return ('Reading the screen was not allowed. Run once in a terminal (Desktop Mode):  '
                    'bash steamos/setup.sh   (it prepares a copy of ffmpeg that may read the screen).')
        return 'No way to read the screen worked on this PC; the lines above say why for each one.'
    return ''


class App:
    def __init__(self, zenity=None, popen=subprocess.Popen, connected=None, stream_log=STREAM_LOG,
                 restore=None, poll_s=0.2):
        self.zenity = zenity or shutil.which('zenity') or 'zenity'
        self.popen = popen
        self.connected = connected or (lambda: bool(launcher.dji_usb_nodes()))
        self.stream_log = stream_log
        self.restore = restore or self._restore_goggles
        self.poll_s = poll_s
        self.proc = None
        self.zoom = 1.0
        self.ever_started = False

    # ---- dialogs ---------------------------------------------------------
    def _dialog_cmd(self, title, text, buttons, kind='--question'):
        """zenity dialog with 1-3 buttons: the first is the default (OK), the last is Cancel (also
        what closing the window means), a middle one is an extra button."""
        cmd = [self.zenity, kind, '--title', TITLE, '--no-markup', '--width', '560',
               '--text', '%s\n\n%s' % (title, text), '--ok-label', buttons[0]]
        if kind == '--question':
            cmd += ['--cancel-label', buttons[-1]]
            extra = buttons[1:-1]
        else:
            extra = buttons[1:]
        for b in extra:
            cmd += ['--extra-button', b]
        return cmd

    @staticmethod
    def _answer(buttons, returncode, out):
        """Index of the pressed button. zenity: 0 = OK; an extra button prints its label and exits 1;
        Cancel / window closed exits 1 with no output."""
        out = (out or '').strip()
        if returncode == 0:
            return 0
        if out in buttons:
            return buttons.index(out)
        return len(buttons) - 1

    def ask(self, title, text, buttons):
        r = subprocess.run(self._dialog_cmd(title, text, buttons), capture_output=True, text=True)
        return self._answer(buttons, r.returncode, r.stdout)

    def ask_while_streaming(self, title, text, buttons):
        """Like ask(), but returns DIED as soon as the streamer ends by itself (the dialog is closed)."""
        dlg = subprocess.Popen(self._dialog_cmd(title, text, buttons), stdout=subprocess.PIPE, text=True)
        while dlg.poll() is None:
            if self.proc is None or self.proc.poll() is not None:
                dlg.terminate()
                dlg.wait()
                return DIED
            time.sleep(self.poll_s)
        return self._answer(buttons, dlg.returncode, dlg.stdout.read())

    # ---- the streamer ----------------------------------------------------
    def start(self, source):
        if self.proc and self.proc.poll() is None:
            return
        cmd = [PYTHON, LAUNCHER, '--source', source, '--no-restore']
        if self.zoom > 1.0:
            cmd += ['--zoom', str(self.zoom)]
        _log('starting', source, 'zoom', self.zoom)
        self.ever_started = True
        # the streamer's output goes to its own file, so its last lines can be shown if it dies
        with open(self.stream_log, 'wb') as out:
            self.proc = self.popen(cmd, cwd=str(ROOT), start_new_session=True, stdout=out,
                                   stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONUNBUFFERED='1'))

    def kill_sender(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                p.wait(timeout=6)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
        self.proc = None

    def stop_hard(self):
        """Stop / quit: also make the goggles repaint their normal view."""
        self.kill_sender()
        if self.ever_started:
            self.restore()
        _log('stopped')

    @staticmethod
    def _restore_goggles():
        env = launcher.prepare_env(dict(os.environ))
        adb = env.get('SHRAMKO_ADB') or shutil.which('adb')
        if not adb:
            return
        try:
            subprocess.run([adb, 'shell', 'touch /data/local/tmp/fb_stop'], timeout=8, capture_output=True,
                           env=env)
        except Exception:  # noqa: BLE001
            pass

    def report_death(self):
        """The streamer ended by itself: show why. True = try again, False = back to the menu."""
        code = self.proc.poll() if self.proc else None
        self.proc = None
        try:
            with open(self.stream_log, 'r', errors='replace') as f:
                lines = [ln.rstrip() for ln in f if ln.strip()]
        except OSError:
            lines = []
        _log('streamer ended by itself, exit code', code)
        for ln in lines[-15:]:
            _log('  |', ln)
        tail = '\n'.join(ln.strip()[:200] for ln in lines[-6:]) or '(the streamer printed nothing)'
        hint = death_hint(lines)
        text = ('The streamer ended by itself (exit code %s). Its last lines:\n\n%s%s\n\nFull output: %s'
                % (code, tail, '\n\n' + hint if hint else '', self.stream_log))
        return self.ask('Streaming stopped', text, ['Try again', 'Back']) == 0

    # ---- the flow --------------------------------------------------------
    def run(self):
        try:
            self._flow()
        finally:
            self.stop_hard()

    def _flow(self):
        while True:
            if not self.connected():
                if self.ask('No goggles detected',
                            'Plug the goggles into this PC with a data cable and power them on, '
                            'then choose "Check again".', ['Check again', 'Quit']) == 0:
                    continue
                return
            i = self.ask('Goggles connected', 'Ready to stream. What would you like to send to the goggles?',
                         ['My screen', 'Test pattern', 'Quit'])
            if i == 2:
                return
            source = 'desktop' if i == 0 else 'test'
            what = 'this screen' if source == 'desktop' else 'the test pattern'
            self.start(source)
            while True:
                j = self.ask_while_streaming(
                    'Streaming to goggles',
                    'Sending %s to the goggles. The first start takes about 10 seconds.\n'
                    'Goggles 2 / Integra: open More > DJI Virtual Flight.\n\n'
                    'Zoom: %s\n\nChoose Stop when you are done.' % (what, ZOOM_LABELS[self.zoom]),
                    ['Restart', 'Zoom', 'Stop'])     # closing the dialog means Stop
                if j == DIED:
                    if self.report_death():
                        self.start(source)
                        continue
                    break
                if j == 1:                      # next zoom step, restart the stream (fast: stays deployed)
                    self.zoom = ZOOMS[self.zoom]
                    self.kill_sender()
                    self.start(source)
                    continue
                if j == 0:                      # restart, e.g. after a glitch
                    self.kill_sender()
                    self.start(source)
                    continue
                break                           # Stop
            self.stop_hard()
            self.ever_started = False


def main():
    launcher.prepare_env()
    app = App()
    if not shutil.which(app.zenity):
        raise SystemExit('zenity not found: the dialogs need it (SteamOS has it). '
                         'Without it use: .venv/bin/python steamos/goggles_link_steamos.py')
    # closing the app any way (Steam's Exit game sends SIGTERM) stops the stream and frees the goggles
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(0))
    app.run()


if __name__ == '__main__':
    main()
