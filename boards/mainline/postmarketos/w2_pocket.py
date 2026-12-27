"""Small offline tools. Only labeled counters and dice preferences are saved here."""
import datetime as dt
from decimal import Decimal
import random
import re

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT, face
from w2_services import durable_home
from w2_text import shorten

MAX_TALLIES, MAX_VALUE = 12, 999999
SIDES = (4, 6, 8, 10, 12, 20, 100, 2)
STEPS = (1, 7, 30, 365)
TEMPLATES = {
    'Shopping': 'Milk\nBread\nApples',
    'Day trip': 'Water\nLunch\nKeys\nTicket\nPower bank',
    'Overnight': 'Clothes\nToothbrush\nCharger\nWallet\nKeys',
    'Lost item': 'Item\nLast seen\nWhen\nWhere to check\nContact',
}


def label(value):
    name = ' '.join(value.split()) if isinstance(value, str) else ''
    if not name.isprintable() or not 1 <= len(name) <= 16:
        raise ValueError('Use 1 to 16 characters')
    return name


def counters(raw):
    result = []
    used = set()
    for item in raw[:MAX_TALLIES]:
        if not isinstance(item, dict):
            continue
        try:
            name = label(item.get('name'))
        except ValueError:
            continue
        value = item.get('value')
        if type(value) is not int or not 0 <= value <= MAX_VALUE or name.casefold() in used:
            continue
        used.add(name.casefold())
        result.append(dict(name=name, value=value))
    return result


def rolls(count, sides):
    if type(count) is not int or not 1 <= count <= 6 or type(sides) is not int or sides not in SIDES:
        raise ValueError('Invalid dice')
    return tuple(random.randint(1, sides) for _ in range(count))


def read_day(text):
    if not re.fullmatch('[0-9]{8}', text):
        raise ValueError('Use YYYYMMDD')
    return dt.date(int(text[:4]), int(text[4:6]), int(text[6:]))


def amount(text, bill):
    if not re.fullmatch(r'-?[0-9]{1,10}(?:[.,][0-9]{1,6})?', text):
        raise ValueError('Enter a decimal number')
    value = Decimal(text.replace(',', '.'))
    if bill and not 0 <= value < 100000000:
        raise ValueError('Check bill amount')
    return format(value, 'f')


