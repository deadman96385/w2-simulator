"""Short-lived service calls, hardware readback and low-level audio support."""

import csv
from dataclasses import dataclass
import ctypes as ct
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess as sp
import time
from w2_board import W2
from w2_fm import HIGH, LOW, tune_channel


def read(path, default=''):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return default


def command(*args, timeout=5, stdin=None, limit=8192):
    try:
        result = sp.run(
            args,
            input=stdin,
            text=True,
            errors='replace',
            stdout=sp.PIPE,
            stderr=sp.PIPE,
            timeout=timeout,
            env={**os.environ, 'LC_ALL': 'C'},
        )
        return (
            result.returncode == 0,
            (result.stdout if result.returncode == 0 else result.stderr or result.stdout).strip()[
                :limit
            ],
        )
    except (OSError, sp.TimeoutExpired) as e:
        return False, args[0] + (' timed out' if isinstance(e, sp.TimeoutExpired) else ' unavailable')


def control(*args, stdin=None):
    return command('sudo', '-n', '/usr/local/sbin/w2-control', *args, timeout=40, stdin=stdin)


# Motor burst length in ms and number of bursts, also used by the visual score.
PATTERNS = {'tap': (22, 1), 'notice': (85, 1), 'timer': (130, 2), 'alarm': (200, 3),
            'pulse': (22, 1), 'downbeat': (72, 1), 'interval': (75, 3),
            'turn': (220, 1), 'urgent': (175, 4)}
STRENGTH = {'Light': 22000, 'Medium': 40000, 'Strong': 65535}


def cue_command(*args, cancel=None, timeout=5):
    """Bound a single motor, feedbackd or tone process and reap it before handover."""
    feedback = args[0] == 'fbcli'
    if cancel is None and not feedback:
        return command(*args, timeout=timeout)
    if cancel is not None and cancel.is_set():
        return False, ''
    try:
        with sp.Popen(args, stdin=sp.PIPE if feedback else sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT,
                      text=True, errors='replace', env={**os.environ, 'LC_ALL': 'C'}) as proc:
            end = time.monotonic()+timeout
            while (cancel is None or not cancel.is_set()) and time.monotonic() < end:
                try:
                    # fbcli interprets EOF like Return. Keep its pipe open
                    # until completion instead of closing stdin on launch.
                    if feedback:
                        proc.wait(timeout=.03)
                    output, _ = proc.communicate(timeout=.03)
                    return proc.returncode == 0, output
                except sp.TimeoutExpired:
                    continue
            if not feedback:
                proc.terminate()
            try:
                proc.communicate(input='\n' if feedback else None, timeout=.3)
            except sp.TimeoutExpired:
                proc.kill()
                proc.communicate()
    except OSError:
        pass
    return False, ''


def vibrate_digit(digit, strength, cancel=None):
    if type(digit) is not int or not 0 <= digit <= 9:
        raise ValueError('Expected a single digit')
    return cue_command('beebzzr', '-s', str(STRENGTH[strength]), '-d', '65' if digit else '360',
                       '-b', str(digit or 1), cancel=cancel)[0]


def vibrate(event, strength, engine, chime, cancel=None):
    """Return the accepting backend, or False if neither accepted the signal."""
    if engine == 'Visual':
        return False
    name = {
        'timer': 'w2-timer',
        'alarm': 'w2-alarm',
        'notice': 'w2-notice',
        'interval': 'w2-interval',
        'turn': 'w2-turn',
        'urgent': 'w2-urgent',
        'tap': 'w2-tap',
        'pulse': 'w2-tap',
        'downbeat': 'w2-downbeat',
    }[event]
    played = False
    if engine == 'Feedbackd':
        ok, out = cue_command('fbcli', '-E', name, '-t', '-1', timeout=3, cancel=cancel)
        played = ok and 'No feedback' not in out
    if not played and (cancel is None or not cancel.is_set()):
        backend = 'Motor'
        length, count = PATTERNS[event]
        played, _ = cue_command('beebzzr', '-s', str(STRENGTH[strength]), '-d', str(length),
                                '-b', str(count), cancel=cancel)
    else:
        backend = engine
    if chime and event != 'tap' and engine == 'Motor' and (cancel is None or not cancel.is_set()):
        try:
            audio_route()
            cue_command(
                'sox',
                '-q',
                '-n',
                '-t',
                'alsa',
                'plughw:0,0',
                'synth',
                '0.12',
                'sine',
                '740',
                'vol',
                '0.08', cancel=cancel,
            )
        except OSError:
            pass
    return backend if played else False


@dataclass(frozen=True)
class BatteryReading:
    taken: float  # CLOCK_BOOTTIME includes suspend
    wall: float
    ma: float | None
    volts: float | None
    celsius: float | None
    mah: float | None
    mwh: float | None


