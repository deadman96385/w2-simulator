"""Read-only Bluetooth Cycling Speed and Cadence measurements."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
from struct import unpack_from

from w2_records import read_bytes, require
from w2_services import save

STALE = 5
STOP = 3
DEFAULT_MM = 2100
ADDRESS = re.compile(r'(?:[0-9A-F]{2}:){5}[0-9A-F]{2}')


def decode(raw):
    if not raw or raw[0] not in (1, 2, 3):
        raise ValueError('Bad CSC flags')
    wheel, crank = raw[0] & 1, raw[0] & 2
    if len(raw) != 1 + 6*wheel + (4 if crank else 0):
        raise ValueError('Bad CSC length')
    return (unpack_from('<IH', raw, 1) if wheel else None,
            unpack_from('<HH', raw, 1+6*wheel) if crank else None)


@dataclass
class Counter:
    crank: bool
    pair: tuple | None = None
    last: float | None = None
    changed: float | None = None
    rate: float | None = None
    reason: str = 'No data'

    def state(self, now):
        if self.last is not None and now-self.last >= STALE:
            return None, 'Signal lost'
        return self.rate, self.reason

    def take(self, pair, now, mm):
        """Return only the accepted revolution delta. Missing fields are independent."""
        if pair is None or (self.last is not None and now <= self.last):
            return
        old, seen = self.pair, self.last
        self.last = now
        if not old or now-seen >= STALE:
            self.pair, self.changed, self.rate = pair, now, None
            self.reason = 'Gap' if old else 'Starting'
            return
        if pair == old:
            if now-self.changed >= STOP:
                self.rate, self.reason = 0, 'Stopped'
                return 0
            return
        elapsed = now-self.changed
        self.pair, self.changed = pair, now
        self.rate = None
        count = pair[0]-old[0]
        ticks = (pair[1]-old[1]) % 65536
        if self.crank:
            count %= 65536
        # Two equal event times or 64 seconds without a new event are ambiguous.
        if elapsed >= 64 or not ticks or abs(ticks/1024-elapsed) > 3:
            self.reason = 'Timing gap'
            return
        if count <= 0 or count*1024 > (5 if self.crank else 30)*ticks:
            self.reason = 'Reset'
            return
        self.rate = count*1024/ticks*(60 if self.crank else mm*.0036)
        self.reason = 'Live'
        return count


class Stream:
    def __init__(self, mm=DEFAULT_MM):
        require(type(mm) is int and 500 <= mm <= 3500)
        self.mm = mm
        self.wheel, self.crank = Counter(False), Counter(True)
        self.last = None
        self.invalid = 0

    def receive(self, raw, now):
        try:
            wheel, crank = decode(raw)
        except ValueError:
            self.invalid += 1
            return
        if self.last is not None and now <= self.last:
            return
        self.last = now
        return self.wheel.take(wheel, now, self.mm), self.crank.take(crank, now, self.mm)

    def values(self, now):
        return self.wheel.state(now)[0], self.crank.state(now)[0]

    def status(self, now):
        if self.last is None:
            return 'Waiting'
        if now-self.last >= STALE:
            return 'Signal lost'
        speed, rpm = self.values(now)
        if speed and rpm == 0:
            return 'Coasting'
        if (speed == 0 and not rpm) or (speed is None and rpm == 0):
            return 'Stopped' if speed == 0 else 'Crank stopped'
        if speed is not None and rpm is not None:
            return 'Wheel + crank'
        if speed is not None:
            return 'Wheel only' if self.crank.last is None else 'Wheel live'
        if rpm is not None:
            return 'Crank only' if self.wheel.last is None else 'Crank live'
        return 'Checking sensor'


def profile_path():
    return Path.home()/'.w2-cycling.json'


def profiles():
    path = profile_path()
    if not path.exists() and not path.is_symlink():
        return {}
    obj = json.loads(read_bytes(path, 8192))
    require(isinstance(obj, dict) and obj.get('version') == 1)
    items = obj['sensors']
    require(isinstance(items, dict) and len(items) <= 16)
    for addr, item in items.items():
        require(ADDRESS.fullmatch(addr) and isinstance(item, dict))
        name, mm = item['name'], item['mm']
        require(isinstance(name, str) and name.isprintable() and 0 < len(name) <= 48)
        require(type(mm) is int and 500 <= mm <= 3500)
    return items


def update_profile(address, name=None, mm=DEFAULT_MM):
    require(ADDRESS.fullmatch(address))
    items = profiles()
    if name is None:
        items.pop(address, None)
    else:
        require(type(mm) is int and 500 <= mm <= 3500)
        require(isinstance(name, str) and name.isprintable() and 0 < len(name) <= 48)
        require(address in items or len(items) < 16)
        items[address] = {'name': name, 'mm': mm}
    raw = json.dumps(dict(version=1, sensors=items), ensure_ascii=False)
    require(len(raw.encode()) <= 8192)
    save(profile_path(), raw)
    return items

