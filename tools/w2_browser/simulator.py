"""The browser worker owns a single Watch and its disposable Emscripten filesystem."""
import sys

if sys.platform != 'emscripten':
    raise RuntimeError('Run this module only in the W2 Pyodide worker')

from concurrent.futures import Future
from dataclasses import replace
import datetime as dt
import json
import os
from pathlib import Path
import time
from types import ModuleType

# The FM and privileged policy modules import fcntl, even for page rendering.
# No device handles, suspend clock or system services exist in this worker.
sys.modules['fcntl'] = ModuleType('fcntl')
time.CLOCK_BOOTTIME = time.CLOCK_MONOTONIC
from w2_services import Forecast, WeatherHour
from PIL import Image, ImageDraw


# MEMFS has no hard links. The watch uses link for exclusive publication
# of new files. This worker has a single writer and no persistent storage.
def publish(source, destination):
    data = Path(source).read_bytes()
    with open(destination, 'xb') as out:
        out.write(data)


os.link = publish
from w2_board import W2
from w2_clock import Occurrence
from w2_layout import Panel
from w2_ui import Watch
import w2_extras
import w2_pages


def sample_files():
    home = Path.home()
    (home / 'notes.txt').write_text('Weekend hike\n\nPack water, a trail map and lunch.')
    (home / 'contacts.json').write_text(json.dumps({
        'Ada Park': '+12025550123', 'Milo Reed': '+12025550145', 'Sam Bell': '+12025550164',
    }))
    for folder in ('Documents', 'Pictures', 'Notes', 'Music', 'Recordings'):
        (home / folder).mkdir(exist_ok=True)
    (home / 'Documents/Ridge trail.txt').write_text(
        'Ridge trail\n\nFrom the old station, follow the blue markers toward the river. '
        'Cross the wooden bridge and turn left at the fork.\n\n'
        'The trail climbs for 2 km through cedar trees. Stop at the lookout for a view '
        'of the lake. Return along the lower path to the station.')
    for name, sky, sun, ridge in [('Dawn', '#f49f7f', '#ffe6a1', '#854a6f'),
                                  ('Dusk', '#6279bd', '#daeaff', '#303e7b')]:
        photo = Image.new('RGB', (560, 420), sky)
        draw = ImageDraw.Draw(photo)
        draw.ellipse((300, 78, 426, 204), sun)
        draw.polygon([(0, 250), (172, 90), (336, 260), (500, 130), (560, 192),
                      (560, 420), (0, 420)], ridge)
        draw.polygon([(0, 310), (140, 246), (266, 332), (560, 198), (560, 420), (0, 420)], '#17233d')
        photo.save(home / f'Pictures/{name}.png')
    battery = Path('/sys/class/power_supply/mt6350-battery')
    battery.mkdir(parents=True, exist_ok=True)
    for field, value in dict(capacity=78, status='Discharging', voltage_now=3850000,
                             current_now=-25000, temp=254).items():
        (battery / field).write_text(str(value))


def agenda():
    return [Occurrence(START + dt.timedelta(minutes=offset), title, 'event',
                       end=START + dt.timedelta(minutes=offset+45))
            for offset, title in [(30, 'Design review'), (120, 'Meet Sam'), (1440, 'Ridge walk')]]


class LocalJobs:
    """Complete local jobs in the worker. Pages consumes futures on its usual tick."""
    def submit(self, fn, *args):
        future = Future()
        try:
            future.set_result(fn(*args))
        except Exception as error:
            future.set_exception(error)
        return future


class Simulator(Watch):
    def __init__(self):
        self.backlight = 50
        super().__init__(self.set_light)
        self.pool = LocalJobs()
        self.volume = (9, 15)
        self.simulated_iio = True
        for offset, steps in enumerate([4268, 7800, 5430, 2400, 5280, 3150, 6930]):
            day = self.daily.day((START.date() - dt.timedelta(days=offset)).isoformat())
            day.steps = steps
            day.move_minutes = sum(1 << (240+i*16) for i in range(steps//200))
        self.city = 'Portland'
        self.forecast = Forecast(self.city, 14, 'Partly cloudy', 16, 'Rain', '11:55', 17, 9, tuple(
            WeatherHour(f'{h}:00', t, sky, rain, t+1, t-1) for h, t, sky, rain in (
                (12, 14, 'Partly cloudy', 10), (13, 15, 'Overcast', 20), (14, 16, 'Rain', 80),
                (15, 14, 'Rain', 65), (16, 13, 'Overcast', 25))))
        self.forecast_when = int(time.time()) - 600
        self.inbox.post('Transit', 'Train on time', 'Platform 3 · Central Station')
        self.inbox.post('Weather', 'Rain in 10 min', 'Light showers until 3 pm.')
        self.inbox.post('Calendar', 'Design review', 'Starts in 30 minutes.')
        self.inbox.banner_until = 0

    def set_light(self, level):
        self.backlight = level

    @staticmethod
    def read_sensor(key):
        return {'steps': '4268', 'accel': (-714, 428, 8150), 'magn': (360, 0, 400),
                'anglvel': (0, 0, 0)}.get(key)

    @property
    def delay(self):
        return 90 if self.active or self.face_press or self.beating else 200

    def open_client(self, entry):
        self.inbox.post('Simulator', 'Requires Linux', 'X11 tools run on the watch or in QEMU.')

    def handle(self, kind, value):
        reverse = self.opts['reverse']
        if kind == 'contact':
            self.face_contact(self.board.gesture(value, reverse) if value else None)
        elif kind == 'gesture':
            self.gesture(*self.board.gesture(value[:4], reverse), held=value[4])
        elif kind == 'key':
            self.key(getattr(self.board, value))
        elif kind == 'notify':
            self.inbox.post('Messages', 'Sam Bell', 'Meet you at the trailhead in 10 minutes!')
        elif kind in ('shape', 'open'):
            if self.dimmed:
                self.key(self.board.power)
            self.go('home')
            if kind == 'shape':
                self.panel = Panel(value)
                self.board = replace(self.board, panel=self.panel)
            elif value != 'home':
                self.push(value)

        now = time.monotonic()
        # Keep the showcase awake between visitors. Power still dims and wakes it.
        self.last = now
        if self.tick(now, after_input=kind != 'tick') or kind != 'tick':
            frame = self.board.image(self.draw(now), self.opts['reverse'])
            return frame.convert('RGBA').tobytes()


sample_files()
START = dt.datetime.now().replace(second=0, microsecond=0)
w2_extras.agenda = agenda
w2_pages.modem = lambda *args: None
watch = Simulator()
w2_pages.speaker = lambda value=None: watch.volume if value is None else (value, 15)
apps = [(app.page, app.title) for app in watch.registry.index.values()]
