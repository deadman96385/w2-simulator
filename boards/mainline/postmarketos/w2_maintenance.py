"""Persistent, single-writer work queue. Run one bounded step on a shell worker."""
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import shutil
import re
import time
from threading import RLock

from w2_delivery import (BLOCK, RESERVE, Expired, Local, Remote, Request, append, digest,
                         publish, validate)
from w2_device import read
from w2_records import read_bytes, require
from w2_services import Forecast, WeatherHour, save, weather

_forecast_lock = RLock()
MAX_JOBS = 16
REFRESH = 7200
TERMINAL = ('Complete', 'Expired', 'Cancelled', 'Check source', 'Changed locally')
OWNER = {'Map': 'Maps', 'Sync': 'Collections', 'Weather': 'Weather', 'Route': 'Routes', 'Departure': 'Travel', 'Guide': 'Travel',
         'Photo': 'Gallery', 'Picture': 'Gallery', 'Audio': 'Music', 'Face': 'Face studio', 'Backup': 'Backup'}


@dataclass(frozen=True)
class Conditions:
    charging: bool
    wifi: bool
    hot: bool
    free: int


def conditions():
    base = Path('/sys/class/power_supply')
    usb = read(base/'mt6350-usb/online', read(base/'usb/online'))
    status = read(base/'mt6350-battery/status', read(base/'battery/status'))
    charging = usb == '1' or status in ('Charging', 'Full')
    # Do not wake NetworkManager for an availability check.
    link = read('/sys/class/net/wlan0/operstate') == 'up'
    routes = [line.split() for line in read('/proc/net/route').splitlines()]
    defaults = [r for r in routes if len(r) >= 8 and r[1] == r[7] == '00000000']
    wifi = link and bool(defaults) and all(r[0] == 'wlan0' for r in defaults)
    hot = False
    for zone in Path('/sys/class/thermal').glob('thermal_zone*'):
        temp = read(zone/'temp')
        if temp.isdigit():
            for path in zone.glob('trip_point_*_temp'):
                point = read(path)
                if (read(path.with_name(path.name[:-4]+'type')) in ('passive', 'hot', 'critical')
                        and point.isdigit() and 0 < int(point) <= int(temp)):
                    hot = True
    return Conditions(charging, wifi, hot, shutil.disk_usage(Path.home()).free)


def cache_path():
    return Path.home()/'.w2-forecast.json'


