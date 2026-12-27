"""Watch controls for sensor-independent workouts."""
import time

from w2_art import INK, CARD, MINT, BLUE, GOLD, RED, SOFT, dial
from w2_sports import ManualSession, MANUAL, EXERCISES, LEGS
from w2_timers import duration


def plural(n, name):
    return f'{n} {name}' + ('' if n == 1 else 's')


def cycle(items, value):
    return items[(items.index(value)+1) % len(items)]


def load_label(item):
    return 'Body' if item['unit'] == 'Body' else f"{item['weight']} {item['unit']}"


def difference(seconds):
    if seconds == 0:
        return 'On target'
    return duration(abs(seconds)) + (' behind' if seconds > 0 else ' ahead')


class Training:
    def sport_picker(self, name):
        self.sport = name
        self.track_gps = False
        self.plan = 'Free'
        self.back()

    def draw_sports(self, now):
        self.header('Sport')
        for i, name in enumerate(('Walk', 'Run') + MANUAL):
            self.pair_chip(125+150*(i % 2), 138+69*(i//2), 141, name,
                      lambda n=name: self.sport_picker(n), MINT if name == self.sport else CARD,
                      INK if name == self.sport else BLUE, 53, 17)

        if self.registry.supports('bluetooth'):
            self.chip(200, 337, 148, 'Cycle', lambda: self.sport_picker('Cycle'),
                      MINT if self.sport == 'Cycle' else CARD, INK if self.sport == 'Cycle' else BLUE, 44, 18)

    def reset_finish_draft(self):
        self.goal_km, self.goal_time = self.pace_finish or (5, 5*self.sport_settings['Pacer'])
        self.goal_step = 60
        self.goal_basis = (self.goal_time, self.goal_km)

    def edit_finish(self):
        self.reset_finish_draft()
        self.push('pacegoal')

    def draw_pacegoal(self, now):
        self.header('Finish time')
        km, seconds = self.goal_km, self.goal_time
        def distance(step):
            self.goal_km = max(1, min(100, km+step))
            total, distance = self.goal_basis
            self.goal_time = round(total*self.goal_km/distance)
        def adjust(step):
            self.goal_time = max(120*km, min(900*km, seconds+step*self.goal_step))
            self.goal_basis = (self.goal_time, km)
        def apply():
            self.pace_finish = (km, seconds)
            self.back()
        def clear():
            self.pace_finish = None
            self.back()
        for y, fn, text, low, high in (
                (130, distance, str(km)+' km', km <= 1, km >= 100),
                (186, adjust, duration(seconds), seconds <= 120*km, seconds >= 900*km)):
            self.chip(85, y, 60, '−', None if low else lambda f=fn: f(-1), height=46, size=24)
            self.text(200, y, text, 23, MINT, width=160)
            self.chip(315, y, 60, '+', None if high else lambda f=fn: f(1), height=46, size=24)
        steps = {60:'1 min', 15:'15 sec', 1:'1 sec', 300:'5 min'}
        self.chip(200, 241, 205, 'Step · '+steps[self.goal_step]+'  ›',
                  lambda: setattr(self, 'goal_step', cycle(tuple(steps), self.goal_step)), height=44, size=17)
        self.text(200, 282, 'Average '+duration(round(seconds/km))+'/km', 17, SOFT)
        self.pair_chip(137, 326, 119, 'Pace only', clear, CARD, BLUE, 44, 16)
        self.pair_chip(263, 326, 119, 'Apply', apply, MINT, INK, 44, 17)

    def manual_setup(self):
        sport = self.sport
        self.row_chip(133, 222, sport+'  ›', lambda: self.push('sports'), height=48)
        label, options, suffix, line = {
            'Strength': ('Rest', (30, 60, 90, 120, 180), 's', 'Log sets, reps and load'),
            'Multisport': ('First', LEGS, '', 'Time legs and transitions'),
            'Pacer': ('Pace', tuple(range(120, 901, 15)), '/km', 'Tap at each kilometre'),
            'Race': ('Start', (60, 120, 180, 300, 600), '', 'Sync to the minute'),
        }[sport]
        value = self.sport_settings[sport]
        shown = duration(value) if sport in ('Race', 'Pacer') else str(value)
        if sport == 'Pacer':
            caption = 'Set finish time  ›'
            if self.pace_finish:
                km, seconds = self.pace_finish
                caption = f'{km} km in {duration(seconds)}  ›'
                shown = duration(round(seconds/km))
                label = 'Avg'
            self.row_chip(181, 252, caption, self.edit_finish, CARD, BLUE, 40, 17)
        else:
            self.text(200, 180, line, 17, SOFT)
        def adjust(step):
            if sport == 'Pacer' and self.pace_finish:
                km, seconds = self.pace_finish
                self.pace_finish = (km, max(km*120, min(km*900, seconds+step*15*km)))
                return
            self.sport_settings[sport] = options[(options.index(value)+step) % len(options)]
        self.chip(72, 228, 59, '−', lambda: adjust(-1), height=49, size=24)
        self.text(200, 228, label+' '+shown+suffix, 18, BLUE, width=188)
        self.chip(328, 228, 59, '+', lambda: adjust(1), height=49, size=24)
        self.setup_links(274)
        self.chip(200, 321, 178, 'Start', self.start_workout, self.action_accent, INK, 50)

    def begin_manual(self):
        cfg = self.sport_settings
        self.training = ManualSession(self.sport, self.sport_clock(), time.time(),
                                      pace=cfg['Pacer'], rest=cfg['Strength'],
                                      first=cfg['Multisport'], countdown=cfg['Race'], finish=self.pace_finish)
        self.next_leg = 'Cycle'
        self.proposal = None
        self.save_error = ''

    def sport_clock(self):
        return time.monotonic()+self.slept

    def manual_live(self, run, now):
        elapsed = run.seconds(now)
        # Match the interval screen. Keep Pause and the sport action stationary.
        color = self.action_accent if run.running else GOLD
        title = run.sport
        value = duration(int(elapsed))
        detail = ''
        if run.sport == 'Strength':
            count, reps = len(run.sets), sum(s['reps'] for s in run.sets)
            note = plural(count, 'set')+' · '+plural(reps, 'rep')
            rest = run.rest_end is not None
            if rest:
                title = 'Rest'
                value = duration(run.rest_end-elapsed)
                dial(self.d, (run.rest_end-elapsed)/run.rest, color, square=self.panel.square)
            if count:
                last = run.sets[-1]
                detail = f"{last['exercise']} · {last['reps']} × {load_label(last)}"
            else:
                detail = 'Rest after set · '+duration(run.rest)
            label = 'End rest' if rest else 'Log set'
            action = (lambda: setattr(run, 'rest_end', None)) if rest else self.edit_set if len(run.sets)<100 else None
            if action is None:
                label = '100 sets'
        elif run.sport == 'Pacer':
            note = (difference(run.markers[-1]['delta']) if run.markers else
                    'Manual pace' if self.workout_locked else 'Tap at each kilometre')
            label, action = '+1 km', lambda: run.kilometre(self.sport_clock())
            count = len(run.markers)
            progress = f'{count}/{run.km_limit}' if run.finish else str(count)
            pace = f'{progress} km · {duration(run.pace)}/km'
            if count == run.km_limit:
                label, action = 'Complete', None
                detail = f'{count} km in '+duration(round(run.markers[-1]['at']))
            elif self.workout_locked or (run.finish and count+1 == run.km_limit):
                detail = pace
            else:
                self.row_chip(224, 262, pace+'  ›', lambda: self.push('pacechange'), height=48, size=17)
        elif run.sport == 'Race':
            value = duration(int(elapsed-run.start_at)) if run.started else duration(run.start_at-elapsed)
            note = 'Race time' if run.started else 'To start'
            label, action = ('Lap', self.record_split) if run.started else ('Sync', self.preview_sync)
            if run.started:
                note += ' · ' + plural(len(run.splits), 'lap')
                if run.splits:
                    previous = run.splits[-2] if len(run.splits)>1 else run.start_at
                    detail = 'Last lap · '+duration(int(run.splits[-1]-previous))
                if len(run.splits) == 100:
                    label, action = '100 laps', None
            else:
                dial(self.d, (run.start_at-elapsed)/run.start_at, color, square=self.panel.square)
                detail = 'Sync to the minute'
        else:
            transition = run.leg == 'Transition'
            value = duration(int(elapsed-run.changed))
            note = run.leg + ' · ' + duration(int(elapsed)) + ' total'
            if transition:
                if self.workout_locked:
                    detail = 'Next · '+self.next_leg
                else:
                    self.row_chip(224, 210, self.next_leg+'  ›',
                              lambda: setattr(self, 'next_leg', cycle(LEGS, self.next_leg)), height=48)
                def begin():
                    if run.switch(self.sport_clock(), self.next_leg):
                        self.next_leg = 'Cycle' if run.leg == 'Run' else 'Run'
                label, action = 'Begin leg', begin
            else:
                if self.workout_locked:
                    detail = plural(len(run.laps), 'lap')
                else:
                    self.row_chip(224, 180, f'Lap · {len(run.laps)}',
                              (lambda: run.leg_lap(self.sport_clock())) if run.running and len(run.laps)<100 else None,
                              height=48)
                label, action = 'Change', lambda: run.switch(self.sport_clock(), 'Transition')
                if len(run.legs) >= 98:
                    action = None
        if self.workout_locked:
            self.text(200, 75, title, 22, width=216)
        else:
            self.header(title if run.running else 'Paused', action=True)
            self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('sportlog'), 22)
        self.text(200, 132, value, 52 if len(value)<=6 else 40, color, width=280)
        self.text(200, 180, note, 20, BLUE, width=320)
        if detail:
            self.text(200, 224, detail, 18, SOFT, width=310)
        if self.workout_locked:
            self.locked_footer()
            return
        self.pair_chip(131, 284, 129, 'Pause' if run.running else 'Resume', self.pause_workout,
                  GOLD if run.running else self.action_accent, INK, 56)
        self.pair_chip(269, 284, 129, label if run.running else 'Finish',
                  action if run.running else lambda: self.push('finishworkout'),
                  self.action_accent if run.running else RED, INK, 56, 17)
        if run.running:
            self.workout_footer()
        else:
            if self.protect_workout:
                self.recovery_footer()
            else:
                self.text(200, 339, title, 15, SOFT)

    def edit_set(self, index=None):
        run = self.training
        self.set_index = len(run.sets) if index is None else index
        self.set_draft = dict(run.sets[-1 if index is None else index]) if run.sets else dict(
            exercise=EXERCISES[0], reps=10, unit='Body', weight=0)
        self.push('strengthset')

    def draw_strengthset(self, now):
        run = self.training
        self.header('Set '+str(self.set_index+1))
        if not isinstance(run, ManualSession):
            return
        draft = self.set_draft
        def change(name, options):
            draft[name] = cycle(options, draft[name])
        def adjust(key, delta, low, high):
            draft[key] = max(low, min(high, draft[key]+delta))
        def save():
            keys = ('exercise', 'reps', 'unit', 'weight')
            if run.save_set(self.sport_clock(), self.set_index, *(draft[k] for k in keys)):
                self.back()
        self.row_chip(127, 208, draft['exercise']+'  ›', lambda: change('exercise', EXERCISES), height=44)
        for y, key, title, lo, hi in ((182, 'reps', str(draft['reps'])+' reps', 1, 99),
                                      (240, 'weight', load_label(draft), 0, 500)):
            enabled = key == 'reps' or draft['unit'] != 'Body'
            for x, delta in ((83, -1), (317, 1)):
                fn = lambda k=key, step=delta, a=lo, b=hi: adjust(k, step, a, b)
                self.chip(x, y, 62, '−' if delta < 0 else '+', fn if enabled else None, height=48)
            if key == 'weight':
                self.chip(200, y, 150, title+'  ›', lambda: change('unit', ('Body', 'kg', 'lb')), height=48)
            else:
                self.text(200, y, title, 20, MINT)
        updating = self.set_index < len(run.sets)
        self.row_chip(300, 210, 'Update' if updating else 'Save + rest', save, MINT, INK, 48)
        self.chip(200, 350, 140, 'Cancel' if updating else 'Skip set', self.back,
                  CARD if updating else GOLD, SOFT if updating else INK, 40, 16)

    def draw_pacechange(self, now):
        self.header('Next pace')
        run = self.training
        if not isinstance(run, ManualSession):
            return
        self.text(200, 139, 'Applies after next marker', 17, SOFT)
        def adjust(step):
            run.next_pace = min(900, max(120, run.next_pace+step))
        self.chip(83, 203, 63, '−', lambda: adjust(-15))
        self.text(200, 203, duration(run.next_pace)+'/km', 24, MINT)
        self.chip(317, 203, 63, '+', lambda: adjust(15))
        if run.finish:
            remaining = run.km_limit-len(run.markers)-1
            projected = run.target + run.pace + remaining*run.next_pace
            if not run.adjusted and run.next_pace == run.pace:
                projected = run.finish[1]
            self.text(200, 250, 'Target '+duration(projected), 17, BLUE)
        self.row_chip(292, 180, 'Done', self.back, height=48)

    def preview_sync(self):
        self.proposal = self.training.propose_sync(self.sport_clock())
        if self.proposal:
            self.push('racesync')

    def draw_racesync(self, now):
        self.header('Race sync')
        run = self.training
        if not self.proposal or not isinstance(run, ManualSession):
            return
        _, left, adjust = self.proposal
        def apply():
            run.sync_start(self.sport_clock(), self.proposal)
            self.proposal = None
            self.back()
        self.text(200, 142, duration(left)+' → '+duration(left-adjust), 25, MINT)
        self.text(200, 188, f'Start {adjust} seconds earlier', 18, SOFT)
        self.row_chip(250, 200, 'Race started' if run.started else 'Apply', None if run.started else apply)
        self.chip(200, 319, 162, 'Back', self.back, height=46)

    def draw_sportlog(self, now):
        run = self.training
        if not isinstance(run, ManualSession):
            self.header('Log')
            return
        rows = []
        if run.sport == 'Strength':
            for i, item in enumerate(run.sets):
                rows.append(('graph', f"{i+1} {item['exercise']}", str(item['reps'])+'× '+load_label(item),
                             lambda n=i: self.edit_set(n)))
        elif run.sport == 'Multisport':
            result = run.summary(now+self.slept)
            rows.extend([('clock', 'Active', duration(int(result['active_seconds'])), None),
                         ('clock', 'Changes', duration(int(result['transition_seconds'])), None)])
            for i, leg in enumerate(result['legs']):
                if leg['sport'] != 'Transition':
                    rows.append(('graph', leg['sport']+' · '+plural(len(leg['laps']), 'lap'),
                                 duration(int(leg['seconds'])), None))
        elif run.sport == 'Race':
            rows = [('clock', 'Lap '+str(i+1), duration(t-run.start_at), None) for i,t in enumerate(run.splits)]
        else:
            rows = [('clock', str(m['km'])+' km', difference(m['delta']), None) for m in run.markers]
        self.dial_menu('Log', rows, action=True)
        self.icon(self.panel.action_x, 75, 'notes', BLUE, self.live_journal, 22)
        if not rows:
            self.text(200, 200, 'No entries yet', 20, SOFT)
