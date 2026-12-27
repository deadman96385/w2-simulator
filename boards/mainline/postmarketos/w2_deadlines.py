"""Two optional Linux timer descriptors. Neither can wake a sleeping board."""
import errno
import os
import time

from w2_schedule import next_event


class Deadline:
    def __init__(self, loop, wake, clock, api=os):
        self.loop, self.wake, self.clock, self.api = loop, wake, clock, api
        self.fd = None
        self.at = None
        try:
            self.flags = api.TFD_TIMER_ABSTIME
            if clock == time.CLOCK_REALTIME:
                self.flags |= api.TFD_TIMER_CANCEL_ON_SET
            self.fd = api.timerfd_create(clock, flags=api.TFD_NONBLOCK | api.TFD_CLOEXEC)
            loop.add_reader(self.fd, self.ready)
        except (OSError, AttributeError, ValueError, NotImplementedError):
            self.close()

    def ready(self):
        try:
            self.api.read(self.fd, 8)
        except BlockingIOError:
            return
        except OSError as exc:
            if exc.errno != errno.ECANCELED:
                self.close()
        self.at = None
        self.wake()

    def arm(self, at):
        if self.fd is not None and self.at != at:
            try:
                self.api.timerfd_settime(self.fd, flags=self.flags, initial=at or 0)
                self.at = at
            except (OSError, ValueError, OverflowError):
                self.close()

    def close(self):
        if self.fd is not None:
            self.loop.remove_reader(self.fd)
            self.api.close(self.fd)
            self.fd = self.at = None


class PlayerExit:
    """Listen for the local player's exit without taking over Popen.wait()."""
    def __init__(self, loop, wake, api=os):
        self.loop, self.wake, self.api = loop, wake, api
        self.job = self.fd = None

    def follow(self, job):
        if job is not self.job:
            self.close()
            self.job = job
            if job is not None:
                fd = None
                try:
                    fd = self.api.pidfd_open(job.pid)
                    self.loop.add_reader(fd, self.wake)
                    self.fd = fd
                except (AttributeError, OSError, ValueError, NotImplementedError):
                    # Keep polling on older kernels and during process exit.
                    if fd is not None:
                        self.api.close(fd)
        return job is None or self.fd is not None

    def close(self):
        if self.fd is not None:
            self.loop.remove_reader(self.fd)
            self.api.close(self.fd)
        self.fd = self.job = None


def quiet_wait(w, now, wait):
    """Extend only quiet home and local music waits with no polling clients."""
    if (w.page not in ('home', 'music') or w.jobs or w.dirty or w.active or w.ringing
            or w.face_press is not None or w.focus >= 0 or w.concealed or w.template
            or w.native.app or w.link.active or w.link.task or w.bt.task or w.bike.task
            or w.link.find.ringing or w.speech.pending or w.speech.sound or w.speech.ready
            or w.speech.route or w.current_cue or w.beating or w.take or w.pod_job
            or w.mpd_playing or w.radio.fd is not None or w.fm_task or w.sleep_source
            or w.training or w.trail or w.gps_enabled or w.daily.tracking or w.daily.trip
            or w.daily_dirty or w.downloads or w.update_commands or w.prefs_error
            or w.field_revision is not None or w.opts['date_travel'] or w.inbox.changed
            or w.inbox.pending or w.inbox.banner_until > now or w.active_timers()
            or (w.dimmed and w.sleep_record and w.sleep_record.private)):
        return wait
    # Bound fallback checks, preserve gauge cadence and dim on time. Input,
    # D-Bus, alarm descriptors and player exit can interrupt the wait.
    delay = min(7.5 if w.dimmed else 5., w.last_power + 15 - now)
    if not w.dimmed:
        delay = min(delay, w.last + w.dim_timeout - now)
    return max(.005, delay)


class Deadlines:
    def __init__(self, loop, wake, watch, api=os):
        self.watch = watch
        self.recheck = False
        self.key = None
        self.civil = None

        def changed():
            self.key = None
            self.recheck = True
            wake()

        self.wall = Deadline(loop, changed, time.CLOCK_REALTIME, api)
        self.elapsed = Deadline(loop, wake, time.CLOCK_BOOTTIME, api)
        self.player = PlayerExit(loop, wake, api)

    def session_wait(self, wait):
        player_ready = self.player.follow(self.watch.player.job)
        if self.elapsed.fd is None or self.wall.fd is None or not player_ready:
            return self.limit(wait)
        delay = self.limit(quiet_wait(self.watch, time.monotonic(), wait))
        if self.elapsed.fd is None or self.wall.fd is None:
            return min(delay, wait)
        return delay

    def limit(self, wait):
        watch = self.watch
        wall = time.time()
        elapsed = time.clock_gettime(time.CLOCK_BOOTTIME)
        due = min((r['due'] for r in watch.active_timers()), default=None)
        end = getattr(watch, 'mode_due', None)
        if end is not None:
            due = end if due is None else min(due, end)
        for target in getattr(watch, 'sleep_targets', {}).values():
            due = target['due'] if due is None else min(due, target['due'])
        routine = getattr(watch, 'routine', None)
        if routine and routine.due is not None:
            due = routine.due if due is None else min(due, routine.due)
        run = getattr(watch, 'training', None)
        if run and (stage := run.deadline()) is not None:
            due = stage if due is None else min(due, stage)
        self.elapsed.arm(due)
        rows = watch.rules
        # Include the minute for the face, clock corrections and fallback rechecks.
        minute = int(wall // 60)
        key = (minute, watch.clock_zone, watch.slept, tuple((
            r['alarm'], r['repeat'], r['mask'], r['date'], r['fired'],
            r['alarm_zone'], r['snooze_at'], tuple(r.get('skip_dates', ()))) for r in rows))
        if key != self.key:
            self.key = key
            self.civil = min([(minute+1)*60] + [
                event[0] for row in rows if (event := next_event(row, wall, watch.clock_zone))])
            self.wall.arm(self.civil)
        # If an alert became due during drawing, run the next tick immediately.
        if wall >= self.civil:
            self.recheck = True
            self.key = None
        if self.wall.fd is None or self.recheck:
            wait = min(wait, max(.005, self.civil-wall))
        if due is not None and (self.elapsed.fd is None or elapsed >= due):
            wait = min(wait, max(.005, due-elapsed))
        return wait

    def close(self):
        self.player.close()
        self.elapsed.close()
        self.wall.close()
