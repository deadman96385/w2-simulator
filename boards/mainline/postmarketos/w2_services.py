"""Small bounded adapters for the W2 pages. Blocking I/O runs off the display loop."""

from w2_atomic import save as save
from w2_calculator import Calc as Calc
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit, quote_plus
from urllib.request import Request, urlopen


def file_stamp(path):
    """Identify a selected personal file across a confirmation or worker delay."""
    try:
        if not path or path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            return None
        info = path.stat()
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    except OSError:
        return None


def monitor(previous, root=Path('/proc')):
    counters = list(map(int, (root / 'stat').read_text().splitlines()[0].split()[1:9]))
    if len(counters) < 4 or min(counters) < 0:
        raise ValueError('Invalid CPU sample')
    total, idle = sum(counters), sum(counters[3:5])
    busy = None
    if previous and total > previous[0] and 0 <= idle - previous[1] <= total - previous[0]:
        busy = max(0, round(100 * (1 - (idle - previous[1]) / (total - previous[0]))))
    mem = {
        line.split(':')[0]: int(line.split()[1]) // 1024
        for line in (root / 'meminfo').read_text().splitlines()
        if line.startswith(('MemTotal:', 'MemAvailable:'))
    }
    return (total, idle), busy, mem.get('MemAvailable'), mem.get('MemTotal')


def speaker(value=None):
    cards = Path('/proc/asound/cards').read_text()
    match = re.search(r'^\s*(\d+)\s+\[mt6580mt6350\s*\]', cards, re.M)
    if not match:
        raise OSError('No W2 sound card')

    def run(*args):
        return subprocess.check_output(
            ['amixer', '-c', match[1], *args], text=True, stderr=subprocess.DEVNULL, timeout=2
        )

    if value is not None:
        run('sset', 'Speaker', str(value))
    data = run('sget', 'Speaker')
    limits = re.search(r'Limits: Playback 0 - (\d+)', data)
    actual = re.search(r'Mono: Playback (\d+)', data)
    if not limits or not actual or not int(limits[1]):
        raise OSError('Speaker unavailable')
    return int(actual[1]), int(limits[1])


PRIVATE_PREFS = Path('/var/lib/w2-preferences')


def preferences_directory():
    return PRIVATE_PREFS if Path('/etc/w2-device-state').is_file() else Path.home()


def persistent_mount(lines, home, device, vm):
    for line in lines:
        left, _, right = line.partition(' - ')
        fields, fs = left.split(), right.split()
        if len(fields) < 6 or len(fs) < 3 or fields[2] != device:
            continue
        if 'rw' not in fields[5].split(',') or 'rw' not in fs[2].split(','):
            continue
        if home == str(PRIVATE_PREFS) and fields[4] == home:
            return fields[3] == '/preferences' and fs[:2] == ['ext4', '/dev/loop1']
        if fields[4] == '/home' and vm and home == '/home/watch':
            return fs[:2] == ['ext4', '/dev/mmcblk0p22']
        if fields[4] == home and fs[0] in ('ext4', 'f2fs', 'btrfs', 'xfs'):
            return fs[1].startswith(('/dev/mmcblk', '/dev/nvme', '/dev/sd', '/dev/dm-', '/dev/mapper/'))
    return False


def durable_preferences():
    directory = preferences_directory()
    if directory != PRIVATE_PREFS:
        return durable_home()
    try:
        if directory.is_symlink():
            return False
        dev = directory.stat().st_dev
        with open('/proc/self/mountinfo', errors='replace') as rows:
            return persistent_mount(rows, str(directory), f'{os.major(dev)}:{os.minor(dev)}', False)
    except OSError:
        return False


def durable_home():
    home = Path.home()
    vm = Path('/etc/w2-vm-home').is_file()
    try:
        if home.is_symlink() or (not vm and not os.path.ismount(home)):
            return False
        dev = home.stat().st_dev
        with open('/proc/self/mountinfo', errors='replace') as rows:
            return persistent_mount(rows, str(home), f'{os.major(dev)}:{os.minor(dev)}', vm)
    except OSError:
        return False


def address(text):
    text = text.strip()
    if not text:
        raise ValueError('Empty address')
    if '://' not in text:
        if not any(c.isspace() for c in text) and ('.' in text or text.split(':')[0] == 'localhost'):
            text = 'https://' + text
        else:
            return 'https://html.duckduckgo.com/html/?q=' + quote_plus(text)
    p = urlsplit(text)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username is not None:
        raise ValueError('Use HTTP or HTTPS')
    return text


def fetch(url):
    request = Request(url, headers={'User-Agent': 'W2/1.0 (postmarketOS)'})
    with urlopen(request, timeout=7) as response:
        final = response.geturl()
        if urlsplit(final).scheme not in ('https', 'http'):
            raise ValueError('Unsupported destination')
        data = response.read(512 * 1024)
        try:
            return final, data.decode(response.headers.get_content_charset() or 'utf8', 'replace')
        except LookupError:
            return final, data.decode('utf8', 'replace')


class WeatherHour(NamedTuple):
    time: str
    temp: int
    sky: str
    rain: int | None
    high: int | None
    low: int | None


class Forecast(NamedTuple):
    city: str
    temp: int
    sky: str
    later: int
    outlook: str
    stamp: str
    high: int | None
    low: int | None
    hours: tuple
    wind: int | None = None
    uv: int | None = None
    sunrise: str = ''
    sunset: str = ''


