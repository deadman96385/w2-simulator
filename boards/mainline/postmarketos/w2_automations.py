"""Two explicit event sources, fixed local actions and a volatile activity log."""
from collections import deque
import time

from w2_plan_pages import PlanPages
from w2_art import BLUE, CARD, GOLD, INK, LILAC, MINT, SOFT, glyph

EVENTS = ('Charger', 'Workout')
TIMES = ('Any time', 'After 21:00', 'Before 21:00')
ACTIONS = ('Open Nightstand', 'Show summary', 'Start Quiet')


class Automations(PlanPages):
    def init_automations(self):
        self.auto_index = 0
        self.auto_history = deque(maxlen=4)
        self.auto_last = {}
        self.auto_result = ''
        self.charge_announced = False
        self.power_seen = False

    def auto_allowed(self, event):
        window = self.opts[event + '_window']
        return window == 'Any time' or (time.localtime().tm_hour >= 21) == (window == 'After 21:00')

    def auto_outcome(self, event, now):
        if self.opts['auto_paused']:
            return 'All rules paused'
        if not self.opts[event + '_enabled']:
            return 'Rule off'
        if not self.auto_allowed(event):
            return 'Outside time window'
        if now - self.auto_last.get(event, -600) < 600:
            return 'Repeat blocked'
        return self.opts[event + '_action']

    def run_automation(self, event, summary):
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        result = self.auto_outcome(event, now)
        # Opening a page must not interrupt alarms, private screens or edits.
        if result == 'Open Nightstand':
            if not self.charging:
                result = 'Not charging'
            elif self.page not in ('home', 'workout') or self.ringing or self.active_mode:
                result = 'Watch in use'
            else:
                self.dock()
        elif result == 'Start Quiet':
            self.inbox.quiet = True
            self.inbox.banner_until = 0
        elif result == 'Show summary':
            self.inbox.post(event, 'Summary', summary)
        if result in ACTIONS:
            self.auto_last[event] = now
        self.auto_history.appendleft((time.strftime('%H:%M'), event, result))
        self.dirty = True

    def charging_event(self, connected, percent):
        prior = self.charging
        self.charging = connected
        if connected and not prior:
            self.senders_revealed = False
            if self.page == 'detail':
                self.go('inbox')
            self.dirty = True
        if not connected:
            self.charge_announced = False
        elif self.power_seen and not prior:
            self.run_automation('Charger', self.charge_label() + ' · ' + self.power[1])
        self.power_seen = True
        if (connected and self.opts['charge_notice'] and not self.charge_announced
                and percent is not None and percent >= 80):
            self.charge_announced = True
            self.inbox.post('Battery', 'Charge reached 80%', f'{percent}% charged', silent=True)
            self.dirty = True

    def draw_automations(self, now):
        self.header('Automations', action=True)
        self.icon(self.panel.action_x, 75, 'calendar', MINT, self.open_plans, 22, title='My plans')
        for i, event in enumerate(EVENTS):
            y = 145 + 78*i
            box = (57, y-34, 259, y+34)
            self.d.rounded_rectangle(box, 22, CARD)
            glyph(self.im, 83, y, ('power', 'graph')[i], (BLUE, LILAC)[i], 25)
            self.text(104, y-12, event, 19, anchor='lm')
            self.text(104, y+12, self.opts[event + '_action'], 15, SOFT, anchor='lm', width=149)
            self.button(box, lambda j=i: self.edit_automation(j))
            on = self.opts[event + '_enabled']
            self.chip(304, y, 76, 'On' if on else 'Off', lambda j=i: self.toggle_auto(j),
                      MINT if on else CARD, INK if on else SOFT, 46, 17)
        self.pair_chip(139, 299, 114, 'Test dock' if not self.auto_index else 'Test run',
                  self.test_auto, CARD, MINT, 47, 16)
        self.pair_chip(261, 299, 114, 'Log', lambda: self.push('autolog'), CARD, MINT, 47, 17)
        paused = self.opts['auto_paused']
        self.chip(200, 351, 153, 'Resume all' if paused else 'Pause all',
                  lambda: self.cycle('auto_paused'), INK, MINT if paused else GOLD, 41, 16)

    def toggle_auto(self, i):
        self.auto_index = i
        self.cycle(EVENTS[i] + '_enabled')

    def edit_automation(self, i):
        self.auto_index = i
        self.push('autoedit')

    def draw_autoedit(self, now):
        event = EVENTS[self.auto_index]
        self.dial_menu('Edit rule', [
            ('power' if not self.auto_index else 'graph', 'When',
             'Connected' if not self.auto_index else 'Saved workout', None),
            ('clock', 'Only if', self.opts[event + '_window'], lambda: self.push('autowindow')),
            ('grid', 'Then', self.opts[event + '_action'].removeprefix('Open '), lambda: self.push('autoaction')),
            ('info', 'Test rule', 'Dry run', self.test_auto),
        ])

    def auto_options(self, field, title, options):
        key = EVENTS[self.auto_index] + field

        def choose(option):
            self.opts[key] = option
            self.back()

        self.dial_menu(title, [('clock' if field == '_window' else 'grid', name.removeprefix('Open '),
                                'Selected' if name == self.opts[key] else '', lambda n=name: choose(n))
                               for name in options])

    def draw_autowindow(self, now):
        self.auto_options('_window', 'Only if', TIMES)

    def draw_autoaction(self, now):
        self.auto_options('_action', 'Then', ACTIONS)

    def test_auto(self):
        self.auto_result = self.auto_outcome(EVENTS[self.auto_index], time.clock_gettime(time.CLOCK_BOOTTIME))
        self.push('autotest')

    def draw_autotest(self, now):
        self.header('Dry run')
        self.text(200, 143, EVENTS[self.auto_index] + time.strftime(' · %H:%M'), 19, SOFT)
        self.text(200, 198, self.auto_result, 23, MINT if self.auto_result in ACTIONS else GOLD, width=340)
        self.text(200, 244, 'No action taken', 17, SOFT)
        self.chip(200, 310, 149, 'Done', self.back, CARD, MINT)

    def draw_autolog(self, now):
        self.header('Rule log')
        if not self.auto_history:
            self.text(200, 200, 'No triggers yet', 20, SOFT)
        for i, (stamp, event, result) in enumerate(self.auto_history):
            y = 133 + 59*i
            self.text(200, y-10, result, 18, MINT if result in ACTIONS else SOFT)
            self.text(200, y+12, stamp + ' · ' + event, 15, SOFT)
