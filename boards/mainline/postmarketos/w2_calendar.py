"""Local Calcurse writes with stale-row protection and recurrence exceptions."""
import datetime as dt
import os
import re
from pathlib import Path
import tempfile
from threading import Lock

from w2_clock import Occurrence
from w2_device import command
from w2_services import save

LIMIT = 256 * 1024
DATES = r'\d{2}/\d{2}/\d{4}'
RULE = re.compile(r'\{1[DW](?: -> '+DATES+r')?(?: !'+DATES+r')*\}')
LOCK = Lock()
MODES = ('Once', 'Daily', 'Weekly')


def split_record(event):
    """Only modify forms we can round-trip. Leave notes and native flags intact."""
    if not event or not event.source or not event.title or not event.source.endswith(event.title):
        return None
    prefix = event.source[:-len(event.title)]
    base = DATES + (r' @ \d\d:\d\d -> '+DATES+r' @ \d\d:\d\d' if event.end else r' \[1\]')
    ending = r'\|' if event.end else ''
    if event.recurring:
        return re.fullmatch(base+r' ('+RULE.pattern+r') '+ending, prefix)
    return re.fullmatch(base+(ending if event.end else ' '), prefix)


def event_key(event):
    """Local, private identity for a dated reminder, stable across other exceptions."""
    match = split_record(event)
    if not match:
        return ''
    base = event.source
    if event.recurring:
        rule = re.sub(' !'+DATES, '', match[1])
        base = base[:match.start(1)]+rule+base[match.end(1):]
    return event.when.date().isoformat()+' '+base


def record(event, repeat):
    title = ' '.join(event.title.split())
    if (not title or len(title) > 128 or title != event.title or repeat not in MODES
            or not 1970 <= event.when.year <= 2099 or '\0' in title):
        raise ValueError
    rule = {'Once': '', 'Daily': '{1D} ', 'Weekly': '{1W} '}[repeat]
    if not event.end:
        return event.when.strftime('%m/%d/%Y')+' [1] '+rule+title
    if event.end <= event.when or event.end.year > 2099:
        raise ValueError
    for instant in (event.when, event.end):
        if dt.datetime.fromtimestamp(instant.timestamp()) != instant or instant.second or instant.microsecond:
            raise ValueError
    fmt = '%m/%d/%Y @ %H:%M'
    return (event.when.strftime(fmt)+' -> '+event.end.strftime(fmt)
            + (' '+rule if rule else '') + '|' + title)


def exception(event):
    match = split_record(event)
    day = event.when.date()
    if not match or not event.recurring:
        raise ValueError
    base, *dates = match[1][:-1].split(' !')
    excluded = {dt.datetime.strptime(value, '%m/%d/%Y').date() for value in dates}
    if day in excluded:
        raise ValueError
    excluded.add(day)
    rule = base+''.join(date.strftime(' !%m/%d/%Y') for date in sorted(excluded))+'}'
    return event.source[:match.start(1)]+rule+event.source[match.end(1):]


def calendar_path():
    home = Path.home()
    legacy = home/'.calcurse'
    if legacy.is_dir():
        return legacy/'apts'
    data = Path(os.environ.get('XDG_DATA_HOME') or home/'.local/share')
    if not data.is_absolute():
        raise ValueError('Calendar directory must be absolute')
    return data/'calcurse/apts'


def snapshot(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError
    if not path.exists():
        return ''
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError
    return path.read_bytes().decode('utf-8')


def change_event(old, new, repeat='Once', series=False):
    """Check the candidate with the installed Calcurse before replacing apts."""
    with LOCK:
        try:
            path = calendar_path()
            before = snapshot(path)
            rows = before.splitlines(keepends=True)
            records = [line.rstrip('\r\n') for line in rows]
            changed = []
            if old:
                if not split_record(old):
                    return 'Use Calcurse'
                if records.count(old.source) != 1:
                    return 'Event changed' if old.source not in records else 'Duplicate events'
                index = records.index(old.source)
                if old.recurring and not series:
                    excluded = exception(old)
                    changed.append(excluded)
                    rows[index] = excluded+'\n'
                else:
                    del rows[index]
                del records[index]
            if new:
                added = record(new, repeat)
                if added in records:
                    return 'Already exists'
                if rows and not rows[-1].endswith('\n'):
                    rows[-1] += '\n'
                rows.append(added+'\n')
                changed.append(added)
            after = ''.join(rows)
            if len(after.encode()) > LIMIT:
                return 'Calendar full'
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder)/'apts').write_text(after, encoding='utf-8')
                ok, data = command('calcurse', '-D', folder, '-G', stdin='', limit=LIMIT+1)
                if not ok or len(data) > LIMIT or any(row not in data.splitlines() for row in changed):
                    return 'Check calendar'
            if snapshot(path) != before:
                return 'Calendar changed'
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            save(path, after, replace=path.exists())
            return 'Saved' if new else 'Removed'
        except (ValueError, OverflowError):
            return 'Check event data'
        except OSError:
            return 'Cannot save'


def make_event(day, title, start, minutes, repeat):
    when = dt.datetime.combine(day, start or dt.time())
    end = when+dt.timedelta(minutes=minutes) if start is not None else None
    entry = Occurrence(when, title, 'event' if end else 'day', end=end, recurring=repeat != 'Once')
    return Occurrence(when, title, entry.kind, end=end, source=record(entry, repeat), recurring=entry.recurring)
