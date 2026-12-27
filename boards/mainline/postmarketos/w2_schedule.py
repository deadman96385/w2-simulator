"""Civil recurrence rules. Compare instants, deduplicate by intended civil minute."""
import datetime as dt
from functools import lru_cache
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re

MODES = ('Off', 'Once', 'Daily', 'Weekdays', 'Weekends', 'Custom')
SNOOZES = (5, 10, 15, 1, 3)
MAX_ALARMS = 12
MAX_REMINDERS = 16
MAX_SKIPS = 32
LOCAL = 'Local'
GRACE = 120
HISTORY = 8
STAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}')


def hhmm(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def eligible(day, mode, mask=0):
    return (mode in ('Once', 'Daily') or (mode == 'Weekdays' and day.weekday() < 5)
            or (mode == 'Weekends' and day.weekday() >= 5)
            or (mode == 'Custom' and bool(mask & (1 << day.weekday()))))


def alarm_due(local, minutes, mode, last):
    return (eligible(local, mode) and local.hour * 60 + local.minute == minutes
            and last != (local.date(), minutes))


def skip_dates(values):
    """Calendar dates in the rule's own zone, independent of elapsed snoozes."""
    dates = set()
    if isinstance(values, list):
        for value in values:
            if isinstance(value, str) and len(value) == 10:
                try:
                    day = dt.date.fromisoformat(value)
                except ValueError:
                    continue
                if 1970 <= day.year <= 2099:
                    dates.add(day.isoformat())
                if len(dates) >= MAX_SKIPS:
                    break
    return sorted(dates)


def clean_alarm(row, fallback, reminder=False):
    if not isinstance(row, dict):
        return None
    minutes, mode = row.get('alarm'), row.get('repeat')
    if type(minutes) is not int or not 0 <= minutes < 1440 or mode not in MODES:
        return None
    date = ''
    if reminder:
        try:
            day = dt.date.fromisoformat(row.get('date', ''))
        except (TypeError, ValueError):
            return None
        if not 1970 <= day.year <= 2099 or mode not in ('Once', 'Off'):
            return None
        date = day.isoformat()
    label = row.get('label')
    label = ' '.join(label.split())[:24] if isinstance(label, str) else ''
    snooze = row.get('snooze_at')
    if type(snooze) not in (float, int) or not 0 < snooze < 4102444800:
        snooze = 0
    fired = row.get('fired')
    seen = row.get('seen')
    seen = [s for s in seen[-HISTORY:] if isinstance(s, str) and STAMP.fullmatch(s)] if isinstance(seen, list) else []
    snooze_min = row.get('snooze_min')
    mask = row.get('mask')
    uid = row.get('rule_id')
    zone = row.get('alarm_zone')
    if not isinstance(zone, str) or len(zone) > 64:
        zone = LOCAL
    if zone != LOCAL:
        try:
            if not zone:
                raise ValueError('Empty zone')
            ZoneInfo(zone)
        except (ValueError, ZoneInfoNotFoundError):
            # Never silently reinterpret a fixed-time appointment in local time.
            zone, mode = LOCAL, 'Off'
    linked = {}
    if reminder and isinstance(row.get('event_key'), str) and 0 < len(row['event_key']) <= 1024:
        linked = dict(event_key=row['event_key'], event_lead=5 if row.get('event_lead') == 5 else 0)
    return dict(**linked, alarm=minutes, repeat=mode, label=label or fallback, snooze_at=float(snooze),
                skip_dates=[] if reminder else skip_dates(row.get('skip_dates')),
                seen=seen, fired=fired[:16] if isinstance(fired, str) else '',
                snooze_min=snooze_min if type(snooze_min) is int and snooze_min in SNOOZES else 5,
                mask=mask if type(mask) is int and 1 <= mask <= 127 else 31,
                rule_id=uid if isinstance(uid, str) and re.fullmatch('[a-f0-9]{32}', uid) else uuid4().hex,
                alarm_zone=zone, date=date, owner='reminder' if reminder else 'alarm')


def zone_for(row, local):
    zone = row.get('alarm_zone', LOCAL)
    return local if zone == LOCAL else zone


@lru_cache(maxsize=512)
def civil_instant(day, minute, zone):
    """Select the first fold. For a gap, advance to the first real wall minute."""
    tz = ZoneInfo(zone) if zone else None
    target = dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=minute)
    stamp = target.isoformat(timespec='minutes')
    for skip in range(1441):
        candidate = target + dt.timedelta(minutes=skip)
        epoch = candidate.replace(tzinfo=tz, fold=0).timestamp()
        if dt.datetime.fromtimestamp(epoch, tz).replace(tzinfo=None) == candidate:
            return epoch, stamp, skip
    raise ValueError('Invalid time zone transition')


