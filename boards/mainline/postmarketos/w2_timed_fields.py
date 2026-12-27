"""Local, bounded watch-face timelines. Only the visible date field subscribes."""
from dataclasses import dataclass
from datetime import datetime
import math

from w2_records import INVALID
from w2_trip import LIMIT, read_index, load_item


@dataclass(frozen=True)
class Window:
    key: str
    start: float
    end: float
    expires: float
    text: str
    action: str
    privacy: str
    available: float = -math.inf
    compact: str = ""

    def __post_init__(self):
        if (not self.key or not self.text or not self.action or not self.privacy
                or not math.isfinite(self.start) or not math.isfinite(self.end)
                or not max(self.start, self.available) < min(self.end, self.expires)):
            raise ValueError('Invalid face window')


@dataclass(frozen=True)
class Timeline:
    windows: tuple = ()

    def __post_init__(self):
        if (not isinstance(self.windows, tuple) or len(self.windows) > LIMIT*3
                or len({w.key for w in self.windows}) != len(self.windows)):
            raise ValueError('Invalid face timeline')

    def at(self, now, grants):
        """None delegates to the ordinary field with its original tap target."""
        active = (w for w in self.windows if w.privacy in grants
                  and max(w.start, w.available) <= now < min(w.end, w.expires))
        return min(active, key=lambda w: (w.end-w.start, w.key), default=None)

    def boundary(self, now):
        return min((when for w in self.windows for when in (max(w.start, w.available), min(w.end, w.expires))
                    if when > now), default=math.inf)


def departure_windows(name, state, service):
    if state == 'Cancelled':
        return ()
    scheduled = service['scheduled']
    until = service['expires']
    updated = service['updated']
    windows = []

    def add(tag, start, end, expiry, text, available=-math.inf):
        if max(start, available) < min(end, expiry):
            windows.append(Window(name+'/'+tag, start, end, expiry, text, name, 'travel', available,
                                  'Platform ›' if tag == 'platform' else ''))

    def clock(moment):
        return datetime.fromtimestamp(moment, service['zone']).strftime('%H:%M')

    # A schedule is usable offline. A prediction and its platform have a
    # separate lifetime measured from this service's own update.
    available = -math.inf
    if state == 'Ready' and updated is not None:
        fresh_until = updated+90
        moment = service['predicted'] or scheduled
        if service['predicted']:
            add('expected', moment-1800, moment,
                min(until, fresh_until), 'Due '+clock(moment), updated)
            available = fresh_until
        if service['platform']:
            add('platform', moment-300, moment,
                min(until, fresh_until), 'Plat '+service['platform'], updated)
    add('schedule', scheduled-1800, scheduled, until, 'Sched '+clock(scheduled), available)
    return tuple(windows)


def pinned_services(now):
    """Read just departure records on a worker, without decoding images or routes."""
    for name in read_index()['pins']:
        if not name.endswith('.card.json'):
            continue
        try:
            card = load_item(name, now, departure_only=True)
            if card.service and card.state != 'Cancelled':
                yield name, card.title, card.state, card.service
        except INVALID:
            continue


def pinned_timeline(now):
    windows = []
    for name, _, state, service in pinned_services(now):
        try:
            windows.extend(departure_windows(name, state, service))
        except INVALID:
            continue
    return Timeline(tuple(windows))

