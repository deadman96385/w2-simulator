"""Opt-in day and trip records. A missing interval never creates steps."""
import csv
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from io import StringIO
import json
import math
from pathlib import Path

from w2_providers import step_delta
from w2_records import documents, read_bytes, require
from w2_services import file_stamp, save

DAYS = 90
LIMIT = 256 * 1024
GAP = 180
GOALS = (1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000, 12000, 15000, 20000)
REMIND = (0, 30, 45, 60, 90, 120)
REASONS = ('Paused', 'Sensor off', 'No reading', 'Counter reset', 'Counter jump',
           'Sample gap', 'New sensor', 'New boot', 'New day', 'Zone changed', 'Clock changed')


def count(n, high):
    require(type(n) is int and 0 <= n <= high)


def stamp(n):
    require(type(n) in (float, int) and math.isfinite(n) and 0 <= n < 2**34)


def day_key(text):
    require(date.fromisoformat(text).isoformat() == text)


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec='seconds') if t else ''


@dataclass
class Day:
    steps: int | None = None
    water: int = 0
    sleeps: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    gap_count: int = 0
    first: int = 0
    last: int = 0
    # One bit per observed local minute with a positive step delta. Historical
    # records without minute data must not be presented as zero movement.
    move_minutes: int | None = None

    def __post_init__(self):
        if self.move_minutes is not None:
            count(self.move_minutes, (1 << 1440)-1)
        if self.steps is not None:
            count(self.steps, 2**40)
        count(self.water, 40000)
        count(self.gap_count, 2**31)
        stamp(self.first)
        stamp(self.last)
        require(isinstance(self.gaps, list) and len(self.gaps) <= 8)
        for t, reason in self.gaps:
            stamp(t)
            require(reason in REASONS)
        require(isinstance(self.sleeps, list) and len(self.sleeps) <= 8)
        for start, end in self.sleeps:
            stamp(start)
            stamp(end)
            require(0 < end-start <= 86400)

    def gap(self, wall, reason):
        self.gaps = self.gaps[-7:]+[[int(wall), reason]]
        self.gap_count += 1

    def activity(self):
        if self.steps is None or self.move_minutes is None:
            return self.steps, None, None
        mask = self.move_minutes
        return (self.steps, mask.bit_count(),
                sum(bool((mask >> (h*60)) & ((1 << 60)-1)) for h in range(24)))

    @property
    def rest(self):
        return sum(b-a for a, b in self.sleeps)


@dataclass
class Reading:
    raw: int
    taken: float
    wall: float
    date: str
    zone: str
    epoch: str
    bits: int

    def __post_init__(self):
        require(type(self.bits) is int and self.bits in (0, 16, 32))
        count(self.raw, 2**(self.bits or 32)-1)
        stamp(self.taken)
        stamp(self.wall)
        day_key(self.date)
        for value in (self.zone, self.epoch):
            require(isinstance(value, str) and len(value) <= 192 and value.isprintable())

    def difference(self, old):
        if self.epoch != old.epoch or self.bits != old.bits:
            if self.epoch.partition('/')[0] != old.epoch.partition('/')[0]:
                return None, 'New boot'
            return None, 'New sensor'
        seconds = self.taken-old.taken
        if self.zone != old.zone:
            return None, 'Zone changed'
        if abs((self.wall-old.wall)-seconds) > 5:
            return None, 'Clock changed'
        return step_delta(old.raw, self.raw, seconds, GAP, self.bits)


