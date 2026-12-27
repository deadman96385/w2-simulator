"""Concurrent countdowns. Persist Linux boottime deadlines, never wall-clock guesses."""
import math
import re
from pathlib import Path
import time
from uuid import uuid4

from w2_art import BLUE, CARD, GOLD, INK, MINT, ORANGE, PINK, SOFT, dial, face
from w2_text import shorten

MAX_TIMERS = 8
ALERTS = (('watch','Watch settings'), ('vibrate','Vibration only'), ('visual','Visual only'))
MAX_DURATION = 5940
PRESETS = (('Tea', 180), ('Laundry', 1800), ('Focus', 1500), ('Break', 300), ('Custom', 60))


def duration(seconds):
    mins, secs = divmod(max(0, math.ceil(seconds)), 60)
    return f'{mins:02d}:{secs:02d}'


def field_duration(seconds, coarse=False):
    if not coarse:
        return duration(seconds)
    return '<1 min' if seconds < 60 else f'{math.ceil(seconds/60)} min'


def parse_duration(value):
    """Accept seconds or a minutes and seconds pair, without rollover."""
    value = value.strip()
    if re.fullmatch(r'[0-9]{1,2}:[0-5][0-9]', value):
        minutes, seconds = map(int, value.split(':'))
        total = 60*minutes + seconds
    elif re.fullmatch(r'[0-9]{1,4}', value):
        total = int(value)
    else:
        return None
    return total if 10 <= total <= MAX_DURATION else None


def boot_identity():
    try:
        return Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    except OSError:
        return ''


def bounded(value, low, high, default):
    return value if type(value) in (int, float) and low <= value <= high else default


def countdown(name='Timer', seconds=60):
    return dict(id=uuid4().hex, name=name, preset=seconds, left=seconds, loop=False,
                boot='', due=None, uncertain=False, owner='timer')


def recover_timers(values, boot, now):
    timers = []
    for item in values[:MAX_TIMERS]:
        if not isinstance(item, dict):
            continue
        name = item.get('name')
        if not isinstance(name, str) or not name.strip():
            continue
        preset = int(bounded(item.get('preset'), 10, MAX_DURATION, 60))
        row = countdown(' '.join(name.split())[:20], preset)
        key = item.get('id')
        if isinstance(key, str) and len(key) == 32 and all(t['id'] != key for t in timers):
            row['id'] = key
        row.update(left=bounded(item.get('left'), 0, MAX_DURATION, preset),
                   loop=item.get('loop') is True, uncertain=item.get('uncertain') is True)
        if item.get('due') is not None:
            due = bounded(item['due'], 0, now + MAX_DURATION + 1, None)
            if boot and boot == item.get('boot') and due is not None:
                row.update(boot=boot, due=due, uncertain=False)
            else:
                row.update(uncertain=True, left=preset)
        if 'alert' in item:
            row['alert'] = item['alert'] if item['alert'] in ('watch','vibrate','visual') else 'visual'
        if item.get('paused') is True and row['due'] is None and not row['uncertain']:
            row['paused'] = True
        timers.append(row)
    return timers or [countdown()]


