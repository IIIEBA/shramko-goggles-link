"""Deploy the Eyepiece receiver to a rooted DJI Goggles 3 and stream the PC screen.

Assumes ADB root is already enabled (see goggles_usb.enable()). Ports toolya's
natartos install flow (grom-labs/toolya cli/src/natartos.rs, selinux.rs, AGPL-3.0):
SELinux permissive via devmem, remount /vendor rw, push loader + mods + bridge,
enable mods, inject the loader into dji_glasses, start the bridge, adb forward.

Then runs ../eyepiece-pc/eyepiece_pc.py so the monitor appears in the goggles.

Verified live 2026-11-28 on DJI Goggles 3 fw 01.00.1400: ~100 fps, head tracking.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
# In the dev tree, put the orchestrator and sender dirs on sys.path so the
# imports below (and in-process eyepiece_pc) resolve. Frozen builds find these
# as bundled top-level modules regardless of sys.path.
for _p in (str(HERE), str(REPO / 'eyepiece-pc')):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from _paths import resource_path, bundled_exe  # noqa: E402

DIST = Path(resource_path('goggles-mods/dist'))
SENDER = REPO / 'eyepiece-pc' / 'eyepiece_pc.py'  # dev reference; frozen calls run() in-process

# SELinux selinux_state addresses per kernel build (toolya contract); enforce +1.
SELINUX_ADDRS = ['0x17b6648', '0x17e6888']
EP_PORT = 42420
MODS = ['hook_overlay.so', 'hook_menu.so', 'mod_zuim_eyepiece.so']
BRIDGE_REMOTE = '/vendor/natartos/apps/eyepiece/eyepiece_bridge'


NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# No mDNS discovery: without it adb opens no network socket, so Windows Firewall has nothing to ask about.
ADB_ENV = dict(os.environ, ADB_MDNS='0')


def find_adb(explicit=None):
    cands = [explicit, os.environ.get('SHRAMKO_ADB')]
    if os.name == 'nt':
        cands += [bundled_exe('adb.exe'), r'C:\dev\_tools\platform-tools\adb.exe']
    else:
        cands += [bundled_exe('adb'), '/opt/homebrew/bin/adb', '/usr/local/bin/adb',
                  os.path.expanduser('~/platform-tools/adb'), '/usr/bin/adb']
    cands += ['adb']
    for c in cands:
        if not c:
            continue
        try:
            subprocess.run([c, 'version'], capture_output=True, check=True, env=ADB_ENV, creationflags=NO_WINDOW)
            return c
        except (OSError, subprocess.CalledProcessError):
            continue
    hint = ('install it with Homebrew:  brew install android-platform-tools' if os.name != 'nt'
            else 'install platform-tools')
    raise SystemExit('adb not found; set SHRAMKO_ADB or %s' % hint)


class Adb:
    """adb pinned to the goggles, so a phone with USB debugging on the same PC does not confuse it."""

    def __init__(self, adb, serial=None):
        self.adb = adb
        self.serial = serial

    def _run(self, args, timeout=60, targeted=True):
        cmd = [self.adb] + (['-s', self.serial] if targeted and self.serial else []) + list(args)
        try:
            return subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                  timeout=timeout, env=ADB_ENV, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(cmd, 124, '', 'adb timed out after %d s' % timeout)

    def shell(self, cmd, check=False, timeout=60):
        r = self._run(['shell', cmd], timeout=timeout)
        if check and r.returncode:
            raise RuntimeError('adb shell failed: %s\n%s' % (cmd, r.stderr))
        return (r.stdout or '') + (r.stderr or '')

    def push(self, local, remote):
        # local must be a native Windows path; remote stays literal
        r = self._run(['push', str(local), remote], timeout=120)
        if r.returncode:
            raise RuntimeError('push %s -> %s failed: %s' % (local, remote, r.stderr))

    def forward(self, port):
        r = self._run(['forward', 'tcp:%d' % port, 'tcp:%d' % port])
        if r.returncode:
            raise RuntimeError('adb forward failed: %s' % (r.stderr or r.stdout))

    def devices(self):
        """[(serial, state, description)] as adb sees them now."""
        out = self._run(['devices', '-l'], timeout=30, targeted=False).stdout or ''
        rows = []
        for ln in out.splitlines()[1:]:
            parts = ln.split()
            if len(parts) >= 2:
                rows.append((parts[0], parts[1], ' '.join(parts[2:])))
        return rows

    def find_goggles(self):
        """Serial of the goggles in service mode, or None. Remembers it for the next commands."""
        ready = [(s, d) for s, st, d in self.devices() if st == 'device']
        for s, d in ready:
            low = d.lower()
            if 'zv90' in low or 'e3t' in low or 'dji' in low:
                self.serial = s
                return s
        for s, _d in ready:       # description did not say: ask the device itself
            r = subprocess.run([self.adb, '-s', s, 'shell', 'pidof dji_glasses'], capture_output=True, text=True,
                               env=ADB_ENV, creationflags=NO_WINDOW)
            if (r.stdout or '').strip():
                self.serial = s
                return s
        return None

    def online(self):
        return bool(self.find_goggles())

    def exec_out(self, cmd, timeout=120):
        """Raw bytes of a shell command's output (adb exec-out does no line-ending translation)."""
        full = [self.adb] + (['-s', self.serial] if self.serial else []) + ['exec-out', cmd]
        try:
            return subprocess.run(full, capture_output=True, timeout=timeout, env=ADB_ENV,
                                  creationflags=NO_WINDOW).stdout or b''
        except subprocess.TimeoutExpired:
            return b''

    def kill_server(self):
        self._run(['kill-server'], timeout=20, targeted=False)


