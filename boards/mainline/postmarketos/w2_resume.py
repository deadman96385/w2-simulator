"""One explicitly enabled local workout copy. Restore never starts a sensor."""
from w2_art import INK, CARD, MINT, BLUE, GOLD, RED, SOFT
import w2_checkpoint as disk
from w2_services import durable_home
from w2_timers import duration


class WorkoutRecovery:
    def init_recovery(self):
        self.protect_workout = False
        self.copy_stamp = disk.stamp()
        self.copy_signature = None
        self.copy_due = 0
        self.copy_failed = False
        self.copy_preview = self.preview_stamp = None
        self.next_leg = 'Cycle'

    def setup_links(self, y):
        self.chip(146, y, 128, 'History', self.open_sessions, CARD, BLUE, 40, 17)
        self.chip(272, y, 114, 'Auto · On' if self.protect_workout else 'Recovery',
                  lambda: self.push('sessionprotect'), CARD,
                  MINT if self.protect_workout else BLUE, 40, 16)

    def draw_sessionprotect(self, now):
        self.header('Recovery')
        if self.training or self.copy_stamp is not None:
            self.text(200, 182, 'Session in progress', 20, GOLD)
            return
        self.text(200, 125, 'For the next workout', 21, MINT)
        self.text(200, 164, 'Save every minute and on edits', 17, width=324)
        self.text(200, 195, 'Includes GPS tracks and notes', 17, width=324)
        self.text(200, 229, 'Local · stays after reboot' if durable_home() else 'RAM · lost on reboot', 17, GOLD)
        def choose(value):
            self.protect_workout = value
            self.back()
        self.row_chip(279, 220, 'Enable auto-save', lambda: choose(True), MINT, INK, 48, 18)
        self.row_chip(332, 160, 'Keep off' if not self.protect_workout else 'Turn off',
                      lambda: choose(False), CARD, BLUE, 42, 17)

    def checkpoint_tick(self, now):
        run = self.training
        if (not self.protect_workout or run is None or
                'workout-save' in self.jobs or 'workout-copy' in self.jobs):
            return
        signature = disk.changed(run, self.next_leg)
        if signature == self.copy_signature and (now < self.copy_due or
                                                 (not run.running and not self.copy_failed)):
            return
        data = disk.snapshot(run, now, self.next_leg)

        def written(result):
            if self.training is not run:
                return
            if result:
                self.copy_stamp = result
            elif not self.copy_failed:
                self.inbox.post('Workout', 'Auto-save failed', 'Pause to retry')
            self.copy_failed = not result
            self.copy_signature = signature
            self.copy_due = now+60
        self.submit('workout-copy', disk.write, (data, self.copy_stamp), written)

    def recovery_footer(self):
        if not self.protect_workout:
            return
        if 'workout-copy' in self.jobs:
            self.text(200, 338, 'Saving copy…', 17, SOFT)
        elif self.copy_failed:
            self.row_chip(338, 185, 'Retry auto-save', lambda: setattr(self, 'copy_due', 0),
                          CARD, GOLD, 40, 16)
        else:
            self.text(200, 338, 'Copy saved' if durable_home() else 'Copy in RAM', 17, MINT)

    def pending_workout(self):
        self.header('Workout')
        self.text(200, 135, 'Unfinished workout', 23, MINT)
        self.text(200, 175, 'Review before starting another', 17, SOFT, width=316)

        def review():
            self.copy_preview = None
            self.preview_stamp = self.copy_stamp
            self.push('sessionrecover')
            def loaded(result):
                self.copy_preview = result or (None, 'Cannot read copy')
            self.submit('workout-read', disk.read, (self.copy_stamp,), loaded)
        self.row_chip(229, 246, 'Review copy', review, MINT, INK, 52)
        self.row_chip(299, 188, 'History', self.open_sessions, CARD, BLUE, 46, 18)

    def recover_gps(self, run):
        return (run.gps and self.registry.supports('gnss') and
                bool(run.simulated) == bool(self.simulated_gps))

    def restore_workout(self):
        if (self.training or not self.copy_preview or not self.copy_preview[0]
                or 'workout-remove' in self.jobs):
            return
        run, next_leg = self.copy_preview
        try:
            ready = disk.stamp() == self.copy_stamp == self.preview_stamp and not disk.completed(run)
        except disk.INVALID:
            ready = False
        if not ready:
            self.copy_preview = None, 'Copy changed'
            return
        run.start += self.sport_clock()
        run.gps = self.recover_gps(run)
        self.training = run
        self.next_leg = next_leg
        self.copy_preview = None
        self.sport, self.plan = run.sport, 'Free'
        self.show_metrics = run.sport == 'Cycle'
        self.protect_workout = True
        self.copy_signature = self.proposal = self.metrics_started = None
        self.copy_failed = self.track_gps = False
        self.lap_until = 0
        self.save_error = ''
        self.go('workout')

    def draw_sessionrecover(self, now):
        self.header('Recovery')
        if not self.copy_preview or self.training:
            self.text(200, 184, 'Reading…' if 'workout-read' in self.jobs else 'No copy selected', 20, SOFT)
            return
        run, message = self.copy_preview
        if run:
            self.text(200, 122, run.sport+' · '+duration(int(run.active)), 23, MINT, width=280)
            self.text(200, 157, run.date[:16].replace('T',' ')+' UTC', 16, SOFT)
            gps = self.recover_gps(run)
            self.text(200, 190, ('Simulated GPS' if run.simulated else 'GPS')+' on resume'
                      if gps else 'GPS off', 18, GOLD)
            self.text(200, 222, 'Auto-save continues', 16, BLUE)
            self.row_chip(271, 234, 'Restore paused', self.restore_workout, MINT, INK, 51)
        else:
            self.text(200, 155, message, 22, GOLD)
            self.text(200, 201, 'History stays untouched', 17, SOFT)
            self.row_chip(261, 195, 'Back', self.back, height=48)
        if self.copy_stamp:
            self.row_chip(329, 176, 'Delete copy', lambda: self.push('sessionforget'), CARD, RED, 44, 17)
        else:
            self.text(200, 323, 'Check storage', 17, GOLD)

    def draw_sessionforget(self, now):
        self.header('Delete copy')
        if not self.copy_stamp or self.training:
            self.text(200, 180, 'No copy selected', 20, SOFT)
            return
        self.text(200, 148, 'Lose this progress?', 23)
        self.text(200, 191, 'History stays untouched', 17, SOFT)
        self.row_chip(249, 210, 'Keep', self.back, MINT, INK, 50)
        def forget():
            def done(ok):
                self.init_recovery()
                if not ok:
                    self.inbox.post('Workout', 'Could not delete copy')
                if self.page in ('sessionrecover','sessionforget'):
                    self.go('workout')
            self.submit('workout-remove', disk.remove, (self.preview_stamp,), done)
        self.row_chip(315, 188, 'Delete copy', forget, RED, INK, 48, 17)
