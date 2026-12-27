"""Daily goal rings over opt-in observations, with a shared week view."""
from copy import deepcopy
from datetime import date
from w2_art import CARD, GOLD, INK, MINT, BLUE, ORANGE, SOFT
from w2_daily import GOALS, Day, persist
from w2_preferences import stage_preferences

LABELS = ('Steps', 'Active min', 'Move hours')
COLORS = (MINT, BLUE, ORANGE)


def readings(day):
    return day.activity()


class GoalRings:
    def init_rings(self):
        self.ring_metric = 0
        self.goal_error = ''
        self.goal_metric = 0
        self.goal_saving = False
        self.ring_draft = self.daily.goal

    def activity_goals(self):
        return (self.daily.goal, self.opts['minute_goal'], self.opts['move_goal'])

    def cycle_metric(self):
        self.ring_metric = (self.ring_metric+1)%3

    def edit_goal(self, metric=None):
        if self.daily_invalid or self.goal_saving:
            return
        self.goal_error = ''
        self.goal_metric = self.ring_metric if metric is None else metric
        self.ring_draft = self.activity_goals()[self.goal_metric]
        self.push('ringgoal')

    def draw_goalrings(self, now):
        day = self.daily.days.get(date.today().isoformat(), Day())
        m = self.ring_metric
        goals, values = self.activity_goals(), readings(day)
        for i, value in enumerate(values):
            radius = 155-21*i
            box = (200-radius, 195-radius, 200+radius, 195+radius)
            self.d.arc(box, 142, 398, CARD, 14)
            if value:
                self.d.arc(box, 142, 142+max(2, 256*min(value/goals[i], 1)), COLORS[i], 14)
        self.text(200, 141, LABELS[m], 18, COLORS[m])
        value = values[m]
        label = '—' if value is None else f'{value:,}'
        self.text(200, 183, label, 41 if len(label) <= 6 else 23, COLORS[m], width=176)
        progress = '' if value is None else f' · {100*value//goals[m]:,}%'
        if value and value*100 < goals[m]:
            progress = ' · <1%'
        goal = f'of {goals[m]:,}'
        self.text(200, 221, goal + progress, 16, SOFT, width=186)
        self.button((114, 128, 286, 239), self.cycle_metric, LABELS[m], label + ' ' + goal)
        if self.daily_invalid:
            caption = 'Check log ›'
        elif self.daily_error:
            caption = 'Save failed ›'
        elif day.gap_count:
            caption = 'Partial ›'
        elif not self.providers.supported('steps'):
            caption = 'Logs ›'
        elif not self.daily.tracking:
            caption = 'Track…'
        elif not self.daily.last:
            caption = 'Sensor ›'
        else:
            caption = 'Today ›'
        self.chip(200, 270, 146, caption, lambda: self.push('daylog'),
                  CARD, GOLD if day.gap_count or self.daily_error or self.daily_invalid else BLUE, 42, 16)
        self.pair_chip(147, 323, 98, 'Week', None if self.daily_invalid else lambda: self.push('dayweek'), CARD, MINT, 46, 17)
        self.pair_chip(253, 323, 98, 'Goal', None if self.daily_invalid or self.goal_saving else self.edit_goal, CARD, MINT, 46, 17)

    def save_ring_goal(self):
        if self.page != 'ringgoal' or self.dimmed or self.daily_invalid:
            return
        metric, value = self.goal_metric, self.ring_draft
        if metric:
            key = 'minute_goal' if metric == 1 else 'move_goal'
            self.capture_settings()
            try:
                stage_preferences(self, {**self.opts, key: value})
            except (OSError, ValueError):
                self.goal_error = 'Check storage' if self.compatible else 'Newer settings format'
                return
            self.opts[key] = value
            self.back()
            return

        if 'daily-save' in self.jobs:
            return
        draft = deepcopy(self.daily)
        draft.goal = value
        generation = self.page_generation
        self.goal_saving = True
        def done(ok):
            self.goal_saving = False
            here = self.page == 'ringgoal' and self.page_generation == generation
            if ok:
                # Samples received while writing belong to the live log.
                self.daily.goal = value
                self.daily_error = ''
                if here:
                    self.back()
            elif here:
                self.goal_error = 'Check storage'
            else:
                self.inbox.post('Activity', 'Goal not saved')
        self.submit('daily-save', persist, (draft,), done)

    def draw_ringgoal(self, now):
        m = self.goal_metric
        choices = (GOALS, range(5, 181, 5), range(1, 25))[m]
        busy = m == 0 and 'daily-save' in self.jobs
        def adjust(amount):
            i = choices.index(self.ring_draft)
            self.ring_draft = choices[min(len(choices)-1, max(0, i+amount))]
        self.header('Daily goal')
        self.text(200, 122, LABELS[m], 20, COLORS[m])
        self.text(200, 168, f'{self.ring_draft:,}', 41, COLORS[m])
        self.pair_chip(146, 233, 98, '−', (lambda: adjust(-1)) if not busy and self.ring_draft > choices[0] else None, height=47)
        self.pair_chip(254, 233, 98, '+', (lambda: adjust(1)) if not busy and self.ring_draft < choices[-1] else None, height=47)
        self.text(200, 277, self.goal_error or f'Current · {self.activity_goals()[m]:,}', 16,
                  GOLD if self.goal_error else SOFT, width=250)
        self.row_chip(324, 180, 'Saving…' if busy else 'Retry' if self.goal_error else 'Save goal',
                      None if busy or self.daily_invalid else self.save_ring_goal, self.action_accent, INK, 50)