def current_graph(history, now, window=1800, max_gap=900):
    """Return runs with actual seconds from the right edge and signed milliamps."""
    segments = []
    previous = None
    for sample in history:
        row = sample.get('reading')
        if not row or row.ma is None or not 0 <= now-row.taken <= window:
            previous = None
            continue
        if previous is None or not 0 < row.taken-previous < max_gap:
            segments.append([])
        segments[-1].append((row.taken-now, row.ma))
        previous = row.taken
    return segments


def battery_sample(extended=False):
    base = Path('/sys/class/power_supply')
    dev = base / 'mt6350-battery'
    if not dev.exists():
        dev = base / 'battery'

    taken = time.clock_gettime(time.CLOCK_BOOTTIME)
    wall = time.time()

    def number(name, scale):
        try:
            return int(read(dev / name)) / scale
        except (ValueError, OverflowError):
            return None

    ma = number('current_now', 1000)
    temp = number('temp', 10)
    volts = number('voltage_now', 1e6)
    fields = [
        f'{v:.{n}f} {u}'
        for v, n, u in ((ma, 1, 'mA'), (volts, 2, 'V'), (temp, 1, '°C'))
        if v is not None
    ]
    reading = BatteryReading(taken, wall, ma, volts, temp, number('charge_now', 1000),
                             number('energy_now', 1000))
    source = 'MT6350' if dev.name == 'mt6350-battery' else 'sysfs'
    raw = read(dev / 'capacity')
    percent = int(raw) if re.fullmatch(r'[0-9]{1,3}', raw) and int(raw) <= 100 else None
    status = read(dev / 'status')
    if status not in ('Charging', 'Full', 'Not charging', 'Discharging'):
        status = 'Unknown'
    online = read(base / 'mt6350-usb/online', read(base / 'usb/online'))
    plugged = None if status == 'Unknown' else status != 'Discharging'
    if online in ('0', '1'):
        plugged = online == '1'
    rate_text = ''
    if extended:
        ok, devices = command('upower', '-e', timeout=2)
        for name in devices.splitlines() if ok else []:
            if '/battery_' in name:
                ok, data = command('upower', '-i', name, timeout=2)
                if ok:
                    rate = re.search(r'energy-rate:\s+(.+)', data)
                    rate_text = rate[1] if rate else ''
                    break
    return dict(
        ma=ma,
        reading=reading,
        values='  ·  '.join(fields),
        status=status,
        percent=percent,
        rate=rate_text,
        source=source,
        plugged=plugged,
    )


def performance(extended=False):
    from w2_policy import CPU as base, snapshot
    cpu = snapshot()
    speed = read(base / 'scaling_cur_freq')
    driver = read(base / 'scaling_driver', 'CPUFreq unavailable')
    if extended:
        ok, info = command('cpupower', 'frequency-info', '-d', timeout=2)
        if ok and info:
            driver = info.splitlines()[-1].strip()
    return dict(
        speed=f'{int(speed)//1000} MHz' if speed.isdigit() else '—',
        driver=driver,
        cores=os.cpu_count(),
        **cpu,
    )


def motion(kind):
    if kind not in W2.channels:
        return None
    for dev in Path('/sys/bus/iio/devices').glob('iio:device*'):
        if read(dev / 'name').startswith(W2.motion_driver) and (dev / f'in_{kind}_x_raw').exists():
            try:
                return tuple(int((dev / f'in_{kind}_{axis}_raw').read_text()) for axis in 'xyz')
            except ValueError:
                return None


def attitude(axes):
    if not axes or not any(axes):
        return 'No gravity vector'
    axis = max(range(3), key=lambda i: abs(axes[i]))
    return (('Left up', 'Right up'), ('Bottom up', 'Upright'), ('Face up', 'Face down'))[axis][axes[axis] < 0]


def sensors():
    lines = []
    for dev in sorted(Path('/sys/bus/iio/devices').glob('iio:device*')):
        name = read(dev / 'name')
        if name.startswith(W2.motion_driver):
            for prefix in W2.channels:
                if all((dev / f'in_{prefix}_{axis}_raw').exists() for axis in 'xyz'):
                    lines.append((prefix, 'XYZ'))
            if (dev / 'in_steps_input').exists():
                lines.append(('Steps', 'IIO'))
        lines.append((name, 'IIO'))
    return lines


def optical():
    ok, data = control('optical')
    if not ok:
        return []
    frames = [
        (int(row['data_64_67_hex'][:2], 16), row['contact'] == '1')
        for row in csv.DictReader(io.StringIO(data))
    ]
    return frames if len(frames) == 24 else []


class GPSFix(tuple):
    """The standard four GPS fields, with optional gpsd error and receiver time."""
    def __new__(cls, lat, lon, speed, track, report):
        fix = super().__new__(cls, (lat, lon, speed, track))

        def metres(key):
            value = report.get(key)
            if type(value) in (float, int) and 0 < value <= 100000 and math.isfinite(value):
                return value

        # Never convert a dilution of precision ratio into a distance.
        fix.error_m = metres('eph')
        if fix.error_m is None and metres('epx') and metres('epy'):
            fix.error_m = math.hypot(report['epx'], report['epy'])
        fix.stamp = report.get('time') if isinstance(report.get('time'), str) else None
        return fix