def cached():
    try:
        obj = json.loads(read_bytes(cache_path(), 32768))
        require(obj['version'] == 1 and type(obj['when']) is int and 0 < obj['when'] < 2**33)
        require(isinstance(obj['city'], str) and 1 <= len(obj['city']) <= 80)
        forecast = Forecast(*obj['forecast'])
        require(len(forecast.hours) <= 5)
        for n, limit in ((forecast.wind, 600), (forecast.uv, 40)):
            require(n is None or (type(n) is int and 0 <= n <= limit))
        for stamp in (forecast.sunrise, forecast.sunset):
            require(isinstance(stamp, str) and (not stamp or re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', stamp)))
        hours = tuple(WeatherHour(*h) for h in forecast.hours)
        for sample in (forecast, *hours):
            require(isinstance(sample.sky, str) and type(sample.temp) is int)
            for n in (sample.high, sample.low):
                require(n is None or type(n) is int)
        require(all(isinstance(v, str) for v in (forecast.city, forecast.outlook, forecast.stamp)))
        require(type(forecast.later) is int)
        for hour in hours:
            require(isinstance(hour.time, str) and (hour.rain is None or type(hour.rain) is int))
        return obj['city'], forecast._replace(hours=hours), obj['when']
    except (OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError):
        return '', None, 0


def store_forecast(city, result, when):
    require(isinstance(result, Forecast))
    data = json.dumps(dict(version=1, city=city, when=int(when), forecast=result))
    require(len(data) <= 32768 and not cache_path().is_symlink())
    with _forecast_lock:
        save(cache_path(), data)


def age_label(when, now):
    if not when:
        return ''
    seconds = int(now - when)
    if seconds < 0:
        return 'Check clock'
    if seconds < 60:
        return 'Just now'
    if seconds >= 86400:
        return f'{seconds//86400} d ago'
    return f'{seconds//60} min ago' if seconds < 3600 else f'{seconds//3600} h ago'


@dataclass
class Job:
    request: Request
    automatic: bool
    due: int
    once: bool = False
    paused: bool = False
    state: str = 'Queued'
    last: str = ''
    finished: int = 0
    version: str = ''
    total: int = 0
    offset: int = 0
    prior: str = ''
    prior_version: str = ''
    publishing: str = ''
    transferred: int = 0
    starts: int = 0

    def __post_init__(self):
        require(all(type(b) is bool for b in (self.automatic, self.once, self.paused)))
        require(all(type(x) is int and x >= 0 for x in
                    (self.due, self.offset, self.total, self.finished, self.transferred, self.starts)))
        require(self.offset <= self.total <= self.request.limit)
        require(all(isinstance(s, str) and len(s) <= 200 for s in
                    (self.last, self.state, self.version, self.prior, self.prior_version, self.publishing)))
        require(not any(c in self.version for c in '\r\n'))

    @property
    def ident(self):
        return self.request.ident

    def waiting(self, env, priority, now):
        if self.state in TERMINAL:
            return self.state
        if self.request.expires and now >= self.request.expires:
            return 'Expired'
        if self.paused:
            return 'Paused'
        if now < self.request.earliest or (now < self.due and not self.once):
            return 'Scheduled'
        if priority:
            return priority
        if env.hot:
            return 'Cooling down'
        if env.free < RESERVE+max(0, (self.total or self.request.estimated or self.request.limit)-self.offset):
            return 'Out of space'
        if self.automatic and not self.once and not env.charging:
            return 'Waiting for charging'
        if self.request.network == 'Wi-Fi' and not env.wifi:
            return 'Waiting for Wi-Fi'
        return ''


def reader(spec):
    return Remote(spec) if spec.network == 'Wi-Fi' else Local(spec)


class Scheduler:
    """The shell only sees snapshots. A command wakes the queue without parallel writers."""
    def __init__(self, observe=conditions, source=reader, forecast=weather, clock=time.time):
        self.observe, self.source, self.forecast, self.clock = observe, source, forecast, clock
        self.path = Path.home()/'.w2-maintenance.json'
        self.jobs = {}
        self.verified = set()
        self.error = ''
        self.changes = None
        self.reload()

    def reload(self):
        self.verified.clear()
        try:
            if not self.path.exists() and not self.path.is_symlink():
                self.jobs = {}
                return
            data = json.loads(read_bytes(self.path, 131072))
            require(data['version'] == 1 and len(data['jobs']) <= MAX_JOBS)
            entries = []
            for item in data['jobs']:
                spec = Request(**item.pop('request'))
                entries.append(Job(spec, **item))
            self.jobs = {j.ident:j for j in entries}
            require(len(entries) == len(self.jobs))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
            self.jobs = {}
            self.error = 'Check queue file'

    def persist(self):
        require(not self.path.is_symlink())
        data = json.dumps(dict(version=1, jobs=[asdict(j) for j in self.jobs.values()]))
        require(len(data) <= 131072)
        save(self.path, data)

    def clear_part(self, job):
        self.verified.discard(job.ident)
        if job.request.kind != 'Weather':
            partial, _ = job.request.paths()
            partial.unlink(missing_ok=True)
        job.offset = job.total = 0
        job.version = job.publishing = ''

    def command(self, op, arg):
        if op == 'city':
            for entry in self.jobs.values():
                if entry.request.kind == 'Weather' and entry.request.source != arg:
                    entry.state, entry.paused = 'Cancelled', False
            return
        if op in ('schedule', 'download'):
            spec = arg
            old = self.jobs.get(spec.ident)
            if old and (old.request != spec or old.state == 'Check source' and old.offset == old.total):
                self.clear_part(old)
            require(old or len(self.jobs) < MAX_JOBS)
            if spec.kind == 'Weather':
                for entry in self.jobs.values():
                    if entry.request.kind == 'Weather' and entry.ident != spec.ident:
                        entry.state = 'Cancelled'
            if old and old.request == spec:
                old.automatic, old.once, old.paused = op == 'schedule', False, False
                old.due, old.state = spec.earliest, 'Queued'
            else:
                item = Job(spec, op == 'schedule', spec.earliest)
                if old:
                    item.prior = old.prior
                self.jobs[spec.ident] = item
            self.verified.discard(spec.ident)
            return
        job = self.jobs[arg]
        self.verified.discard(job.ident)
        if op == 'cancel':
            self.clear_part(job)
            job.state, job.paused = 'Cancelled', False
        elif op == 'forget':
            require(job.state in TERMINAL)
            self.clear_part(job)
            del self.jobs[arg]
        elif op == 'pause':
            require(job.state not in TERMINAL)
            job.paused = True
        elif op in ('once', 'resume'):
            require(job.state not in ('Expired', 'Changed locally'))
            if job.state == 'Check source' and job.offset == job.total:
                self.clear_part(job)
            job.paused = False
            job.state = 'Queued'
            if op == 'once':
                job.once = True
        else:
            raise ValueError('Unsupported operation')

    def completed(self, job, reason, now):
        job.finished = int(now)
        job.last = reason
        job.once = False
        job.publishing = ''
        self.verified.discard(job.ident)
        if job.automatic:
            job.due = int(now)+REFRESH
            job.state = 'Scheduled'
        else:
            job.state = 'Complete'

    def guard(self, job, priority):
        # Check again before a transfer and activation, including after a slow socket read.
        reason = job.waiting(self.observe(), priority(), self.clock())
        if reason:
            if reason == 'Expired':
                self.clear_part(job)
            self.verified.discard(job.ident)
            job.state = reason
            return False
        return True

    def step(self, job, priority):
        spec = job.request
        if spec.kind == 'Weather':
            city = cached()[0]
            if city and city != spec.source:
                job.state = 'Cancelled'
                return
            job.starts += 1
            result = self.forecast(spec.source)
            with _forecast_lock:
                if self.guard(job, priority):
                    if cached()[0] not in ('', spec.source):
                        job.state = 'Cancelled'
                        return
                    now = self.clock()
                    store_forecast(spec.source, result, now)
                    self.changes = spec.source, result, int(now)
                    self.completed(job, 'Updated', now)
            return

        part, target = spec.paths()
        require(not target.is_symlink() and not part.is_symlink())
        if job.ident not in self.verified:
            previous = digest(target) if target.exists() else ''
            if job.publishing and previous == job.publishing:
                job.prior = previous
                job.prior_version = job.version
                self.completed(job, 'Updated', self.clock())
                return
            if previous and previous != job.prior:
                # Forgetting drops ownership. Reattach only to identical approved bytes.
                expected = spec.sha256
                if not job.prior and spec.network == 'Local':
                    local = Local(spec)
                    before = local.metadata()
                    require(before[1] <= spec.limit)
                    expected = digest(local.path)
                    require(before == local.metadata())
                if job.prior or previous != expected:
                    job.state = 'Changed locally'
                    return
                validate(spec, target, self.clock())
                size = target.stat().st_size
                require(size <= spec.limit)
                job.prior = previous
                job.total = job.offset = size
                self.completed(job, 'Unchanged', self.clock())
                return
            source = self.source(spec)
            version, total = source.metadata()
            require(0 < total <= spec.limit)
            job.starts += 1
            if previous and job.prior_version == version and job.total == total and not part.exists():
                if spec.kind == 'Departure':
                    validate(spec, target, self.clock())
                self.completed(job, 'Unchanged', self.clock())
                return
            if (version != job.version or total != job.total or not part.exists()
                    or part.stat().st_size != job.offset):
                self.clear_part(job)
                job.version, job.total = version, total
            self.verified.add(job.ident)

        if job.offset < job.total:
            if not self.guard(job, priority):
                return
            source = self.source(spec)
            need = min(BLOCK, job.total-job.offset)
            block = source.read(job.version, job.offset, need, job.total)
            require(len(block) == need)
            job.transferred += need
            if not self.guard(job, priority):
                return
            append(part, job.offset, block)
            job.offset += need
        if job.offset < job.total:
            job.state = 'Copying'
            return
        checksum = digest(part)
        if spec.network == 'Local':
            local = Local(spec)
            require(local.metadata() == (job.version, job.total))
            require(checksum == digest(local.path) and local.metadata() == (job.version, job.total))
        require(not spec.sha256 or spec.sha256 == checksum)
        validate(spec, part, self.clock())
        if not self.guard(job, priority):
            return
        require(not target.is_symlink())
        if target.exists() and digest(target) != job.prior:
            job.state = 'Changed locally'
            return
        # Record intent first so a reboot between rename and bookkeeping is idempotent.
        job.publishing = checksum
        self.persist()
        publish(part, target)
        job.prior = checksum
        job.prior_version = job.version
        self.completed(job, 'Updated', self.clock())

    def advance(self, operation=None, priority=lambda: ''):
        self.changes = None
        if self.error:
            return [], self.error, None
        previous = deepcopy(self.jobs)
        try:
            if operation:
                self.command(*operation)
            env, now = self.observe(), self.clock()
            todo = []
            for job in self.jobs.values():
                state = job.waiting(env, priority(), now)
                if state:
                    if state == 'Expired' and job.state != state:
                        self.clear_part(job)
                    self.verified.discard(job.ident)
                    job.state = state
                else:
                    job.state = 'Queued'
                    todo.append(job)
            if todo:
                def rank(job):
                    return (not job.once and job.automatic, job.request.expires or 2**34,
                            job.request.kind not in ('Departure', 'Weather'), job.due)
                current = min(todo, key=rank)
                try:
                    self.step(current, priority)
                except Expired:
                    self.clear_part(current)
                    current.state = 'Expired'
                except Exception:
                    # A failed operation never deletes the last complete item. No retry loop.
                    self.verified.discard(current.ident)
                    if self.guard(current, priority):
                        current.state = 'Check source'
                        current.last = 'Update failed'
            if previous != self.jobs:
                self.persist()
            return deepcopy(list(self.jobs.values())), '', self.changes
        except (OSError, ValueError, KeyError, TypeError):
            self.reload()
            return deepcopy(list(self.jobs.values())), self.error or 'Cannot save queue', None

