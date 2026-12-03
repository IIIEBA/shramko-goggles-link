"""SteamOS / Linux port: ffmpeg commands for kmsgrab, x11grab and VAAPI, the launcher's checks and the
dialog app's flow. No goggles, no ffmpeg, no zenity: commands are only built, dialogs are faked.
"""
import stat
import subprocess
import sys
import time
from pathlib import Path

import eyepiece_pc as ep_pc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'steamos'))
import goggles_app  # noqa: E402
import goggles_link_steamos as launcher  # noqa: E402


def _vf(cmd):
    return cmd[cmd.index('-vf') + 1]


def _cmd(**kw):
    return ep_pc.encoder_command('ffmpeg', kw.pop('source', 'desktop'), 100, 40, 0, 1, **kw)


# ---- ffmpeg commands ------------------------------------------------------------------------------
def test_kmsgrab_vaapi_scales_on_the_card_and_uploads_1080p():
    cmd = _cmd(encoder='h264_vaapi', capture='kmsgrab')
    assert cmd[cmd.index('-f') + 1] == 'kmsgrab'
    assert cmd[cmd.index('-framerate') + 1] == '100'
    assert '-init_hw_device' in cmd and cmd[cmd.index('-filter_hw_device') + 1] == 'va'
    assert cmd.index('-init_hw_device') < cmd.index('-i')
    vf = _vf(cmd)
    assert vf.startswith('hwmap=derive_device=vaapi,scale_vaapi=w=1920:h=1080:format=nv12')
    assert 'hwdownload,format=nv12,crop=min(iw\\,1920):min(ih\\,1080),pad=1920:1080:' in vf
    assert vf.endswith(',hwupload')
    assert cmd[-2:] == ['h264', 'pipe:1']


def test_kmsgrab_zoom_scales_larger_and_cuts_the_centre():
    vf = _vf(_cmd(encoder='h264_vaapi', capture='kmsgrab', zoom=1.5))
    assert 'scale_vaapi=w=2880:h=1620:' in vf
    assert 'crop=min(iw\\,1920):min(ih\\,1080)' in vf


def test_kmsgrab_with_x264_needs_no_upload_and_no_filter_device():
    cmd = _cmd(encoder='libx264', capture='kmsgrab')
    assert '-init_hw_device' not in cmd
    assert 'hwupload' not in _vf(cmd)
    assert _vf(cmd).endswith('pad=1920:1080:(ow-iw)/2:(oh-ih)/2')


def test_x11grab_uses_display_and_the_common_fit(monkeypatch):
    monkeypatch.setenv('DISPLAY', ':7')
    cmd = _cmd(encoder='libx264', capture='x11grab')
    assert cmd[cmd.index('-f') + 1] == 'x11grab'
    assert cmd[cmd.index('-i') + 1] == ':7'
    assert _vf(cmd).startswith('scale=1920:1080:force_original_aspect_ratio=decrease')
    assert _vf(_cmd(encoder='h264_vaapi', capture='x11grab')).endswith('format=nv12,hwupload')


def test_test_pattern_with_vaapi_is_uploaded():
    assert _vf(_cmd(source='test', encoder='h264_vaapi', capture='test')) == 'format=nv12,hwupload'


def test_vaapi_encoder_meets_the_decoder_rules():
    a = ep_pc._encoder_args('h264_vaapi', 100, 40, 1)
    assert a[a.index('-bf') + 1] == '0' and a[a.index('-refs') + 1] == '1'
    assert a[a.index('-rc_mode') + 1] == 'CBR'
    assert a[a.index('-bsf:v') + 1] == 'h264_metadata=aud=insert'
    assert a[a.index('-g') + 1] == '100' and a[a.index('-idr_interval') + 1] == '0'


def test_linux_lists_are_known_to_the_command_line():
    for name in ('h264_vaapi', 'libx264'):
        assert name in ep_pc.ALL_ENCODERS and name in ep_pc.ENCODER_NAMES
    assert {'kmsgrab', 'x11grab'} <= set(ep_pc.ALL_CAPTURES)


