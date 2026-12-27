"""Local, read-only diagnostics. Only the allowlisted support snapshot can leave the viewer."""
import os
from pathlib import Path
import re
import secrets
import selectors
import shutil
import subprocess
from threading import Event
import time

from w2_art import BLUE, CARD, INK, MINT, SOFT, dial
from w2_registry import CAPABILITIES
from w2_services import durable_home, save


def firmware(base=Path('/lib/firmware')):
    root = base / 'mediatek/mt6580'
    groups = [
        ('BHA250', [base / 'bosch/bha250.fw']),
        ('Radio patches', [root / f'ROMv2_lm_patch_1_{i}_hdr.bin' for i in (0, 1)]),
        ('Wi-Fi', [root / 'WIFI_RAM_CODE_6580']),
        ('FM', [root / f'mt6580_fm_v1_{i}.bin' for i in ('patch', 'coeff')]),
        ('Sleep', [root / f'pcm_{i}.bin' for i in ('suspend', 'sodi', 'deepidle')]),
    ]
    for label, paths in groups:
        try:
            for path in paths:
                path.stat()
            status = 'Present' if all(p.is_file() for p in paths) else 'Missing'
        except FileNotFoundError:
            status = 'Missing'
        except OSError:
            status = 'Unknown'
        yield label, status


SERVICES = ('dbus-daemon', 'NetworkManager', 'bluetoothd', 'mpd', 'gpsd', 'ModemManager', 'iio-sensor-prox')


def processes(cancel, end, root=Path('/proc')):
    running, users = set(), []
    with os.scandir(root) as entries:
        for item in entries:
            if cancel.is_set() or time.monotonic() >= end:
                raise TimeoutError
            if not item.name.isdecimal():
                continue
            try:
                with (Path(item.path) / 'status').open(errors='replace') as f:
                    status = dict(line.split(':', 1) for line in f.read(4096).splitlines() if ':' in line)
                name = status['Name'].strip()
                if status['State'].strip()[0] not in 'ZX':
                    running.add(name)
                if 'VmRSS' in status:
                    users.append((int(status['VmRSS'].split()[0]), name))
            except (OSError, ValueError, IndexError, KeyError):
                continue  # The process can exit between enumeration and open.
    if not running:
        raise OSError('No readable processes')
    return running, sorted(users, reverse=True)[:5]


def command(args, cancel, end):
    """Bound both time and bytes, even for a stalled or very noisy utility."""
    data = bytearray()
    with selectors.DefaultSelector() as selector, subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        try:
            selector.register(child.stdout, selectors.EVENT_READ)
            while not cancel.is_set() and time.monotonic() < end:
                if not selector.select(.05):
                    continue
                chunk = os.read(child.stdout.fileno(), 4096)
                if not chunk:
                    if child.poll() is None:
                        cancel.wait(.02)
                        continue
                    return child.returncode, data.decode(errors='replace').strip()
                data.extend(chunk)
                if len(data) > 8192:
                    return 0, data[:8192].decode(errors='replace') + '\n[Output limited]'
            raise TimeoutError
        finally:
            if child.poll() is None:
                child.kill()


def kernel():
    # Omit build suffixes, which can include a builder or host name.
    release = re.match(r'\d+(?:\.\d+){0,3}', os.uname().release)
    return 'Linux ' + (release[0] if release else 'unknown')


def link_state(path=Path('/sys/class/net/wlan0/operstate')):
    try:
        value = path.read_text().strip()
    except FileNotFoundError:
        return 'absent'
    except OSError:
        return 'unknown'
    return value if value in ('up', 'down', 'dormant', 'lowerlayerdown') else 'unknown'


