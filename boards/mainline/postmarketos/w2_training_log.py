"""Validate saved manual workout details before displaying or exporting them."""
from w2_sports import EXERCISES, LEGS, MANUAL, finish_split


def number(value, low=0, high=10**9, *, integer=False):
    if (type(value) not in (int, float) or (integer and type(value) is not int)
            or not low <= value <= high):
        raise ValueError('Invalid training value')
    return value


def series(items):
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError('Invalid workout log')
    return items


def entries(data):
    """Select only typed, known columns. Do not propagate unrelated fields or journal notes."""
    if data.get('source') != 'watch' or data.get('sport') not in MANUAL:
        return
    sport = data['sport']
    previous = 0
    if sport == 'Strength':
        for index, row in enumerate(series(data['sets']), 1):
            if row['exercise'] not in EXERCISES or row['unit'] not in ('Body', 'kg', 'lb'):
                raise ValueError('Unknown exercise or unit')
            previous = number(row['at'], previous)
            yield dict(set=index, exercise=row['exercise'], reps=number(row['reps'], 1, 99, integer=True),
                       weight=number(row['weight'], 0, 500), unit=row['unit'], at_seconds=previous)
    elif sport == 'Multisport':
        leg = 0
        for row in series(data['legs']):
            name = row['sport']
            if name not in (*LEGS, 'Transition'):
                raise ValueError('Unknown leg')
            if name != 'Transition':
                leg += 1
            total = number(row['seconds'])
            yield dict(leg=leg, activity=name, lap=0, seconds=total, leg_elapsed_seconds=total)
            previous = 0
            for lap, stamp in enumerate(series(row['laps']), 1):
                number(stamp, previous, total)
                yield dict(leg=leg, activity=name, lap=lap, seconds=round(stamp-previous, 2),
                           leg_elapsed_seconds=stamp)
                previous = stamp
    elif sport == 'Pacer':
        km, goal = data.get('goal_km'), data.get('goal_seconds')
        if km is not None or goal is not None:
            finish_split(km, goal, 1)
        target = 0
        for index, row in enumerate(series(data['markers']), 1):
            number(row['km'], index, index, integer=True)
            at = number(row['at'], previous)
            pace = number(row['pace'], 120, 900, integer=True)
            target += pace
            number(row['target'], target, target, integer=True)
            delta = number(row['delta'], -90000, integer=True)
            if abs(at-target-delta) > .51 or (km and index > km):
                raise ValueError('Inconsistent split')
            yield dict(km=index, seconds=round(at-previous, 2), at_seconds=at, pace_seconds=pace,
                       target_seconds=target, delta_seconds=delta, goal_km=km, goal_seconds=goal)
            previous = at
    else:
        start = previous = number(data['countdown_seconds'])
        value = data.get('correction_seconds')
        correction = number(0 if value is None else value, 0, 59, integer=True)
        for lap, stamp in enumerate(series(data['splits_seconds']), 1):
            number(stamp, previous)
            yield dict(lap=lap, seconds=round(stamp-previous, 2), race_seconds=round(stamp-start, 2),
                       countdown_seconds=start, correction_seconds=correction)
            previous = stamp


def log_rows(data):
    try:
        return list(entries(data))
    except (KeyError, ValueError, TypeError, OverflowError):
        # Keep the base record and summary export available for older or damaged detail data.
        return []


def describe(row):
    """Return a title, a primary value and two lines of context for a saved row."""
    from w2_timers import duration

    def clock(seconds):
        return duration(round(seconds))
    if 'km' in row:
        delta = row['delta_seconds']
        status = clock(abs(delta))+(' behind' if delta > 0 else ' ahead') if delta else 'On target'
        return (str(row['km'])+' km', status, 'Split '+clock(row['seconds'])+' · Total '+clock(row['at_seconds']),
                'Target '+clock(row['target_seconds']))
    if 'exercise' in row:
        load = 'Bodyweight' if row['unit'] == 'Body' else str(row['weight'])+' '+row['unit']
        return ('Set '+str(row['set']), row['exercise'], str(row['reps'])+' reps · '+load,
                'Logged at '+clock(row['at_seconds']))
    if 'activity' in row:
        lap = row['lap']
        if row['activity'] == 'Transition':
            return ('After leg '+str(row['leg']), 'Transition', clock(row['seconds']), 'Between sports')
        return ('Leg '+str(row['leg']), row['activity'], ('Lap '+str(lap) if lap else 'Total')+' · '+clock(row['seconds']),
                'In leg '+clock(row['leg_elapsed_seconds']) if lap else 'Active')
    return ('Lap '+str(row['lap']), clock(row['seconds']), 'Race time '+clock(row['race_seconds']),
            'Sync · '+str(row['correction_seconds'])+' s earlier' if row['correction_seconds'] else 'No correction')
