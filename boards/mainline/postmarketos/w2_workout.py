"""Walk/run controls. A workout can claim GPS independently of the manual GPS tool."""
import time

from PIL import Image

from w2_design import intervals, duration as plan_duration, valid_plan
from w2_activity import Session, PLANS
from w2_bike import clock as bike_time, reading
from w2_art import INK, CARD, MINT, BLUE, GOLD, RED, SOFT, dial
from w2_services import durable_home
from w2_navigation import Navigation
from w2_sports import MANUAL, ManualSession
from w2_training import Training, plural
from w2_timers import duration
from w2_journal import Journal


import w2_checkpoint as disk
from w2_resume import WorkoutRecovery


class Workouts(Navigation, Training, Journal, WorkoutRecovery):
    def init_workout(self):
        self.init_navigation()
        self.init_journal()
        self.init_recovery()
        self.sport_settings = dict(Strength=60, Multisport='Run', Pacer=360, Race=180)
        self.pace_finish = None
        self.reset_finish_draft()
        self.set_index = 0
        self.proposal = None
        self.training = None
        self.lock_offer = self.lock_owner = None
        self.lock_contact = False
        self.sport = 'Walk'
        self.plan = 'Free'
        self.track_gps = False
        self.show_metrics = False
        self.metrics_started = None
        self.lap_until = 0
        self.save_error = ''

    @property
    def workout_locked(self):
        return (self.page == 'workout' and self.lock_owner is not None and
                self.lock_owner is self.training and self.training.running)

    def offer_workout_lock(self):
        if self.page == 'workout' and self.training and self.training.running:
            self.lock_offer = self.training
            self.push('workoutlock')

    def draw_workoutlock(self, now):
        self.header('Touch lock')
        if not self.lock_offer or self.lock_offer is not self.training or not self.training.running:
            self.text(200, 185, 'Workout changed', 22, GOLD)
        else:
            self.text(200, 138, 'Press Power to lock', 24, MINT, width=320)
            self.text(200, 184, 'Power or Back unlocks', 20, width=330)
            self.text(200, 224, 'Timing continues', 18, SOFT)
            self.text(200, 255, 'Alarms end the lock', 17, SOFT)
        self.row_chip(313, 174, 'Cancel', self.back, height=48)

    def workout_lock_key(self, code):
        # A real key press is needed to arm. A board without a usable key
        # therefore cannot get stuck behind a touch-only confirmation.
        if self.workout_locked:
            if code in (self.board.power, self.board.back):
                self.lock_owner = None
                self.focus = -1
                self.buttons = []
                self.last = time.monotonic()
                self.dirty = True
                if self.dimmed:
                    self.screen_wakes['Key'] += 1
                    self.resume_display(True)
            return True
        if (self.page != 'workoutlock' or self.dimmed or self.concealed
                or code not in (self.board.power, self.board.back)):
            return False
        run = self.lock_offer
        self.back()
        if (code == self.board.power and run and run is self.training and
                run.running and self.page == 'workout'):
            self.lock_owner = run
        self.buttons = []
        self.last = time.monotonic()
        return True

    def workout_footer(self, alternate='', action=None, *, highlight=False):
        if alternate:
            self.pair_chip(159, 336, 114, alternate, action, GOLD if highlight else CARD,
                           INK if highlight else BLUE, 44, 16)
            self.pair_chip(263, 336, 80, 'Lock', self.offer_workout_lock, CARD, BLUE, 44, 16)
        else:
            self.row_chip(337, 184, 'Touch lock', self.offer_workout_lock, CARD, BLUE, 44, 17)

    def locked_footer(self):
        self.text(200, 286, 'Touch locked', 23, GOLD)
        self.text(200, 326, 'Power or Back to unlock', 16, SOFT, width=242)

    def start_workout(self):
        if self.training:
            return
        self.copy_stamp = disk.stamp()
        if self.copy_stamp is not None:
            return
        if self.sport in MANUAL:
            self.begin_manual()
            self.checkpoint_tick(self.sport_clock())
            return
        gps = self.track_gps and self.registry.supports('gnss')
        if self.plan == 'Custom' and not valid_plan(self.opts['custom_intervals']):
            self.plan = 'Free'
        custom = intervals(self.opts['custom_intervals']) if self.plan == 'Custom' else None
        self.training = Session(self.sport, self.plan, gps, time.monotonic()+self.slept,
                                time.time(), self.simulated_gps, custom=custom)
        self.show_metrics = self.sport == 'Cycle'
        self.metrics_started = None
        self.lap_until = 0
        self.save_error = ''
        if gps:
            self.location('workout', True)
        self.checkpoint_tick(self.sport_clock())

    def workout_tick(self, now):
        self.sample_workout(now)
        self.checkpoint_tick(now+self.slept)

    def sample_workout(self, now):
        run = self.training
        if not run or not run.running:
            return
        if run.advance(now + self.slept):
            self.buzz('interval')
            self.dirty = True
        if isinstance(run, ManualSession):
            return
        if run.sport != 'Cycle':
            run.sample_steps(self.providers.read('steps', now), self.slept)
        if run.gps:
            fix = self.providers.read('gps', now)
            if 'workout' in self.gps_owners:
                run.sample_position(fix, self.slept, time.time() - (now - fix.taken))

    def pause_workout(self):
        if 'workout-save' in self.jobs:
            return
        run = self.training
        run.pause(time.monotonic() + self.slept)
        if run.gps:
            self.location('workout', run.running)

    def record_split(self):
        now = time.monotonic()
        self.training.lap(now + self.slept)
        self.lap_until = now + 2

    def toggle_metrics(self):
        self.show_metrics = not self.show_metrics
        self.metrics_started = time.monotonic()

    def draw_workoutsensors(self, now):
        self.header('Sensors', action=True)
        run = self.training
        if not run or isinstance(run, ManualSession):
            return
        def maps():
            self.region_notice = ''
            self.push('runmaps')
        self.icon(self.panel.action_x, 75, 'web', BLUE, maps, 22, title='Workout maps')
        steps = ('≥ ' if run.partial else '') + str(run.steps) if run.steps is not None else '—'
        if run.sport == 'Cycle':
            self.row_chip(139, 224, 'Bike sensors', lambda: self.push('bike'), MINT, INK, 49)
        else:
            self.text(200, 140, steps + ' steps', 26, MINT, width=275)
        self.text(200, 195, f'{run.metres/1000:.2f} km' if run.points else 'No distance', 30, BLUE)
        label = 'Simulated' if run.simulated else 'GPS' if run.gps else 'GPS off'
        if run.sport == 'Cycle':
            label = ('GPS test' if self.simulated_gps else 'GPS') if run.gps else 'GPS off'
        self.text(200, 244, label + '  ·  ' + plural(run.gaps, 'gap') + ('  ·  Full' if run.truncated else ''), 16, SOFT)
        self.chip(200, 306, 193, 'Field notes', self.live_journal, height=46)

    def draw_interval(self, run, now, elapsed):
        active = run.seconds(elapsed)
        total = duration(int(elapsed - run.start))
        clock = duration(int(active))
        timed = run.stage < len(run.stages)
        color = MINT if run.running else GOLD
        name = run.sport
        if timed:
            name, seconds = run.stages[run.stage]
            remaining = max(0, seconds - active + run.stage_start)
            if name in ('Run', 'Walk'):
                rounds = sum(part == 'Run' for part, _ in run.stages)
                index = sum(part == 'Run' for part, _ in run.stages[:run.stage+1])
                name += f' {index}/{rounds}'
            if run.stage + 1 < len(run.stages):
                following, length = run.stages[run.stage+1]
                upcoming = 'Next · ' + following + ' ' + duration(length)
            else:
                upcoming = 'Next · Free'
            dial(self.d, remaining / seconds, color, square=self.panel.square)
        else:
            upcoming = 'Goal met' if run.stages else plural(len(run.splits), 'lap')
        left = self.panel.row_inset(63)
        if self.workout_locked:
            self.text(200, 75, name, 22, width=216)
        else:
            self.header(name if run.running else 'Paused', action=True)
            self.icon(self.panel.action_x, 75, 'graph', BLUE, lambda: self.push('workoutsensors'), 22)
            self.button((left, 105, 400-left, 248), self.toggle_metrics)
        # Crossfade only the readings so the controls stay in place.
        progress = 1
        if self.metrics_started is not None:
            progress = min(1, max(0, (now - self.metrics_started) / .24))
            if progress == 1:
                self.metrics_started = None
        mix = progress if self.show_metrics else 1 - progress
        region = (left-4, 103, 404-left, 251)
        if mix < 1:
            self.text(200, 141, duration(remaining) if timed else clock, 54, color, width=275)
            self.text(200, 188, 'Active ' + clock + ' · Elapsed ' + total, 16, SOFT, width=292)
            self.text(200, 226, upcoming, 18, BLUE)
            if mix > 0:
                ring = self.im.crop(region)
                self.d.rectangle(region, INK)
        if mix > 0:
            first = ('Left', duration(remaining)) if timed else ('Steps', str(run.steps) if run.steps is not None else '—')
            values = [first, ('Active', clock), ('Elapsed', total), ('Laps', str(len(run.splits)))]
            if run.sport == 'Cycle':
                speed, rpm = self.bike.stream.values(bike_time()) if self.bike.stream else (None, None)
                distance = reading(run.wheel_mm/1e6, 2) if run.wheel_mm is not None else '—'
                values = [('km/h', reading(speed, 1)), ('rpm', reading(rpm)),
                          ('Active', clock), ('Wheel km', distance)]
            for i, (label, value) in enumerate(values):
                x, width = self.panel.columns(i%2, 2) if self.panel.square else (131 + 138*(i%2), 130)
                y = 139 + 72*(i//2)
                self.d.rounded_rectangle((x-width//2, y-33, x+width//2, y+33), 18, CARD)
                self.text(x, y-15, label, 15, SOFT)
                self.text(x, y+11, value, 25, BLUE if i else color, width=width-10)
            if mix < 1:
                self.im.paste(Image.blend(ring, self.im.crop(region), mix), region)

    def draw_workout(self, now):
        run = self.training
        if not run:
            if self.copy_stamp is not None:
                self.pending_workout()
                return
            self.header('Workout', action=True)
            self.icon(self.panel.action_x, 75, 'gps', BLUE, self.open_routes, 22)

            if self.sport in MANUAL:
                self.manual_setup()
                return

            def cycle():
                names = list(PLANS)
                if valid_plan(self.opts['custom_intervals']):
                    names.append('Custom')
                self.plan = names[(names.index(self.plan)+1) % len(names)]

            def gps():
                self.track_gps = not self.track_gps

            self.pair_chip(126, 136, 136, self.sport,
                      lambda: self.push('sports'), height=49)
            if self.sport == 'Cycle':
                self.pair_chip(274, 136, 136, 'Sensor', lambda: self.push('bike'), height=49)
            else:
                self.pair_chip(274, 136, 136, self.plan, cycle, height=49)
            plan = {'Free': 'Open duration', '10 min': '10 min goal', 'Intervals': '20 min · 4 rounds'}
            if self.plan == 'Custom':
                plan['Custom'] = duration(plan_duration(self.opts['custom_intervals']))
            label = plan[self.plan] + '  ·  ' + self.profile
            if self.sport == 'Cycle':
                label = 'Free ride · Sensor optional'
                if self.bike.stream:
                    label = ('Simulated' if self.bike.simulated else 'CSC')+' · '+self.bike.stream.status(bike_time())
            if self.sport != 'Cycle' and self.plan in ('Intervals', 'Custom'):
                length = plan[self.plan].split(' · ')[0]
                self.chip(200, 182, 234, length+' · Edit intervals ›', self.edit_intervals,
                          CARD, BLUE, 38, 16)
            else:
                self.text(200, 184, label, 16, SOFT, width=344)
            if self.registry.supports('gnss'):
                mode = 'Simulated' if self.simulated_gps else 'On'
                self.chip(200, 226, 258, 'GPS  ·  ' + (mode if self.track_gps else 'Off'), gps,
                          CARD, BLUE, 46, 18)
            self.setup_links(272)
            busy = bool({'control', 'gpsd'} & self.jobs.keys()) and self.track_gps
            self.chip(200, 321, 178, 'Wait…' if busy else 'Start', None if busy else self.start_workout,
                      self.action_accent, INK, 51)
            return
        elapsed = now + self.slept
        if isinstance(run, ManualSession):
            self.manual_live(run, elapsed)
            return
        self.draw_interval(run, now, elapsed)
        if self.workout_locked:
            self.locked_footer()
            return
        busy = 'workout-save' in self.jobs or ('gpsd' in self.jobs and run.gps)
        self.pair_chip(128, 279, 130, 'Wait…' if busy else 'Pause' if run.running else 'Resume',
                  None if busy else self.pause_workout, GOLD if run.running else self.action_accent, INK, 50)
        if run.running:
            lap = 'Lap ' + str(len(run.splits)) if now < self.lap_until else 'Lap'
            self.pair_chip(272, 279, 130, lap if len(run.splits) < 100 else '100 laps',
                      self.record_split if len(run.splits) < 100 else None, self.action_accent, INK, 50)
            if run.sport == 'Cycle':
                self.workout_footer('Sim bike' if self.bike.simulated else 'Sensor', lambda: self.push('bike'))
            elif run.stage < len(run.stages):
                self.workout_footer('Skip stage', lambda: run.advance(time.monotonic()+self.slept, True),
                                    highlight=True)
            else:
                self.workout_footer()
        else:
            self.recovery_footer()
            self.pair_chip(272, 279, 130, 'Finish', lambda: self.push('finishworkout'), RED, INK, 50)

    def end_workout(self, export):
        run = self.training
        if not run or run.running or {'workout-save','workout-copy'} & self.jobs.keys():
            return

        def finished(file):
            if self.training is not run:
                return
            if not file:
                self.save_error = 'Save failed · retry'
                self.inbox.post('Workout', self.save_error)
                return
            self.training = None
            self.init_recovery()
            if self.copy_stamp is not None:
                self.inbox.post('Workout', 'Check remaining copy')
            if run.sport == 'Cycle':
                self.bike.stop()
            self.track_gps = False
            if self.page in ('finishworkout', 'discardworkout'):
                self.go('workout')
            if export is not None:
                self.inbox.post('Workout', 'Saved' if durable_home() else 'Saved in RAM', file)
                self.run_automation('Workout', run.sport + ' · ' + duration(int(run.active)))

        if self.copy_stamp:
            stamp = self.copy_stamp
            now = self.sport_clock()
            def finalize():
                if export is None:
                    return disk.remove(stamp)
                if disk.completed(run):
                    return None
                file = run.export(now, export)
                try:
                    disk.remove(stamp)
                except disk.INVALID:
                    pass  # A completed summary takes precedence on the next review.
                return file
            self.submit('workout-save', finalize, (), finished)
        elif export is None:
            finished(True)
        else:
            self.submit('workout-save', run.export, (time.monotonic()+self.slept, export), finished)

    def draw_finishworkout(self, now):
        self.header('Finish')
        run = self.training
        if not run:
            return
        busy = bool({'workout-save', 'workout-copy'} & self.jobs.keys())
        total = duration(int(now+self.slept-run.start))
        if isinstance(run, ManualSession):
            recap = run.summary(now+self.slept)
            sport = run.sport
            if sport == 'Strength':
                value = plural(len(run.sets), 'set')+' · '+plural(recap['reps'], 'rep')
            elif sport == 'Pacer':
                value = f"{len(run.markers)} km"
                if run.finish:
                    value += ' of '+str(run.km_limit)
                elif run.markers:
                    value += ' · '+duration(run.markers[-1]['pace'])+'/km'
            elif sport == 'Race':
                value = 'Race time · ' + duration(int(recap['race_seconds']))
            else:
                value = 'Changes · ' + duration(int(recap['transition_seconds']))
            upper = sport+' · '+duration(int(recap['active_seconds']))
            lower = 'Elapsed '+total+' · '+value
            state = 'Manual'
        else:
            upper = 'Active  ' + duration(int(run.active)) + '  ·  ' + plural(len(run.splits), 'lap')
            lower = 'Elapsed  ' + total + '  ·  ' + plural(run.stage, 'stage')
            state = ('Simulated' if run.simulated else 'GPS' if run.gps else 'GPS off')+'  ·  '+plural(run.gaps, 'gap')
            if run.sport == 'Cycle':
                wheel = reading(run.wheel_mm/1e6, 2) if run.wheel_mm is not None else '—'
                lower = 'Wheel '+wheel+' km · '+reading(run.crank_turns)+' turns'
                gps = 'GPS '+plural(run.gaps, 'gap') if run.gps else 'GPS off'
                state = ('Simulated · ' if run.simulated else '') + gps
        self.text(200, 123, upper, 19, width=278)
        self.text(200, 158, lower, 16, SOFT, width=332)
        self.text(200, 193, self.save_error or state + ('  ·  RAM' if not durable_home() else ''), 16, BLUE)
        self.chip(200, 238, 234, 'Saving…' if busy else 'Save summary',
                  None if busy else lambda: self.end_workout(False), MINT, INK, 46)
        self.chip(200, 291, 222, 'Save with GPX' if run.points else 'No track',
                  None if busy or not run.points else lambda: self.end_workout(True), height=45, size=17)
        self.chip(200, 341, 149, 'Discard', None if busy else lambda: self.push('discardworkout'),
                  RED, INK, 40, 16)

    def draw_discardworkout(self, now):
        self.header('Discard')
        self.text(200, 150, 'Delete this session?', 23)
        self.text(200, 191, 'Unsaved data will be lost', 17, SOFT)
        self.chip(200, 248, 211, 'Keep', self.back, MINT, INK, 50)
        self.chip(200, 313, 180, 'Discard', lambda: self.end_workout(None), RED, INK, 50)
