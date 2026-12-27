"""Day dial and free time derived from the existing Calcurse agenda."""
import datetime as dt
import math

from w2_art import BLUE, CARD, GOLD, INK, SOFT, rim_segment
from w2_clock import Occurrence
from w2_extras import agenda, add_event
from w2_event_pages import EventPages

OPEN, CLOSE = 8*60, 18*60


def hm(minutes):
    return f'{minutes//60:02}:{minutes%60:02}'


def day_windows(events, day, length, now):
    """Clip and merge busy intervals, then find future quarter-hour starts."""
    midnight = dt.datetime.combine(day, dt.time())
    busy = []
    for item in events:
        if item.kind == 'day' and item.when.date() == day:
            return [(OPEN, CLOSE)], []
        if item.kind != 'event' or not item.end or item.end <= item.when:
            continue
        start = max(OPEN, int((item.when-midnight).total_seconds()//60))
        end = min(CLOSE, math.ceil((item.end-midnight).total_seconds()/60))
        if end > start:
            busy.append((start, end))
    gaps = []
    cursor = max(OPEN, math.ceil((now-midnight).total_seconds()/60))
    for start, end in sorted(busy) + [(CLOSE, CLOSE)]:
        first = (cursor+14)//15*15
        if start-first >= length:
            gaps.append((first, start))
        cursor = max(cursor, end)
    return busy, gaps


def reserve_focus(day, start, length):
    # Re-query off the UI thread, including time spent on the confirmation page.
    events = agenda()
    if events is None:
        return 'Calendar unavailable'
    _, gaps = day_windows(events, day, length, dt.datetime.now())
    if not any(a <= start and start+length <= b for a, b in gaps):
        return 'Slot taken'
    if not add_event(day, 'Focus time', dt.time(*divmod(start, 60)), length):
        return 'Import failed'
    return 'Added'


class Planner(EventPages):
    def start_planner(self):
        now = dt.datetime.now()
        self.plan_date = now.date() + dt.timedelta(days=now.time() > dt.time(17))
        self.slot_minutes = 60
        self.slot_request = None
        self.slot_result = ''

    def openings(self):
        if self.events is None or 'calendar' in self.jobs or any(not isinstance(e, Occurrence) for e in self.events):
            return [], []
        return day_windows(self.events, self.plan_date, self.slot_minutes, dt.datetime.now())

    def review_slot(self, start):
        if 'add_event' not in self.jobs:
            self.slot_request = (self.plan_date, start, self.slot_minutes)
            self.slot_result = ''
            self.push('focusbooking')

    def day_dial(self):
        if self.events and not isinstance(self.events[0], Occurrence):
            self.draw_agenda(0)
            return
        busy, gaps = self.openings()
        circle = (17, 17, 383, 383)
        if self.panel.square:
            rim_segment(self.d, 0, 1, CARD, 9)
        else:
            self.d.ellipse(circle, outline=CARD, width=14)
        for intervals, color in ((busy, BLUE), (gaps, self.action_accent)):
            for a, b in intervals:
                if self.panel.square:
                    rim_segment(self.d, (a-OPEN)/(CLOSE-OPEN), (b-OPEN)/(CLOSE-OPEN), color, 9)
                    continue
                start = -90 + (a-OPEN)*.6
                self.d.arc(circle, start, max(start+.5, -91+(b-OPEN)*.6), color, 14)
        self.header(self.plan_date.strftime('%a %d %b'), action=True)
        self.icon(self.panel.action_x, 75, 'calendar', self.action_accent, lambda: self.push('agenda'), 22)
        if gaps:
            start, end = gaps[0]
            self.text(200, 124, 'Next opening', 19, SOFT)
            self.text(200, 173, hm(start), 52, self.action_accent)
            self.text(200, 219, 'Free until '+hm(end), 19)
            self.button((72, 107, 328, 238), lambda: self.review_slot(start))
        else:
            status = 'Loading…' if 'calendar' in self.jobs else (
                'Calendar unavailable' if self.events is None else 'No openings')
            self.text(200, 164, status, 22)
            self.text(200, 205, 'Planning hours 08–18', 17, SOFT)
        self.pair_chip(139, 271, 114, f'{self.slot_minutes} min', self.next_duration, CARD, self.action_accent, 48, 17)
        self.pair_chip(261, 271, 114, 'All slots', lambda: self.push('openings'), CARD, self.action_accent, 48, 17)
        self.chip(200, 326, 143, 'Agenda', lambda: self.push('agenda'), CARD, self.action_accent, 44, 16)

    def next_duration(self):
        self.slot_minutes = {60: 30, 30: 45, 45: 60}[self.slot_minutes]
        self.scroll = 0

    def draw_openings(self, now):
        self.header(self.plan_date.strftime('%a %d %b'))
        _, gaps = self.openings()
        self.rows([(hm(a)+' – '+hm(b), lambda start=a: self.review_slot(start))
                   for a, b in gaps], 'Calendar unavailable' if self.events is None else 'No openings')

        def step(n):
            self.plan_date += dt.timedelta(days=n)
            self.scroll = 0

        today = dt.date.today()
        for n in (-1, 1):
            allowed = today <= self.plan_date + dt.timedelta(days=n) <= today+dt.timedelta(days=13)
            self.chip(200+n*84, 320, 55, '‹' if n < 0 else '›',
                      (lambda delta=n: step(delta)) if allowed else None, CARD, self.action_accent, 44, 24)
        self.chip(200, 320, 100, f'{self.slot_minutes} min', self.next_duration, CARD, self.action_accent, 44, 16)

    def draw_focusbooking(self, now):
        self.header('Focus time')
        if not self.slot_request:
            return
        day, start, length = request = self.slot_request
        self.text(200, 122, day.strftime('%a %d %b'), 19, SOFT)
        self.text(200, 169, hm(start)+' – '+hm(start+length), 29)
        busy = 'add_event' in self.jobs
        message = 'Checking…' if busy else self.slot_result or f'{length} minutes'
        self.text(200, 218, message, 20, GOLD if message == 'Slot taken' else self.action_accent)

        def complete(result):
            self.slot_result = result or 'Check calendar'
            self.calendar_changed()
            self.read_agenda()
            if self.page != 'focusbooking':
                self.inbox.post('Calendar', self.slot_result)

        def confirm():
            self.submit('add_event', reserve_focus, request, complete)

        if self.slot_result:
            self.row_chip(287, 200, 'Done' if self.slot_result == 'Added' else 'Find another',
                      self.back, self.action_accent, INK)
        else:
            self.row_chip(287, 223, 'Add to calendar', None if busy else confirm, self.action_accent, INK)
