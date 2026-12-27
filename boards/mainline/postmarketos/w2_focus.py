"""A repeating focus routine with one suspend-aware deadline and two views."""
from dataclasses import dataclass
from datetime import date
import json
import math
from pathlib import Path
import time
from PIL import Image
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, dial
from w2_actions import Action
from w2_preferences import stage_preferences
from w2_records import read_bytes, require
from w2_services import durable_home, save


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def clock(seconds):
    return f'{seconds//60:02}:{seconds%60:02}'


@dataclass
class Routine:
    work: int = 25
    rest: int = 5
    rounds: int = 4
    index: int = 0
    completed: int = 0
    due: float | None = None
    paused: float | None = None
    done: bool = False

    @property
    def duration(self):
        return (self.rest if self.index % 2 else self.work)*60

    def remaining(self, now):
        if self.due is not None:
            return max(0, self.due-now)
        return self.duration if self.paused is None else self.paused

    def advance(self, now, skip=False, *, credit=None):
        previous = self.index
        while not self.done and (skip or (self.due is not None and now >= self.due)):
            if not skip and self.index % 2 == 0:
                self.completed += 1
                if credit:
                    credit(self.due)
            self.index += 1
            if self.index >= 2*self.rounds-1:
                self.finish()
            elif self.due is not None:
                self.due = (now if skip else self.due)+self.duration
            else:
                self.paused = self.duration
            if skip:
                break
        return previous != self.index

    def toggle(self, now=None):
        if now is None:
            now = elapsed()
        self.advance(now)
        if self.done:
            return
        if self.due is None:
            self.due = now+self.remaining(now)
            self.paused = None
        else:
            self.paused, self.due = self.remaining(now), None

    def finish(self):
        self.due = self.paused = None
        self.done = True


@dataclass
class FocusDay:
    day: str
    blocks: int = 0
    minutes: int = 0

    @staticmethod
    def path():
        return Path.home()/'.w2-focus.json'

    @classmethod
    def read(cls, today):
        path = cls.path()
        if not path.exists() and not path.is_symlink():
            return cls(today)
        record = json.loads(read_bytes(path, 512))
        require(type(record) is dict and set(record) == {'day', 'blocks', 'minutes', 'version'})
        version = record.pop('version')
        require(type(version) is int and version == 1)
        row = cls(**record)
        require(date.fromisoformat(row.day).isoformat() == row.day)
        require(type(row.blocks) is int and type(row.minutes) is int and 0 <= row.blocks <= 10000)
        require(5*row.blocks <= row.minutes <= 60*row.blocks and row.minutes % 5 == 0)
        return row if row.day == today else cls(today)

    def write(self):
        path = self.path()
        require(not path.is_symlink())
        save(path, json.dumps(dict(version=1, day=self.day, blocks=self.blocks, minutes=self.minutes)))


def local_day(wall):
    return date.fromtimestamp(wall).isoformat()


