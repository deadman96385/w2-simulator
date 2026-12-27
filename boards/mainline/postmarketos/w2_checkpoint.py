"""Private workout checkpoints. Only session data crosses the reboot boundary."""
import copy
import json
import os
from pathlib import Path
import re
import stat

from w2_activity import Session, MAX_POINTS, PLANS
from w2_atomic import save
from w2_design import intervals
from w2_records import INVALID, documents, require, read_bytes, timestamp, validate_marks
from w2_sports import ManualSession, LEGS, MANUAL
from w2_training_log import entries, number, series

LIMIT = 2 * 1024 * 1024
BASE = ('ident', 'date', 'start_offset', 'sport', 'plan', 'gps', 'simulated', 'stages',
        'stage', 'stage_start', 'splits', 'steps', 'partial', 'metres', 'gaps', 'truncated',
        'wheel_mm', 'crank_turns', 'marks', 'restores')
FIELDS = {
    'Strength': ('sets', 'rest', 'rest_end'),
    'Multisport': ('legs', 'leg', 'changed', 'laps'),
    'Pacer': ('pace', 'next_pace', 'finish', 'adjusted', 'markers', 'target'),
    'Race': ('start_at', 'correction', 'started'),
}


def path():
    return Path.home()/'.w2-workout.json'


def stamp():
    try:
        s = path().lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return False
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        return False
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def snapshot(run, now, next_leg='Cycle'):
    # GPS rows are immutable. Never hand a mutable UI list to the disk worker.
    fields = BASE + FIELDS.get(run.sport, ())
    data = {k: copy.deepcopy(getattr(run, k)) for k in fields}
    return dict(data, version=1, elapsed=now-run.start, active=run.seconds(now),
                points=run.points.copy(), next_leg=next_leg)


def changed(run, next_leg):
    # A new position or step count alone can wait for the next minute.
    signature = (run.running, run.stage, len(run.splits), tuple(m['id'] for m in run.marks))
    if run.sport == 'Strength':
        return signature, tuple(tuple(row.items()) for row in run.sets), run.rest_end
    if run.sport == 'Multisport':
        return signature, len(run.legs), len(run.laps), next_leg
    if run.sport == 'Pacer':
        return signature, len(run.markers), run.next_pace
    if run.sport == 'Race':
        return signature, run.start_at, run.started
    return signature


def integer(v, low=0, high=10**9):
    return number(v, low, high, integer=True)


def stages(data):
    plan = data['plan']
    if plan != 'Custom':
        require(data['stages'] == [list(item) for item in PLANS[plan]])
        return PLANS[plan]
    parts = data['stages']
    require(isinstance(parts, list) and 2 <= len(parts) <= 42)
    durations = {}
    for name, seconds in parts:
        unit = 15 if name in ('Walk', 'Run') else 60
        durations[name] = integer(seconds, 1, 1800)//unit
    custom = intervals((durations.get('Warm up', 0), durations['Run'], durations['Walk'],
                        sum(name == 'Run' for name, _ in parts), durations.get('Cool down', 0)))
    require(parts == [list(item) for item in custom])
    return custom


def validate_manual(run):
    require(not run.gps and not run.points and run.plan == 'Free')
    if run.sport == 'Strength':
        integer(run.rest, 1, 180)
        if run.rest_end is not None:
            number(run.rest_end, 0, run.active+run.rest)
        for row in series(run.sets):
            require(set(row) == {'at','exercise','unit','weight','reps'})
            number(row['at'], 0, round(run.active, 2))
    elif run.sport == 'Multisport':
        number(run.changed, 0, run.active)
        require(run.leg in (*LEGS, 'Transition') and len(series(run.legs)) < 100)
        for leg in run.legs:
            require(set(leg) == {'sport','seconds','laps'})
        require(abs(sum(leg['seconds'] for leg in run.legs)-run.changed) <= .51)
    elif run.sport == 'Pacer':
        integer(run.pace, 120, 900)
        integer(run.next_pace, 120, 900)
        require(type(run.adjusted) is bool)
        if run.finish is not None:
            km, goal = run.finish
            run.finish = (km, goal)
        for row in series(run.markers):
            require(set(row) == {'km','at','pace','target','delta'})
            number(row['at'], 0, round(run.active, 2))
        require(integer(run.target) == sum(row['pace'] for row in run.markers))
    else:
        integer(run.start_at, 1, 600)
        require(type(run.started) is bool)
        if run.correction is not None:
            integer(run.correction, 1, 59)
    # Use the same bounds, enum and split consistency checks as saved history.
    list(entries(run.summary(0)))