def gps():
    with socket.create_connection(('127.0.0.1', 2947), timeout=2) as conn:
        conn.sendall(b'?WATCH={"enable":true,"json":true};\n')
        with conn.makefile('rb') as f:
            for _ in range(14):
                line = f.readline(8192)
                if not line:
                    break
                data = json.loads(line)
                if (
                    data.get('class') == 'TPV'
                    and data.get('mode', 0) >= 2
                    and 'lat' in data
                    and 'lon' in data
                ):
                    lat, lon = float(data['lat']), float(data['lon'])
                    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                        continue
                    speed, track = data.get('speed'), data.get('track')
                    if type(speed) not in (float, int) or not math.isfinite(speed) or speed < 0:
                        speed = None
                    if type(track) not in (float, int) or not 0 <= track < 360:
                        track = None
                    return GPSFix(lat, lon, speed, track, data)


def audio_route(record=False, fm=False, enable=True):
    failed = False
    for n in (1, 2):
        source = 'FM' if fm else 'DL1'
        route = f'UL1_CH{n} ADDA_UL_CH{n}' if record else f'ADDA_DL_CH{n} {source}_CH{n}'
        ok, _ = command(
            'amixer', '-q', 'cset', 'name=' + route + ' Switch', str(int(enable)), timeout=2
        )
        if not ok:
            if enable:
                raise OSError('Route unavailable')
            failed = True  # Always try to release both sides of the route.
    if failed:
        raise OSError('Route unavailable')


class FMPlayback:
    """Hold the MT6580 direct FM route. The PCM has no DMA read pointer."""

    def __init__(self):
        self.alsa = a = ct.CDLL('libasound.so.2')
        self.pcm = ct.c_void_p()
        self.check(a.snd_pcm_open(ct.byref(self.pcm), b'hw:0,3', 0, 0))
        try:
            # S16_LE, RW_INTERLEAVED, stereo. One priming frame permits
            # START. Continuous writes would block forever on this DAI.
            self.check(a.snd_pcm_set_params(self.pcm, 2, 3, 2, 48000, 0, 100000))
            self.check(a.snd_pcm_writei(self.pcm, ct.byref(ct.c_uint32()), ct.c_ulong(1)))
            if a.snd_pcm_state(self.pcm) == 2:  # PREPARED
                self.check(a.snd_pcm_start(self.pcm))
            if not self.running():
                raise OSError('FM playback did not start')
        except Exception:
            self.close()
            raise

    def check(self, result):
        if result < 0:
            self.alsa.snd_strerror.restype = ct.c_char_p
            raise OSError(-result, self.alsa.snd_strerror(result).decode())

    def running(self):
        return bool(self.pcm) and self.alsa.snd_pcm_state(self.pcm) == 3  # RUNNING

    def close(self):
        if self.pcm:
            self.alsa.snd_pcm_drop(self.pcm)
            self.alsa.snd_pcm_close(self.pcm)
            self.pcm = None


class Receiver:
    """Keep the tuner open for as long as the radio is playing."""

    def __init__(self):
        self.fd = None
        self.output = None
        self.station = 9850
        self.ps = [' '] * 8
        self.last_rds = None
        self.group = None

    def tune(self, step=0):
        freq = max(LOW, min(HIGH, self.station + step))
        if self.fd is None:
            self.fd = os.open('/dev/radio0', os.O_RDWR | os.O_NONBLOCK)
        try:
            tune_channel(self.fd, freq)
            if self.output is None:
                audio_route(fm=True)
                self.output = FMPlayback()
            self.station = freq
            self.reset_rds()
            return True
        except Exception:
            self.close()
            raise

    def reset_rds(self):
        self.ps = [' '] * 8
        self.last_rds = None
        self.group = None

    def search(self, task):
        # The second descriptor shares the chip. Disconnect the PCM before
        # sweeping and keep the original session alive for its sleep timer.
        playing = self.fd is not None
        if playing:
            self.output.close()
            self.output = None
        try:
            return task.run(self.station)
        finally:
            if playing:
                self.tune()

    def rds(self):
        try:
            data = os.read(self.fd, 96)
        except BlockingIOError:
            return
        for i in range(0, len(data) - 2, 3):
            lo, hi, block = data[i : i + 3]
            if block & 128:
                self.group = None
            elif block & 7 == 1:
                self.group = (lo & 3) * 2 if hi >> 4 == 0 else None
            elif block & 7 == 3 and self.group is not None:
                self.last_rds = time.monotonic()
                self.ps[self.group : self.group + 2] = [
                    chr(x) if 32 <= x < 127 else ' ' for x in (hi, lo)
                ]
                self.group = None

    def close(self):
        self.reset_rds()
        output, self.output = self.output, None
        fd, self.fd = self.fd, None
        try:
            if output:
                output.close()
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                finally:
                    audio_route(fm=True, enable=False)