def test_drm_card_takes_the_card_with_a_connected_output(tmp_path):
    for name, status in (('card0-HDMI-A-1', 'disconnected'), ('card1-DP-1', 'connected')):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'status').write_text(status + '\n')
    (tmp_path / 'card1' / 'device' / 'drm' / 'renderD129').mkdir(parents=True)
    assert ep_pc.drm_card(env={}, sysfs=str(tmp_path)) == ('/dev/dri/card1', '/dev/dri/renderD129')
    assert ep_pc.drm_card(env={'SHRAMKO_DRM_CARD': '/dev/dri/card3'}, sysfs=str(tmp_path)) == \
        ('/dev/dri/card3', '/dev/dri/renderD128')
    assert ep_pc.drm_card(env={}, sysfs=str(tmp_path / 'none')) == ('/dev/dri/card0', '/dev/dri/renderD128')


# ---- launcher --------------------------------------------------------------------------------------
def test_prepare_env_picks_up_setup_tools_and_drops_steam_runtime(tmp_path):
    (tmp_path / 'platform-tools').mkdir()
    (tmp_path / 'platform-tools' / 'adb').write_text('')
    kms = tmp_path / 'ffmpeg-kms'
    kms.write_text('')
    env = {'LD_PRELOAD': 'overlay.so', 'LD_LIBRARY_PATH': '/steam-runtime', 'HOME': '/h'}
    launcher.prepare_env(env, root=tmp_path, kms_ffmpeg=kms)
    assert env == {'HOME': '/h', 'SHRAMKO_ADB': str(tmp_path / 'platform-tools' / 'adb'),
                   'SHRAMKO_FFMPEG': str(kms)}
    own = {'SHRAMKO_ADB': '/my/adb', 'SHRAMKO_FFMPEG': '/my/ffmpeg'}
    assert launcher.prepare_env(dict(own), root=tmp_path, kms_ffmpeg=kms) == own
    assert launcher.prepare_env({}, root=tmp_path / 'empty', kms_ffmpeg=tmp_path / 'no') == {}


def test_dji_nodes_come_from_sysfs_and_access_is_checked(tmp_path):
    for name, vid, bus, dev in (('1-2', '2ca3', 1, 7), ('1-3', '046d', 1, 8), ('usb1', '1d6b', 1, 1)):
        d = tmp_path / name
        d.mkdir()
        (d / 'idVendor').write_text(vid + '\n')
        (d / 'busnum').write_text('%d\n' % bus)
        (d / 'devnum').write_text('%d\n' % dev)
    (tmp_path / '1-2:1.0').mkdir()                      # interface entry: no idVendor
    nodes = launcher.dji_usb_nodes(sysfs=str(tmp_path), dev_root='/dev/bus/usb')
    assert nodes == ['/dev/bus/usb/001/007']
    assert launcher.no_access(nodes, access=lambda p, m: False) == nodes
    assert launcher.no_access(nodes, access=lambda p, m: True) == []
    assert launcher.dji_usb_nodes(sysfs=str(tmp_path / 'missing')) == []


# ---- dialog app -------------------------------------------------------------------------------------
def test_zenity_answers_map_to_buttons():
    b = ['Restart', 'Zoom', 'Stop']
    assert goggles_app.App._answer(b, 0, '') == 0
    assert goggles_app.App._answer(b, 1, 'Zoom\n') == 1
    assert goggles_app.App._answer(b, 1, '') == 2          # Cancel or window closed
    cmd = goggles_app.App(zenity='zenity')._dialog_cmd('T', 'text', b)
    assert cmd[cmd.index('--ok-label') + 1] == 'Restart'
    assert cmd[cmd.index('--cancel-label') + 1] == 'Stop'
    assert cmd[cmd.index('--extra-button') + 1] == 'Zoom'