class Timers:
    def init_timers(self):
        self.timer_pressed = None
        self.timer_feedback = ''
        self.timer_removal = None
        self.boot_id = boot_identity()
        self.timers = self.opts['timers'] = recover_timers(
            self.opts['timers'], self.boot_id, time.clock_gettime(time.CLOCK_BOOTTIME))
        self.timer = next((t for t in self.timers if t['id'] == self.opts['timer_id']), self.timers[0])
        self.opts['timer_id'] = self.timer['id']
        if any(t['uncertain'] for t in self.timers):
            self.inbox.post('Timer', 'Check timers', 'Elapsed time unknown after restart. Start again.')

    @property
    def deadline(self):
        due = self.timer['due']
        return due - self.slept if due is not None else None

    @deadline.setter
    def deadline(self, value):
        self.invalidate_timer_alert(self.timer)
        self.timer.pop('paused',None)
        self.timer.update(due=value + self.slept if value is not None else None,
                          boot=self.boot_id if value is not None else '', uncertain=False)

    @property
    def remaining(self):
        return self.timer['left']

    @property
    def preset(self):
        return self.timer['preset']

    def active_timers(self):
        return sorted((t for t in self.timers if t['due'] is not None), key=lambda t: t['due'])

    def timer_targets(self):
        if self.visible_page in ('home', 'tasks', 'focustimer'):
            r = self.routine
            phase = r.index, r.due, r.paused, r.done
            if self.visible_page == 'focustimer':
                return self.page_generation, phase
        else:
            phase = None
        if self.visible_page in ('home', 'tasks', 'timer', 'timers', 'schedule', 'schedulelist',
                                 'minitimes', 'timerreset') or self.mini_timer_visible():
            return (self.page_generation, self.timer['id'], tuple((t['id'], t['due']) for t in self.timers), phase)
        return None

    def time_left(self, row, now):
        return row['left'] if row['due'] is None else max(0, row['due'] - self.slept - now)

    def invalidate_timer_alert(self, row):
        for note in self.inbox.current():
            if note.source == ('countdown',row['id']) and note.actions:
                note.actions = ()
                note.revision += 1
                self.inbox.changed = True

    def timer_alert(self, row, title, message):
        self.invalidate_timer_alert(row)
        completed = row.copy()
        def act(key):
            if key != 'repeat':
                return
            if row != completed or not any(t is row for t in self.timers) or row['due'] is not None:
                self.inbox.post('Timer','Timer changed','Check your timers')
                return
            self.command_timer(row,'toggle')
        actions = () if row['loop'] else ('repeat','Repeat')
        mode = row.get('alert','watch')
        self.inbox.post('Timer',title,message,actions=actions,source=('countdown',row['id']),
                        local_action=act,silent=mode=='visual',allow_chime=mode=='watch')

    def timer_tick(self, now):
        elapsed = now + self.slept
        for row in self.active_timers():
            if elapsed < row['due']:
                break
            count = 1 + int((elapsed - row['due']) // row['preset'])
            if row['loop']:
                row['due'] += row['preset'] * count
            else:
                row.update(due=None, boot='', left=row['preset'])
            title = 'Time is up' if row['name'] == 'Timer' else row['name']
            message = (f'{count} rounds elapsed' if row['loop'] and count > 1
                       else duration(row['preset']) + ' countdown finished')
            self.timer_alert(row, title, message)
            if self.timer_targets():
                self.focus = -1
            self.dirty = True

    def adjust(self, delta):
        if self.deadline is None:
            seconds = min(MAX_DURATION, max(10, self.preset + delta))
            self.invalidate_timer_alert(self.timer)
            self.timer.pop('paused',None)
            self.timer.update(left=seconds, preset=seconds, uncertain=False)

    @staticmethod
    def timer_paused(row):
        return (row['due'] is None and not row['uncertain']
                and (row.get('paused',False) or row['left'] != row['preset']))

    def command_timer(self, row, command):
        """Control a specific live instance without moving the Timers selection."""
        if not any(t is row for t in self.timers) or command not in ('toggle','extend','reset'):
            return False
        now = time.monotonic()
        elapsed = now + self.slept
        due = row['due']
        if due is not None and due <= elapsed:
            self.timer_tick(now)
            return False
        if command == 'extend' and (due is None or due >= elapsed + MAX_DURATION):
            return False
        self.invalidate_timer_alert(row)
        row.pop('paused',None)
        if command == 'reset':
            row.update(due=None, left=row['preset'], boot='', uncertain=False)
        elif command == 'extend':
            row.update(due=min(elapsed+MAX_DURATION,due+60))
        elif due is None:
            row.update(due=elapsed+(row['left'] or row['preset']), boot=self.boot_id, uncertain=False)
        else:
            row.update(left=due-elapsed, due=None, boot='', paused=True)
        self.dirty = True
        return True

    def extend_timer(self):
        self.command_timer(self.timer,'extend')

    def toggle_timer(self):
        self.command_timer(self.timer,'toggle')

    def reset_timer(self):
        self.command_timer(self.timer,'reset')

    def choose_timer(self, key):
        row = next((t for t in self.timers if t['id'] == key), None)
        if row is None:
            return False
        self.timer = row
        self.opts['timer_id'] = key
        return True

    def select_timer(self, key):
        if self.choose_timer(key):
            if self.parents.get('timers') in ('timer', 'widgets'):
                self.back()
            else:
                self.push('timer')

    def add_timer(self, name, seconds):
        if len(self.timers) >= MAX_TIMERS:
            return
        row = countdown(name, seconds)
        self.timers.append(row)
        self.choose_timer(row['id'])
        self.back()
        self.select_timer(row['id'])

    def draw_timer(self, now):
        row = self.timer
        others = sum(t is not row for t in self.active_timers())
        suffix = f' +{others}' if others else ''
        measure = face(17).getlength
        name = shorten(row['name'], (236 if self.panel.square else 122)-measure(suffix), measure)
        self.header(name+suffix, action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('timers'), 23, title='All timers')
        left = self.time_left(row, now)
        ratio = min(1, left / row['preset'])
        if self.panel.square:
            self.d.rounded_rectangle((16, 186, 384, 194), 4, CARD)
            if ratio:
                self.d.rounded_rectangle((16, 186, 16+max(1, round(368*ratio)), 194), 4, ORANGE)
            offset, width = 94, 180
        else:
            dial(self.d, ratio, ORANGE)
            offset, width = 69, 126
        self.text(200, 141 if self.panel.square else 150, duration(left), 65, ORANGE)
        inset = self.panel.row_inset(69)
        self.button((inset, 105, 400-inset, 194), lambda: self.push('timeroptions'),
                    'Time remaining', 'Check timer' if row['uncertain'] else duration(left))
        if row['uncertain']:
            self.text(200, 226, 'Restart · time unknown', 18, GOLD)
        elif row['due'] is None:
            centers = (60, 153, 247, 340) if self.panel.square else (96, 165, 235, 304)
            for x, step in zip(centers, (-60, -10, 10, 60)):
                self.pill(x, 230, 86 if self.panel.square else 65, f'{step:+}s', lambda s=step: self.adjust(s))
        else:
            self.chip(200-offset, 229, width, '+1 min', self.extend_timer, CARD, MINT, 49)
            self.chip(200+offset, 229, width, 'Repeat' if row['loop'] else 'Options',
                      lambda: self.push('timeroptions'), CARD, GOLD if row['loop'] else SOFT, 49, 17)
        if not self.panel.square:
            offset, width = 64, 113
        self.pill(200-offset, 301, width, 'Reset',
                  (lambda:self.review_timer_reset(row)) if row['due'] is not None or self.timer_paused(row)
                  else self.reset_timer)
        caption = 'Pause' if row['due'] is not None else 'Resume' if self.timer_paused(row) else 'Start'
        self.chip(200+offset, 301, width, caption, self.toggle_timer,
                  GOLD if row['due'] is not None else self.action_accent, INK, 52, 18)

    def draw_timers(self, now):
        rows = [('timer', t['name'], ('? ' if t['uncertain'] else '▶ ' if t['due'] is not None else '')
                 + duration(self.time_left(t, now)), lambda key=t['id']: self.select_timer(key))
                for t in self.timers]
        if len(rows) < MAX_TIMERS:
            rows.append(('grid', 'Add timer', '+', lambda: self.push('timeradd')))
        else:
            rows.append(('info', 'Timer limit', str(MAX_TIMERS), None))
        self.dial_menu('Timers', rows)

    def draw_timeradd(self, now):
        self.dial_menu('Add timer', [('timer', name, duration(seconds),
                                      lambda n=name, s=seconds: self.add_timer(n, s))
                                     for name, seconds in PRESETS])

    def draw_timeroptions(self, now):
        row = self.timer

        def rename(value):
            name = ' '.join(value.split())[:20]
            if name and self.timer is row:
                self.invalidate_timer_alert(row)
                row['name'] = name
            self.timer_feedback = '' if name else 'Enter a name'

        def change(value):
            total = parse_duration(value)
            if total is None:
                self.timer_feedback = 'Use 00:10 to 99:00'
            elif self.timer is row and row['due'] is None:
                self.invalidate_timer_alert(row)
                row.pop('paused',None)
                row.update(preset=total, left=total, uncertain=False)
                self.timer_feedback = 'Duration saved'

        def review():
            self.timer_removal = row['id']
            self.push('timerremove')

        def repeat():
            self.invalidate_timer_alert(row)
            row['loop'] = not row['loop']

        self.header('Timer setup',action=True)
        self.icon(self.panel.action_x,75,'bell',BLUE,lambda:self.push('timerfeedback'),23,title='Timer alerts')
        self.row_chip(131, 266, 'Rename', lambda: self.edit('Label', row['name'], 20, rename), height=49)
        self.row_chip(187, 280, 'Duration  ·  ' + duration(row['preset']),
                      (lambda: self.edit('m:ss or sec', '', 5, change, numeric=True))
                      if row['due'] is None else None, height=49)
        self.row_chip(243, 266, 'Repeat  ·  ' + ('On' if row['loop'] else 'Off'),
                      repeat, CARD, MINT, 49)
        enabled = len(self.timers) > 1 and row['due'] is None
        self.row_chip(299, 222, 'Remove', review if enabled else None, CARD, PINK, 49)
        hint = 'Pause to edit' if row['due'] is not None else 'Keep one timer' if not enabled else ''
        self.text(200, 348, self.timer_feedback or hint, 15, SOFT, width=207)

    def draw_timerfeedback(self, now):
        row = self.timer
        self.header('Timer alerts')
        self.text(200,119,row['name'],17,SOFT,width=272)
        def choose(mode):
            if self.timer is not row or not any(t is row for t in self.timers):
                return
            if mode != row.get('alert','watch'):
                self.invalidate_timer_alert(row)
                row['alert'] = mode
            self.dirty = True
        selected = row.get('alert','watch')
        for i,(mode,label) in enumerate(ALERTS):
            on = selected == mode
            self.row_chip(164+i*54,258,label+('  ✓' if on else ''),lambda m=mode:choose(m),
                          MINT if on else CARD,INK if on else BLUE,48,17)
        if self.inbox.is_quiet or 'Timer' in self.inbox.muted:
            hint = 'Quiet or muted'
        elif selected == 'visual' or self.opts['engine']=='Visual' or not self.registry.supports('motor'):
            hint = 'No buzz or sound'
        elif selected == 'vibrate' or self.opts['engine']!='Motor' or not self.opts['chime']:
            hint = 'No alert tone'
        else:
            hint = 'Tone if audio free'
        self.text(200,329,hint,16,SOFT,width=225)

    def draw_timerremove(self, now):
        self.header('Remove?')
        row = self.timer
        def eligible():
            return (row is self.timer and row['id'] == self.timer_removal and row['due'] is None
                    and len(self.timers) > 1 and row in self.timers)

        def remove():
            if not eligible():
                return
            self.invalidate_timer_alert(row)
            self.detach_mini_timer(row)
            self.timers.remove(row)
            for layout in ('digital_live', 'analog_live'):
                for option in ('hidden', 'order'):
                    keys = self.opts[layout][option]
                    if 'timer/' + row['id'] in keys:
                        keys.remove('timer/' + row['id'])
            self.choose_timer(self.timers[0]['id'])
            self.go(self.parents.get('timeroptions', 'timer'))

        self.text(200, 147, row['name'] if eligible() else 'Timer changed', 23, width=294)
        self.text(200, 190, duration(row['left']) + ' remaining', 18, SOFT)
        self.pair_chip(126, 263, 140, 'Cancel', self.back)
        self.pair_chip(274, 263, 140, 'Remove', remove if eligible() else None, PINK, INK)

    def review_timer_reset(self, row, key=None):
        self.timer_reset_request = key,row,row.copy()
        self.push('timerreset')

    def draw_timerreset(self, now):
        self.header('Reset timer?')
        request = getattr(self,'timer_reset_request',None)
        if not request:
            self.row_chip(241,176,'Back',self.back)
            return
        key,row,before = request
        def fresh():
            current = self.mini_timer(key) if key else self.timer
            return current is row and before==row and any(t is row for t in self.timers)
        def confirm():
            if fresh():
                self.command_timer(row,'reset')
            self.back()
        self.text(200,145,row['name'],23,MINT,width=272)
        self.text(200,193,'Return to '+duration(row['preset'])+'?' if fresh() else 'Timer changed',19,GOLD)
        self.text(200,228,'Other timers stay as they are',16,SOFT)
        self.pair_chip(134,288,116,'Cancel',self.back,height=48,size=17)
        self.pair_chip(266,288,116,'Reset',confirm if fresh() else None,CARD,PINK,48,17)

