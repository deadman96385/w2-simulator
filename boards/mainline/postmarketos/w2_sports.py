"""Manual workout modes. Every deadline runs on the session's active clock."""
import math

from w2_activity import Session


EXERCISES = ('Squat', 'Press', 'Row', 'Lunge', 'Curl', 'Pull-up')
LEGS = ('Run', 'Cycle', 'Swim', 'Walk')
MANUAL = ('Strength', 'Multisport', 'Pacer', 'Race')


def finish_split(km, seconds, marker):
    """Round cumulative targets to whole seconds, preserving the exact finish."""
    if not (type(km) is int and 1 <= km <= 100 and type(seconds) is int
            and 120*km <= seconds <= 900*km and 0 <= marker <= km):
        raise ValueError('Invalid finish plan')
    return (2*marker*seconds + km) // (2*km)


class ManualSession(Session):
    def __init__(self, sport, now, wall, *, pace=360, countdown=180, first='Run', rest=60, finish=None):
        super().__init__(sport, 'Free', False, now, wall)
        self.sets = []
        self.rest = rest
        self.rest_end = None
        self.legs = []
        self.leg = first
        self.changed = 0
        self.laps = []
        self.finish = finish if sport == 'Pacer' else None
        self.adjusted = False
        self.pace = self.next_pace = finish_split(*self.finish, 1) if self.finish else pace
        self.markers = []
        self.target = 0
        self.start_at = countdown
        self.correction = None
        self.started = False

    def deadline(self):
        if self.running:
            if self.sport == 'Strength' and self.rest_end is not None:
                return self.since + self.rest_end - self.active
            if self.sport == 'Race' and not self.started:
                return self.since + self.start_at - self.active

    def advance(self, now, skip=False):
        elapsed = self.seconds(now)
        if self.sport == 'Strength' and self.rest_end is not None and elapsed >= self.rest_end:
            self.rest_end = None
            return True
        if self.sport == 'Race' and not self.started and elapsed >= self.start_at:
            self.started = True
            return True
        return False

    def save_set(self, now, index, exercise, reps, unit, weight):
        if not (0 <= index <= len(self.sets) and index < 100 and 1 <= reps <= 99
                and unit in ('Body', 'kg', 'lb') and exercise in EXERCISES and 0 <= weight <= 500):
            return False
        new = index == len(self.sets)
        at = round(self.seconds(now), 2) if new else self.sets[index]['at']
        item = dict(exercise=exercise, reps=reps, unit=unit, weight=0 if unit == 'Body' else weight, at=at)
        if new:
            if not self.running:
                return False
            self.sets.append(item)
            self.rest_end = self.seconds(now) + self.rest
        else:
            self.sets[index] = item
        return True

    def current_leg(self, now):
        return dict(sport=self.leg, seconds=round(self.seconds(now)-self.changed, 2),
                    laps=list(self.laps))

    def switch(self, now, next_leg):
        if not self.running or len(self.legs) >= 99:
            return False
        transition = self.leg == 'Transition'
        if not (next_leg in LEGS if transition else next_leg == 'Transition'):
            return False
        self.legs.append(self.current_leg(now))
        self.leg = next_leg
        self.changed = self.seconds(now)
        self.laps = []
        return True

    def leg_lap(self, now):
        if self.running and self.leg != 'Transition' and len(self.laps) < 100:
            self.laps.append(round(self.seconds(now)-self.changed, 2))

    @property
    def km_limit(self):
        return self.finish[0] if self.finish else 100

    def kilometre(self, now):
        seconds = self.seconds(now)
        if not self.running or len(self.markers) >= self.km_limit or (self.markers and seconds-self.markers[-1]['at'] < 1):
            return
        self.target += self.pace
        self.markers.append(dict(km=len(self.markers)+1, at=round(seconds, 2), pace=self.pace,
                                 target=self.target, delta=round(seconds-self.target)))
        # A user edit replaces only the intervals after this marker.
        self.adjusted |= self.next_pace != self.pace
        if self.finish and not self.adjusted and len(self.markers) < self.km_limit:
            self.next_pace = finish_split(*self.finish, len(self.markers)+1) - self.target
        self.pace = self.next_pace

    def propose_sync(self, now):
        left = math.ceil(self.start_at-self.seconds(now))
        if not self.running or left <= 0 or self.started:
            return None
        adjustment = left % 60
        if adjustment == 0:
            return None
        return self.start_at, left, adjustment

    def sync_start(self, now, proposal):
        if (not proposal or self.started or not self.running or self.start_at != proposal[0]
                or self.seconds(now) >= self.start_at):
            return False
        self.start_at -= proposal[2]
        self.correction = proposal[2]
        return True

    def summary(self, now):
        data = super().summary(now)
        active = self.seconds(now)
        data.update(method='manual', paused_seconds=round(now-self.start-active, 2))
        if self.sport == 'Strength':
            data.update(sets=self.sets, reps=sum(s['reps'] for s in self.sets), rest_seconds=self.rest)
        elif self.sport == 'Multisport':
            legs = self.legs+[self.current_leg(now)]
            change = sum(leg['seconds'] for leg in legs if leg['sport']=='Transition')
            data.update(legs=legs, transition_seconds=round(change, 2),
                        active_seconds=round(max(0, active-change), 2))
        elif self.sport == 'Pacer':
            data.update(markers=list(self.markers), kilometres=len(self.markers))
            if self.finish:
                data.update(goal_km=self.finish[0], goal_seconds=self.finish[1])
        elif self.sport == 'Race':
            data.update(countdown_seconds=self.start_at, correction_seconds=self.correction,
                        race_seconds=round(max(0, active-self.start_at), 2))
        return data
