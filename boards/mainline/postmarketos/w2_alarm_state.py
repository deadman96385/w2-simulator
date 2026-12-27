"""Private alarm checkpoints. A save tracks rule changes, not clock ticks."""
import datetime as dt
from uuid import uuid4
from zoneinfo import ZoneInfo

from w2_schedule import next_event, occurrence, zone_for


def signature(row, local):
    return [row['owner'], row['alarm'], row['repeat'], row['mask'], row['date'],
            row['alarm_zone'], zone_for(row, local)]


def unique_ids(rows):
    used = set()
    for row in rows:
        if row['rule_id'] in used:
            row['rule_id'] = uuid4().hex
        used.add(row['rule_id'])


def saved_occurrence(row, local, state):
    """Use a saved date only when it still matches this rule and its zone."""
    if not isinstance(state, dict) or state.get('rule') != signature(row, local):
        return None
    try:
        day = dt.date.fromisoformat(state['next'])
        if 1970 <= day.year <= 2100:
            return occurrence(row, day, zone_for(row, local))
    except (KeyError, ValueError, TypeError, OverflowError):
        pass


def local_stamp(row, local, wall):
    zone = zone_for(row, local)
    return dt.datetime.fromtimestamp(wall, ZoneInfo(zone) if zone else None).strftime('%Y-%m-%dT%H:%M')


def checkpoint(row, local, wall, sounding, sleep):
    """The next rule and the pending snooze are independent."""
    state = {}
    if row['repeat'] != 'Off':
        preview = dict(row, snooze_at=0)
        event = next_event(preview, wall, local)
        if event is not None:
            state.update(rule=signature(row, local), next=event[1][:10])
    if sounding:
        state['ring'] = sounding
    if sleep and row['snooze_at']:
        state['sleep'] = sleep
    return state


def snooze_clock(row, state, boot, elapsed, wall):
    """Prefer boottime on one kernel. A restart can use only a plausible civil target."""
    if not row['snooze_at'] or not isinstance(state, dict):
        return None
    sleep = state.get('sleep')
    if not isinstance(sleep, dict) or sleep.get('wall') != row['snooze_at']:
        return None
    delay = sleep.get('seconds')
    due = sleep.get('due')
    if type(delay) is not int or not 0 < delay <= 900:
        return None
    if (boot and sleep.get('boot') == boot and type(due) in (int, float)
            and 0 < due <= elapsed + delay + 1):
        return dict(boot=boot, due=due, wall=row['snooze_at'], seconds=delay)
    remaining = row['snooze_at'] - wall
    if remaining > delay + 1:
        # The clock predates the original snooze. Do not arm a phantom alert.
        raise ValueError('Clock moved backwards across reboot')
    if remaining > 0:
        return dict(boot=boot, due=elapsed + remaining, wall=row['snooze_at'], seconds=delay)


def new_snooze(row, boot, elapsed, wall):
    delay = row['snooze_min'] * 60
    row['snooze_at'] = wall + delay
    return dict(boot=boot, due=elapsed + delay, wall=wall + delay, seconds=delay)


def project_snooze(row, sleep, elapsed, wall):
    """Refresh the display after a time correction, without drifting or writing each tick."""
    if not sleep or row['snooze_at'] != sleep['wall']:
        return False
    left = sleep['due'] - elapsed
    projected = wall + left
    if (abs(projected - row['snooze_at']) > .5 or
            (left <= 0) != (row['snooze_at'] <= wall)):
        sleep['wall'] = row['snooze_at'] = projected
    return True

