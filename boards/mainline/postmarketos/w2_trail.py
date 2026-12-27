"""Session-only GPX following. All horizontal distances are metres."""
from datetime import datetime
import math

from w2_activity import distance, MAX_POINTS
from w2_routes import bearing, length


def deviation(route, here):
    """Shortest distance to a real segment, including single-point segments."""
    best = math.inf
    for line in route.segments:
        a, b = route.project(line[0])
        best = min(best, (here[0]-a)**2 + (here[1]-b)**2)
        for pos in line[1:]:
            x, y = route.project(pos)
            dx, dy = x-a, y-b
            u, v = here[0]-a, here[1]-b
            scale = dx*dx + dy*dy
            t = min(1, max(0, (u*dx+v*dy)/scale)) if scale else 0
            best = min(best, (u-dx*t)**2 + (v-dy*t)**2)
            a, b = x, y
    return math.sqrt(best)


class Retrace:
    """Follow the last contiguous leg in reverse, never nearest-match across a loop."""
    def __init__(self, line, gap=False):
        self.points = [line[0]]
        self.distances = [0.]
        for point in line[1:]:
            step = distance(self.points[-1], point)
            if step >= 4:
                self.points.append(point)
                self.distances.append(self.distances[-1]+step)
        if self.distances[-1] < 15:
            raise ValueError('Record at least 15 m')
        self.index = len(self.points)-1
        self.gap = gap
        self.status = 'Find last fix'
        self.remaining = None
        self.near = 0

    @property
    def target(self):
        return self.points[self.index]

    def update(self, point, error):
        if self.near >= 2:
            return
        if error > 12:
            self.status = 'Weak accuracy'
            self.remaining = None
            self.near = 0
            return
        # Only consume contiguous, nearby samples. A later crossing may be
        # spatially closer but cannot become a candidate out of order.
        start = self.distances[self.index]
        while self.index and start-self.distances[self.index] < 30:
            if distance(point, self.target) > max(7, error):
                break
            self.index -= 1
        delta = distance(point, self.target)
        limit = 25 if self.index == len(self.points)-1 else (
            25+self.distances[self.index+1]-self.distances[self.index])
        if delta > limit:
            self.status = 'Lost trail'
            self.remaining = None
            self.near = 0
            return
        self.remaining = delta+self.distances[self.index]
        self.status = 'Retracing'
        self.near = self.near+1 if self.index == 0 and delta <= max(7,error) else 0
        if self.near == 1:
            self.remaining = None
            self.status = 'Checking start' if not self.gap else 'Checking gap'
        if self.near >= 2:
            self.status = 'Gap · stop here' if self.gap else 'Start reached'
            self.remaining = 0
            return self.status