def decode(raw):
    data = json.loads(raw)
    sport = data['sport']
    require(integer(data['version']) == 1 and data['next_leg'] in LEGS)
    require(re.fullmatch('[0-9a-f]{32}', data['ident']))
    timestamp(data['date'])
    integer(data['start_offset'], -840, 840)
    for key in ('gps','partial','simulated','truncated'):
        require(type(data[key]) is bool)
    elapsed = number(data['elapsed'])
    active = number(data['active'], 0, elapsed+1e-6)
    parts = stages(data)
    if sport in MANUAL:
        run = ManualSession(sport, 0, 0)
    else:
        require(sport in ('Walk','Run','Cycle'))
        run = Session(sport, data['plan'], data['gps'], 0, 0, custom=parts)
    for key in BASE + FIELDS.get(sport, ()):
        if key != 'stages':
            setattr(run, key, data[key])
    run.since, run.start, run.active = None, -max(active, elapsed), active
    run.restores = integer(run.restores)+1
    integer(run.stage, 0, len(parts))
    number(run.stage_start, 0, active+1e-6)
    previous = 0
    for split in series(run.splits):
        previous = number(split, previous, round(active, 2))
    if run.steps is not None:
        integer(run.steps)
        run.partial = True
    if run.wheel_mm is not None:
        require(sport == 'Cycle')
        integer(run.wheel_mm, 0, 10**12)
    if run.crank_turns is not None:
        require(sport == 'Cycle')
        integer(run.crank_turns)
    integer(run.gaps)
    number(run.metres)
    require(isinstance(data['points'], list) and len(data['points']) <= MAX_POINTS)
    for at, lat, lon, new in data['points']:
        timestamp(at)
        require(type(new) is bool and (new or run.points))
        run.points.append((at, number(lat,-90,90), number(lon,-180,180), new))
    require(len(json.dumps(run.marks)) <= 131072)
    for mark in validate_marks(run.marks):
        if mark['point'] is not None:
            lat, lon = mark['point']
            number(lat,-90,90)
            number(lon,-180,180)
        if mark['kind'] == 'Note':
            require(0 < len(mark['text']) <= 120)
        else:
            require(Path(mark['name']).name == mark['name'])
    if sport in MANUAL:
        validate_manual(run)
    run.advance(0)
    return run, data['next_leg']


def completed(run):
    # A crash can occur between writing the final summary and removing the draft.
    name = run.sport.lower()+'-'+run.ident+'.json'
    return any(os.path.lexists(documents()/(prefix+name)) for prefix in ('', 'sim-'))


def read(expected):
    try:
        require(expected and stamp() == expected)
        run, next_leg = decode(read_bytes(path(), LIMIT))
        require(stamp() == expected)
        return (None, 'Already saved') if completed(run) else (run, next_leg)
    except INVALID:
        return None, 'Cannot read copy'


def write(data, expected):
    text = json.dumps(data, allow_nan=False, separators=(',', ':'))
    require(len(text) <= LIMIT and expected is not False and stamp() == expected)
    save(path(), text, replace=expected is not None)
    result = stamp()
    require(result)
    return result


def remove(expected):
    require(expected and stamp() == expected)
    path().unlink()
    fd = os.open(path().parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return True