def diagnostics(mode, cancel, device, sample, timeout=3):
    end = time.monotonic() + timeout
    if mode == 'Storage':
        usage = shutil.disk_usage(Path.home())
        return ['Persistent home' if durable_home() else 'RAM filesystem',
                f'{usage.free // 1048576} MiB free', f'{usage.total // 1048576} MiB total']
    if mode == 'Clock':
        stamp = time.time()
        return [time.strftime('%Y-%m-%d', time.localtime(stamp)),
                time.strftime('Local %H:%M:%S', time.localtime(stamp)),
                time.strftime('UTC %H:%M:%S', time.gmtime(stamp)),
                f'Up {int(time.clock_gettime(time.CLOCK_BOOTTIME))} s']
    if mode in ('Services', 'Support', 'Memory'):
        running, users = processes(cancel, end)
        if mode == 'Memory':
            return [*sample, 'Largest RSS', *([f'{name} · {size / 1024:.1f} MiB' for size, name in users]
                                              or ['No readable sizes'])]
        lines = ['Process snapshot', *(f'{s} · {"seen" if s in running else "unseen"}' for s in SERVICES),
                 'Some start on demand.']
        if mode == 'Services':
            return lines
        board, panel, variant, caps = device
        # No raw logs, network identifiers, filesystem paths or user process names.
        return [board, f'{panel} · {variant}', kernel(), f'Wi-Fi · {link_state()}',
                'Profile features', *(f'{c} · {"on" if c in caps else "off"}' for c in sorted(CAPABILITIES)),
                'Firmware files', *(f'{label} · {state}' for label, state in firmware()),
                'Hardware untested', *lines]
    if mode not in ('Network', 'Recent logs'):
        raise ValueError('Unknown check')
    try:
        code, output = command(['ip', 'addr'] if mode == 'Network' else ['logread', '-l', '8'], cancel, end)
    except FileNotFoundError:
        return ['Missing utility', 'ip' if mode == 'Network' else 'logread']
    if code:
        return ['Check failed', f'Exit code {code}']
    # Keep measured wrapping cheap on ARM, including single-line log floods.
    return [output[:1600] + ('\n[Output limited]' if len(output) > 1600 else '') or 'No data available']


def export_support(report):
    folder = Path.home() / 'Documents'
    folder.mkdir(exist_ok=True)
    if folder.is_symlink():
        raise OSError('Unsafe folder')
    path = folder / f'W2-{secrets.token_hex(4)}.txt'
    save(path, report, replace=False)
    return path.name


