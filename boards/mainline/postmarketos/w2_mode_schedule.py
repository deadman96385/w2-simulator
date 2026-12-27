"""Weekly local-time modes. Times are half-open and days refer to the start."""
from dataclasses import dataclass
import datetime as dt
from zoneinfo import ZoneInfo

from w2_schedule import civil_instant, hhmm


WEEK = 7*1440
DEFAULTS = {'Theater': (1140,1260,96), 'Sleep': (1320,420,127),
            'Workout': (420,480,31), 'Desk': (540,1020,31)}


def default_plan(name):
    start,end,days = DEFAULTS[name]
    return dict(start=start,end=end,days=days,skip='')


def valid(plan):
    if not isinstance(plan,dict) or set(plan) != {'start','end','days','skip'}:
        return False
    if (any(type(plan[k]) is not int or not 0 <= plan[k] < 1440 for k in ('start','end'))
            or plan['start']==plan['end'] or type(plan['days']) is not int or not 1 <= plan['days'] <= 127):
        return False
    skip = plan['skip']
    if skip == '':
        return True
    try:
        return isinstance(skip,str) and len(skip)==10 and dt.date.fromisoformat(skip).isoformat()==skip
    except ValueError:
        return False


def spans(plan):
    length = (plan['end']-plan['start']) % 1440
    for day in range(7):
        if plan['days'] & (1 << day):
            start = day*1440 + plan['start']
            yield start,min(WEEK,start+length)
            if start+length > WEEK:
                yield 0,start+length-WEEK


def conflict(plans,name,plan):
    for key,other in plans.items():
        if key!=name and any(a<d and c<b for a,b in spans(plan) for c,d in spans(other)):
            return key


def clean_plans(plans):
    # An ambiguous or malformed schedule must not silently suppress alarms.
    safe = {name:plans[name].copy() for name in DEFAULTS if valid(plans.get(name))}
    return {k:p for k,p in safe.items() if not conflict(safe,k,p)}


def days_label(days):
    return {127:'Daily',31:'Weekdays',96:'Weekends',0:'No days'}.get(days,
        ' '.join(c for i,c in enumerate(('Mo','Tu','We','Th','Fr','Sa','Su')) if days & (1<<i)))


def span_label(plan):
    return hhmm(plan['start'])+'–'+hhmm(plan['end'])


@dataclass(frozen=True)
class Window:
    name: str
    day: str
    start: float
    end: float
    adjusted: bool


def window(name,plan,wall,zone,*,upcoming=False):
    """Use the same gap and first-fold rule as the watch alarms, including overnight."""
    today = dt.datetime.fromtimestamp(wall,ZoneInfo(zone) if zone else None).date()
    for offset in range(-1,16 if upcoming else 1):
        day = today+dt.timedelta(days=offset)
        if not plan['days'] & (1<<day.weekday()) or plan['skip']==day.isoformat():
            continue
        following = day+dt.timedelta(days=int(plan['end']<plan['start']))
        start,_,gap = civil_instant(day,plan['start'],zone)
        end,_,end_gap = civil_instant(following,plan['end'],zone)
        if start<end and wall<end and (upcoming or start<=wall):
            return Window(name,day.isoformat(),start,end,bool(gap or end_gap))


def current(plans,wall,zone):
    for name,plan in plans.items():
        match = window(name,plan,wall,zone)
        if match:
            return match
