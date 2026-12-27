"""Day, trip, and manual activity controls for the round watch shell."""
from copy import deepcopy
from datetime import date, timedelta
import time
from uuid import uuid4

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_daily import Daily, Day, Reading, REMIND, export, export_path, load, persist
from w2_services import durable_home, file_stamp
from w2_rings import GoalRings, LABELS, COLORS, readings


def hours(seconds):
    if 0 < seconds < 60:
        return f'{int(seconds)} s'
    return f'{int(seconds)//3600}h {int(seconds)//60%60:02}m'


def shown(steps):
    return '—' if steps is None else f'{steps:,}'


def local_day(wall):
    return time.strftime('%Y-%m-%d', time.localtime(wall))


class Everyday(GoalRings):
    def init_daily(self):
        self.daily_invalid = False
        try:
            self.daily = load()
        except (OSError, KeyError, ValueError, TypeError, RecursionError, OverflowError, AttributeError):
            self.daily = Daily()
            self.daily_invalid = True
        self.init_rings()
        self.daily_boot = self.boot_id or uuid4().hex
        self.daily_seen = self.breath_started = self.idle_since = None
        self.daily_notified = False
        self.daily_date = None
        self.sleep_note = ''
        self.daily_dirty = False
        self.daily_next = self.daily_retry = 0
        self.daily_error = self.daily_message = ''
        self.export_stamp = None
        self.erase_error = ''
        self.daily_after = 0

    def save_daily(self, immediate=True):
        self.daily_dirty = True
        if immediate:
            self.daily_next = self.daily_retry = 0
            self.flush_daily(time.monotonic())
        self.dirty = True

    def flush_daily(self, now):
        if (not self.daily_dirty or self.daily_invalid or 'daily-save' in self.jobs
                or now < max(self.daily_next, self.daily_retry)):
            return
        self.daily_dirty = False
        self.daily_next = now+60

        def done(ok):
            if not ok:
                self.daily_error = 'Save failed'
                self.daily_dirty = True
                self.daily_retry = time.monotonic()+60
            else:
                self.daily_error = ''
        self.submit('daily-save', persist, (deepcopy(self.daily),), done)

    def daily_status(self):
        if self.daily_invalid:
            return 'Unreadable history'
        if self.daily_error:
            return self.daily_error
        if self.daily_dirty and 'daily-save' not in self.jobs:
            return 'Pending'
        if 'daily-save' in self.jobs:
            return 'Saving…'
        return 'On device' if durable_home() else 'Until reboot'

    def daily_gap(self, reason):
        if self.daily.last:
            self.daily.missing(time.time(), reason)
            self.save_daily()
        self.idle_since = None

    def daily_sample(self, sample, wall):
        d = self.daily
        if not sample.usable:
            if sample.quality in ('off', 'denied', 'unavailable', 'unsupported', 'waiting'):
                self.daily_gap('Sensor off' if sample.quality == 'off' else 'No reading')
            return
        taken = sample.taken + self.slept
        zone = self.clock_zone or time.strftime('%Z') or 'Local'
        epoch = self.daily_boot+'/'+getattr(sample.value, 'epoch', '')
        current = Reading(int(sample.value), taken, wall, local_day(wall), zone, epoch,
                          getattr(sample.value, 'bits', 0))
        initial = not d.last or d.baseline or (d.trip and d.trip_steps is None)
        prior_raw = d.last.raw if d.last else None
        count = d.observe(current)
        if initial or (count is None and d.tracking) or time.monotonic() >= self.daily_next or count or (
                d.trip and current.raw != prior_raw):
            self.save_daily(initial or count is None and d.tracking)
        if count != 0 or not d.reminder or self.idle_since is None:
            self.idle_since, self.daily_notified = taken, False
        elif (not self.daily_notified and taken-self.idle_since >= d.reminder*60
              and not self.inbox.is_quiet and not d.quiet(time.localtime(wall).tm_hour)
              and not d.sleep_start and not self.training and not self.ringing and not self.recording):
            self.daily_notified = True
            self.inbox.post('Activity', 'Time to move?', f'No steps recorded for {d.reminder} minutes.')

    def daily_tick(self, now):
        if (self.daily.tracking or self.daily.trip) and self.providers.supported('steps'):
            sample = self.providers.read('steps', now)
            if (sample.taken != self.daily_seen and sample.taken >= self.daily_after
                    and sample.quality not in ('loading', 'stale')):
                self.daily_seen = sample.taken
                self.daily_sample(sample, time.time() - max(0, now-sample.taken))
        self.flush_daily(now)
        if self.breath_started is not None:
            if self.page != 'daybreath' or self.dimmed:
                self.breath_started = None
            elif now-self.breath_started < 60:
                self.last = now
            else:
                self.dirty = True
                self.breath_started = None

    def daily_toggle(self, trip=False):
        active = self.daily.trip if trip else self.daily.tracking
        if self.daily_invalid or (not active and not self.providers.supported('steps')):
            return
        self.daily_after = time.monotonic()
        if trip:
            self.daily.toggle_trip(time.time())
        else:
            self.daily.set_tracking(not self.daily.tracking, time.time())
            self.idle_since = None
        self.save_daily()

    def draw_daylog(self, now):
        self.header('Daily', action=True)
        self.icon(self.panel.action_x, 75, 'gear', BLUE, lambda: self.push('dayoptions'), 22)
        d = self.daily
        if self.daily_invalid:
            self.text(200, 152, 'Unreadable history', 21, GOLD)
            self.text(200, 196, 'File kept on device', 17)
            self.row_chip(265, 180, 'Reset…', lambda: self.push('dayerase'))
            return
        day = d.days.get(local_day(time.time()), Day())
        self.text(200, 125, 'Today · '+self.daily_status(), 16, GOLD if self.daily_error else SOFT, width=270)
        self.text(200, 166, shown(day.steps), 44, width=280)
        self.d.rounded_rectangle((85, 199, 315, 209), 5, CARD)
        part = min(1, (day.steps or 0)/d.goal)
        if part:
            self.d.rounded_rectangle((85, 199, 85+max(4, round(230*part)), 209), 5, MINT)
        supported = self.providers.supported('steps')
        if not supported:
            caption = 'Step sensor unavailable'
        elif d.tracking and not d.last:
            caption = 'Turn on in Steps' if self.data.get('steps') == '' else 'Waiting for sensor'
        else:
            caption = ('Partial · ' if day.gap_count else '')+f'Goal · {d.goal:,} steps'
        self.text(200, 228, caption, 17, GOLD if day.gap_count else MINT, width=293)
        if supported and d.tracking and not d.last:
            self.button((70, 107, 330, 242), lambda: self.push('steps'), 'Step counter', caption)
        else:
            self.button((70, 107, 330, 242), lambda: self.push('dayweek'), 'Today', shown(day.steps))
        self.pair_chip(132, 273, 128, 'Pause' if d.tracking else 'Track…',
                  self.daily_toggle if d.tracking else (lambda: self.push('daystart')) if supported else None,
                  MINT, INK, 46, 17)
        self.pair_chip(268, 273, 128, 'Trip · On' if d.trip else 'Trip', lambda: self.push('daytrip'),
                  CARD, BLUE, 46, 17)
        self.pair_chip(148, 330, 98, 'Week', lambda: self.push('dayweek'), height=45, size=16)
        self.pair_chip(252, 330, 98, 'Logs', lambda: self.push('daycare'), height=45, size=16)

    def draw_daystart(self, now):
        self.header('Track steps')
        for i, line in enumerate(('Read steps each minute', 'even with the screen dim.',
                                  'Keep up to 90 logged days.', 'Turn the sensor on in Steps.')):
            self.text(200, 126+i*31, line, 16, width=280)
        self.text(200, 253, self.daily_status(), 16, GOLD)
        def start():
            if not self.daily.tracking:
                self.daily_toggle()
            self.back()
        self.row_chip(308, 192, 'Start tracking', start, MINT, INK, 50, 18)

    def draw_daytrip(self, now):
        d = self.daily
        self.header('Trip')
        self.text(200, 140, shown(d.trip_steps), 42, MINT, width=268)
        label = 'Partial coverage' if d.trip_partial else 'Waiting for sensor' if d.trip and not d.last else (
            'Counting' if d.trip else 'Last trip' if d.trip_start else 'No trip yet')
        self.text(200, 183, label, 18, GOLD if d.trip_partial else SOFT)
        started = time.strftime('%d %b %H:%M', time.localtime(d.trip_start)) if d.trip_start else ''
        self.text(200, 218, 'From '+started if started else 'Starts at zero', 17)
        self.text(200, 249, 'Samples while dim · '+self.daily_status(), 15, SOFT, width=288)
        self.row_chip(307, 194, 'End trip' if d.trip else 'New trip',
                  (lambda: self.daily_toggle(True)) if d.trip or self.providers.supported('steps') else None,
                  CARD if d.trip else MINT, RED if d.trip else INK, 49, 18)

    def draw_dayoptions(self, now):
        d = self.daily
        def cycle(key, values):
            setattr(d, key, values[(values.index(getattr(d, key))+1) % len(values)])
            self.idle_since = None
            self.save_daily()
        if self.daily_invalid:
            self.dial_menu('Daily', [('gear', 'Reset history', '›', lambda: self.push('dayerase'))])
            return
        self.dial_menu('Daily', [
            ('hand', 'Goal', f'{d.goal:,}', None if self.goal_saving else lambda: self.edit_goal(0)),
            ('bell', 'Move after', f'{d.reminder} min' if d.reminder else 'Off',
             lambda: cycle('reminder', REMIND)),
            ('moon', 'Quiet from', f'{d.quiet_start:02}:00', lambda: cycle('quiet_start', range(24))),
            ('sun', 'Until', f'{d.quiet_end:02}:00', lambda: cycle('quiet_end', range(24))),
            ('hand', 'Step sensor', '›', lambda: self.push('steps')) if self.providers.supported('steps') else
            ('hand', 'Step sensor', 'Missing', None),
            ('download', 'Export CSV', '›', lambda: self.push('dayexport')),
            ('gear', 'Erase history', '›', lambda: self.push('dayerase')),
            ('info', 'Retry save', '›', self.save_daily) if self.daily_error else
            ('info', 'History', self.daily_status(), None),
        ])

    def draw_dayweek(self, now):
        selected = self.daily_date or date.today()
        d = self.daily
        rings = self.parents.get('dayweek') == 'goalrings'
        metric = self.ring_metric if rings else 0
        goal = self.activity_goals()[metric]
        self.header('Week', action=True)
        self.icon(self.panel.action_x, 75, 'info', BLUE, lambda: self.push('daytotals'), 22,
                  title='Week totals')
        if rings:
            self.row_chip(120, 207, LABELS[metric]+'  ›', self.cycle_metric, CARD, COLORS[metric], 36, 17)
        else:
            self.text(200, 119, selected.strftime('%a %d %b'), 18, BLUE)
        days = [selected-timedelta(days=n) for n in reversed(range(7))]
        rows = [d.days.get(key.isoformat(), Day()) for key in days]
        values = [readings(row)[metric] for row in rows]
        ceiling = max(goal, *(v or 0 for v in values))
        pitch, bar = (52, 15) if self.panel.square else (39, 10)
        hit = pitch//2-1
        for i, (key, row) in enumerate(zip(days, rows)):
            x = 200+pitch*(i-3)
            h = round(63*(values[i] or 0)/ceiling)
            color = GOLD if row.gap_count else COLORS[metric]
            self.d.rounded_rectangle((x-bar, 142, x+bar, 208), 8, CARD)
            if values[i] is not None:
                self.d.rounded_rectangle((x-bar, 208-max(h, 4), x+bar, 208), min(8, max(2, h//2)), color)
            self.text(x, 225, key.strftime('%a')[0], 15, BLUE if key == selected else SOFT)
            self.button((x-hit, 139, x+hit, 236), lambda k=key: self.day_detail(k),
                        key.strftime('%a %d %b'), shown(values[i])+' '+LABELS[metric])
        goal_y = 208-round(63*goal/ceiling)
        for x in range(200-3*pitch-bar-5, 200+3*pitch+bar+5, 9):
            self.d.line((x, goal_y, x+3, goal_y), SOFT)
        end = rows[-1]
        unit = ('step', 'active min', 'move hour')[metric] if values[-1] == 1 else LABELS[metric].lower()
        status = 'No readings' if values[-1] is None else shown(values[-1])+' '+unit
        if end.gap_count:
            status += ' · Partial'
        self.text(200, 257, status, 18, width=294)
        def shift(n):
            # Skip empty weeks without losing sparse manual entries.
            if n < 0:
                nearest = max(key for key in d.days if key < days[0].isoformat())
                self.daily_date = (selected-timedelta(days=7)
                                   if (selected-date.fromisoformat(nearest)).days < 14
                                   else date.fromisoformat(nearest))
            else:
                nearest = min((key for key in d.days if key > selected.isoformat()), default=date.today().isoformat())
                self.daily_date = min(date.today(), max(date.fromisoformat(nearest), selected+timedelta(days=7)))
        older = any(key < days[0].isoformat() for key in d.days)
        self.chip(116, 307, 68, '‹', (lambda: shift(-7)) if older else None)
        self.chip(200, 307, 92, 'Details', lambda: self.day_detail(selected), height=50, size=16)
        self.chip(284, 307, 68, '›', (lambda: shift(7)) if selected < date.today() else None)

    def draw_daytotals(self, now):
        selected = self.daily_date or date.today()
        metric = self.ring_metric if self.parents.get('dayweek') == 'goalrings' else 0
        goal = self.activity_goals()[metric]
        start = selected-timedelta(days=6)
        days = [self.daily.days.get((start+timedelta(days=i)).isoformat(), Day()) for i in range(7)]
        values = [readings(day)[metric] for day in days]
        known = [value for value in values if value is not None]
        self.header('Week totals')
        self.text(200, 117, start.strftime('%d %b')+' – '+selected.strftime('%d %b'), 16, SOFT)
        self.text(200, 154, LABELS[metric], 19, COLORS[metric])
        self.text(200, 194, shown(sum(known)) if known else '—', 33, COLORS[metric], width=310)
        count = len(known)
        self.text(200, 237, '1 day with readings' if count == 1 else f'{count} days with readings', 17, width=296)
        self.text(200, 269, f'Met goal · {sum(v >= goal for v in known)} of {len(known)}' if known
                  else 'No readings', 17, SOFT)
        self.text(200, 303, f'Partial · {sum(bool(day.gap_count) for day in days)}   Missing · {7-len(known)}',
                  16, GOLD, width=250)

    def day_detail(self, key):
        self.detail_date = key
        self.push('daydetail')

    def draw_daydetail(self, now):
        key = getattr(self, 'detail_date', date.today())
        day = self.daily.days.get(key.isoformat(), Day())
        self.header(key.strftime('%d %b'))
        def hm(stamp):
            return time.strftime('%H:%M', time.localtime(stamp))
        lines = [shown(day.steps)+' steps']
        if day.gap_count:
            lines.append(f'Partial · {day.gap_count} gaps' if day.gap_count != 1 else 'Partial · 1 gap')
        _, active, moving = readings(day)
        lines += ['Active min · '+shown(active), 'Move hours · '+shown(moving)]
        if day.first:
            lines.append('Seen '+hm(day.first)+' – '+hm(day.last))
        lines += [f'Water · {day.water} ml', 'Sleep · '+(hours(day.rest) if day.sleeps else '—')]
        for start, end in reversed(day.sleeps):
            fmt = '%H:%M:%S' if end-start < 60 else '%H:%M'
            lines.append(time.strftime(fmt, time.localtime(start))+' – '+time.strftime(fmt, time.localtime(end)))
        if day.gaps:
            lines.append('Recent gaps')
        lines.extend(hm(t)+'  '+reason for t, reason in reversed(day.gaps))
        self.lines(self.wrapped('\n'.join(lines)), 6, 123)
        if self.max_scroll:
            self.chip(200, 332, 150, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, height=44, size=16)

    def draw_daycare(self, now):
        day = self.daily.days.get(local_day(time.time()), Day())
        self.dial_menu('Logs', [
            ('sun', 'Water', f'{day.water} ml', lambda: self.push('daywater')),
            ('moon', 'Sleep', 'Started' if self.daily.sleep_start else hours(day.rest) if day.rest else '›',
             lambda: self.push('daysleep')),
            ('timer', 'Breathe', '1 min', lambda: self.push('daybreath')),
            ('graph', 'Today', '›', lambda: self.day_detail(date.today())),
        ])

    def draw_daywater(self, now):
        self.header('Water')
        key = local_day(time.time())
        water = self.daily.days.get(key, Day()).water
        self.text(200, 135, 'Logged today', 18, SOFT)
        self.text(200, 187, f'{water:,} ml', 38, BLUE)
        def change(n):
            self.daily.day(key).water = water+n
            self.save_daily()
        self.pair_chip(133, 254, 126, '− 250', (lambda: change(-250)) if water >= 250 else None, height=52)
        self.pair_chip(267, 254, 126, '+ 250', (lambda: change(250)) if water <= 39750 else None,
                  MINT, INK, 52)
        self.text(200, 317, self.daily_status(), 16, SOFT)

    def draw_daysleep(self, now):
        self.header('Sleep')
        key = local_day(time.time())
        d = self.daily
        day = d.days.get(key, Day())
        start = d.sleep_start
        self.text(200, 133, 'Manual log', 18, SOFT)
        self.text(200, 173, 'From '+time.strftime('%H:%M', time.localtime(start)) if start else (
            hours(day.rest) if day.sleeps else 'No log today'), 26, BLUE)
        self.text(200, 213, self.sleep_note or 'Saved on the day you wake', 16, SOFT, width=302)
        def log():
            stamp = time.time()
            if d.log_sleep(stamp, local_day(stamp)):
                self.sleep_note = ''
                self.save_daily()
            else:
                self.sleep_note = 'Check time or daily limit'
        def undo():
            if start:
                d.sleep_start = 0
            elif day.sleeps:
                day.sleeps.pop()
            self.sleep_note = ''
            self.save_daily()
        self.row_chip(268, 206, 'Wake now' if start else 'Start now', log, MINT, INK, 49)
        if start or day.sleeps:
            self.chip(200, 327, 164, 'Cancel' if start else 'Undo last', undo, height=44, size=16)

    def draw_daybreath(self, now):
        self.header('Breathe')
        active = self.breath_started is not None
        t = max(0, now-self.breath_started) if active else 0
        expand = t % 10 < 4
        level = (t%10)/4 if expand else (10-t%10)/6
        r = round(54+32*level)
        self.d.ellipse((200-r, 194-r, 200+r, 194+r), CARD, MINT if expand else BLUE, 4)
        self.text(200, 184, ('In' if expand else 'Out') if active else 'Slow', 20)
        self.text(200, 211, f'{max(0,60-int(t))} s' if active else '1 min', 16, SOFT)
        def toggle():
            self.breath_started = None if active else time.monotonic()
        self.chip(200, 321, 162, 'Stop' if active else 'Start', toggle, height=48)

    def review_daily_export(self):
        self.daily_message = ''
        self.export_stamp = None
        try:
            self.export_stamp = file_stamp(export_path())
        except (ValueError, OSError):
            self.daily_message = 'Check Documents'

    def draw_dayexport(self, now):
        self.header('Export')
        busy = 'daily-export' in self.jobs
        rows = len(self.daily.days)
        replace = self.export_stamp is not None
        label = 'Replace CSV' if replace else 'Export CSV'
        if self.daily_message in ('Check Documents', 'File changed', 'Export failed'):
            label = 'Review again'
        self.text(200, 124, f'{rows} logged day' + ('s' if rows != 1 else ''), 20)
        self.text(200, 156, 'Steps, gaps, water and sleep', 16, SOFT, width=286)
        self.text(200, 191, 'Documents / W2-activity.csv', 17, BLUE, width=320)
        self.text(200, 220, 'Replaces previous CSV' if replace else 'New private file', 15, GOLD if replace else SOFT)
        self.text(200, 246, 'Exporting…' if busy else self.daily_message or 'Plain text', 16, SOFT)

        def write():
            if self.page != 'dayexport' or self.dimmed or self.daily_invalid or 'daily-export' in self.jobs:
                return
            if label == 'Review again':
                self.review_daily_export()
                return
            stamp = self.export_stamp
            def worker(data):
                try:
                    if stamp != file_stamp(export_path()):
                        return 'File changed'
                    export(data, expected=stamp)
                except (ValueError, OSError):
                    return 'Export failed'
                return 'Saved'
            def done(result):
                if self.page == 'dayexport':
                    self.review_daily_export()
                    self.daily_message = result or 'Export failed'
                elif result != 'Saved':
                    self.inbox.post('Activity', 'Export failed')
            self.submit('daily-export', worker, (deepcopy(self.daily),), done)

        self.chip(200, 306, 196, label, None if busy or self.daily_invalid else write, MINT, INK, 48, 17)

    def draw_dayerase(self, now):
        self.header('Erase?')
        self.text(200, 131, 'Daily history and trip', 19, RED)
        self.text(200, 172, 'Resets tracking and logs.', 17)
        self.text(200, 205, 'Keeps workouts and CSV.', 17)
        self.text(200, 227, self.erase_error, 15, GOLD)
        def erase():
            if self.page != 'dayerase' or self.dimmed or 'daily-save' in self.jobs or 'daily-export' in self.jobs:
                return
            empty = Daily()
            try:
                persist(empty)
            except (OSError, ValueError):
                self.erase_error = 'Cannot save · retry'
                return
            self.daily = empty
            self.init_rings()
            self.daily_invalid = False
            self.daily_error = self.sleep_note = self.daily_message = ''
            self.daily_date = self.idle_since = None
            self.daily_dirty = False
            self.daily_retry = self.daily_next = 0
            self.go('daylog')
        busy = 'daily-export' in self.jobs or 'daily-save' in self.jobs
        self.row_chip(262, 210, 'Erase history', None if busy else erase, RED, INK, 48, 18)
        self.chip(200, 324, 150, 'Keep', self.back, height=45, size=17)