def _selinux_is_permissive(adb):
    out = adb.shell('getenforce 2>/dev/null; cat /sys/fs/selinux/enforce 2>/dev/null')
    return 'permissive' in out.lower() or out.strip().endswith('0')


def find_selinux_state(adb):
    """Physical address of the kernel's selinux_state, found by its shape. None unless exactly one fits.

    For firmware whose address is not in SELINUX_ADDRS. Read-only: the kernel data area named in
    /proc/iomem is copied out and searched for the one place that looks like
        bool disabled=0, enforcing, checkreqprot, initialized=1, policycap[...], (padding), *avc, *ss
    with two distinct kernel pointers. On fw 01.00.1400 this finds 0x17b6648 and nothing else
    (checked 2026-11-29), the same address the table has.
    """
    import re
    import struct
    m = re.search(r'([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:\s*Kernel data', adb.shell('cat /proc/iomem'))
    if m:
        start = int(m.group(1), 16) & ~0xFFF
        end = (int(m.group(2), 16) + 0x1000) & ~0xFFF
    else:
        # While SELinux is still enforcing /proc/iomem is not readable (seen live 2026-11-29), so
        # take the low memory where this chip's kernel image sits. The read may stop early at a
        # reserved area; what was read before that is still searched.
        start, end = 0x00080000, 0x02000000
    if not 0 < end - start <= (64 << 20) or start == 0:
        return None
    data = adb.exec_out('busybox dd if=/dev/mem bs=4096 skip=%d count=%d 2>/dev/null'
                        % (start // 4096, (end - start) // 4096))
    if len(data) < (4 << 20):
        return None

    def kernel_pointer(v):
        return (v >> 48) == 0xFFFF and (v & 7) == 0 and v < 0xFFFFFFFFFFFFF000

    found = []
    for off in range(0, len(data) - 64, 4):
        b = data[off:off + 4]
        if b[0] != 0 or b[1] != 1 or b[2] not in (0, 1) or b[3] != 1:      # enforcing=1, initialized=1
            continue
        for ncap in range(4, 13):
            if any(c not in (0, 1) for c in data[off + 4:off + 4 + ncap]):
                break
            p = (off + 4 + ncap + 7) & ~7
            if any(data[off + 4 + ncap:p]):
                continue
            avc, ss = struct.unpack_from('<QQ', data, p)
            if kernel_pointer(avc) and kernel_pointer(ss) and avc != ss:
                found.append(start + off)
                break
    return found[0] if len(found) == 1 else None


def selinux_permissive(adb, wait_s=30.0, log=print):
    """Clear selinux_state.enforcing through /dev/mem, then wait until the kernel sees it.

    The write goes through an uncached /dev/mem mapping while the kernel reads its own cached copy,
    so getenforce can still say Enforcing right after a successful write. Seen live 2026-11-29 on a
    freshly booted Goggles 3: the old one-shot check failed although the byte was already 0, and the
    goggles reported Permissive minutes later. So: check first, write once, then poll, touching a
    few MB of memory between polls so the stale cache line gets evicted.

    The address comes from the table of known firmware builds; when none of them holds the
    expected bytes (another firmware), it is located by find_selinux_state().
    """
    if _selinux_is_permissive(adb):
        return True
    hit = ''
    if not os.environ.get('SHRAMKO_SELINUX_SCAN'):
        addrs = ' '.join(SELINUX_ADDRS)
        hit = adb.shell('for A in %s; do V=$(busybox devmem $A 32 2>/dev/null) || continue; '
                        'case "$V" in 0x01000100|0x01000000) '
                        'busybox devmem $(printf 0x%%X $((A+1))) 8 0x00; echo HIT $A; break;; esac; done' % addrs)
    if 'HIT' not in hit:
        addr = find_selinux_state(adb)
        if addr is None:
            log('      no known SELinux address fits this firmware and the search found no single match')
            return False
        log('      SELinux state located by search at 0x%X' % addr)
        adb.shell('busybox devmem 0x%X 8 0x00' % (addr + 1))
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if _selinux_is_permissive(adb):
            log('      permissive after %.1f s' % (time.time() - t0))
            return True
        adb.shell('busybox dd if=/dev/zero of=/dev/null bs=4M count=8 2>/dev/null')
        time.sleep(0.5)
    return False


PUSHED = ['natartos_loader.so'] + MODS + ['eyepiece_bridge', 'inject.sh']


def verify_dist(dist=None):
    """Check every file that goes into the goggles against SHA256SUMS.txt. Raises SystemExit.

    These files run as root inside the goggles, so nothing is pushed unless each one is listed
    in the manifest and matches it byte for byte. This catches a damaged download, a half-updated
    checkout or one swapped file; it cannot catch someone who replaced the manifest as well.
    """
    import hashlib
    dist = Path(dist or DIST)
    manifest = dist / 'SHA256SUMS.txt'
    try:
        lines = manifest.read_text(encoding='utf-8').splitlines()
    except OSError as e:
        raise SystemExit('the receiver files cannot be checked: %s is not readable (%s)' % (manifest, e))
    want = {}
    for ln in lines:
        parts = ln.split()
        if len(parts) == 2 and len(parts[0]) == 64:
            want[parts[1].lstrip('*')] = parts[0].lower()
    for name in PUSHED:
        if name not in want:
            raise SystemExit('the receiver file %s is not listed in SHA256SUMS.txt - nothing was sent '
                             'to the goggles' % name)
        try:
            got = hashlib.sha256((dist / name).read_bytes()).hexdigest()
        except OSError as e:
            raise SystemExit('the receiver file %s is missing or unreadable (%s)' % (name, e))
        if got != want[name]:
            raise SystemExit('the receiver file %s does not match SHA256SUMS.txt (it is damaged or was '
                             'changed) - nothing was sent to the goggles' % name)


def already_deployed(adb):
    """True if the receiver bridge is already listening in the goggles, so the slow 6-step
    deploy can be skipped and streaming can start again in a second or two."""
    try:
        if not adb.online():
            return False
        return '0100007F:A5B4' in (adb.shell('cat /proc/net/tcp 2>/dev/null') or '')  # 127.0.0.1:42420
    except Exception:  # noqa: BLE001
        return False


def restore_goggles(adb, log=print):
    """Tell the goggles' overlay to drop our frames and repaint their normal view.

    The overlay watches for /data/local/tmp/fb_stop; touching it makes it clean up and restart
    dji_glasses, so the goggles return to normal without a reboot. Without this they hold the
    last streamed frame, frozen - which also matters for the OLED panels.
    """
    try:
        adb.shell('touch /data/local/tmp/fb_stop')
        log('goggles returned to their normal view')
    except Exception as e:  # noqa: BLE001
        log('could not restore the goggles (%s); power them off and on to clear a frozen frame' % e)


def deploy(adb, log=print):
    verify_dist()
    log('      receiver files match SHA256SUMS.txt')
    log('[1/6] SELinux permissive...')
    if not selinux_permissive(adb, log=log):
        raise SystemExit('this goggles firmware is not supported yet (its protection could not be '
                         'switched to permissive)')
    log('[2/6] remount /vendor rw + dirs...')
    adb.shell('mount -o remount,rw /vendor')
    adb.shell('mkdir -p /vendor/natartos/mods /vendor/natartos/enabled '
              '/vendor/natartos/apps/eyepiece /data/local/tmp; chmod 777 /data/local/tmp')
    log('[3/6] push loader + mods + bridge + inject...')
    adb.push(DIST / 'natartos_loader.so', '/vendor/natartos/natartos_loader.so')
    for m in MODS:
        adb.push(DIST / m, '/vendor/natartos/mods/' + m)
    adb.push(DIST / 'eyepiece_bridge', BRIDGE_REMOTE)
    adb.push(DIST / 'inject.sh', '/vendor/natartos/inject.sh')
    adb.shell('chmod 644 /vendor/natartos/natartos_loader.so /vendor/natartos/mods/*.so; '
              'chmod 755 %s /vendor/natartos/inject.sh' % BRIDGE_REMOTE)
    log('[4/6] enable mods...')
    adb.shell('for m in %s; do touch /vendor/natartos/enabled/$m; done; sync' % ' '.join(MODS))
    log('[5/6] inject loader into dji_glasses...')
    adb.shell('busybox pkill -9 eyepiece_bridge 2>/dev/null; '
              'rm -f /data/local/tmp/natartos_inject.log /data/local/tmp/fb_stop /data/local/tmp/fb_override; '
              'setsid sh /vendor/natartos/inject.sh </dev/null >/dev/null 2>&1 &')
    for _ in range(12):
        time.sleep(1)
        env = adb.shell('P=$(pidof dji_glasses); tr "\\0" "\\n" < /proc/$P/environ 2>/dev/null | grep LD_PRELOAD')
        if 'natartos_loader.so' in env:
            log('      dji_glasses up with loader')
            break
    else:
        raise SystemExit('dji_glasses did not come up with the loader')
    log('[6/6] start bridge + forward...')
    adb.shell('rm -f /data/local/tmp/eyepiece.lock /data/local/tmp/eyepiece.log; '
              'setsid sh -c "exec %s -l /data/local/tmp/eyepiece.log" </dev/null >/dev/null 2>&1 &' % BRIDGE_REMOTE)
    time.sleep(3)
    listening = '0100007F:A5B4' in adb.shell('cat /proc/net/tcp')
    if not listening:
        raise SystemExit('bridge not listening on %d; see adb shell cat /data/local/tmp/eyepiece.log' % EP_PORT)
    adb.forward(EP_PORT)
    log('      bridge listening on %d, port forwarded' % EP_PORT)


def main():
    p = argparse.ArgumentParser(description='Deploy Eyepiece to Goggles 3 and stream the PC screen.')
    p.add_argument('--adb')
    p.add_argument('--no-stream', action='store_true', help='deploy only, do not start the sender')
    p.add_argument('--source', choices=('desktop', 'test'), default='desktop')
    p.add_argument('--keyframe-seconds', type=int, default=1)
    args, rest = p.parse_known_args()

    adb = Adb(find_adb(args.adb))
    if not adb.online():
        raise SystemExit('no adb device. Enable ADB first: python goggles_usb.py then enable().')
    deploy(adb)
    if args.no_stream:
        print('Deployed. Start the stream with: python eyepiece-pc/eyepiece_pc.py', flush=True)
        return
    print('Streaming the desktop to the goggles (Ctrl+C to stop)...', flush=True)
    # In-process so this works both from the dev tree and a frozen build (no
    # python/sys.executable script to relaunch when frozen).
    import eyepiece_pc
    eyepiece_pc.main(['--source', args.source, '--keyframe-seconds', str(args.keyframe_seconds),
                      '--headtrack', *rest])


if __name__ == '__main__':
    main()