class DiagnosticPages:
    def init_diagnostics(self):
        self.diagnostic = ''
        self.output = []
        self.check_cancel = None
        self.report = ''
        self.resumes = 0
        self.reset_cpu()

    def reset_cpu(self):
        self.cpu = (None, None, None, None)
        self.previous_cpu = None
        self.load_history = []
        self.next_cpu = 0

    def draw_monitor(self, now):
        _, busy, avail, total = self.cpu
        dial(self.d, (busy or 0) / 100, MINT, square=self.panel.square)
        self.header('Monitor')
        self.text(200, 121, 'CPU busy', 18, MINT)
        self.text(200, 165, f'{busy}%' if busy is not None else '—', 51)
        left, step = (26, 12) if self.panel.square else (56, 10)
        for i in range(30):
            x = left + step * i
            value = self.load_history[i-30] if i >= 30-len(self.load_history) else None
            self.d.line((x, 234, x, 234-round(34*(value or 0)/100)), MINT if value is not None else SOFT, step-3)
        memory = f'{avail} of {total} MiB available' if None not in (avail, total) else 'Memory unavailable'
        self.text(200, 256, memory, 19, BLUE, width=308)
        self.pair_chip(134, 302, 126, 'System info', lambda: self.push('system'), size=16, height=46)
        self.pair_chip(266, 302, 126, 'Speed', lambda: self.push('performance'), size=17, height=46)
        self.row_chip(353, 164, 'Usage details', lambda: self.inspect('Memory'), CARD, MINT, 42, 16)

    def sample_lines(self):
        current, busy, avail, total = self.cpu
        lines = [f'Shell resumes · {self.resumes}']
        if None not in (avail, total):
            lines += [f'{avail} MiB available', f'{total} MiB total']
        if busy is not None and self.previous_cpu:
            ticks, idle = (a-b for a, b in zip(current, self.previous_cpu))
            lines += [f'CPU busy · {busy}%', f'{idle} idle / {ticks} ticks']
        else:
            lines.append('No CPU interval')
        return lines

    def draw_system(self, now):
        self.header('System')
        self.text(200, 119, self.board.name, 26, MINT, width=268)
        self.text(200, 154, f'{self.panel.value} · {self.registry.variant}', 19, width=316)
        self.text(200, 185, 'postmarketOS · ' + kernel(), 17, BLUE, width=336)
        usb = 'serial' if Path('/dev/ttyGS0').exists() else 'no serial'
        self.text(200, 213, f'USB {usb} · Wi-Fi {link_state()}', 16, SOFT, width=326)
        self.pair_chip(124, 254, 146, 'Services', lambda: self.inspect('Services'), height=44, size=17)
        self.pair_chip(276, 254, 146, 'Firmware', lambda: self.push('firmware'), height=44, size=17)
        self.row_chip(303, 238, 'Support report', lambda: self.inspect('Support'), CARD, MINT, 44, 18)
        self.row_chip(352, 144, 'Monitor', lambda: self.push('monitor'), height=42, size=16)

    def cancel_check(self):
        if self.check_cancel:
            self.check_cancel.set()
            self.check_cancel = None
            job = self.jobs.pop('diag', None)
            if job:
                job[0].cancel()
        self.report = ''
        self.output = []

    def inspect(self, name):
        marker = Event()
        device = (self.board.name, self.panel.value, self.registry.variant, self.registry.capabilities)
        sample = self.sample_lines() if name == 'Memory' else ()
        self.push('output')
        self.cancel_check()
        self.check_cancel = marker
        self.diagnostic = name
        self.scroll = 0

        def run():
            try:
                return diagnostics(name, marker, device, sample)
            except TimeoutError:
                if name == 'Support':
                    return None
                return ['Check timed out', 'Try again']

        def show(lines):
            if self.check_cancel is not marker:
                return
            self.check_cancel = None
            if lines and name == 'Support':
                self.report = '\n'.join(lines) + '\n'
            self.output = self.wrapped('\n'.join(lines or ['Check unavailable', 'Try again']))

        self.submit('diag', run, (), show)

    def save_support(self):
        if not self.report or 'support-save' in self.jobs:
            return
        generation = self.page_generation

        def done(name):
            if generation != self.page_generation:
                return
            self.scroll = 0
            if name:
                self.report = ''
                self.output = self.wrapped('Saved in Documents\n' + name + '\nPrivate copy\n' +
                                           ('Persistent home' if durable_home() else 'Lost on reboot'))
            else:
                self.output = ['Save failed', 'Check free space', *self.wrapped(self.report)]

        self.submit('support-save', export_support, (self.report,), done)

    def draw_terminal(self, now):
        self.header('Diagnostics')
        for i, name in enumerate(('Network', 'Storage', 'Clock', 'Services', 'Recent logs', 'Support')):
            x = 123 if i % 2 == 0 else 277
            self.pair_chip(x, 133 + 61 * (i//2), 148, name, lambda n=name: self.inspect(n),
                           CARD, MINT if name == 'Support' else BLUE, 54, 17)
        if self.registry.supports('x11') and any(a.icon == 'term' for a in self.apps):
            self.row_chip(326, 190, 'Open XTerm', lambda: self.tool('term'), CARD, MINT)
        else:
            self.text(200, 326, 'XTerm unavailable', 17, SOFT)

    def draw_output(self, now):
        self.header(self.diagnostic)
        if self.check_cancel:
            self.text(200, 184, 'Reading…', 22, MINT)
            self.row_chip(279, 184, 'Cancel', self.back)
            return
        self.lines(self.output, 6)
        if self.report:
            self.text(200, 295, 'Save to Documents?', 16, SOFT)
        if 'support-save' in self.jobs and self.diagnostic == 'Support':
            self.text(200, 332, 'Saving…', 17, MINT)
            return
        if self.report:
            label, fn = 'Save', self.save_support
        elif self.diagnostic == 'Memory':
            label, fn = 'Live', self.back
        else:
            label, fn = 'Refresh', lambda: self.inspect(self.diagnostic)
        if self.max_scroll:
            self.pair_chip(143, 330, 108, 'Next' if self.scroll < self.max_scroll else 'Top',
                           self.more_rows, height=46, size=17)
            self.pair_chip(257, 330, 108, label, fn, MINT, INK, 46, 17)
        else:
            self.row_chip(330, 154, label, fn, MINT, INK, 46, 17)
