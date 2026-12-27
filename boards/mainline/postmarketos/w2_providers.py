"""Shared, demand-driven samples for the native shell. No worker per subscriber."""
from dataclasses import dataclass, replace
import errno


@dataclass(frozen=True)
class Source:
    capability: str
    origin: str
    unit: str
    page: str
    interval: float


SOURCES = {
    'steps': Source('iio', 'BHA250', 'steps', 'steps', 2),
    'accel': Source('iio', 'IIO', 'raw', 'motion', .5),
    'anglvel': Source('iio', 'IIO', 'raw', 'motion', .5),
    'magn': Source('iio', 'IIO', 'raw', 'motion', .5),
    'gps': Source('gnss', 'gpsd', 'degrees', 'gps', 2),
}


@dataclass(frozen=True)
class Sample:
    key: str
    value: object
    quality: str
    taken: float
    expiry: float

    @property
    def source(self):
        return SOURCES[self.key]

    @property
    def usable(self):
        return self.quality in ('fresh', 'simulated')


class StepCount(str):
    """Keep the source's counter width and device instance with a displayable reading."""
    def __new__(cls, value, epoch='', bits=0):
        result = super().__new__(cls, value)
        result.epoch, result.bits = epoch, bits
        return result


def step_delta(before, value, elapsed, limit, bits=0):
    # Reject jumps above eight steps a second, with slack for quantised event delivery.
    # A decrease only qualifies as a wrap on a known, continuous counter.
    if not 0 < elapsed <= limit:
        return None, 'Sample gap'
    delta = value-before
    if delta < 0:
        if not bits or max(before, value) >= 1 << bits:
            return None, 'Counter reset'
        delta += 1 << bits
    if delta > 8*elapsed + 4:
        return None, 'Counter reset' if value < before else 'Counter jump'
    return delta, ''


def measure(reader, key):
    try:
        value = reader(key)
    except PermissionError:
        return None, 'denied'
    except OSError as exc:
        return None, 'waiting' if key == 'steps' and exc.errno == errno.ENODATA else 'unavailable'
    except (ValueError, TypeError, KeyError):
        return None, 'unavailable'
    if value is None:
        return None, 'waiting' if key == 'gps' else 'unavailable'
    if key == 'steps':
        if value == '':
            return '', 'off'
        if not str(value).isascii() or not str(value).isdigit():
            return None, 'unavailable'
        if len(str(value)) > 10 or int(value) >= 1 << (getattr(value, 'bits', 0) or 32):
            return None, 'unavailable'
        if not isinstance(value, StepCount):
            value = StepCount(value)
    return value, 'fresh'


class Providers:
    def __init__(self, registry, data, simulated=False):
        self.registry = registry
        self.data = data
        self.simulated = simulated
        self.owners = {}
        self.cache = {}
        self.next = {}
        self.generation = dict.fromkeys(SOURCES, 0)

    def supported(self, key):
        return self.registry.supports(SOURCES[key].capability)

    def read(self, key, now):
        if not self.supported(key):
            return Sample(key, None, 'unsupported', now, now)
        if key not in self.owners:
            return Sample(key, None, 'off', now, now)
        sample = self.cache.get(key)
        if not sample:
            return Sample(key, None, 'loading', now, now)
        if sample.usable and now >= sample.expiry:
            return replace(sample, quality='stale', value=None)
        return sample

    def invalidate(self, key):
        self.generation[key] += 1
        self.cache.pop(key, None)
        self.next.pop(key, None)
        self.data.pop(key, None)

    def reset(self):
        for key in tuple(self.owners):
            self.invalidate(key)
        self.owners.clear()

    def sync(self, requests, now, submit, jobs, reader):
        """Reconcile (owner, key, period) leases before collecting worker results."""
        owners = {}
        for owner, key, period in requests:
            if self.supported(key):
                owners.setdefault(key, {})[owner] = max(period, SOURCES[key].interval)
        for key in self.owners.keys() - owners.keys():
            self.invalidate(key)
            if key in jobs:
                jobs[key][0].cancel()
        self.owners = owners
        changed = False
        for key, subscribers in owners.items():
            period = min(subscribers.values())
            sample = self.read(key, now)
            if sample.quality == 'stale' and key in self.data:
                self.data.pop(key)
                changed = True
            if key in jobs or now < min(self.next.get(key, 0), sample.taken + period):
                continue
            self.next[key] = now + period

            def done(result, k=key, ticket=self.generation[key], ttl=max(5, period * 2)):
                if ticket != self.generation[k] or k not in self.owners:
                    return
                value, quality = result or (None, 'unavailable')
                if quality == 'fresh' and self.simulated and k == 'gps':
                    quality = 'simulated'
                self.cache[k] = Sample(k, value, quality, now, now + ttl)
                self.data[k] = value

            submit(key, measure, (reader, key), done)
        return changed
