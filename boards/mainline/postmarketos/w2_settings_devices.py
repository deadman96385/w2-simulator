"""Readback for wake controls and explicit watch clock operations."""
import datetime as dt
from pathlib import Path
import time

from w2_art import BLUE, GOLD, INK, MINT, SOFT
from w2_device import control, read
from w2_wifi import clock_status


def wake_state(root=Path('/sys/bus/i2c/drivers')):
    def node(pattern):
        matches = list(root.glob(pattern))
        return matches[0] if len(matches) == 1 else None

    def enabled(path):
        return {'enabled': 'On', 'disabled': 'Off'}.get(
            read(path/'power/wakeup') if path else '', 'Missing')

    hub = node('bha250/*-0028')
    gesture = read(hub/'wake_gesture') if hub else ''
    tilt = enabled(hub)
    if gesture not in ('0', '54', '55', '56', '57'):
        tilt = 'Missing'
    elif tilt == 'On' and gesture != '54':
        tilt = 'Other' if gesture != '0' else 'Off'
    return tilt, enabled(node('it7260/*-0046'))


def change_wake(index, expected):
    before = wake_state()
    if before[index] != expected or expected not in ('On', 'Off'):
        return before, 'Check current state'
    wanted = 'Off' if expected == 'On' else 'On'
    action = (('still', 'tilt'), ('single', 'double'))[index][int(wanted == 'On')]
    ok, _ = control(action)
    after = wake_state()
    if after[index] != wanted or not ok:
        return after, 'Not confirmed · retry'
    return after, 'Change confirmed'


def adjust_clock(stamp):
    if stamp is None:
        ok, _ = control('sync')
        state = clock_status()
        return state, 'Synced' if ok and state == 'Synced' else 'Check sync'
    start = time.monotonic()
    ok, _ = control('clock', str(stamp))
    elapsed = time.monotonic()-start
    verified = ok and stamp-1 <= time.time() <= stamp+elapsed+2
    return clock_status(), 'Time set' if verified else 'Check time'


class SettingsDevices:
    def init_settings_devices(self):
        self.gesture_values = ('Reading', 'Reading')
        self.gesture_note = ''
        self.manual_time = None
        self.clock_result = ''
        self.sync_result = ''
        self.sync_state = 'Check'

    def settings_devices_tick(self, now):
        if self.page == 'gestures' and self.registry.available('gestures'):
            if 'wake-change' not in self.jobs:
                self.refresh_gestures()
            self.next_stats = now + 6
        if self.page == 'datetime':
            if 'set-time' not in self.jobs:
                def receive(value):
                    self.sync_state = value or 'Unavailable'
                    if value == 'Synced':
                        self.sync_result = ''
                self.page_request('sync-status', clock_status, (), receive)
            self.next_stats = now + 12

    def refresh_gestures(self):
        def receive(value):
            self.gesture_values = value or ('Missing', 'Missing')
        if self.registry.available('gestures') and 'wake-change' not in self.jobs:
            self.page_request('read-wake', wake_state, (), receive)

    def change_gesture(self, index, expected):
        if (self.page != 'gestures' or not self.registry.available('gestures')
                or 'wake-change' in self.jobs or expected != self.gesture_values[index]):
            return
        self.gesture_note = ''
        def done(result):
            self.gesture_values, self.gesture_note = result or (('Missing', 'Missing'), 'Check sensor')
            self.next_stats = 0
        self.submit('wake-change', change_wake, (index, expected), done)

    def draw_gestures(self, now):
        if not self.registry.available('gestures'):
            self.header('Gestures')
            self.text(200, 190, 'Motion unavailable', 20, GOLD)
            return
        busy = 'wake-change' in self.jobs
        rows = []
        for index, name in enumerate(('Raise to wake', 'Double tap')):
            state = self.gesture_values[index]
            def toggle(i=index, value=state):
                self.change_gesture(i, value)
            rows.append(('hand', name, state, toggle if state in ('On', 'Off') and not busy else None))
        def recheck():
            self.gesture_note = ''
            self.refresh_gestures()
        rows += [('info', 'Sensor status', '›', lambda: self.push('sensors')),
                 ('back', 'Check again', '›', None if busy else recheck)]
        self.dial_menu('Gestures', rows)
        note = 'Checking…' if busy else self.gesture_note
        if note:
            self.text(200, 342, note, 15, MINT if note == 'Change confirmed' else GOLD, width=220)

    def set_clock(self, text):
        try:
            if len(text) != 4 or not text.isascii() or not text.isdigit():
                raise ValueError()
            now = dt.datetime.now()
            value = now.replace(hour=int(text[:2]), minute=int(text[2:]), second=0, microsecond=0)
            if dt.datetime.fromtimestamp(value.timestamp()) != value:
                raise ValueError()
        except ValueError:
            self.inbox.post('Clock', 'Enter a valid time', 'Use four digits, e.g. 0830')
            return
        self.manual_time = value
        self.push('clockconfirm')

    def run_time_change(self, manual=False):
        if 'set-time' in self.jobs:
            return
        stamp = None
        if manual:
            value = self.manual_time
            if not value or self.page != 'clockconfirm':
                return
            self.back()
            if value.date() != dt.date.today():
                self.clock_result = 'Check date'
                return
            stamp = int(value.timestamp())
        if self.page != 'datetime':
            return
        def finish(result):
            self.sync_state, outcome = result or ('Unavailable', 'Check time' if manual else 'Check sync')
            self.clock_result = outcome if manual else ''
            self.sync_result = 'Retry' if outcome == 'Check sync' else ''
            self.recheck_clock = True
            self.today_refresh = 0
            self.next_stats = 0
        self.submit('set-time', adjust_clock, (stamp,), finish)

    def draw_clockconfirm(self, now):
        self.header('Set time')
        value = self.manual_time
        self.text(200, 129, self.opts['zone'].split('/')[-1].replace('_', ' '), 18, BLUE, width=272)
        self.text(200, 175, value.strftime('%H:%M') if value else '—', 38)
        self.text(200, 211, 'Network sync can change it', 16, SOFT)
        self.row_chip(259, 264, 'Set local time', (lambda: self.run_time_change(True)) if value else None,
                      MINT, INK, 50)
        self.row_chip(319, 202, 'Cancel', self.back, height=50)