class FocusPages:
    def init_focus(self):
        today = local_day(time.time())
        self.focus_clear_day = None
        self.focus_invalid = False
        self.focus_unsaved = False
        self.focus_error = ''
        try:
            self.focus_day = FocusDay.read(today)
        except (OSError, ValueError, RecursionError, TypeError, OverflowError):
            self.focus_day = FocusDay(today)
            self.focus_invalid = True
        self.new_routine()

    def new_routine(self):
        self.routine = Routine(*self.opts['routine'])
        self.focus_list = False
        self.focus_flip = None
        self.focus_edit = self.opts['routine'].copy()
        self.focus_error = ''
        self.apply_focus_quiet()

    def apply_focus_quiet(self):
        r = self.routine
        active = self.opts['focus_quiet'] and r.due is not None and r.index%2 == 0
        if active and not self.inbox.focus_quiet:
            self.inbox.banner_until = 0
        self.inbox.focus_quiet = active

    def save_focus_day(self):
        if self.focus_invalid:
            return
        try:
            self.focus_day.write()
        except (OSError, ValueError):
            self.focus_unsaved = True
        else:
            self.focus_unsaved = False

    def settle_focus(self, now):
        r = self.routine
        if r.due is None or now < r.due:
            return False
        ends = []
        r.advance(now, credit=ends.append)
        wall = time.time()
        today = local_day(wall)
        completed = sum(local_day(wall-(now-end)) == today for end in ends)
        if completed:
            if self.focus_day.day != today:
                self.focus_day = FocusDay(today)
            self.focus_day.blocks += completed
            self.focus_day.minutes += completed*r.work
            self.save_focus_day()
        self.apply_focus_quiet()
        if r.done and ends:
            self.focus_completed()
        state = 'Routine complete' if r.done else ('Break' if r.index%2 else 'Focus')
        detail = f'{r.completed} of {r.rounds} blocks complete'
        if self.focus_unsaved or self.focus_invalid:
            detail += ' · Check daily total'
        self.inbox.post('Focus timer', state, detail, silent=self.inbox.is_quiet)
        self.dirty = True
        return True

    def focus_tick(self, now):
        self.settle_focus(now+self.slept)

    def focus_control(self, routine, phase, operation):
        # A tap on an expired block must never skip or pause its successor.
        if self.page != 'focustimer' or self.dimmed or routine is not self.routine:
            return
        now = elapsed()
        if self.settle_focus(now) or routine.done or phase != (routine.index, routine.due, routine.paused):
            return
        if operation == 'skip':
            routine.advance(now, True)
        elif operation == 'stop':
            if routine.due is not None:
                routine.toggle(now)
            self.push('focusstop')
        else:
            routine.toggle(now)
        self.apply_focus_quiet()
        self.dirty = True

    def save_focus_prefs(self, **updates):
        self.capture_settings()
        try:
            stage_preferences(self, {**self.opts, **updates})
        except (OSError, ValueError):
            self.focus_error = 'Check storage' if self.compatible else 'Newer settings format'
            return False
        self.opts.update(updates)
        self.focus_error = ''
        self.apply_focus_quiet()
        return True

    def focus_header(self, title):
        self.header(title, action=True)
        def today():
            self.focus_error = ''
            self.push('focustoday')
        self.icon(self.panel.action_x, 75, 'moon' if self.opts['focus_quiet'] else 'info',
                  GOLD if self.focus_invalid or self.focus_unsaved else BLUE, today, 22, title='Focus today')

    def draw_focustoday(self, now):
        self.header('Focus today')
        day = self.focus_day
        if day.day != local_day(time.time()):
            day = FocusDay(local_day(time.time()))
        bad = self.focus_invalid
        self.text(200, 129, '—' if bad else f'{day.minutes} min', 31, MINT, width=260)
        count = '1 full block' if day.blocks == 1 else f'{day.blocks} full blocks'
        self.text(200, 166, 'Unreadable total' if bad else count, 17, GOLD if bad else SOFT)
        def toggle():
            self.save_focus_prefs(focus_quiet=not self.opts['focus_quiet'])
        quiet = self.opts['focus_quiet']
        self.row_chip(211, 260, 'Quiet work · '+('On' if quiet else 'Off'), toggle,
                      CARD, MINT if quiet else BLUE, 46, 18)
        self.text(200, 254, self.focus_error or 'During work blocks only', 16,
                  GOLD if self.focus_error else SOFT, width=286)
        if self.focus_unsaved:
            self.text(200, 278, 'Total not saved', 15, GOLD)
            self.chip(200, 324, 166, 'Retry save', self.save_focus_day, height=46, size=17)
        else:
            status = 'Daily total on watch' if durable_home() else 'Total until reboot'
            self.text(200, 278, 'File kept on watch' if bad else status, 15, SOFT)
            def clear():
                self.focus_error = ''
                self.focus_clear_day = (day.day, day.blocks, day.minutes)
                self.push('focusclear')
            self.chip(200, 324, 166, 'Reset file…' if bad else 'Clear today…',
                      clear if bad or day.blocks else None, height=46, size=17)

    def draw_focusclear(self, now):
        self.header('Clear today?')
        self.text(200, 139, 'Reset the daily total', 20)
        self.text(200, 179, 'Keeps your routine', 17, SOFT)
        self.text(200, 205, 'and current session.', 17, SOFT)
        self.text(200, 239, self.focus_error, 16, GOLD)
        original = self.focus_clear_day
        def clear():
            if self.page != 'focusclear' or self.dimmed:
                return
            if (original != (self.focus_day.day, self.focus_day.blocks, self.focus_day.minutes)
                    or original[0] != local_day(time.time())):
                self.back()
                self.focus_error = 'Total changed · check again'
                return
            empty = FocusDay(local_day(time.time()))
            try:
                empty.write()
            except (OSError, ValueError):
                self.focus_error = 'Check storage'
                return
            self.focus_day = empty
            self.focus_invalid = self.focus_unsaved = False
            self.focus_error = ''
            self.back()
        self.pair_chip(135, 290, 118, 'Keep', self.back, CARD, self.action_accent)
        self.pair_chip(265, 290, 118, 'Clear', clear, RED, INK)

    def switch_focus(self):
        self.focus_list = not self.focus_list
        self.focus_flip = time.monotonic()

    def focus_center(self, r, remaining, color, show_list):
        run = r.due is not None
        paused = r.paused is not None
        block = 'Break' if r.index%2 else 'Focus'
        if not show_list:
            self.text(200, 119, f'{block} · {1+r.index//2} of {r.rounds}', 18, color)
            self.text(200, 175, clock(remaining), 57)
            for j in range(r.rounds):
                x = 200+24*j-12*(r.rounds-1)
                self.d.ellipse((x-6, 225, x+6, 237), color if j <= r.index//2 else CARD, SOFT)
            return
        last = r.index == 2*r.rounds-2
        following = 'Finish' if last else 'Focus' if r.index%2 else 'Break'
        value = '✓' if last else str(r.work if r.index%2 else r.rest)+' min'
        for y, title, hint, text, fg in (
            (136, block, 'In progress' if run else 'Paused' if paused else 'First block', clock(remaining), color),
            (206, following, 'Up next', value, SOFT),
        ):
            edge = 16 if self.panel.square else 71
            self.d.rounded_rectangle((edge, y-31, 400-edge, y+31), 17, '#143831' if y == 136 else CARD)
            self.text(edge+19, y-10, title, 19, fg, anchor='lm')
            self.text(edge+19, y+13, hint, 15, SOFT, anchor='lm')
            self.text(381-edge, y, text, 26, fg, anchor='rm')

    def draw_focustimer(self, now):
        r = self.routine
        if r.done:
            self.focus_flip = None
            self.focus_header('Summary')
            self.text(200, 153, f'{r.completed} / {r.rounds}', 44, MINT)
            self.text(200, 205, 'Focus blocks complete', 19)
            self.text(200, 245, f'{r.completed*r.work} min in full blocks', 17, SOFT)
            self.row_chip(307, 182, 'New session', self.new_routine, self.action_accent, INK)
            return
        seconds = math.ceil(r.remaining(now+self.slept))
        color = BLUE if r.index%2 else self.action_accent
        running, paused = r.due is not None, r.paused is not None
        dial(self.d, seconds/r.duration, color, square=self.panel.square)
        title = f'Round {1+r.index//2} / {r.rounds}' if self.focus_list else 'Focus timer'
        self.focus_header('Paused' if paused else title)
        edge = 16 if self.panel.square else 70
        self.button((edge, 104, 400-edge, 239), self.switch_focus,
                    'Show countdown' if self.focus_list else 'Show block plan',
                    ('Break ' if r.index%2 else 'Focus ')+clock(seconds))
        region = (edge-1, 103, 401-edge, 240)
        if self.focus_flip is not None and now-self.focus_flip < .25:
            progress = max(0, (now-self.focus_flip)/.25)
            self.focus_center(r, seconds, color, not self.focus_list)
            before = self.im.crop(region)
            self.d.rectangle(region, INK)
            self.focus_center(r, seconds, color, self.focus_list)
            self.im.paste(Image.blend(before, self.im.crop(region), progress), region)
        else:
            self.focus_flip = None
            self.focus_center(r, seconds, color, self.focus_list)

        def edit():
            self.focus_error = ''
            self.focus_edit = self.opts['routine'].copy()
            self.push('focusedit')

        phase = r.index, r.due, r.paused
        def control(operation):
            return lambda: self.focus_control(r, phase, operation)

        active = running or paused
        y = 276 if active else 289
        self.pair_chip(133, y, 123, 'Pause' if running else 'Resume' if paused else 'Start',
                       control('toggle'), GOLD if running else self.action_accent, INK, 50)
        self.pair_chip(267, y, 123, 'Skip' if active else 'Edit',
                       control('skip') if active else edit, GOLD if active else CARD,
                       INK if active else self.action_accent, 50)
        if active:
            self.chip(200, 334, 142, 'Stop', control('stop'), RED, INK, 44)
        else:
            length = r.rounds*r.work+(r.rounds-1)*r.rest
            next_block = 'One block' if r.rounds == 1 else f'Then {r.rest} min off'
            self.text(200, 345, f'{length} min total' if self.focus_list else next_block, 16, SOFT)

    def draw_focusstop(self, now):
        r = self.routine
        def finish():
            if self.page != 'focusstop' or self.dimmed or self.routine is not r or r.paused is None:
                return
            r.finish()
            self.apply_focus_quiet()
            self.back()
        self.header('End focus?')
        self.text(200, 157, clock(math.ceil(r.remaining(now+self.slept))), 45, MINT)
        self.text(200, 204, 'Current block paused', 18, SOFT)
        self.text(200, 235, f'{r.completed} of {r.rounds} blocks done', 17)
        self.pair_chip(135, 290, 118, 'Keep', self.back, CARD, self.action_accent)
        self.pair_chip(265, 290, 118, 'Stop', finish, RED, INK)

    def draw_focusedit(self, now):
        self.header('Routine')
        draft = self.focus_edit
        for j, title in enumerate(('Focus', 'Break', 'Rounds')):
            y = 137+j*58
            step = (5, 1, 1)[j]
            bound = (60, 15, 6)[j]
            for direction, key, label in [(-1, 'Decrease', '−'), (1, 'Increase', '+')]:
                x = 58 if self.panel.square else 94
                spec = Action(f'focusedit.{j}.{key}', f'{key} {title}', 'focusedit', value=str(draft[j]))
                new = draft[j]+step*direction
                def shift(index=j, value=new):
                    draft[index] = value
                self.chip(x if direction < 0 else 400-x, y, 72 if self.panel.square else 51,
                          label, shift if step <= new <= bound else None, height=48, spec=spec)
            self.text(200, y, f'{title} · {draft[j]}' + ('m' if j < 2 else ''), 18)
        def save_draft():
            if self.page == 'focusedit' and not self.dimmed and self.save_focus_prefs(routine=draft.copy()):
                self.new_routine()
                self.back()
        if self.focus_error:
            self.text(200, 288, self.focus_error, 15, GOLD, width=205)
        self.row_chip(329 if self.focus_error else 320, 145, 'Retry' if self.focus_error else 'Save',
                      save_draft, self.action_accent, INK, 47)
