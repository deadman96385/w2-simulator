"""Durable Weather preferences and one reviewed phone forecast, separate from Open-Meteo."""
from dataclasses import asdict, dataclass
from datetime import date, timedelta
import json
from pathlib import Path
import time

from w2_records import read_bytes, require
from w2_services import save

MAX_PLACES = 8
# Each array occupies a single GATT attribute of at most 512 bytes.
MAX_DAYS = 256
# OpenWeather condition IDs. Keep significant conditions distinct from ordinary rain or cloud.
GROUPS = {
    'Thunderstorms': (200, 201, 202, 210, 211, 212, 221, 230, 231, 232),
    'Drizzle': (300, 301, 302, 310, 311, 312, 313, 314, 321),
    'Rain': (500, 501, 502, 503, 504, 520, 521, 522, 531),
    'Freezing rain': (511,),
    'Snow': (600, 601, 602, 620, 621, 622),
    'Sleet': (611, 612, 613, 615, 616),
    'Mist': (701,), 'Smoke': (711,), 'Haze': (721,), 'Dust': (731, 761), 'Fog': (741,),
    'Sand': (751,), 'Ash': (762,), 'Squalls': (771,), 'Tornado': (781,),
    'Clear': (800,), 'Mostly clear': (801,), 'Partly cloudy': (802,), 'Cloudy': (803,), 'Overcast': (804,),
}
CONDITIONS = {code: sky for sky, codes in GROUPS.items() for code in codes}


def city_name(name):
    require(isinstance(name, str) and name.isprintable() and name == name.strip()
            and 0 < len(name) <= 80 and len(name.encode()) <= 240)
    return name


@dataclass(frozen=True)
class Outlook:
    city: str
    received: int
    start: str
    codes: tuple
    lows: tuple
    highs: tuple

    def __post_init__(self):
        city_name(self.city)
        require(type(self.received) is int and 0 < self.received < 2**33)
        first = date.fromisoformat(self.start)
        require(first.isoformat() == self.start and 1970 <= first.year <= 2242)
        for values in (self.codes, self.lows, self.highs):
            require(type(values) is tuple and 1 <= len(values) <= MAX_DAYS
                    and len(values) == len(self.codes) and all(type(n) is int for n in values))
        require(all(c in CONDITIONS for c in self.codes))
        require(all(150 <= lo <= hi <= 360 for lo, hi in zip(self.lows, self.highs)))

    @property
    def span(self):
        return '1 day' if len(self.codes) == 1 else f'{len(self.codes)} days'

    def day(self, index):
        return date.fromisoformat(self.start)+timedelta(days=index)

    def today(self):
        return (date.fromtimestamp(time.time())-self.day(0)).days

    def temperatures(self, index):
        return self.lows[index]-273, self.highs[index]-273


@dataclass(frozen=True)
class WeatherBook:
    phone: Outlook | None = None
    use_phone: bool = False
    fahrenheit: bool = False
    places: tuple = ()

    def __post_init__(self):
        require(self.phone is None or isinstance(self.phone, Outlook))
        require(type(self.use_phone) is bool and type(self.fahrenheit) is bool)
        require(not self.use_phone or self.phone is not None)
        require(isinstance(self.places, tuple) and len(self.places) <= MAX_PLACES)
        require(len({city_name(n).casefold() for n in self.places}) == len(self.places))

    @property
    def unit(self):
        return '°F' if self.fahrenheit else '°C'

    def degrees(self, c, unit=False):
        if c is None:
            return '—'
        n = round(c*9/5+32) if self.fahrenheit else c
        return str(n)+(self.unit if unit else '°')

    def range_text(self, outlook, index):
        lo, hi = outlook.temperatures(index)
        return self.degrees(lo)+' / '+self.degrees(hi, True)

    def write(self):
        path = book_path()
        require(not path.is_symlink())
        data = json.dumps(dict(version=1, **asdict(self)), ensure_ascii=False)
        require(len(data.encode()) <= 8192)
        save(path, data)
        return self


def book_path():
    return Path.home()/'.w2-weather.json'


def load_book():
    path = book_path()
    if not path.is_symlink() and not path.exists():
        return WeatherBook(), ''
    try:
        obj = json.loads(read_bytes(path, 8192))
        require(obj.pop('version') == 1 and isinstance(obj['places'], list))
        obj['places'] = tuple(obj['places'])
        raw = obj['phone']
        if raw is not None:
            for key in ('codes', 'lows', 'highs'):
                require(isinstance(raw[key], list))
                raw[key] = tuple(raw[key])
            obj['phone'] = Outlook(**raw)
        return WeatherBook(**obj), ''
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        return WeatherBook(), 'Check weather storage'
