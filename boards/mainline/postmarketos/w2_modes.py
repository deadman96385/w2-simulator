"""Temporary mode overrides. Keep base preferences intact while a preset is active."""
import math
import time

from w2_mode_planner import ModePlanner
from w2_schedule import hhmm

from w2_art import MINT, LILAC, BLUE, GOLD, CARD, INK, SOFT, PINK, glyph


DURATIONS = (0, 15, 30, 60, 120, 480)
PRESETS = {
    'Theater': ('video', LILAC, 'Low light · Key wake only'),
    'Sleep': ('moon', BLUE, 'Low light · Tap wake off'),
    'Workout': ('graph', MINT, 'Larger workout metrics'),
    'Desk': ('calendar', GOLD, 'Private alert previews'),
}


class Modes(ModePlanner):
    mode_presets = PRESETS

    def init_modes(self):
        self.init_mode_plans()
        self.mode_choice = 'Theater'
        self.mode_boxes = {}
        self.mode_revision = 0
        self.mode_contact = None
        self.mode_minutes = 0
        self.mode_due = None
        self.mode_remaining = None
        for key in ('mode_alarms', 'mode_quiet'):
            self.opts[key] = [name for name in PRESETS if name in self.opts[key]]

    @property
    def mode_dim(self):
        return self.active_mode in ('Sleep', 'Theater')

    @property
    def alerts_private(self):
        return self.opts['private'] or self.active_mode == 'Desk'

    @property
    def suppress_alarms(self):
        return bool(self.active_mode and self.active_mode not in self.opts['mode_alarms'])

    def effective_light(self, level):
        if getattr(self, 'page', '') in ('night', 'nightcharge'):
            level = min(level, 12)
        if getattr(self, 'profile', '') == 'Saver':
            level = min(level, 30)
        return min(level, 10) if self.mode_dim else level

    def brightness(self, level):
        try:
            self.set_backlight(self.effective_light(level))
        except (OSError, ValueError):
            self.light_error = self.dirty = True
            return False
        self.light_error = False
        return True

    def set_level(self, level):
        if self.brightness(level) is not False:
            self.level = level
        self.dirty = True

    def mode_policy(self):
        self.inbox.mode_quiet = self.active_mode in self.opts['mode_quiet']
        if self.inbox.mode_quiet:
            self.inbox.banner_until = 0

    def set_mode(self, name, minutes=0):
        self.skip_window(time.time())
        self.apply_mode(name,minutes)

    def apply_mode(self, name, minutes=0):
        self.mode_revision += 1
        self.active_mode = name
        self.mode_due = time.monotonic()+self.slept+60*minutes if name and minutes else None
        self.mode_remaining = minutes if self.mode_due else None
        self.mode_minutes = 0
        self.mode_policy()
        self.focus = -1
        if not self.dimmed:
            self.brightness(100 if self.page == 'torch' else self.level)
        self.dirty = True

    def mode_tick(self, now):
        if self.mode_due is None:
            self.scheduled_tick(time.time())
            return
        # Convert the deadline once. Subtracting now first can leave a tiny
        # positive remainder at the boundary and suppress a simultaneous alarm.
        deadline = self.mode_due - self.slept
        left = math.ceil((deadline-now)/60)
        if left <= 0:
            self.apply_mode('')
            self.scheduled_tick(time.time(),force=True)
        elif left != self.mode_remaining:
            self.mode_remaining = left
            if self.page in ('modepreview', 'modes', 'quick'):
                self.dirty = True

    def mode_length(self):
        i = DURATIONS.index(self.mode_minutes)
        self.mode_minutes = DURATIONS[(i+1) % len(DURATIONS)]

    def confirm_mode(self, previous):
        # An expired preview must never turn an Exit tap into an activation.
        if previous == self.active_mode:
            self.set_mode('' if previous == self.mode_choice else self.mode_choice, self.mode_minutes)
        self.back()

    def mode_exit_text(self):
        if self.mode_window:
            return 'Exit '+self.active_mode+' · '+hhmm(self.opts['mode_plans'][self.active_mode]['end'])
        remaining = f' · {self.mode_remaining}m' if self.mode_remaining else ''
        return 'Exit ' + self.active_mode + remaining

    def mode_option(self, key):
        values = self.opts[key]
        if self.mode_choice in values:
            values.remove(self.mode_choice)
        else:
            values.append(self.mode_choice)
        self.mode_policy()

    def choose_mode(self, name, settings=False):
        self.mode_choice = name
        self.mode_minutes = 0
        self.push('modesettings' if settings else 'modepreview')

    def draw_modes(self, now):
        self.header('Modes',action=True)
        self.icon(self.panel.action_x,75,'calendar',BLUE,lambda:self.push('modeplans'),22,title='Schedules')
        self.mode_boxes.clear()
        for i, (name, (icon, color, _)) in enumerate(PRESETS.items()):
            half = 90 if self.panel.square else 64
            x, y = 200 + (half+4)*(2*(i % 2)-1), 153 + 93 * (i // 2)
            rect = (x-half, y-42, x+half, y+42)
            active = self.active_mode == name
            self.d.rounded_rectangle(rect, 23, CARD, color if active else None, 3)
            glyph(self.im, x, y-13, icon, color, 29)
            self.text(x, y+17, name, 18, color if active else SOFT)
            self.mode_boxes[name] = rect
            self.button(rect, lambda n=name: self.choose_mode(n))
        if self.active_mode:
            self.row_chip(326, 224, self.mode_exit_text(), self.exit_mode, CARD, MINT, 48, 17)
        else:
            self.text(200, 325, 'Hold for settings', 17, SOFT)

    def exit_mode(self):
        self.set_mode('')
        if self.page == 'modes':
            self.back()

    def draw_modepreview(self, now):
        name = self.mode_choice
        active = self.active_mode == name
        self.header(name, action=True)
        self.icon(self.panel.action_x, 75, 'gear', BLUE, lambda: self.push('modesettings'), 22)
        prior = self.active_mode
        if active:
            status = f'{self.mode_remaining} min left' if self.mode_remaining else 'Active until exit'
            if self.mode_window:
                status = 'Scheduled to '+hhmm(self.opts['mode_plans'][name]['end'])
            self.text(200, 124, status, 18, SOFT)
        else:
            duration = f'For {self.mode_minutes} min' if self.mode_minutes else 'Until exit'
            self.row_chip(123, 236, duration + '  ›', self.mode_length, CARD, BLUE, 42, 17)
        self.text(200, 166, PRESETS[name][2], 19, width=308)
        self.text(200, 204, 'Quiet notifications' if name in self.opts['mode_quiet'] else 'Usual notifications', 18)
        rings = name in self.opts['mode_alarms']
        self.row_chip(252, 252, 'Alarms on' if rings else 'Alarms off',
                  lambda: self.push('modesettings'), CARD, MINT if rings else PINK, 47)
        action = 'Exit ' if active else 'Switch to ' if prior else 'Enable '
        self.row_chip(318, 236, action + name, lambda: self.confirm_mode(prior), MINT, INK, 52, 18)

    def draw_modesettings(self, now):
        name = self.mode_choice
        self.header(name, action=True)
        self.icon(self.panel.action_x,75,'calendar',BLUE,lambda:self.plan_edit(name),22,title='Edit schedule')
        self.text(200,120,'Scheduled' if name in self.opts['mode_plans'] else 'Mode settings',18,SOFT)
        for i, (key, title) in enumerate((('mode_alarms', 'Alarms'), ('mode_quiet', 'Quiet notifications'))):
            on = name in self.opts[key]
            self.chip(200, 176 + 66*i, 300, title + ('   On' if on else '   Off'),
                      lambda k=key: self.mode_option(k), CARD, MINT if on else BLUE)
        self.chip(200, 317, 158, 'Done', self.back, CARD, MINT, 50)
