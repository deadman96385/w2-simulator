"""Local civil alarms and calcurse occurrences shared by faces, Today and Clock."""
from dataclasses import dataclass, field, replace
from collections import Counter
import datetime as dt
import re
import time
from zoneinfo import ZoneInfo

from w2_art import CARD, INK, MINT, BLUE, SOFT, GOLD, RED, dial, glyph
from w2_device import command

from w2_schedule import (MODES, SNOOZES, MAX_ALARMS, MAX_REMINDERS, LOCAL, hhmm, clean_alarm,
                         next_ring, next_event, reconcile, alarm_due as alarm_due,
                         MAX_SKIPS, zone_for, occurrence)
from w2_timers import duration
from w2_mirror import occurrence_code
from w2_alarm_state import (checkpoint, local_stamp, new_snooze, project_snooze, saved_occurrence,
                            snooze_clock, unique_ids)


@dataclass(frozen=True, order=True)
class Occurrence:
    when: dt.datetime
    title: str
    kind: str
    index: int = -1
    end: dt.datetime | None = None
    source: str = field(default='', compare=False, repr=False)
    recurring: bool = field(default=False, compare=False)
    desktop: tuple = field(default=(), compare=False, repr=False)


def calendar_items(days=1, first=None):
    """Keep the native source record for conflict checks and single-occurrence changes."""
    args = ['calcurse', '-Q', '--days', str(days)]
    if first:
        args.extend(['--from', first.strftime('%m/%d/%Y')])
    for prefix, marker in (('', 'ROW'), ('recur-', 'SERIES')):
        suffix = r'\n' + marker + ' %(raw)'
        args.extend(['--format-' + prefix + 'event', 'ALL %m' + suffix,
                     '--format-' + prefix + 'apt', 'AT %s %e %m' + suffix])
    limit = 512 * 1024
    ok, lines = command(*args, stdin='', limit=limit)
    if not ok or len(lines) >= limit:
        return None
    return parse_calendar(lines, days, first)


def calendar_span(first, days):
    # Calcurse skips the previous occurrence of an overnight repeat on its
    # second date. Include the preceding start, then clip by actual overlap.
    events = calendar_items(days+1, first-dt.timedelta(days=1))
    if events is None:
        return None
    start = dt.datetime.combine(first, dt.time())
    end = start + dt.timedelta(days=days)
    return [e for e in events if e.when < end and (e.when >= start or (e.end and e.end > start))]


def today_events():
    return calendar_span(dt.date.today(), 1)


def desktop_events(day):
    import w2_collections as sync
    result = []
    start = dt.datetime.combine(day, dt.time())
    stop = start+dt.timedelta(days=1)
    for doc in sync.active().values():
        for key, records in doc['lists'].items():
            for row in records:
                if key.startswith('calendar/'):
                    when, end = (sync.calendar_time(row[k]).astimezone().replace(tzinfo=None)
                                 for k in ('start', 'end'))
                    if when < stop and end > start:
                        result.append(Occurrence(when, row['title'], 'event', end=end, desktop=(key, row)))
                elif key.startswith('tasks/') and row['due'] == day.isoformat() and row['done'] == 'no':
                    result.append(Occurrence(start, row['title'], 'day', desktop=(key, row)))
    return result


def parse_calendar(text, days=1, first=None):
    day = dt.datetime.combine(first or dt.date.today(), dt.time()) if days == 1 else None
    groups = [[]]
    for line in text.splitlines():
        try:
            if line.startswith(('ROW ', 'SERIES ')):
                if not groups[-1] or groups[-1][-1].source:
                    return None
                groups[-1][-1] = replace(groups[-1][-1], source=line.split(' ', 1)[1],
                                         recurring=line.startswith('SERIES '))
            elif days > 1 and line.endswith(':') and not line.startswith(('AT ', 'ALL ')):
                day = None
                groups.append([])
                match = re.fullmatch(r'(\d{1,2})/(\d{1,2})/(\d{2}|\d{4}):', line)
                if match:
                    m, d, y = map(int, match.groups())
                    day = dt.datetime(y+2000 if y < 100 else y, m, d)
            elif line.startswith('ALL '):
                if day is None:
                    return None
                groups[-1].append(Occurrence(day, line[4:], 'day'))
            elif line.startswith('AT '):
                _, start, end, title = line.split(' ', 3)
                when = dt.datetime.fromtimestamp(int(start))
                if int(end) >= int(start):
                    groups[-1].append(Occurrence(when, title, 'event', end=dt.datetime.fromtimestamp(int(end))))
        except (ValueError, OSError, OverflowError):
            continue
    # The same interval can be reported under each day that it touches.
    # Keep its maximum multiplicity on any single day, including exact twins.
    seen = Counter()
    items = []
    for group in groups:
        counts = Counter()
        for item in group:
            key = item, item.source
            counts[key] += 1
            if counts[key] > seen[key]:
                items.append(item)
                seen[key] = counts[key]
    return sorted(items)