class PocketTools:
    def init_pocket(self):
        self.opts['tallies'] = counters(self.opts['tallies'])
        self.tally = self.pinned_counter()
        if not self.tally:
            self.opts['tally_pin'] = ''
        self.tally_history = {}
        self.dice_log = []
        if self.opts['die_sides'] not in SIDES:
            self.opts['die_sides'] = 6
        if self.opts['die_count'] not in range(1, 7):
            self.opts['die_count'] = 2
        self.day_step = 1
        self.day_base = dt.date.today()
        self.day_end = self.day_base + dt.timedelta(days=7)

    def pinned_counter(self):
        return next((r for r in self.opts['tallies'] if r['name'] == self.opts['tally_pin']), None)

    def open_counter(self, row):
        self.tally = row
        self.push('tally')

    def counter_name(self, value, rename=False):
        try:
            name = label(value)
        except ValueError as exc:
            self.inbox.post('Counters', str(exc))
            return
        rows = self.opts['tallies']
        old = self.tally if rename else None
        if any(r is not old and r['name'].casefold() == name.casefold() for r in rows):
            self.inbox.post('Counters', 'Name already used')
        elif old:
            if self.pinned_counter() is old:
                self.opts['tally_pin'] = name
            self.tally_history[name] = self.tally_history.pop(old['name'], [])
            old['name'] = name
        elif len(rows) < MAX_TALLIES:
            row = dict(name=name, value=0)
            rows.append(row)
            self.back()
            self.open_counter(row)

    def draw_tallies(self, now):
        rows = self.opts['tallies']
        items = [('graph', r['name'], str(r['value']), lambda row=r: self.open_counter(row)) for r in rows]
        if len(rows) < MAX_TALLIES:
            items.append(('grid', 'Add counter', '+', lambda: self.push('tallyadd')))
        self.dial_menu('Counters', items)
        if not rows:
            self.text(200, 210, 'Count with one tap', 20)
            self.text(200, 249, 'Undo each change', 17, SOFT)
            self.text(200, 300, 'On device' if durable_home() else 'Until reboot', 16, GOLD)

    def draw_tallyadd(self, now):
        rows = [('keyboard', 'Your label', '›', lambda: self.edit('Counter name', '', 16, self.counter_name))]
        used = {r['name'].casefold() for r in self.opts['tallies']}
        for name in ('Score', 'Laps', 'Cups'):
            if name.casefold() not in used:
                rows.append(('graph', name, '+', lambda n=name: self.counter_name(n)))
        self.dial_menu('Add counter', rows)

    def counter_change(self, delta, row=None):
        row = self.tally if row is None else row
        new = 0 if delta is None else row['value'] + delta
        if not 0 <= new <= MAX_VALUE or new == row['value']:
            return
        history = self.tally_history.setdefault(row['name'], [])
        history.append(row['value'])
        del history[:-20]
        row['value'] = new
        if self.opts['tally_buzz'] and not self.opts['taps'] and self.registry.supports('motor'):
            self.buzz('tap')

    def quick_count(self):
        row = self.pinned_counter()
        if not row:
            self.push('tallies')
            return
        self.open_counter(row)
        self.counter_change(1)

    def draw_tally(self, now):
        row = self.tally
        if not row:
            self.draw_tallies(now)
            return
        self.header('Counter', action=True)
        self.icon(self.panel.action_x, 75, 'gear', BLUE, lambda: self.push('tallyoptions'), 22)
        history = self.tally_history.get(row['name'])
        value = row['value']
        self.text(200, 123, shorten(row['name'], 296, face(20).getlength), 20, BLUE)
        self.text(200, 181, str(value), 58, width=300)
        self.row_chip(252, 295, '+1' if value < MAX_VALUE else 'At limit',
                      (lambda: self.counter_change(1)) if value < MAX_VALUE else None, MINT, INK, 58, 26)
        self.pair_chip(143, 319, 106, '−1', (lambda: self.counter_change(-1)) if value else None,
                       CARD, GOLD, 50, 21)
        self.pair_chip(257, 319, 106, 'Undo', (lambda: row.update(value=history.pop())) if history else None,
                       CARD, BLUE, 50, 18)

    def draw_tallyoptions(self, now):
        if not self.tally:
            self.draw_tallies(now)
            return
        row = self.tally
        pinned = self.pinned_counter() is row and self.opts['shortcut'] == 'Tally'

        def pin():
            if pinned:
                self.opts['tally_pin'] = ''
            else:
                self.opts.update(tally_pin=row['name'], shortcut='Tally')
            self.back()

        items = [
            ('keyboard', 'Rename', '›', lambda: self.edit('Counter name', row['name'], 16,
                                                         lambda name: self.counter_name(name, True))),
            ('grid', 'Unpin +1' if pinned else 'Pin +1', 'Controls', pin),
            ('back', 'Reset', '›' if row['value'] else '0',
             (lambda: self.push('tallyreset')) if row['value'] else None),
            ('close', 'Delete', '›', lambda: self.push('tallydelete')),
        ]
        if self.registry.supports('motor'):
            items.append(('hand', 'Vibrate', 'On' if self.opts['tally_buzz'] else 'Off',
                          lambda: self.cycle('tally_buzz')))
        self.dial_menu('Counter setup', items)

    def confirm_tally(self, remove):
        row = self.tally
        if not row:
            self.draw_tallies(0)
            return

        def change():
            if remove:
                if self.pinned_counter() is row:
                    self.opts['tally_pin'] = ''
                self.tally_history.pop(row['name'], None)
                self.opts['tallies'].remove(row)
                self.tally = None
                self.go(self.parents.get('tally', 'tallies'))
            else:
                self.counter_change(None)
                self.go('tally')

        self.header('Delete?' if remove else 'Reset?')
        self.text(200, 134, row['name'], 17, width=316)
        self.text(200, 177, str(row['value']), 34, GOLD)
        self.text(200, 216, 'Cannot undo deletion' if remove else 'Undo available', 16, SOFT)
        self.row_chip(268, 234, 'Delete' if remove else 'Reset to zero', change, PINK, INK, 52)
        self.row_chip(327, 167, 'Cancel', self.back, height=46)

    def draw_tallyreset(self, now):
        self.confirm_tally(False)

    def draw_tallydelete(self, now):
        self.confirm_tally(True)

    def draw_dice(self, now):
        count, sides = self.opts['die_count'], self.opts['die_sides']

        def cycle(key, choices):
            self.cycle(key, choices)
            self.dice_log.clear()

        def roll():
            self.dice_log.insert(0, rolls(count, sides))
            del self.dice_log[8:]

        self.header('Dice', action=True)
        self.icon(self.panel.action_x, 75, 'clock', BLUE, lambda: self.push('dicelog'), 22)
        self.pair_chip(132, 137, 128, '1 die' if count == 1 else f'{count} dice',
                       lambda: cycle('die_count', tuple(range(1, 7))), CARD, BLUE, 51, 18)
        self.pair_chip(268, 137, 128, f'{sides} sides',
                       lambda: cycle('die_sides', SIDES), CARD, BLUE, 51, 18)
        if self.dice_log:
            result = self.dice_log[0]
            self.text(200, 206, str(sum(result)), 52, MINT)
            self.text(200, 256, ' + '.join(map(str, result)), 16, width=340)
        else:
            self.text(200, 208, 'Tap to change dice', 19)
            self.text(200, 246, f'{count} to {count*sides}', 18, SOFT)
        self.row_chip(311, 210, 'Roll again' if self.dice_log else 'Roll', roll, MINT, INK)

    def draw_dicelog(self, now):
        self.header('Recent rolls')
        self.scroll_window(len(self.dice_log), 4)
        for i, roll in enumerate(self.dice_log[self.scroll:self.scroll+4]):
            y = 132 + i*56
            separator = '+' if len(roll) > 4 else ' + '
            self.text(200, y, separator.join(map(str, roll)), 16, SOFT, width=304)
            self.text(200, y+24, '= ' + str(sum(roll)), 19, MINT)
        if not self.dice_log:
            self.text(200, 200, 'No rolls yet', 20, SOFT)
        elif self.max_scroll:
            self.chip(200, 358, 124, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, CARD, MINT, 40, 16)

    def change_day(self, base, text):
        try:
            date = read_day(text)
        except ValueError:
            self.inbox.post('Date math', 'Use a valid YYYYMMDD')
            return
        if base:
            self.day_base = date
        else:
            self.day_end = date

    def draw_daymath(self, now):
        def adjust(by):
            self.day_end += dt.timedelta(days=by)

        def step():
            self.day_step = STEPS[(STEPS.index(self.day_step)+1) % len(STEPS)]

        def reset():
            self.day_end = self.day_base = dt.date.today()
            self.day_step = 1

        self.header('Date math')
        for base, value, y in ((True, self.day_base, 128), (False, self.day_end, 242)):
            text = ('From  ' if base else 'To  ') + value.strftime('%a %d %b ') + f'{value.year:04}'
            self.row_chip(y, 284, text,
                          lambda b=base: self.edit('YYYYMMDD', '', 8, lambda v: self.change_day(b, v), numeric=True),
                          CARD, BLUE, 46, 17)
        days = (self.day_end - self.day_base).days
        self.text(200, 184, f'{days:+,} ' + ('day' if abs(days) == 1 else 'days') if days else 'Same day',
                  31, MINT, width=355)
        for x, direction in ((107, -1), (293, 1)):
            by = direction*self.day_step
            ok = 1 <= self.day_end.toordinal()+by <= dt.date.max.toordinal()
            self.chip(x, 299, 72, '−' if by < 0 else '+', (lambda d=by: adjust(d)) if ok else None,
                      CARD, MINT, 48, 25)
        self.chip(200, 299, 100, str(self.day_step)+'d  ›', step, CARD, GOLD, 48, 18)
        self.chip(200, 349, 134, 'Today', reset, CARD, BLUE, 40, 16)

    def use_template(self, template, title=None):
        from w2_notes import note_filename
        try:
            path = self.note_dir/note_filename(title if title is not None else template)
            if self.note_dir.is_symlink() or path.is_symlink():
                raise ValueError('Check the Notes folder')
            old = (path.exists() or path.with_suffix('.txt.save').exists()
                   or path in self.note_drafts or (path == self.notes_file and self.note_dirty))
            if title is not None and old:
                raise ValueError('Title unavailable')
        except (ValueError, OSError) as exc:
            self.inbox.post('Lists', str(exc) if isinstance(exc, ValueError) else 'Cannot open note')
            return
        self.parents['notes'] = self.page
        self.switch_note(path)
        if not old and self.notes == '' and not self.note_existed:
            self.draft(TEMPLATES[template])

    def draw_pocketlists(self, now):
        self.header('Quick lists', action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('listcopy'), 22)
        for i, template in enumerate(TEMPLATES):
            self.row_chip(130+i*56, 267 if i in (0, 3) else 302, template,
                          lambda t=template: self.use_template(t), height=49)
        self.text(200, 346, 'Edit, then Save', 15, SOFT)

    def draw_listcopy(self, now):
        self.dial_menu('New from', [
            ('notes', name, '›', lambda n=name: self.edit('List title', '', 36, lambda t: self.use_template(n, t)))
            for name in TEMPLATES])

    def calculator_shortcut(self, bill):
        def apply(text):
            try:
                result = amount(text, bill)
            except ValueError as exc:
                self.inbox.post('Calc', str(exc))
                return
            self.calc.clear()
            self.calc.enter(result)
            self.push(page)

        c = self.calc
        page = 'calcbill' if bill else 'calcunit'
        title = 'Split bill' if bill else 'Convert'
        valid = not c.error and (not bill or 0 <= Decimal(c.text) < 100000000)
        self.header(title)
        self.text(200, 128, 'Calculator value', 17, SOFT)
        self.text(200, 172, c.text, 27, width=310)
        self.row_chip(235, 258, 'Split this bill' if bill else 'Convert this',
                      (lambda: self.push(page)) if valid else None, MINT, INK)
        self.row_chip(303, 229, 'Enter amount' if bill else 'Enter value',
                      lambda: self.edit(title, '', 12, apply, numeric=True), CARD, BLUE, 50)

    def draw_units(self, now):
        self.calculator_shortcut(False)

    def draw_splitbill(self, now):
        self.calculator_shortcut(True)