def occurrence(row, day, zone):
    if row.get('date') and row['date'] != day.isoformat():
        return None
    if not eligible(day, row['repeat'], row.get('mask', 31)):
        return None
    if row['repeat'] != 'Once' and day.isoformat() in row.get('skip_dates', ()):
        return None
    value = civil_instant(day, row['alarm'], zone)
    if row.get('fired') != value[1] and value[1] not in row.get('seen', ()):
        return value


def next_event(row, wall, local):
    zone = zone_for(row, local)
    candidates = []
    if row['snooze_at']:
        candidates.append((row['snooze_at'], 'snooze', 0))
    day = dt.datetime.fromtimestamp(wall, ZoneInfo(zone) if zone else None).date()
    # A backward date correction may revisit several already handled days.
    span = 8 * (len(row.get('seen', ())) + len(row.get('skip_dates', ())) + 1)
    for offset in range(1 if row.get('date') else span):
        target = dt.date.fromisoformat(row['date']) if row.get('date') else day + dt.timedelta(days=offset)
        due = occurrence(row, target, zone)
        if due and due[0] >= wall:
            candidates.append(due)
            break
    return min(candidates, default=None)


def next_ring(row, now, local=None):
    tz = ZoneInfo(local) if local else None
    wall = now.replace(tzinfo=tz).timestamp() if now.tzinfo is None else now.timestamp()
    value = next_event(row, wall, local)
    return dt.datetime.fromtimestamp(value[0], tz).replace(tzinfo=None) if value else None


def reconcile(row, previous, wall, local, *, delivered=None):
    """Return (ring, missed). Repeated updates within a minute are idempotent."""
    zone = zone_for(row, local)
    tz = ZoneInfo(zone) if zone else None
    end = dt.datetime.fromtimestamp(wall, tz).date()
    earliest = int(wall // 60) * 60
    if previous and wall > previous:
        earliest = min(earliest, (int(previous // 60) + 1) * 60)
    ring, missed = False, []
    if row['snooze_at'] and row['snooze_at'] <= wall:
        if wall - row['snooze_at'] <= GRACE:
            if delivered is not None:
                delivered.append(row['snooze_at'])
            ring = True
        else:
            missed.append(dt.datetime.fromtimestamp(row['snooze_at'], tz).strftime('%Y-%m-%dT%H:%M'))
        row['snooze_at'] = 0.0
    first = dt.datetime.fromtimestamp(earliest, tz).date()
    # Summarize recent misses without iterating years after a clock correction.
    if row.get('date'):
        days = [dt.date.fromisoformat(row['date'])]
    elif row['repeat'] == 'Once':
        # A long absence must not move a one-shot alarm into the latest week.
        days = [first, first + dt.timedelta(days=1)]
    else:
        days = [end - dt.timedelta(days=i) for i in range(min((end-first).days, HISTORY-1), -1, -1)]
    for day in days:
        due = occurrence(row, day, zone)
        if due is None or due[0] > wall:
            continue
        if due[0] < earliest and not row.get('date'):
            continue
        row['seen'] = [*row.get('seen', ()), due[1]][-HISTORY:]
        row['fired'] = due[1]
        if row['repeat'] == 'Once':
            row['repeat'] = 'Off'
        if wall - due[0] <= GRACE:
            if delivered is not None:
                delivered.append(due[0])
            ring = True
        else:
            missed.append(due[1])
    return ring, missed