@dataclass
class Daily:
    tracking: bool = False
    baseline: bool = False
    goal: int = 6000
    reminder: int = 0
    quiet_start: int = 21
    quiet_end: int = 8
    trip: bool = False
    trip_steps: int | None = None
    trip_partial: bool = False
    trip_start: int = 0
    sleep_start: int = 0
    last: Reading | None = None
    days: dict = field(default_factory=dict)

    def __post_init__(self):
        require(all(type(v) is bool for v in (self.tracking, self.trip, self.trip_partial, self.baseline)))
        require(type(self.goal) is int and self.goal in GOALS)
        require(type(self.reminder) is int and self.reminder in REMIND)
        count(self.quiet_start, 23)
        count(self.quiet_end, 23)
        if self.trip_steps is not None:
            count(self.trip_steps, 2**48)
        stamp(self.trip_start)
        stamp(self.sleep_start)
        if self.last is not None:
            require(self.tracking or self.trip)
            if not isinstance(self.last, Reading):
                self.last = Reading(**self.last)
        require(isinstance(self.days, dict) and len(self.days) <= DAYS)
        for key, record in self.days.items():
            day_key(key)
            if not isinstance(record, Day):
                self.days[key] = Day(**record)

    def day(self, key):
        if key not in self.days:
            if len(self.days) >= DAYS:
                del self.days[min(self.days)]
            self.days[key] = Day()
        return self.days[key]

    def set_tracking(self, enabled, wall):
        if self.tracking == enabled:
            return
        if not enabled and self.last and self.last.date in self.days:
            self.days[self.last.date].gap(wall, 'Paused')
        self.tracking = enabled
        self.baseline = enabled
        if not self.trip:
            self.last = None

    def toggle_trip(self, wall):
        self.trip = not self.trip
        if self.trip:
            self.trip_steps = None
            self.trip_start = int(wall)
            self.trip_partial = False
        if not self.tracking:
            self.last = None

    def missing(self, wall, reason):
        if not self.last:
            return
        if self.tracking:
            self.day(self.last.date).gap(wall, reason)
        if self.trip:
            self.trip_partial = True
        self.last = None

    def observe(self, current):
        """Return credited daily steps, or None on baseline or discontinuity."""
        if not (self.tracking or self.trip):
            return
        old = self.last
        if old and current.epoch == old.epoch and current.taken <= old.taken:
            return
        self.last = current
        delta, reason = current.difference(old) if old else (None, '')
        if self.trip:
            if self.trip_steps is None:
                self.trip_steps = 0
            elif reason:
                self.trip_partial = True
            elif delta is not None:
                self.trip_steps += delta
        if not self.tracking:
            return
        if self.baseline:
            self.baseline = False
            delta = None
        if old and old.date != current.date and delta != 0:
            reason = reason or 'New day'
            if old.date in self.days:
                self.days[old.date].gap(current.wall, reason)
            delta = None
        day = self.day(current.date)
        if day.steps is None:
            day.steps = 0
            day.move_minutes = 0
            day.first = int(current.wall)
            delta = None
        if reason:
            day.gap(current.wall, reason)
        day.last = int(current.wall)
        if delta is not None:
            day.steps += delta
            if delta and day.move_minutes is not None:
                local = datetime.fromtimestamp(current.wall)
                day.move_minutes |= 1 << (local.hour*60+local.minute)
        return delta

    def quiet(self, hour):
        a, b = self.quiet_start, self.quiet_end
        return a <= hour < b if a <= b else hour >= a or hour < b

    def log_sleep(self, wall, key):
        if not self.sleep_start:
            self.sleep_start = int(wall)
            return True
        if not 0 < int(wall)-self.sleep_start <= 86400 or len(self.day(key).sleeps) >= 8:
            return False
        self.day(key).sleeps.append([self.sleep_start, int(wall)])
        self.sleep_start = 0
        return True


def path():
    return Path.home()/'.w2-daily.json'


def load():
    p = path()
    if not p.exists() and not p.is_symlink():
        return Daily()
    data = json.loads(read_bytes(p, LIMIT))
    require(type(data['version']) is int and data['version'] == 1)
    return Daily(**data['activity'])


def persist(state):
    raw = json.dumps(dict(version=1, activity=asdict(state)), separators=(',', ':'))
    require(len(raw) <= LIMIT and not path().is_symlink())
    save(path(), raw)
    return True


def export_path():
    path = documents()/'W2-activity.csv'
    require(not path.is_symlink() and (not path.exists() or path.is_file()))
    return path


def export(state, *, expected=...):
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(('local_date', 'steps_seen', 'first_utc', 'last_utc', 'gap_count',
                     'recent_gaps_utc', 'manual_water_ml', 'manual_sleep_seconds', 'manual_windows_utc',
                     'minutes_with_steps', 'hours_with_steps'))
    for key, day in sorted(state.days.items()):
        writer.writerow((key, day.steps, utc(day.first), utc(day.last), day.gap_count,
                         ' | '.join(utc(t)+' '+reason for t, reason in day.gaps), day.water, day.rest,
                         ' | '.join(utc(a)+' to '+utc(b) for a, b in day.sleeps), *day.activity()[1:]))
    dest = export_path()
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    if expected is not ...:
        require(file_stamp(dest) == expected)
    save(dest, stream.getvalue(), replace=expected is not None)
    return True