class Trail:
    """Only live while the guide is open. Never infer a path across a missing interval."""
    def __init__(self, view):
        self.view = view
        self.start = self.reverse = None
        self.new_leg = False
        self.reverse_error = ''
        self.returning = False
        self.lines = []
        self.size = 0
        self.gaps = 0
        self.off = False
        self.seen = self.source_time = None
        self.point = self.candidate = self.taken = self.error = self.away = None
        self.status = 'Waiting for GPS'
        self.hits = self.approach = 0
        self.armed = False

    @property
    def goal(self):
        if self.reverse:
            return 'Retrace', self.reverse.target
        if self.returning:
            return 'Marked start', self.start
        return self.view.route.places[self.view.target]

    def direct(self):
        if not self.point:
            return self.status
        if self.reverse and not self.reverse.remaining:
            return self.reverse.status
        dest = self.goal[1]
        m = distance(self.point, dest)
        if m <= max(5, self.error):
            return 'Near · '+length(m)
        return f'{bearing(self.point, dest):03d}° · {length(m)}'

    @property
    def inside(self):
        return self.point is not None and self.away+self.error <= 20

    def retrace(self):
        if self.size >= MAX_POINTS:
            self.reverse_error = 'Track full'
            return
        if not self.lines or not self.lines[-1]:
            self.reverse_error = 'No track yet'
            return
        try:
            self.reverse = Retrace(self.lines[-1], len(self.lines)>1)
        except ValueError as exc:
            self.reverse_error = str(exc)
            return
        self.reverse_error = ''
        self.returning = True
        if self.point:
            self.reverse.update(self.point, self.error)

    def select(self, returning=False):
        if self.reverse:
            self.new_leg = True
            self.reverse = None
        self.reverse_error = ''
        if returning and self.start is None:
            return
        if not returning and not self.returning:
            self.view.target = (self.view.target + 1) % len(self.view.route.places)
        self.returning = returning
        self.approach = self.hits = 0
        self.armed = False

    def mark(self):
        if self.point and not self.start:
            self.start = self.point
            self.lines = [[self.point]]
            self.size = 1
            self.new_leg = False

    def lost(self, reason):
        if self.point and self.start:
            self.gaps += 1
        if self.reverse:
            if self.reverse.near < 2:
                self.reverse.remaining = None
                self.reverse.near = 0
        self.status = reason
        self.point = self.candidate = self.taken = self.away = self.error = None
        self.approach = self.hits = 0
        self.armed = False

    def observe(self, sample, now):
        """Consume a distinct sample once. Return a transition for a local alert."""
        if not sample.usable or not sample.taken <= now < sample.expiry:
            self.lost('Waiting for GPS')
            return
        if self.seen is not None and sample.taken <= self.seen:
            return
        self.seen = sample.taken
        raw = sample.value
        point = raw[:2]
        if not (-90 <= point[0] <= 90 and -180 <= point[1] <= 180):
            self.lost('Bad coordinates')
            return
        if getattr(raw, 'stamp', None):
            try:
                dt = datetime.fromisoformat(raw.stamp.replace('Z', '+00:00'))
                if not dt.tzinfo:
                    raise ValueError
                stamp = dt.timestamp()
            except (ValueError, OverflowError, OSError):
                self.lost('Check GPS time')
                return
            if self.source_time is not None and stamp <= self.source_time:
                self.lost('Old GPS time')
                return
            self.source_time = stamp
        # The simulator supplies deterministic coordinates without physical uncertainty.
        error = 6 if sample.quality == 'simulated' else getattr(raw, 'error_m', None)
        if not error or not 0 < error <= 20:
            self.lost('No accuracy' if not error else 'Weak accuracy')
            return
        if self.point and sample.taken-self.taken > 7:
            self.lost('Sample gap')
        if self.point is None:
            if self.candidate:
                prior, t = self.candidate
                elapsed = sample.taken-t
                if elapsed > 7 or distance(prior, point) > 15*elapsed:
                    self.candidate = None
            if not self.candidate:
                self.candidate = point, sample.taken
                self.status = 'Checking fix'
                return
            self.candidate = None
            self.new_leg = True
        elif distance(self.point, point) > 15*(sample.taken-self.taken):
            self.lost('Position jump')
            return
        self.point, self.taken, self.error = point, sample.taken, error
        self.away = deviation(self.view.route, self.view.route.project(point))
        if self.reverse:
            return self.reverse.update(point, error)
        if self.start and self.size < MAX_POINTS:
            if self.new_leg:
                self.lines.append([])
            self.lines[-1].append(point)
            self.size += 1
        self.new_leg = False
        if self.returning:
            return
        # Use the error estimate on both sides of the hysteresis band.
        changed = self.inside if self.off else self.away-error >= 35
        self.hits = self.hits+1 if changed else 0
        if self.hits >= 3:
            self.off = not self.off
            self.hits = self.approach = 0
            self.armed = False
            return 'Off course' if self.off else 'Back on course'
        if self.off or self.away+error > 30 or error > 12:
            self.approach = 0
            return
        # A loop or a nearby parallel path cannot skip ahead to a different cue.
        metres = distance(point, self.goal[1])
        if metres >= 30:
            self.armed = True
        self.approach = self.approach+1 if self.armed and metres <= 12 else 0
        if self.approach >= 2 and self.view.target+1 < len(self.view.route.places):
            self.select()
            return 'Next waypoint'