def weather(city):
    def get(url, **params):
        return json.loads(fetch(url + '?' + urlencode(params))[1])

    places = get('https://geocoding-api.open-meteo.com/v1/search', name=city, count=1)
    if not places.get('results'):
        raise ValueError('City not found')
    place = places['results'][0]
    info = get(
        'https://api.open-meteo.com/v1/forecast',
        latitude=place['latitude'],
        longitude=place['longitude'],
        current='temperature_2m,weather_code,wind_speed_10m', wind_speed_unit='kmh',
        hourly='temperature_2m,weather_code,precipitation_probability',
        daily='temperature_2m_max,temperature_2m_min,sunrise,sunset,uv_index_max',
        minutely_15='temperature_2m',
        timezone='auto', forecast_days=2, forecast_hours=5,
        past_minutely_15=4, forecast_minutely_15=20,
    )

    def condition(code):
        if code in (45, 48):
            return 'Fog'
        if code in (85, 86) or 71 <= code <= 77:
            return 'Snow'
        if code >= 95:
            return 'Thunderstorms'
        if code >= 51:
            return 'Rain'
        return ('Clear', 'Mostly clear', 'Partly cloudy', 'Overcast')[code]

    current = info['current']
    hourly = info['hourly']
    def reading(data, field, index=0):
        values = data.get(field, ())
        if index < len(values) and values[index] is not None:
            return round(values[index])

    # Match by city-local hour. An incomplete hour has no reliable range.
    quarter = info.get('minutely_15', {})
    samples = dict(zip(quarter.get('time', ()), quarter.get('temperature_2m', ())))
    hours = []
    for i, stamp in enumerate(hourly.get('time', ())[:5]):
        values = [samples.get(stamp[:13] + ':' + minute) for minute in ('00', '15', '30', '45')]
        complete = None not in values
        hours.append(WeatherHour(
            stamp[11:16], round(hourly['temperature_2m'][i]), condition(hourly['weather_code'][i]),
            reading(hourly, 'precipitation_probability', i),
            round(max(values)) if complete else None, round(min(values)) if complete else None,
        ))
    daily = info.get('daily', {})

    def daylight(key):
        values = daily.get(key)
        if isinstance(values, list) and values and isinstance(values[0], str):
            if re.fullmatch(r'\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d', values[0]):
                return values[0][11:]
        return ''

    wind = current.get('wind_speed_10m')
    uv = reading(daily, 'uv_index_max')
    later = min(3, len(hourly['temperature_2m']) - 1)
    return Forecast(
        place['name'] + ', ' + place.get('country_code', ''),
        round(current['temperature_2m']),
        condition(current['weather_code']),
        round(hourly['temperature_2m'][later]),
        condition(hourly['weather_code'][later]),
        time.strftime('%H:%M'),
        reading(daily, 'temperature_2m_max'), reading(daily, 'temperature_2m_min'), tuple(hours),
        round(wind) if isinstance(wind, (int, float)) and 0 <= wind <= 600 else None,
        uv if uv is not None and 0 <= uv <= 40 else None, daylight('sunrise'), daylight('sunset'),
    )


class Player:
    def __init__(self):
        self.tracks = []
        self.library = {}
        self.index = 0
        self.job = None
        self.paused = False
        self.error = ''

    @property
    def current(self):
        return self.tracks[self.index].name if self.tracks else ''

    def refresh(self, order=(), last=''):
        folder = Path.home() / 'Music'
        self.library = {p.name: p for p in sorted(folder.glob('*'))
                        if p.suffix.lower() in ('.wav', '.mp3') and file_stamp(p)}
        self.arrange(order, self.current or last)

    def arrange(self, order, chosen):
        names = [name for name in order if name in self.library] if order else list(self.library)
        if self.current not in names or chosen != self.current:
            self.stop()
        self.tracks = [self.library[name] for name in names]
        self.index = names.index(chosen) if chosen in names else 0
        self.error = ''

    def advance(self, repeat):
        if repeat == 'One':
            return True
        if self.index+1 < len(self.tracks):
            self.index += 1
        elif repeat == 'All':
            self.index = 0
        else:
            return False
        return True

    def stop(self):
        if self.job:
            self.job.kill()
            self.job.wait()
        self.job = None
        self.paused = False

    def skip(self, step):
        playing = bool(self.job)
        self.stop()
        self.index = (self.index + step) % len(self.tracks)
        self.error = ''
        if playing:
            self.toggle()

    def toggle(self):
        self.error = ''
        try:
            if self.job:
                self.job.send_signal(signal.SIGCONT if self.paused else signal.SIGSTOP)
                self.paused = not self.paused
            elif self.tracks:
                path = self.tracks[self.index]
                if not file_stamp(path):
                    self.error = 'File unavailable'
                    return
                cmd = 'aplay' if path.suffix.lower() == '.wav' else 'mpg123'
                self.job = subprocess.Popen(
                    [cmd, '-q', str(path)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except OSError:
            self.error = 'Player unavailable'

    def poll(self):
        if self.job and self.job.poll() is not None:
            self.error = 'Playback failed' if self.job.returncode else ''
            self.job = None
            self.paused = False
            return True
        return False
