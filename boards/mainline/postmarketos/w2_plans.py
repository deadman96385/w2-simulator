"""One dated source for the clock, Today, briefing and local event rules."""
from dataclasses import dataclass
import datetime as dt
from hashlib import sha256
import time

from w2_calendar import calendar_path, event_key
from w2_clock import calendar_span
from w2_records import INVALID
from w2_timed_fields import Window
from w2_timers import MAX_TIMERS, countdown
import w2_trip as trip

MAX_PLANS = 12
WHEN = ('Always', 'Weekdays', 'Weekend', 'Charging', 'Off charger')
EFFECTS = ('Off', 'Quiet', 'Notify', 'Open Today')
FOCUS = 'Focus'
BREAK = 'Break 5 min'
ON_FINISH = ('Quiet', BREAK, 'Open Today')


def digest(text):
    return sha256(text.encode()).hexdigest()


def identity(item):
    if item == FOCUS:
        return FOCUS
    if isinstance(item, trip.Item):
        if not item.service or not item.source:
            raise ValueError('No departure')
        # The service day and journey identify a saved card across predictions.
        data = item.source
        return digest('\n'.join([item.name]+[data[k] for k in
                      ('agency', 'route', 'direction', 'stop', 'service_day')]))
    key = event_key(item)
    if not key or not item.end:
        raise ValueError('No dated appointment')
    return digest(key)


def same_source(a, b):
    if isinstance(a, trip.Item) and isinstance(b, trip.Item):
        return a.name == b.name and a.source == b.source and a.state == b.state
    return a == b


def draft(item):
    card = isinstance(item, trip.Item)
    focus = item == FOCUS
    return dict(key=identity(item), kind='Trip' if card else FOCUS if focus else 'Event',
                source=item.name if card else '' if focus else item.when.date().isoformat(),
                leave=not focus, walk=12, prep=5, alert=True, notified=False,
                effect=BREAK if focus else 'Off', when='Always', ran=False, muted=False)


def valid(row):
    if type(row) is not dict or row.keys() != draft(FOCUS).keys():
        return False
    src, key = row['source'], row['key']
    if (not isinstance(src, str) or not isinstance(key, str)
            or row['effect'] not in (ON_FINISH if row['kind'] == FOCUS else EFFECTS) or row['when'] not in WHEN
            or any(type(row[k]) is not bool for k in ('leave','alert','notified','ran','muted'))
            or any(type(row[k]) is not int or not lo <= row[k] <= 120
                   for k, lo in [('walk',1), ('prep',0)])):
        return False
    if row['kind'] == FOCUS:
        return key == FOCUS and not src and not row['leave'] and row['effect'] != 'Off'
    if len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
        return False
    if row['kind'] == 'Trip':
        return (src.endswith('.card.json') and len(src) <= 220 and src.isprintable()
                and not src.startswith('.') and '/' not in src and '\\' not in src
                and row['leave'] and row['effect'] == 'Off')
    try:
        return (row['kind'] == 'Event' and (row['leave'] or row['effect'] != 'Off')
                and 1970 <= dt.date.fromisoformat(src).year <= 2099)
    except ValueError:
        return False


def resolve(rows, wall, cache=None):
    """Watch worker. Cache Calcurse output only while the file and zone are unchanged."""
    sources, days = {}, {}
    for row in rows:
        key = row['key']
        try:
            if row['kind'] == FOCUS:
                sources[key] = FOCUS
            elif row['kind'] == 'Trip':
                name = row['source']
                if name not in trip.read_index()['pins']:
                    continue
                item = trip.load_item(name, wall, departure_only=True)
                if item.service and identity(item) == key:
                    sources[key] = item
            else:
                date = dt.date.fromisoformat(row['source'])
                if date not in days:
                    path = calendar_path()
                    info = path.stat()
                    fingerprint = (path, info.st_ino, info.st_mtime_ns, info.st_size, date)
                    events = cache.get(fingerprint) if cache is not None else None
                    if events is None:
                        events = calendar_span(date, 1)
                        if cache is not None and events is not None:
                            if len(cache) >= MAX_PLANS:
                                cache.clear()
                            cache[fingerprint] = events
                    days[date] = events or []
                matches = [e for e in days[date] if e.end and event_key(e) and identity(e) == key]
                if len(matches) == 1:
                    sources[key] = matches[0]
        except INVALID:
            continue
    return sources