def _fake_zenity(tmp_path, body):
    z = tmp_path / 'zenity'
    z.write_text('#!/bin/sh\n' + body + '\n')
    z.chmod(z.stat().st_mode | stat.S_IEXEC)
    return str(z)


def _app(tmp_path, zenity_body='sleep 30', **kw):
    kw.setdefault('restore', lambda: None)
    return goggles_app.App(zenity=_fake_zenity(tmp_path, zenity_body), stream_log=str(tmp_path / 'stream.log'),
                           poll_s=0.02, **kw)


def test_streaming_dialog_closes_when_the_streamer_dies(tmp_path):
    app = _app(tmp_path)
    app.proc = subprocess.Popen(['sh', '-c', 'sleep 0.3; exit 3'])
    t0 = time.monotonic()
    assert app.ask_while_streaming('Streaming', 'x', ['Restart', 'Zoom', 'Stop']) == goggles_app.DIED
    assert time.monotonic() - t0 < 5
    assert app.proc.poll() == 3


def test_streaming_dialog_returns_the_button_while_the_streamer_lives(tmp_path):
    app = _app(tmp_path, zenity_body='echo Zoom; exit 1')
    app.proc = subprocess.Popen(['sleep', '30'], start_new_session=True)   # kill_sender signals the group
    try:
        assert app.ask_while_streaming('Streaming', 'x', ['Restart', 'Zoom', 'Stop']) == 1
    finally:
        app.kill_sender()
    assert app.proc is None


def test_death_report_shows_the_last_lines_and_a_hint(tmp_path):
    app = _app(tmp_path)
    Path(app.stream_log).write_text('Streaming to the goggles\nadb not found; set SHRAMKO_ADB or install platform-tools\n')
    app.proc = subprocess.Popen(['sh', '-c', 'exit 1'])
    app.proc.wait()
    seen = {}
    app.ask = lambda title, text, buttons: seen.update(title=title, text=text, buttons=buttons) or 1
    assert app.report_death() is False
    assert app.proc is None
    assert seen['title'] == 'Streaming stopped' and seen['buttons'] == ['Try again', 'Back']
    assert 'exit code 1' in seen['text'] and 'adb not found' in seen['text']
    assert 'bash steamos/setup.sh' in seen['text']


def test_death_hints():
    assert 'setup.sh' in goggles_app.death_hint(["ModuleNotFoundError: No module named 'usb'"])
    kms = ['  try kmsgrab  + h264_vaapi: no (Failed to get plane resources: Operation not permitted)',
           'could not get a picture into the goggles with any encoder (tried: none worked on this PC)']
    assert 'may read the screen' in goggles_app.death_hint(kms)
    assert goggles_app.death_hint(['the goggles stopped answering (connection closed)']) == ''


def test_flow_start_zoom_stop_then_quit(tmp_path):
    started, restored = [], []

    class P:
        def poll(self):
            return None

    def popen(cmd, **kw):
        started.append(cmd)
        return P()

    app = _app(tmp_path, popen=popen, connected=lambda: True, restore=lambda: restored.append(1))
    app.kill_sender = lambda: setattr(app, 'proc', None)      # never signal the fake process
    menu = iter([0, 2])                                       # My screen, then Quit
    stream = iter([1, 2])                                     # Zoom, then Stop
    app.ask = lambda *a: next(menu)
    app.ask_while_streaming = lambda *a: next(stream)
    app.run()
    assert [c[c.index('--source') + 1] for c in started] == ['desktop', 'desktop']
    assert '--zoom' not in started[0] and started[1][-2:] == ['--zoom', '1.5']
    assert all('--no-restore' in c for c in started)
    assert restored == [1]                                    # once on Stop; Quit after it owes nothing


def test_flow_without_goggles_quits_without_starting(tmp_path):
    started = []
    app = _app(tmp_path, popen=lambda *a, **k: started.append(a), connected=lambda: False)
    answers = iter([0, 1])                                    # Check again, then Quit
    app.ask = lambda *a: next(answers)
    restored = []
    app.restore = lambda: restored.append(1)
    app.run()
    assert started == [] and restored == []


