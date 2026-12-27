"""Watch power, sample coverage, charger events and user-selected limits."""
from collections import Counter, deque
from math import ceil
from dataclasses import dataclass
import time

from w2_art import BLUE, CARD, GOLD, MINT, PINK, SOFT, dial, face
from w2_device import battery_sample, current_graph
from w2_policy import state, SECONDS

THRESHOLDS = (0, 5, 10, 15, 20, 25, 30)
PROFILES = {'eco': 'Saver', 'normal': 'Balanced'}
GAP = 45
WINDOW = 6 * 3600


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def mhz(value):
    return f'{value//1000} MHz' if value else '—'


def remaining(info):
    return max(0, ceil(info.get('due', 0)-elapsed()))


def duration(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f'{seconds}s'
    if seconds < 3600:
        return f'{seconds//60}m {seconds%60:02}s'
    return f'{seconds//3600}h {seconds//60%60:02}m'


@dataclass(frozen=True)
class Charge:
    taken: float
    percent: int | None
    change: str
    screen: bool
    gps: bool
    audio: bool


def charge_graph(points, end):
    runs = []
    previous = None
    for row in points:
        if row.percent is None:
            previous = None
            continue
        if previous is None or not 0 < row.taken - previous < GAP:
            runs.append([])
        runs[-1].append((row.taken-end, row.percent))
        previous = row.taken
    return runs


def coverage(runs, span):
    seen = sum(run[-1][0]-run[0][0] for run in runs)
    return duration(seen), duration(max(0, span-seen))


def usage(points):
    total = Counter()
    for a, b in zip(points, points[1:]):
        delta = b.taken - a.taken
        if 0 < delta < GAP:
            total['observed'] += delta
            for key in ('screen', 'gps', 'audio'):
                if getattr(a, key):
                    total[key] += delta
    return total


class Energy:
    def init_energy(self):
        self.history = deque(maxlen=121)
        self.charge_history = deque(maxlen=1441)
        self.screen_wakes = Counter()
        self.charging = self.docked = False
        self.good_charge = None
        self.warning_choice = self.opts['low_threshold']
        self.profile = PROFILES.get(state().get('mode'), 'Balanced')
        self.boost_result = ''
        self.proposed = 'eco'
        self.profile_error = False

    @property
    def dim_timeout(self):
        return min(15, self.timeout) if self.profile == 'Saver' else self.timeout

    def charge_label(self):
        return self.power[0]+'%' if self.power[0].isdigit() else '—'

    def sample_power(self):
        sample = battery_sample()
        row = sample['reading']
        percent, plugged = sample['percent'], sample['plugged']
        new = (str(percent) if percent is not None else '—', sample['status'],
               str(round(row.volts*1e6)) if row.volts is not None else '—')
        self.dirty |= new != self.power or self.visible_page in ('batteryactivity', 'nightcharge', 'power')
        self.power = new
        if percent is not None:
            self.good_charge = (row.taken, percent)
        threshold = self.opts['low_threshold']
        if not threshold or plugged or (percent is not None and percent >= threshold + 2):
            self.low = False
        elif (not self.low and percent is not None and percent <= threshold
              and plugged is False and sample['status'] == 'Discharging'):
            self.inbox.post('Battery', 'Low battery', f'{percent}% remaining')
            self.low = True
        change = ''
        if plugged is not None:
            if self.power_seen and plugged != self.charging:
                change = 'Connected' if plugged else 'Unplugged'
            self.charging_event(plugged, percent)
            if plugged and self.page in ('night', 'nightcharge'):
                self.docked = True
        source = self.source()
        self.history.append(sample)
        self.charge_history.append(Charge(row.taken, percent, change, not self.dimmed,
                                          self.gps_enabled, bool(source and not source.paused)))

    def edit_warning(self):
        self.warning_choice = self.opts['low_threshold']
        self.push('lowbattery')

    def draw_lowbattery(self, now):
        def step(amount):
            self.warning_choice = THRESHOLDS[(THRESHOLDS.index(self.warning_choice)+amount) % len(THRESHOLDS)]
            self.dirty = True

        def save():
            old = self.opts['low_threshold']
            self.opts['low_threshold'] = self.warning_choice
            if old != self.warning_choice:
                self.low = False
                self.last_power = 0
                self.persist()
            self.back()

        self.header('Low battery')
        self.text(200, 130, 'Warn on discharge', 19, SOFT)
        self.text(200, 195, f'{self.warning_choice}%' if self.warning_choice else 'Off', 44, GOLD)
        x = 61 if self.panel.square else 76
        self.icon(x, 195, 'minus', BLUE, lambda: step(-1), title='Lower warning')
        self.icon(400-x, 195, 'plus', BLUE, lambda: step(1), title='Raise warning')
        self.row_chip(266, 218, 'Save', save, CARD, MINT, 48)
        self.row_chip(326, 168, 'Cancel', self.back, CARD, SOFT, 46)

    def draw_power(self, now):
        self.header('Power', action=True)
        self.icon(self.panel.action_x, 75, 'bell', GOLD, self.edit_warning, 22, title='Low battery warning')
        end = elapsed()
        age = end-self.good_charge[0] if self.good_charge else 0
        fresh = self.power[0].isdigit() and age < GAP
        value = self.charge_label() if fresh else '—'
        if fresh:
            dial(self.d, int(self.power[0])/100, PINK if self.low else MINT, square=self.panel.square)
        self.text(200, 146, value, 70, PINK if self.low and fresh else MINT)
        if fresh:
            self.text(200, 201, self.power[1], 21)
            uv = self.power[2]
            detail = (f'{int(uv)/1e6:.2f} V  ·  ' if uv.isdigit() else '') + duration(age)+' ago'
        else:
            self.text(200, 201, 'Reading unavailable', 19, GOLD)
            detail = f'Last {self.good_charge[1]}% · {duration(age)} ago' if self.good_charge else 'Tap to retry'
        self.text(200, 231, detail, 17, SOFT)
        self.button((60, 111, 340, 246), self.retry_power, 'Refresh battery', value+' '+detail)
        if self.page == 'power':
            saver = self.profile == 'Saver'
            self.row_chip(279, 222, 'End Saver' if saver else 'Saver',
                          lambda: self.review_profile('normal' if saver else 'eco'), CARD, GOLD, 46)
        self.row_chip(339 if self.page == 'power' else 305, 164, 'Details', lambda: self.push('battery'),
                      CARD, MINT, 44)

    def retry_power(self):
        self.last_power = self.next_stats = 0
        self.dirty = True

    def review_profile(self, name):
        self.proposed = name
        self.profile_error = False
        self.push('profilechange')

    def profile_result(self, name, result):
        ok = bool(result and result[0])
        if ok:
            self.profile = PROFILES[name]
            self.data.pop('performance', None)
            if not self.dimmed and self.page not in ('night', 'nightcharge', 'torch'):
                self.brightness(self.level)
        if self.page == 'profilechange' and self.proposed == name:
            self.profile_error = not ok
            if ok:
                self.back()
        else:
            self.inbox.post('Power', PROFILES[name] + (' applied' if ok else ' unavailable'))
        self.dirty = True

    def draw_profiles(self, now):
        self.dial_menu('Profiles', [
            (icon, PROFILES[key], '›', lambda k=key: self.review_profile(k))
            for icon, key in zip(('moon', 'power'), PROFILES)
        ] + [('graph', 'CPU boost', '›', self.open_boost)])
        self.text(200, 314, 'Selected · '+self.profile, 18, MINT)

    def draw_profilechange(self, now):
        name = self.proposed
        self.header(PROFILES[name])
        if 'boost' in self.jobs or self.cpu_reading().get('due'):
            self.text(200, 158, 'Stop boost first', 20, GOLD)
            self.row_chip(232, 218, 'CPU boost', self.open_boost)
            self.row_chip(301, 196, 'Cancel', self.back)
            return
        self.text(200, 127, 'Policy unavailable' if self.profile_error else 'From '+self.profile,
                  19, PINK if self.profile_error else SOFT)
        policy = {'eco': 'Lower CPU limit', 'normal': 'Adaptive CPU'}
        self.text(200, 166, policy[name], 22, MINT)
        self.text(200, 201, 'Up to 30% light · 15s dim' if name == 'eco' else
                  f'{self.level}% light · {self.timeout}s dim', 17)
        self.text(200, 228, 'GPS and audio stay as set', 15, SOFT)
        if 'control' in self.jobs:
            self.text(200, 290, 'Control busy…', 18, GOLD)
        else:
            self.row_chip(278, 208, 'Retry' if self.profile_error else 'Apply',
                          lambda: self.action_job(name), CARD, MINT, 46)
            self.row_chip(336, 162, 'Cancel', self.back, CARD, SOFT, 44)

    def cpu_reading(self):
        info = self.data.get('performance') or {}
        return info if elapsed()-info.get('taken', -100) < 5 else {}

    def draw_performance(self, now):
        self.header('Speed', action=True)
        self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('speedinfo'), 22,
                  title='CPU limits and temperature')
        info = self.cpu_reading()
        self.text(200, 134, info.get('speed', '—'), 39, BLUE)
        requested = 'Boost' if info.get('due') else self.profile
        self.text(200, 175, 'Requested · '+requested, 17, SOFT)
        actual = (info.get('governor') or 'No governor')+' · '+mhz(info.get('ceiling'))
        self.text(200, 204, actual if info else 'Waiting for CPU', 19, width=330)
        temp = info.get('celsius')
        detail = (f'{temp:.1f} °C' if temp is not None else 'No temperature')
        if info.get('reason'):
            detail += ' · '+info['reason']
        size = 16 if face(16).getlength(detail) <= 332 else 14
        self.text(200, 234, detail, size, GOLD, width=332)
        self.pair_chip(129, 281, 120, 'Profiles', lambda: self.push('profiles'), height=46)
        self.pair_chip(271, 281, 120, 'Monitor', lambda: self.push('monitor'), height=46)
        left = remaining(info)
        label = f'Boost · {left}s' if left else 'CPU boost'
        self.row_chip(338, 168, label, self.open_boost, CARD, MINT, 44, 17)

    def draw_speedinfo(self, now):
        self.header('CPU limits')
        info = self.cpu_reading()
        if not info:
            self.text(200, 155, 'No recent sample', 19, SOFT)
            self.row_chip(255, 206, 'Retry', self.retry_power)
            return
        target = info.get('requested')
        values = (
            ('Requested', mhz(target) if target else 'Default'),
            ('Effective', mhz(info.get('ceiling'))),
            ('Hardware', mhz(info.get('maximum'))),
            ('Cooling trip', f"{info['trip']:.1f} °C" if info.get('trip') else '—'),
        )
        for i, (label, value) in enumerate(values):
            x = self.panel.row_inset(70)
            self.text(x, 130+i*39, label, 17, SOFT, anchor='lm')
            self.text(400-x, 130+i*39, value, 18, BLUE, anchor='rm')
        reason = info.get('reason')
        self.text(200, 288, reason or 'Within limits', 18, GOLD if reason else MINT)
        self.text(200, 323, info.get('driver', ''), 15, SOFT, width=240)
        self.text(200, 350, f"{info.get('cores') or '—'} cores", 14, SOFT)

    def open_boost(self):
        self.boost_result = ''
        self.push('boost')

    def change_boost(self, stop=False):
        from w2_device import control
        key = 'control' if stop else 'boost'
        if 'control' in self.jobs or key in self.jobs:
            return
        self.boost_result = ''
        self.next_stats = 0

        def done(result):
            self.next_stats = 0
            self.data.pop('performance', None)
            if result and result[0]:
                self.boost_result = result[1]
            else:
                self.boost_result = 'Stop failed' if stop else 'Boost denied'
                if self.page != 'boost':
                    self.inbox.post('Speed', self.boost_result, 'Check CPU limits')
            self.dirty = True

        self.submit(key, control, ('boost-stop' if stop else 'fast',), done)

    def draw_boost(self, now):
        self.header('CPU boost', action=True)
        self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('speedinfo'), 22,
                  title='CPU limits and temperature')
        info = self.cpu_reading()
        due = info.get('due')
        seconds = remaining(info)
        running = due and info.get('governor') == 'performance' and seconds
        pending = 'control' in self.jobs or ('boost' in self.jobs and not due)
        reason = info.get('reason') or ('Already at performance' if info.get('governor') == 'performance' else '')
        if running:
            label = 'Boost active'
        elif due:
            label = 'Check restoration'
        elif pending:
            label = 'Checking policy…'
        elif not info:
            label = 'Waiting for CPU'
        else:
            label = reason or self.boost_result or 'Temporary boost'
        self.text(200, 126, label, 18, MINT if running else GOLD, width=280)
        self.text(200, 172, f'{seconds if due else SECONDS}s', 43, BLUE)
        self.text(200, 214, 'Ceiling · '+mhz(info.get('ceiling')), 18)
        self.text(200, 240, 'Stops on thermal limit', 16, SOFT)
        if due:
            if not pending:
                self.row_chip(282, 214, 'Retry stop' if self.boost_result == 'Stop failed' else 'Stop boost',
                              lambda: self.change_boost(True), CARD, GOLD, 46)
        elif not pending:
            if not info or reason:
                self.row_chip(282, 214, 'Check again', self.retry_power, CARD, BLUE, 46)
            else:
                self.row_chip(282, 214, 'Retry' if self.boost_result == 'Boost denied' else 'Start boost',
                              self.change_boost, CARD, MINT, 46)
        self.row_chip(338, 164, 'Back' if due or pending or self.boost_result else 'Cancel',
                      self.back, CARD, SOFT, 44)

    def points(self, end):
        return [p for p in self.charge_history if 0 <= end-p.taken <= WINDOW]

    def latest_battery(self):
        live = self.data.get('battery') or {}
        sample = self.history[-1] if self.history else {}
        if live.get('reading') and (not sample or live['reading'].taken > sample['reading'].taken):
            return live
        return sample or live

    def trace(self, top, runs, span, end, points, current=False):
        edge = self.panel.row_inset(52)
        box = (edge, top, 400-edge, top+80)
        self.d.rounded_rectangle(box, 19, CARD)
        values = [value for run in runs for _, value in run]
        if not values:
            self.text(200, top+29, 'No current readings' if current else 'No charge readings', 17, SOFT)
        else:
            if current:
                bound = max(1, max(map(abs, values)))
                low, scale = -bound, 2*bound
                self.d.line((edge+15, top+29, 385-edge, top+29), SOFT)
            else:
                scale = max(20, max(values)-min(values))
                low = max(0, min(100-scale, (max(values)+min(values)-scale)/2))

            def x(offset):
                return 385-edge + (370-2*edge)*offset/max(1, span)

            for run in runs:
                coords = [(x(t), top+46-34*(v-low)/scale) for t, v in run]
                if len(coords) > 1:
                    self.d.line(coords, BLUE if current else MINT, 3)
                px, py = coords[-1]
                self.d.ellipse((px-3, py-3, px+3, py+3), MINT)
            for point in points:
                if point.change and point.taken >= end-span:
                    px = x(point.taken-end)
                    self.d.line((px, top+9, px, top+49), GOLD if point.change == 'Connected' else PINK, 3)
        count = len(values)
        _, missing = coverage(runs, span)
        label = f'{count} sample' + ('s' if count != 1 else '')
        if count > 1:
            label = duration(span) + (' · gaps' if missing != '0s' else ' · sampled')
        self.text(200, top+62, ('mA' if current else 'Charge')+' · '+label+'  ›', 15, SOFT)
        self.button(box, lambda: self.push('coverage' if current else 'currenthistory'),
                    'Coverage' if current else 'Current history', label)

    def battery_header(self):
        self.header('Battery', action=True)
        self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('powerstats'), 22,
                  title='Battery readings')

    def draw_battery(self, now):
        self.battery_header()
        self.text(200, 126, self.charge_label(), 42, MINT)
        end = elapsed()
        points = self.points(end)
        span = points[-1].taken-points[0].taken if points else 0
        last = points[-1].taken if points else end
        self.trace(159, charge_graph(points, last), span, last, points)
        self.row_chip(272, 207, 'Activity  ›', lambda: self.push('batteryactivity'),
                      CARD, self.action_accent, 46, 18)
        self.row_chip(328, 174, self.profile+'  ›', lambda: self.push('profiles'),
                      CARD, self.action_accent, 46, 18)

    def draw_batteryactivity(self, now):
        self.header('Activity', action=True)
        self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('wakecounts'), 22, title='Screen wakes')
        totals = usage(self.points(elapsed()))
        names = {'route': 'Maps', 'workout': 'Workout', 'manual': 'GPS'}
        owners = [names.get(key, 'Other') for key in sorted(self.gps_owners)]
        self.text(200, 123, 'Sampled · '+duration(totals['observed']), 18, SOFT)
        self.text(200, 161, 'Display · '+duration(totals['screen']), 19)
        self.text(200, 199, 'GPS · '+duration(totals['gps']), 19, BLUE)
        self.text(200, 228, ' + '.join(owners) or ('GPS on' if self.gps_enabled else 'GPS off'), 16, SOFT)
        source = self.source()
        audio = 'Idle' if not source else 'Paused' if source.paused else {
            'recorder': 'Recording', 'fm': 'Radio'}.get(source.page, 'Playing')
        self.text(200, 263, audio+' · audio '+duration(totals['audio']), 17)
        self.row_chip(320, 182, 'Readings', lambda: self.push('powerstats'), height=48)

    def draw_wakecounts(self, now):
        self.header('Wakes')
        self.text(200, 123, 'Since shell start', 18, SOFT)
        for i, (key, name) in enumerate((('Touch', 'Touch'), ('Key', 'Button'), ('Wake', 'Wake event'),
                                         ('Alert', 'Notification'))):
            self.text(200, 165+i*38, f'{name} · {self.screen_wakes[key]}', 19)
        self.text(200, 330, f'Resumes · {self.resumes}', 17, MINT)

    def current_window(self, end):
        rows = [s for s in self.history if s.get('reading') and 0 <= end-s['reading'].taken <= 1800]
        if not rows:
            return [], 0, end
        last = rows[-1]['reading'].taken
        return current_graph(rows, last, max_gap=GAP), last-rows[0]['reading'].taken, last

    def draw_currenthistory(self, now):
        data = self.latest_battery()
        self.battery_header()
        self.text(200, 131, self.charge_label(), 40, MINT)
        self.text(200, 173, data.get('status', self.power[1]), 19, width=300)
        reading = data.get('values') or 'No live readings'
        size = 19 if face(19).getlength(reading) <= 332 else 17
        self.text(200, 205, reading, size, BLUE, width=332)
        end = elapsed()
        runs, span, last = self.current_window(end)
        self.trace(228, runs, span, last, self.points(end), True)
        source = data.get('source', 'Waiting')
        if data.get('reading'):
            source += ' · '+duration(end-data['reading'].taken)+' ago'
        self.text(200, 336, source, 16, SOFT, width=218)

    def draw_coverage(self, now):
        self.header('Coverage')
        end = elapsed()
        points = self.points(end)
        runs, span, _ = self.current_window(end)
        full = points[-1].taken-points[0].taken if points else 0
        for y, name, series, seconds in ((127, 'Charge', charge_graph(points, end), full),
                                         (207, 'Current', runs, span)):
            seen, missing = coverage(series, seconds)
            self.text(200, y, f'{name} · {sum(map(len, series))} readings', 18, MINT)
            self.text(200, y+32, f'{seen} seen · {missing} gaps', 17, width=338)
        change = next((p for p in reversed(points) if p.change), None)
        if change:
            self.text(200, 288, change.change+' · '+duration(end-change.taken)+' ago', 17,
                      GOLD if change.change == 'Connected' else PINK)
        else:
            self.text(200, 288, 'No plug changes', 17, SOFT)
        self.text(200, 332, 'Break at 45s or loss', 15, SOFT)

    def draw_powerstats(self, now):
        self.header('Readings', action=True)
        self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('coverage'), 22, title='Coverage')
        data = self.latest_battery()
        latest = data.get('reading')
        if not latest:
            self.row_chip(192, 234, 'Retry readings', self.retry_power)
            return
        values = (('Current', latest.ma, 'mA', 1), ('Voltage', latest.volts, 'V', 2),
                  ('Temperature', latest.celsius, '°C', 1), ('Charge', latest.mah, 'mAh', 1),
                  ('Energy', latest.mwh, 'mWh', 1))
        margin = self.panel.row_inset(74)
        for i, (name, value, unit, precision) in enumerate(values):
            y = 123 + 38*i
            text = '—' if value is None else f'{value:.{precision}f} {unit}'
            self.text(margin, y, name, 17, SOFT, anchor='lm', width=126)
            self.text(400-margin, y, text, 17, BLUE, anchor='rm', width=126)
        stamp = time.strftime('%H:%M:%S', time.localtime(latest.wall))
        rate = data.get('rate')
        source = 'UPower · '+rate if rate else data.get('source', 'Sample')+' · '+stamp
        self.text(200, 310, source, 16, MINT, width=252)
        self.text(200, 339, duration(elapsed()-latest.taken)+' ago', 15, SOFT)