@dataclass(frozen=True)
class Journey:
    ready: float
    leave: float
    start: float
    source: str
    platform: str = ''

    def clock(self, when):
        return time.strftime('%H:%M', time.localtime(when))

    def label(self, wall):
        if wall < self.ready:
            return 'Get ready '+self.clock(self.ready)
        if wall < self.leave:
            return 'Leave '+self.clock(self.leave)
        if self.platform and wall >= self.start-300:
            return 'Plat '+self.platform
        return self.source+' '+self.clock(self.start)


def journey(row, item, wall):
    if item is None or item == FOCUS:
        return
    platform = ''
    if row['kind'] == 'Trip':
        data = item.service
        if item.state == 'Cancelled' or wall >= data['expires']:
            return
        fresh = data['updated'] is not None and 0 <= wall-data['updated'] < 90
        predicted = fresh and data['predicted']
        start = predicted or data['scheduled']
        source = 'Due' if predicted else 'Sched'
        if fresh:
            platform = data['platform']
    else:
        start, source = item.when.timestamp(), 'Event'
    leave = start-row['walk']*60
    return Journey(leave-row['prep']*60, leave, start, source, platform)


def eligible(when, wall, charging):
    weekday = time.localtime(wall).tm_wday < 5
    return {'Always':True, 'Weekdays':weekday, 'Weekend':not weekday,
            'Charging':charging, 'Off charger':not charging}[when]