# ---- the window's model (steamos/goggles_gui.py): no Qt needed -------------------------------------
def _gui():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'steamos'))
    import goggles_gui
    return goggles_gui


class _Proc:
    pid = 99999999

    def __init__(self):
        self.code = None

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        return self.code


def _model(tmp_path, nodes=('/dev/bus/usb/001/004',), denied=()):
    g = _gui()
    started = []

    def popen(cmd, **_kw):
        started.append(cmd)
        return _Proc()
    m = g.Model(popen=popen, usb_nodes=lambda: list(nodes), access=lambda n: list(denied),
                stream_log=str(tmp_path / 'stream.log'))
    m.tick()
    return g, m, started


def test_gui_focus_moves_like_a_dpad(tmp_path):
    _g, m, _ = _model(tmp_path)
    assert m.focus == 'main'
    m.move(0, 1)
    assert m.focus == 'quit'
    m.move(0, -1)
    m.move(0, -1)
    assert m.focus == 'zoom1.5'                       # the one straight above Start
    m.move(-1, 0)
    m.move(-1, 0)
    assert m.focus == 'test'
    m.move(-1, 0)
    assert m.focus == 'desktop'
    m.move(-1, 0)
    assert m.focus == 'desktop'                       # nothing further left: stays
    m.activate('test')
    assert 'zoom1.5' not in m.items()                 # zoom is for the screen only


def test_gui_start_stop_and_command(tmp_path):
    g, m, started = _model(tmp_path)
    m.activate('zoom1.5')
    m.activate('main')
    assert started == [[g.PYTHON, g.LAUNCHER, '--source', 'desktop', '--zoom', '1.5']]
    assert m.streaming() and m.items() == ['main', 'quit'] and m.main_label() == 'Stop'
    (tmp_path / 'stream.log').write_text('MODEL: DJI Goggles 2 | path=bridge\n')
    m.tick()
    assert 'Open More > DJI Virtual Flight' in m.status_text()
    m.back()                                          # B stops
    assert m.stopping and m.main_label() == 'Stopping…'
    m.proc.code = 0
    m.tick()
    assert not m.streaming() and m.failure is None and m.status_text().startswith('Stopped.')


def test_gui_streamer_that_ends_by_itself_opens_the_panel(tmp_path):
    _g, m, started = _model(tmp_path)
    m.activate('main')
    (tmp_path / 'stream.log').write_text('Goggles not found on USB.\n')
    m.proc.code = 1
    m.tick()
    assert m.failure[0] == 'Check the goggles connection' and m.items() == ['again', 'close']
    assert m.focus == 'again'
    m.activate()
    assert len(started) == 2 and m.failure is None


def test_gui_status_without_goggles_and_without_access(tmp_path):
    _g, m, _ = _model(tmp_path, nodes=())
    assert m.status_text().startswith('Connect Goggles 3, Goggles 2 or Integra')
    _g, m, _ = _model(tmp_path, denied=('/dev/bus/usb/001/004',))
    assert 'steamos/setup.sh' in m.status_text()


def test_gui_controller_events():
    g = _gui()
    pad = g.Pad()
    ev = g.JS_EVENT.pack
    data = (ev(0, 1, g.JS_BUTTON | g.JS_INIT, 0) +     # the state at open: not a press
            ev(0, 32767, g.JS_AXIS, 6) + ev(0, 32767, g.JS_AXIS, 6) + ev(0, 0, g.JS_AXIS, 6) +
            ev(0, -32767, g.JS_AXIS, 7) + ev(0, 1, g.JS_BUTTON, 0) + ev(0, 0, g.JS_BUTTON, 0) +
            ev(0, 1, g.JS_BUTTON, 1))
    assert pad.feed(data) == ['right', 'up', 'a', 'b']