class Clock:
    def init_clock(self):
        # Retain the original alarm keys for settings from earlier images.
        self.opts.update(clean_alarm(self.opts, 'Wake up'))
        self.opts['alarms'] = [a for row in self.opts['alarms'][:MAX_ALARMS-1]
                               if (a := clean_alarm(row, 'Alarm'))]
        self.opts['reminders'] = [a for row in self.opts['reminders'][:MAX_REMINDERS]
                                  if (a := clean_alarm(row, 'Reminder', True))]
        self.opts['missed'] = [s[:64] for s in self.opts['missed'][-24:] if isinstance(s, str)]
        self.schedule_paused = None
        self.alarm_index = 0
        self.ring_group = []
        self.ringing = 0
        self.today_items = []
        self.collection_today = []
        self.calendar_state = 'Loading…'
        self.today_checked = 0
        self.today_generation = 0
        self.today_refresh = 0
        self.last_wall = 0
        unique_ids(self.rules)
        self.sleep_targets = {}
        self.ring_stamps = {}
        self.alert_key = None
        self.recheck_clock = False
        self.missed_date = ''
        self.skip_day = None
        self.skip_message = ''
        self.zone_preview = None
        self.zone_alert = 0

    @property
    def alarms(self):
        return [self.opts, *self.opts['alarms']]

    @property
    def snooze(self):
        return self.opts['snooze_at'] or None

    @property
    def rules(self):
        return self.alarms + self.opts['reminders']

    @property
    def rule(self):
        if self.page == 'reminderdate' and self.event_proposal:
            return self.event_proposal[1]
        return self.rules[self.alarm_index]

    def upcoming(self, local, all_rules=False):
        result = []
        for i, row in enumerate(self.rules if all_rules else self.alarms):
            when = next_ring(row, local, self.clock_zone)
            if when:
                result.append(Occurrence(when, row['label'], row['owner'], i))
        return sorted(result)

    def alert_changes(self):
        return (self.clock_zone, tuple((r['rule_id'], r['alarm'], r['repeat'], r['date'], r['mask'],
                                        r['alarm_zone'], r['snooze_at'], r['fired'],
                                        tuple(r['skip_dates'])) for r in self.rules),
                tuple(r['rule_id'] for r in self.ring_group))

    def remember_alerts(self, wall):
        self.alert_key = self.alert_changes()
        state = {}
        for row in self.rules:
            key = row['rule_id']
            saved = checkpoint(row, self.clock_zone, wall, self.ring_stamps.get(key),
                               self.sleep_targets.get(key))
            if saved:
                state[key] = saved
        self.opts['alarm_state'] = state

    def note_miss(self, row, stamp, reason=''):
        label = stamp.replace('T', ' ', 1) + '  ' + row['label']
        if reason:
            label += ' · ' + reason
        self.opts['missed'].append(label[:64])
        self.dirty = True

    def restore_alert(self, row, wall, elapsed):
        key = row['rule_id']
        state = self.opts['alarm_state'].get(key)
        if not isinstance(state, dict):
            return 0
        stamp = state.get('ring')
        if isinstance(stamp, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}', stamp):
            self.note_miss(row, stamp, 'Interrupted')
        try:
            sleep = snooze_clock(row, state, self.boot_id, elapsed, wall)
            if sleep:
                self.sleep_targets[key] = sleep
        except ValueError:
            self.note_miss(row, local_stamp(row, self.clock_zone, row['snooze_at']), 'Check time')
            row['snooze_at'] = 0.0
        saved = saved_occurrence(row, self.clock_zone, state)
        return saved[0] - 1 if saved and saved[0] <= wall else 0

    def alarm_tick(self, now, wall):
        ringing = []
        elapsed = now + self.slept
        rows = self.rules
        if self.sleep_targets:
            # Removing a snoozed rule must also release its elapsed wakeup.
            valid = {r['rule_id'] for r in rows}
            self.sleep_targets = {k: v for k, v in self.sleep_targets.items() if k in valid}
        for row in rows:
            key = row['rule_id']
            previous = self.last_wall or self.restore_alert(row, wall, elapsed)
            if not project_snooze(row, self.sleep_targets.get(key), elapsed, wall):
                self.sleep_targets.pop(key, None)
            delivered = []
            due, missed = reconcile(row, previous, wall, self.clock_zone, delivered=delivered)
            if not row['snooze_at']:
                self.sleep_targets.pop(key, None)
            for stamp in missed:
                self.note_miss(row, stamp)
            if due:
                audible = None
                for at in delivered:
                    stamp = local_stamp(row,self.clock_zone,at)
                    blocker = self.alarm_blocker(at,wall,elapsed) if row['owner']=='alarm' else ''
                    if blocker:
                        self.note_miss(row,stamp,blocker)
                    else:
                        audible = stamp
                if audible:
                    self.ring_stamps[key] = audible
                    ringing.append(row)
        self.last_wall = int(wall)
        if ringing:
            for row in ringing:
                if not any(old is row for old in self.ring_group):
                    self.ring_group.append(row)
                self.inbox.post('Alarm', row['label'], time.strftime('%H:%M', time.localtime(wall)))
            self.ringing = now + 60
            if self.cover_due() or self.concealed:
                self.hide_content()
            self.sleep_record = None
            self.brightness(self.level)
            self.dimmed = False
            self.go('ring')
        if self.ringing and now < self.ringing:
            if ringing or now - self.last_buzz >= 2:
                self.buzz('alarm', True)
            self.last = now
        elif self.ringing:
            for row in self.ring_group:
                stamp = self.ring_stamps.get(row['rule_id'], local_stamp(row, self.clock_zone, wall))
                self.note_miss(row, stamp, 'No response')
            self.dismiss_alarm()
        if len(self.opts['missed']) > 24:
            self.opts['missed'] = sorted(self.opts['missed'], key=lambda s: s[:16])[-24:]
        if self.alert_changes() != self.alert_key:
            self.remember_alerts(wall)

    def dismiss_alarm(self, snooze=False):
        if snooze:
            wall = time.time()
            elapsed = time.monotonic() + self.slept
            for row in self.ring_group:
                self.sleep_targets[row['rule_id']] = new_snooze(row, self.boot_id, elapsed, wall)
        self.ring_group = []
        self.ring_stamps.clear()
        self.ringing = 0
        self.go('home')

    def draw_ring(self, now):
        title = self.ring_group[0]['label'] if self.ring_group else 'Alarm'
        delay = self.ring_group[0]['snooze_min'] if self.ring_group else 5
        if self.concealed:
            self.text(200, 107, 'Alarm', 23, GOLD)
        elif len(self.ring_group) > 1:
            self.row_chip(107, 212, f'{len(self.ring_group)} alerts  ›',
                      lambda: self.push('ringlist'), CARD, GOLD, 47)
        else:
            self.text(200, 107, title, 23, GOLD, width=270)
        self.text(200, 178, time.strftime('%H:%M'), 63)
        caption = 'Snooze all' if len(self.ring_group) > 1 else f'Snooze {delay} min'
        self.row_chip(251, 228, caption, lambda: self.dismiss_alarm(True), GOLD, INK)
        self.chip(200, 320, 156, 'Dismiss', self.dismiss_alarm, RED, INK)

    def draw_ringlist(self, now):
        def dismiss(key):
            self.ring_stamps.pop(key, None)
            self.ring_group = [r for r in self.ring_group if r['rule_id'] != key]
            if not self.ring_group:
                self.dismiss_alarm()
        self.dial_menu('Dismiss one', [('bell', r['label'], 'Dismiss', lambda k=r['rule_id']: dismiss(k))
                                       for r in self.ring_group])

    def select_alarm(self, i):
        self.alarm_index = i
        self.push('alarmedit')

    def add_alarm(self):
        if len(self.alarms) >= MAX_ALARMS:
            return
        row = clean_alarm(dict(alarm=420, repeat='Off'), f'Alarm {len(self.alarms)+1}')
        self.opts['alarms'].append(row)
        self.select_alarm(len(self.alarms)-1)

    def draw_alarm(self, now):
        self.header('Alarms')
        self.icon(self.panel.action_x, 75, 'calendar', BLUE, lambda: self.push('today'), 23)
        alarms = self.alarms
        self.scroll_window(len(alarms), 3)
        for i, row in enumerate(alarms[self.scroll:self.scroll+3]):
            y = 135 + 63*i
            x = self.panel.row_inset((53, 40, 53)[i])
            box = (x, y-28, 400-x, y+28)
            self.d.rounded_rectangle(box, 23, CARD)
            on = row['repeat'] != 'Off' or row['snooze_at']
            self.text(x+18, y, hhmm(row['alarm']), 25, GOLD if on else SOFT, anchor='lm')
            self.text(x+121, y-11, row['label'], 16, width=260-2*x, anchor='lm')
            self.text(x+121, y+11, 'Snoozed' if row['snooze_at'] else row['repeat'],
                      15, MINT if on else SOFT, anchor='lm')
            self.button(box, lambda n=self.scroll+i: self.select_alarm(n))
        if len(alarms) == 1:
            self.text(200, 216, 'Tap a time to edit', 18, SOFT)
        self.row_chip(328, 180, '+ Alarm' if len(alarms) < MAX_ALARMS else '12 alarms',
                  self.add_alarm if len(alarms) < MAX_ALARMS else None, self.action_accent, INK)

    def draw_alarmedit(self, now):
        row = self.rule

        def shift(minutes):
            row.pop('event_key', None)
            row['alarm'] = (row['alarm'] + minutes) % 1440

        def set_time(value):
            if re.fullmatch(r'(?:[01][0-9]|2[0-3])[0-5][0-9]', value):
                shift(int(value[:2])*60 + int(value[2:]) - row['alarm'])
            else:
                self.inbox.post('Alarm', 'Use four digits', 'For example 0730')

        def cycle():
            modes = ('Off', 'Once') if row['date'] else MODES
            row['repeat'] = modes[(modes.index(row['repeat'])+1) % len(modes)]
            if row['repeat'] == 'Off':
                row['snooze_at'] = 0.0

        self.header(row['label'], action=True)
        self.icon(self.panel.action_x, 75, 'calendar', BLUE, lambda: self.push('rulepreview'), 22)
        self.text(200, 181, hhmm(row['alarm']), 51, GOLD)
        self.button((106, 154, 294, 208), lambda: self.edit('HHMM', '', 4, set_time, numeric=True))
        for x, step in ((149, 60), (251, 1)):
            self.pair_chip(x, 126, 86, '+', lambda s=step: shift(s), height=44, size=24)
            self.pair_chip(x, 235, 86, '−', lambda s=step: shift(-s), height=44, size=24)
        self.row_chip(289, 194, row['repeat'], cycle, self.action_accent, INK, 49)
        self.row_chip(343, 165, 'Options', lambda: self.push('alarmoptions'), height=43, size=17)

    def draw_alarmoptions(self, now):
        row = self.rule

        def rename(value):
            label = ' '.join(value.split())
            if label:
                row['label'] = label

        def remove():
            if self.alarm_index:
                if row['date']:
                    self.opts['reminders'].remove(row)
                else:
                    del self.opts['alarms'][self.alarm_index-1]
                self.alarm_index = 0
                self.back()
                self.back()

        def snooze():
            row['snooze_min'] = SNOOZES[(SNOOZES.index(row['snooze_min'])+1) % len(SNOOZES)]
        self.dial_menu('Options', [
            ('notes', 'Rename', '›', lambda: self.edit('Label', row['label'], 24, rename)),
            ('calendar', 'Date' if row['date'] else 'Repeat days', row['date'][5:] or '›',
             lambda: self.push('reminderdate' if row['date'] else 'daymask')),
            ('timer', 'Snooze', str(row['snooze_min'])+' min', snooze),
            ('web', 'Zone', row['alarm_zone'].split('/')[-1], lambda: self.push('alarmzones')),
            ('clock', 'Next alert', '›', lambda: self.push('rulepreview')),
            ('timer', 'Cancel snooze', '›' if row['snooze_at'] else 'Off',
             (lambda: row.update(snooze_at=0.0)) if row['snooze_at'] else None),
            *([('calendar', 'Skip dates', str(len(row['skip_dates'])), lambda: self.push('alarmdates'))]
              if not row['date'] else []),
            ('close', 'Delete', '›' if self.alarm_index else 'Fixed', remove if self.alarm_index else None),
        ])

    def draw_daymask(self, now):
        row = self.rule

        def flip(bit):
            current = row['mask'] if row['repeat'] == 'Custom' else 0
            mask = current ^ bit
            if mask:
                row.update(mask=mask, repeat='Custom')
            else:
                row['repeat'] = 'Off'
        self.header('Repeat days')
        for i, name in enumerate(('Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su')):
            x, y = (92+72*i, 150) if i < 4 else (128+72*(i-4), 224)
            active = row['repeat'] == 'Custom' and row['mask'] & (1 << i)
            self.chip(x, y, 64, name, lambda bit=1 << i: flip(bit),
                      MINT if active else CARD, INK if active else SOFT, 58, 18)
        self.row_chip(303, 202, 'Next alert', lambda: self.push('rulepreview'), height=50)

    def draw_alarmzones(self, now):
        def choose(zone):
            self.rule.pop('event_key', None)
            self.rule['alarm_zone'] = zone
            self.back()
        self.dial_menu('Alarm zone', [('web', 'Follow watch' if zone == LOCAL else zone.split('/')[-1],
                                        '✓' if self.rule['alarm_zone'] == zone else '', lambda z=zone: choose(z))
                                       for zone in [LOCAL, *self.preference_choices()['zone']]])

    def review_skip(self, date):
        self.skip_day = dt.date.fromisoformat(date)
        self.skip_message = ''
        self.push('alarmskip')

    def draw_alarmdates(self, now):
        row = self.rule
        upcoming = next_event(dict(row, snooze_at=0), time.time(), self.clock_zone)
        enabled = upcoming and row['repeat'] not in ('Once', 'Off')
        items = [('calendar', 'Skip next' if enabled else 'Set repeat first',
                  upcoming[1][5:10] if enabled else '', (lambda: self.review_skip(upcoming[1][:10])) if enabled else None)]
        for day in row['skip_dates']:
            items.append(('calendar', day, 'Undo', lambda d=day: self.review_skip(d)))
        self.dial_menu('Skip dates', items)

    def draw_alarmskip(self, now):
        row, day = self.rule, self.skip_day
        if not day:
            return
        date = day.isoformat()
        undo = date in row['skip_dates']
        zone = zone_for(row, self.clock_zone)
        due = occurrence(dict(row, skip_dates=[]), day, zone)
        reason = ''
        if undo and due and due[0] <= time.time() < due[0]+60:
            reason = 'Wait until next minute'
        elif not undo:
            if row['repeat'] in ('Off', 'Once') or not due:
                reason = 'No repeat this day'
            elif due[0] <= time.time():
                reason = 'Time passed'
            elif len(row['skip_dates']) >= MAX_SKIPS:
                reason = 'Remove a date first'

        def change(value):
            try:
                target = dt.datetime.strptime(value, '%Y%m%d').date()
                if not 1970 <= target.year <= 2099 or len(value) != 8:
                    raise ValueError
            except ValueError:
                self.skip_message = 'Use YYYYMMDD'
                return
            self.skip_day, self.skip_message = target, ''

        def apply():
            if due and due[0] <= time.time() < due[0]+60:
                self.dirty = True
                return
            if undo:
                row['skip_dates'].remove(date)
            elif due and due[0] > time.time():
                row['skip_dates'] = sorted([*row['skip_dates'], date])
            else:
                self.skip_message = 'Time passed'
                return
            self.back()

        self.header('Undo skip?' if undo else 'Skip date?')
        city = row['alarm_zone'].split('/')[-1].replace('_', ' ')
        self.text(200, 116, hhmm(row['alarm'])+' · '+city, 17, BLUE, width=260)
        self.row_chip(164, 270, day.strftime('%a %d %b %Y'),
                      lambda: self.edit('YYYYMMDD', '', 8, change, numeric=True), height=47)
        for x, step in ((133, -1), (267, 1)):
            target = day+dt.timedelta(days=step)
            self.pair_chip(x, 218, 118, '− Day' if step < 0 else '+ Day',
                           (lambda d=target: change(d.strftime('%Y%m%d'))) if 1970 <= target.year <= 2099 else None,
                           height=45, size=17)
        info = 'Snooze unchanged' if row['snooze_at'] else 'One date only'
        self.text(200, 263, self.skip_message or reason or info, 16, GOLD if reason or self.skip_message else SOFT)
        self.pair_chip(139, 312, 113, 'Cancel', self.back, height=47, size=17)
        self.pair_chip(261, 312, 113, 'Undo' if undo else 'Skip', None if reason or self.skip_message else apply,
                       MINT, INK, 47, 17)

    def draw_rulepreview(self, now):
        row = self.rule
        enabled = row['repeat'] != 'Off'
        preview = {**row, 'repeat': row['repeat'] if enabled else 'Once'}
        value = next_event(preview, time.time(), self.clock_zone)
        show = bool(enabled and value and value[1] != 'snooze' and self.registry.supports('bluetooth'))
        self.header('Next alert', action=show)
        if show:
            self.icon(self.panel.action_x, 75, 'phone', BLUE, lambda: self.push('mirrorcode'), 22,
                      title='Mirror code')
        stamp = time.strftime('%a %d %b', time.localtime(value[0])) if value else 'Date passed'
        self.text(200, 126, stamp, 19, MINT)
        self.text(200, 178, time.strftime('%H:%M', time.localtime(value[0])) if value else '—', 49, GOLD)
        caption = ('DST adjusted' if value and value[2] else
                   'Snoozed' if value and value[1] == 'snooze' else 'Watch time')
        self.text(200, 228, caption + '  ·  ' + str(row['snooze_min']) + ' min snooze', 16, SOFT, width=312)
        if value:
            minutes = max(0, int((value[0]-time.time()+59.999)//60))
            self.text(200, 263, f'In {minutes//60}h {minutes%60:02}m · Keep watch on', 16, SOFT, width=290)
        else:
            self.text(200, 264, 'Requires running watch', 16, SOFT)
        if row['repeat'] not in ('Off', 'Once') and value:
            if value[1] == 'snooze':
                self.pair_chip(139, 316, 116, 'Skip dates', lambda: self.push('alarmdates'), height=47, size=16)
            else:
                self.pair_chip(139, 316, 116, 'Skip next', lambda: self.review_skip(value[1][:10]), height=47, size=16)
            self.pair_chip(261, 316, 116, 'Done', self.back, MINT, INK, 47, 17)
            return
        self.row_chip(319, 186, 'Done' if enabled else 'Enable once',
                  self.back if enabled else (lambda: self.enable_once(row)) if value else None, height=48)

    def draw_mirrorcode(self, now):
        self.header('Mirror code')
        row = self.rule
        value = next_event(row, time.time(), self.clock_zone) if row['repeat'] != 'Off' else None
        if self.charging or self.dimmed or self.alerts_private:
            self.text(200, 190, 'Code hidden', 21, SOFT)
        elif not value or value[1] == 'snooze':
            self.text(200, 190, 'No scheduled alert', 20, SOFT)
        else:
            code = occurrence_code(row, value[1])
            label = time.strftime('%a %d %b · %H:%M', time.localtime(value[0]))
            self.text(200, 126, label, 19, MINT, width=260)
            self.text(200, 182, ' '.join((code[:4], code[4:8], code[8:])), 29, GOLD, width=330)
            self.text(200, 235, 'Enter in W2 Link for this alert', 17, SOFT, width=308)
            self.text(200, 263, 'Only the watch rings', 17, SOFT, width=280)
        self.row_chip(318, 180, 'Done', self.back, height=48)

    def enable_once(self, row):
        row['repeat'] = 'Once'
        self.back()

    def add_reminder(self, title='Reminder', when=None):
        if len(self.opts['reminders']) >= MAX_REMINDERS:
            self.inbox.post('Clock', '16 reminders saved')
            return
        when = when or dt.datetime.now() + dt.timedelta(minutes=15)
        rule = clean_alarm(dict(alarm=when.hour*60 + when.minute, date=when.date().isoformat(),
                                repeat='Off', label=title), 'Reminder', True)
        if not rule:
            return
        self.opts['reminders'].append(rule)
        self.alarm_index = len(self.rules)-1
        self.push('reminderdate')

    def draw_reminderdate(self, now):
        if self.event_proposal:
            self.alert_review()
            return
        row = self.rule
        day = dt.date.fromisoformat(row['date']) if row['date'] else dt.date.today()

        def change(step):
            target = day + dt.timedelta(days=step)
            if 1970 <= target.year <= 2099:
                row.pop('event_key', None)
                row.update(date=target.isoformat(), repeat='Off', snooze_at=0.0)

        def done():
            if 'alarmedit' in self.parents and self.parents.get('reminderdate') == 'alarmoptions':
                self.back()
            else:
                origin = self.parents.pop('reminderdate', 'reminders')
                self.parents['alarmedit'] = origin
                self.go('alarmedit')

        self.header('Reminder')
        self.text(200, 141, day.strftime('%a %d %b'), 29, MINT)
        self.text(200, 181, day.year, 18, SOFT)
        for x, step in ((92, -7), (164, -1), (236, 1), (308, 7)):
            self.chip(x, 231, 66, f'{step:+}', lambda n=step: change(n), height=52)
        self.row_chip(304, 204, 'Set time', done, self.action_accent, INK, 52)

    def draw_reminders(self, now):
        self.dial_menu('Reminders', [('calendar', 'Add reminder', '+', self.add_reminder)] + [
            ('bell', r['label'], r['date'][5:] if r['repeat'] != 'Off' else 'Off',
             lambda i=i: self.select_alarm(len(self.alarms) + i)) for i, r in enumerate(self.opts['reminders'])])

    def preview_zone(self, zone):
        if zone == self.clock_zone:
            self.back()
            return
        self.zone_preview = zone
        self.zone_alert = 0
        self.push('zonepreview')

    def zone_changes(self, wall):
        """Compare the next civil event for each rule. Snoozes retain elapsed time."""
        target = self.zone_preview or self.clock_zone or 'UTC'
        items = []
        for row in self.rules:
            if row['repeat'] == 'Off':
                continue
            rule = dict(row, snooze_at=0)
            before = next_event(rule, wall, self.clock_zone)
            after = next_event(rule, wall, target)
            items.append((row, before, after))
        return items

    def draw_zonepreview(self, now):
        zone = self.zone_preview or self.clock_zone or 'UTC'
        self.header('Change zone')
        self.text(200, 119, zone.split('/')[-1].replace('_', ' '), 22, BLUE, width=281)
        items = self.zone_changes(time.time())

        def advance():
            self.zone_alert = (self.zone_alert+1) % len(items)

        def use():
            self.set_zone(zone)
            self.today_refresh = 0
            self.today_generation += 1
            self.back()
            if self.page == 'zones':
                self.back()

        def display(value, place):
            if value is None:
                return 'Passed'
            return dt.datetime.fromtimestamp(value[0], ZoneInfo(place) if place else None).strftime('%a %d · %H:%M')

        if items:
            n = self.zone_alert % len(items)
            row, before, after = items[n]
            self.text(200, 156, row['label'], 18, width=323)
            self.text(200, 190, 'Now   ' + display(before, self.clock_zone), 17, SOFT)
            self.text(200, 221, 'New   ' + display(after, zone), 19, GOLD)
            kind = 'Snooze unchanged' if row['snooze_at'] else (
                'Follows watch' if row['alarm_zone'] == LOCAL else 'Fixed zone')
            self.text(200, 254, kind, 16, SOFT)
            if len(items) > 1:
                self.pair_chip(128, 307, 132, f'{n+1}/{len(items)}  ›', advance, CARD, BLUE, 49, 17)
                self.pair_chip(272, 307, 132, 'Use zone', use, MINT, INK, 49, 17)
                return
        else:
            self.text(200, 188, 'No active rules', 21)
            self.text(200, 230, 'Timers and snoozes keep running', 16, SOFT, width=324)
        self.row_chip(307, 180, 'Use zone', use, MINT, INK, 49)

    def draw_missed(self, now):
        def open_day(day):
            self.missed_date = day
            self.push('missedday')

        groups = {}
        for entry in self.opts['missed']:
            day = entry[:10]
            groups[day] = groups.get(day, 0) + 1
        rows = [('calendar', day, str(groups[day]), lambda d=day: open_day(d))
                for day in sorted(groups, reverse=True)]
        self.dial_menu('Missed', rows)
        if not rows:
            self.text(200, 200, 'No missed alerts', 18, SOFT)

    def draw_missedday(self, now):
        entries = (s for s in self.opts['missed'] if s[:10] == self.missed_date)
        rows = []
        for entry in sorted(entries, reverse=True):
            label = entry[18:].partition(' · ')[0] or 'Alert'
            rows.append(('bell', label, entry[11:16], lambda s=entry: self.read_item(s)))
        self.dial_menu(self.missed_date or 'Missed alerts', rows)

    def next_jobs(self, now):
        wall = time.time()
        jobs = []
        for r in self.rules:
            value = next_event(r, wall, self.clock_zone)
            if value:
                jobs.append((value[0], r['owner'], r['rule_id'], r['label'],
                             time.strftime('%a %H:%M', time.localtime(value[0]))))
        for t in self.active_timers():
            left = self.time_left(t, now)
            jobs.append((wall+left, 'timer', t['id'], t['name'], duration(left)))
        return sorted(jobs)

    def open_job(self, owner, key):
        if owner == 'timer':
            if self.choose_timer(key):
                self.push('timer')
        else:
            for i, rule in enumerate(self.rules):
                if rule['owner'] == owner and rule['rule_id'] == key:
                    self.select_alarm(i)
                    return

    def draw_schedule(self, now):
        running = self.active_timers()
        row = self.timer
        if running and row['due'] is None and self.schedule_paused != row['id']:
            row = running[0]
        key = row['id']
        left = self.time_left(row, now)
        active = row['due'] is not None

        def change_timer(extend=False):
            if not self.choose_timer(key):
                return
            if extend:
                self.extend_timer()
            else:
                self.toggle_timer()
                self.schedule_paused = key if self.deadline is None else None

        self.header(row['name'], action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('schedulelist'), 22)
        dial(self.d, left / row['preset'], MINT, square=self.panel.square)
        self.text(200, 139, duration(left), 58, MINT)
        self.button((72, 105, 328, 174), lambda: self.open_job('timer', key))
        label = 'Running' if active else 'Paused' if left != row['preset'] else 'Ready'
        self.text(200, 184, 'Check timer · time unknown' if row['uncertain'] else label, 16, SOFT)
        self.pair_chip(130, 226, 128, '+1 min' if active else 'Timers',
                  (lambda: change_timer(True)) if active else lambda: self.push('timers'),
                  self.action_accent, INK, 48, 18)
        self.pair_chip(270, 226, 128, 'Pause' if active else 'Resume' if label == 'Paused' else 'Start',
                  change_timer, GOLD if active else self.action_accent, INK, 48, 18)
        self.pair_chip(135, 286, 122, 'Alarms', lambda: self.push('alarm'), CARD, self.action_accent, 48, 17)
        self.pair_chip(265, 286, 126, 'Reminders', lambda: self.push('reminders'), CARD, self.action_accent, 48, 17)
        if self.opts['missed']:
            self.chip(200, 340, 142, 'Missed · ' + str(len(self.opts['missed'])),
                      lambda: self.push('missed'), height=40, size=16)

    def draw_schedulelist(self, now):
        rows = [('calendar', 'Reminders', '›', lambda: self.push('reminders')),
                ('bell', 'Alarms', '›', lambda: self.push('alarm')),
                ('timer', 'Timers', '›', lambda: self.push('timers'))]
        if self.opts['missed']:
            rows.append(('clock', 'Missed', str(len(self.opts['missed'])), lambda: self.push('missed')))
        jobs = [('timer' if kind == 'timer' else 'bell', name, stamp, lambda k=kind, u=uid: self.open_job(k, u))
                for _, kind, uid, name, stamp in self.next_jobs(now)]
        routine = self.routine
        status = 'Running' if routine.due is not None else 'Paused' if routine.paused is not None else '›'
        rows.append(('timer', 'Focus timer', status, lambda: self.push('focustimer')))
        rows.append(('grid', 'Collections', '›', self.open_collections))
        self.dial_menu('Schedule', jobs[:1] + rows + jobs[1:])



    def refresh_today(self, now):
        if self.visible_page not in ('today', 'briefing') or self.dimmed or now < self.today_refresh:
            return
        self.today_refresh = now + 60
        generation = self.today_generation
        if 'timeline' in self.jobs:
            self.today_refresh = now + 1
            return

        desktop = []

        def fetch():
            nonlocal desktop
            try:
                desktop = desktop_events(dt.date.today())
            except (ValueError, OSError, OverflowError):
                desktop = None
            return today_events()

        def done(items):
            if generation != self.today_generation:
                self.today_refresh = 0
                return
            self.collection_today = desktop or []
            if items is None:
                self.calendar_state = 'Last known' if self.today_checked else 'Calendar unavailable'
            else:
                self.today_items = items
                self.today_checked = now
                self.calendar_state = ''
            if desktop is None:
                self.calendar_state = 'Check collections'
        self.submit('timeline', fetch, (), done)

    def toggle_today(self):
        self.scroll = 0
        self.cycle('today_focus')

    def draw_today(self, now):
        focus = self.opts['today_focus']
        self.header('Next up' if focus else 'Timeline', action=True)
        self.button((139, 53, 262, 96), self.toggle_today)
        local = dt.datetime.fromtimestamp(time.time())
        self.icon(self.panel.action_x, 75, 'clock', BLUE, lambda: self.push('schedule'), 22)
        events = [e for e in list(self.today_items or ()) + self.collection_today if
                  (e.kind == 'day' and e.when.date() == local.date()) or
                  (e.kind == 'event' and e.end and e.end > local and e.when.date() <= local.date())]
        alerts = self.upcoming(local, True)
        events += [e for e in alerts if e.kind == 'reminder' and e.when.date() == local.date()]
        events.sort()
        state = 'Updating…' if 'timeline' in self.jobs else self.calendar_state
        entry = self.next_plan(time.time())
        if focus and entry:
            self.text(200, 135, 'Leave by plan', 18, BLUE)
            self.text(200, 183, entry.text, 24, width=320)
            self.row_chip(244, 240, 'Open source', lambda: self.open_plan_source(entry), MINT, INK)
            self.row_chip(307, 190, 'Timeline', self.toggle_today, CARD, BLUE, 48)
            return
        if focus:
            timed = [e for e in events if e.kind != 'day' and e.when > local]
            timed.extend(e for e in alerts if e.kind == 'alarm' and e.when.date() == local.date())
            upcoming = min(timed, default=None)
            item = upcoming or next((e for e in events if e.kind == 'event'), None)
            item = item or next(iter(events), None) or next(iter(alerts), None)
            if state:
                self.text(200, 39, state, 14, SOFT, width=174)
            if item:
                stamp = 'All day' if item.kind == 'day' else item.when.strftime('%a %H:%M')
                if item.kind == 'event' and item.end:
                    stamp = ('Now' if item.when <= local else stamp) + ' – ' + item.end.strftime('%H:%M')
                    if item.end.date() > local.date():
                        stamp += item.end.strftime(' %a')
                elif item.kind in ('alarm', 'reminder'):
                    stamp += ' · '+item.kind.title()
                self.text(200, 128, stamp, 18, GOLD if item.kind in ('alarm', 'reminder') else BLUE, width=286)
                self.text(200, 177, item.title, 26, width=306)
                self.button((54, 107, 346, 202), lambda: self.select_alarm(item.index)
                            if item.kind in ('alarm', 'reminder') else self.show_event(item))
                if not item.desktop and item.kind == 'event' and item.when > local + dt.timedelta(minutes=5) and not state:
                    self.row_chip(244, 270, 'Reminder' if self.linked_rule(item) else 'Remind 5 min early',
                              lambda: self.propose_alert(item, 5), MINT, INK)
                else:
                    self.row_chip(244, 220, 'Details', lambda: self.select_alarm(item.index)
                              if item.kind in ('alarm', 'reminder') else self.show_event(item))
            else:
                self.text(200, 186, 'No upcoming plans', 21)
            self.row_chip(307, 190, 'Timeline', self.toggle_today, CARD, BLUE, 48)
            return
        alarms = [e for e in alerts if e.kind == 'alarm']
        visible = 3 - bool(alarms) - bool(entry)
        self.scroll_window(len(events), visible)
        events = sorted(events[self.scroll:self.scroll+visible]+alarms[:1])
        if entry:
            self.row_chip(129, 284, entry.text, lambda: self.open_plan_source(entry), CARD, MINT, 50, 17)
        if not events and not entry:
            glyph(self.im, 200, 148, 'calendar', BLUE, 52)
            self.text(200, 208, state or 'No plans today', 20)
        elif state:
            self.text(200, 41, state, 14, SOFT, width=184)
        for i, item in enumerate(events, start=int(bool(entry))):
            x = self.panel.row_inset((56, 43, 50)[i])
            y = 129 + 56*i
            box = (x, y-25, 400-x, y+25)
            self.d.rounded_rectangle(box, 22, CARD)
            alarm = item.kind in ('alarm', 'reminder')
            stamp = 'All day' if item.kind == 'day' else item.when.strftime('%H:%M')
            if item.kind == 'event' and item.when <= local:
                stamp = 'Now'
            elif item.when.date() != local.date():
                stamp = item.when.strftime('%a %H:%M')
            self.text(x+15, y, stamp, 16, GOLD if alarm else BLUE, anchor='lm')
            left = x + (119 if len(stamp) > 7 else 92)
            self.text(left, y, item.title, 17, anchor='lm', width=380-x-left)
            if alarm:
                self.button(box, lambda n=item.index: self.select_alarm(n))
            else:
                self.button(box, lambda e=item: self.show_event(e))
        self.pair_chip(136, 304, 120, 'Agenda', lambda: self.push('agenda'), height=49, size=17)
        self.pair_chip(264, 304, 120, 'Alarms', lambda: self.push('alarm'), CARD, self.action_accent, 49, 17)
        if self.max_scroll and self.page == 'today':
            self.chip(200, 352, 138, 'More ↓' if self.scroll < self.max_scroll else 'Top ↑',
                      self.more_rows, CARD, BLUE, 39, 16)