class PlanEngine:
    def init_plans(self):
        rows = self.opts['plans']
        if (len(rows) > MAX_PLANS or not all(map(valid, rows))
                or len({row['key'] for row in rows}) != len(rows)):
            self.opts['plans'] = []
        self.focus_quiet_until = 0
        self.context_draft = self.plan_item = None
        self.context_error = ''
        self.plan_zone = None
        self.plan_signature = None
        self.invalidate_plans()

    def invalidate_plans(self):
        self.plan_sources = {}
        self.plan_cache = {}
        self.plan_read = self.plan_check = self.plan_wall = 0
        self.dirty = True

    def move_plans(self, old, new, series):
        if not old or not event_key(old):
            return
        for row in self.opts['plans'][:]:
            if row['kind'] != 'Event':
                continue
            item = self.plan_sources.get(row['key'])
            if row['key'] == identity(old):
                if new and new.end and event_key(new):
                    row.update(source=new.when.date().isoformat(), key=identity(new))
                else:
                    self.opts['plans'].remove(row)
            elif series and item and item.source == old.source:
                self.opts['plans'].remove(row)
        self.invalidate_plans()

    def next_plan(self, wall):
        if self.alerts_private or self.dimmed or self.concealed:
            return
        choices = []
        for row in self.opts['plans']:
            if row['leave']:
                item = self.plan_sources.get(row['key'])
                j = journey(row, item, wall)
                if j and j.ready-1800 <= wall < j.start:
                    choices.append((j.leave if j.leave > wall else j.start, row['key'], j, item))
        if choices:
            _, key, j, item = min(choices)
            text = j.label(wall)
            compact = 'Platform ›' if text.startswith('Plat ') else text
            if self.panel.square and len(text) < 16:
                text += ' · '+item.title
            return Window(key, j.ready-1800, j.start, j.start, text, key, 'plan', compact=compact)

    def open_plan_source(self, entry):
        generation = self.page_generation
        def checked(data):
            if generation != self.page_generation or self.concealed or self.dimmed or self.alerts_private:
                return
            item = (data or {}).get(entry.key)
            if not item or entry != self.next_plan(time.time()) or not same_source(item, self.plan_sources.get(entry.key)):
                self.invalidate_plans()
                self.inbox.post('Plans', 'Check for changes')
            elif isinstance(item, trip.Item):
                self.trip_card = item
                self.push('tripview')
            else:
                self.show_event(item)
        rows = [dict(r) for r in self.opts['plans'] if r['key'] == entry.key]
        self.submit('plan-open', resolve, (rows, time.time()), checked)

    def run_plan(self, row, wall):
        effect = row['effect']
        event = row['kind']
        if self.opts['auto_paused']:
            outcome = 'Paused'
        elif not eligible(row['when'], wall, self.charging):
            outcome = 'Condition unmet'
        elif effect == BREAK and (self.ringing or self.active_mode or self.workout_locked):
            outcome = 'Watch in use'
        elif effect == 'Open Today' and (self.page != 'home' or self.dimmed or self.concealed
                or self.active_mode or self.ringing or self.workout_locked or self.take or self.alerts_private):
            outcome = 'Watch in use'
        else:
            outcome = effect
            if effect == 'Quiet':
                if event == FOCUS:
                    self.focus_quiet_until = time.clock_gettime(time.CLOCK_BOOTTIME)+600
                self.inbox.banner_until = 0
            elif effect == 'Open Today':
                self.push('today')
            elif effect == BREAK:
                # Never replace a running, edited, interrupted or paused countdown.
                timer = next((t for t in self.timers if t['name'] == 'Focus break'), None)
                if timer and (timer['due'] is not None or self.timer_paused(timer) or
                              timer['uncertain'] or timer['preset'] != 300 or timer['loop']):
                    outcome = 'Timer in use'
                elif not timer and len(self.timers) >= MAX_TIMERS:
                    outcome = 'Timers full'
                else:
                    if not timer:
                        timer = countdown('Focus break', 300)
                        self.timers.append(timer)
                    self.command_timer(timer, 'toggle')
            elif effect == 'Notify':
                self.inbox.post('Routines', 'Event started')
        self.auto_history.appendleft((time.strftime('%H:%M'), event, outcome))
        self.dirty = True
        return outcome == effect

    def focus_completed(self):
        for row in self.opts['plans']:
            if row['kind'] == FOCUS:
                self.run_plan(row, time.time())
                self.update_plan_quiet(time.time())

    def update_plan_quiet(self, wall):
        if self.opts['auto_paused']:
            self.focus_quiet_until = 0
        quiet = self.focus_quiet_until > time.clock_gettime(time.CLOCK_BOOTTIME)
        for row in self.opts['plans']:
            if row['kind'] != 'Event' or row['effect'] != 'Quiet' or not row['ran'] or row['muted']:
                continue
            item = self.plan_sources.get(row['key'])
            if self.opts['auto_paused']:
                row['muted'] = True
            elif item and item.when.timestamp() <= wall < item.end.timestamp():
                quiet = True
        if self.inbox.rule_quiet != quiet:
            self.inbox.rule_quiet = quiet
            self.dirty = True

    def end_plan_quiet(self):
        self.focus_quiet_until = 0
        for row in self.opts['plans']:
            item = self.plan_sources.get(row['key'])
            if row['kind'] == 'Event' and row['ran'] and row['effect'] == 'Quiet' and item:
                row['muted'] = True
        self.inbox.rule_quiet = False
        self.auto_history.appendleft((time.strftime('%H:%M'), 'Quiet', 'Stopped manually'))

    def plans_tick(self, wall):
        rows = self.opts['plans']
        if not rows and not self.inbox.rule_quiet:
            return
        if wall < self.plan_wall or self.plan_zone != self.clock_zone:
            self.invalidate_plans()
            self.plan_zone = self.clock_zone
        self.plan_wall = wall
        if wall >= self.plan_check and 'plan-sources' not in self.jobs and any(r['kind'] != FOCUS for r in rows):
            self.plan_check = wall+15
            cache = self.plan_cache
            def loaded(sources):
                if cache is self.plan_cache:
                    self.plan_sources = sources or {}
                    self.plan_read = wall
            self.submit('plan-sources', resolve, ([dict(r) for r in rows], wall, cache), loaded)
        for row in rows:
            item = self.plan_sources.get(row['key'])
            j = journey(row, item, wall)
            if not j:
                continue
            if row['kind'] == 'Event' and row['effect'] != 'Off' and not row['ran'] and wall >= j.start:
                # Never act on a cached file from before the boundary. An
                # update or cancellation may have landed in the last 15 s.
                if self.plan_read < j.start:
                    if 'plan-sources' not in self.jobs:
                        self.plan_check = 0
                    continue
                row['ran'] = True
                if wall < item.end.timestamp() and (row['effect'] == 'Quiet' or wall < j.start+90):
                    row['muted'] = not self.run_plan(row, wall)
            if row['leave'] and row['alert'] and not row['notified'] and wall >= j.ready:
                if self.plan_read < j.ready:
                    if 'plan-sources' not in self.jobs:
                        self.plan_check = 0
                    continue
                row['notified'] = True
                if wall < j.start and wall < j.ready+90:
                    self.inbox.post('Plans', 'Get ready', 'Leave '+j.clock(j.leave))
        self.update_plan_quiet(wall)
        signature = self.next_plan(wall)
        if signature != self.plan_signature:
            self.plan_signature = signature
            self.dirty = True
