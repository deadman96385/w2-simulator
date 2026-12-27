"""Revisioned, read-only desktop data. The same codec runs on Linux and W2."""
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from threading import Lock
import unicodedata

from w2_services import save
from w2_transport import Lifetime

LIFETIME = Lifetime.SNAPSHOT

LIMIT = 128 * 1024
MAX_PEERS = 4
FIELDS = {'calendar': ('id', 'title', 'start', 'end'),
          'contacts': ('id', 'name', 'number'),
          'tasks': ('id', 'title', 'due', 'done')}
LOCK = Lock()


def check(ok, message='Invalid snapshot'):
    if not ok:
        raise ValueError(message)


def unique(items):
    result = dict(items)
    check(len(result) == len(items), 'Duplicate key')
    return result


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def decode(data):
    try:
        return json.loads(data.decode('utf8'), object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError('Invalid JSON') from exc


def read(path, limit=LIMIT):
    check(path.is_file() and not path.is_symlink(), 'Check file')
    with path.open('rb') as stream:
        raw = stream.read(limit+1)
    check(len(raw) <= limit, 'File too large')
    return raw


def slug(name):
    check(isinstance(name, str) and re.fullmatch('[a-z][a-z0-9_-]{0,15}', name), 'Invalid name')
    return name


def kind(key):
    check(isinstance(key, str))
    group, _, name = key.partition('/')
    check(group in FIELDS and slug(name))
    return group


def calendar_time(raw):
    check(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d(?:Z|[+-](?:0\d|1[0-4]):[0-5]\d)', raw),
          'Use a time zone')
    moment = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    check(1971 <= moment.year <= 2099)
    return moment


def validate_row(group, row):
    check(isinstance(row, dict) and set(row) == set(FIELDS[group]), 'Check columns')
    for field, value in row.items():
        check(isinstance(value, str) and len(value) <= 96 and value == value.strip()
              and (value or field == 'due')
              and not any(unicodedata.category(c).startswith('C') for c in value), 'Check field')
    check(re.fullmatch(r'[a-zA-Z0-9_.@:-]{1,64}', row['id']), 'Check record ID')
    if group == 'calendar':
        check(calendar_time(row['start']) < calendar_time(row['end']), 'Check event times')
    elif group == 'tasks':
        check(row['done'] in ('yes', 'no'), 'Use yes or no')
        if row['due']:
            d = date.fromisoformat(row['due'])
            check(1971 <= d.year <= 2099 and d.isoformat() == row['due'], 'Check due date')
    else:
        check(re.fullmatch(r'\+?[0-9]{3,20}', row['number']), 'Check number')


def validate(doc):
    check(isinstance(doc, dict) and set(doc) == {'version', 'owner', 'revision', 'lists', 'removed'})
    check(type(doc['version']) is int and doc['version'] == 1, 'Check version')
    slug(doc['owner'])
    check(type(doc['revision']) is int and 0 < doc['revision'] < 2**31, 'Check revision')
    lists, removed = doc['lists'], doc['removed']
    check(isinstance(lists, dict) and isinstance(removed, list))
    check(0 < len(lists) + len(removed) <= 32 and len(lists) <= 12, 'Check list count')
    for key in removed:
        kind(key)
    check(len(set(removed)) == len(removed) and not set(removed).intersection(lists))
    total = 0
    for key, rows in lists.items():
        group = kind(key)
        check(isinstance(rows, list))
        total += len(rows)
        check(total <= 500, 'Too many entries')
        for row in rows:
            validate_row(group, row)
        check(len({row['id'] for row in rows}) == len(rows), 'Duplicate record')
    check(len(encode(doc).encode()) <= LIMIT, 'File too large')
    return doc


def receipt(doc):
    return dict(version=1, owner=doc['owner'], revision=doc['revision'], status='applied',
                sha256=sha256(encode(doc).encode()).hexdigest())


def active_path():
    return Path.home()/'.w2-collections.json'


def folder():
    path = Path.home()/'Documents'/'Collections'
    check(not path.parent.is_symlink() and not path.is_symlink(), 'Check folder')
    return path


def active():
    path = active_path()
    check(not path.is_symlink(), 'Check storage')
    if not path.exists():
        return {}
    data = decode(read(path, (LIMIT+128)*MAX_PEERS))
    check(isinstance(data, dict) and len(data) <= MAX_PEERS, 'Check storage')
    for owner, doc in data.items():
        check(owner == validate(doc)['owner'], 'Check owner')
    return data


def pending():
    candidates = []
    for file in folder().glob('*.w2sync'):
        if not file.is_symlink() and file.is_file():
            candidates.append((file.stat().st_mtime_ns, file))
    return [p for _, p in sorted(candidates, reverse=True)[:32]]


def review(file):
    check(file.parent == folder() and file.suffix == '.w2sync', 'Check folder')
    doc = validate(decode(read(file)))
    current = active()
    old = current.get(doc['owner'])
    if old is not None:
        check(doc['revision'] >= old['revision'], 'Older revision')
        if doc['revision'] == old['revision']:
            check(doc == old, 'Revision conflict')
        missing = (set(old['lists']) | set(old['removed'])) - set(doc['lists']) - set(doc['removed'])
        check(not missing, 'Missing removal')
    else:
        check(len(current) < MAX_PEERS, 'Four sources saved')
    return old, doc


def apply(file, preview):
    # Bind the decision to BOTH versions. Never overwrite an intervening update.
    with LOCK:
        old, doc = review(file)
        check((old, doc) == preview, 'Review again')
        if old != doc:
            current = active()
            current[doc['owner']] = doc
            save(active_path(), encode(current))
        return receipt(doc)


def forget(doc):
    with LOCK:
        current = active()
        check(current.get(doc['owner']) == doc, 'Review again')
        del current[doc['owner']]
        save(active_path(), encode(current))


def export_ack(doc):
    with LOCK:
        check(active().get(doc['owner']) == doc, 'Review again')
        path = folder()/(doc['owner']+'.w2ack')
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        check(not path.is_symlink(), 'Check file')
        save(path, encode(receipt(doc)))
        return path


def changes(old, doc):
    previous = old['lists'] if old else {}
    for name in sorted(set(previous) | set(doc['lists'])):
        before = {row['id']: row for row in previous.get(name, [])}
        after = {row['id']: row for row in doc['lists'].get(name, [])}
        yield (name, len(after.keys()-before.keys()), len(before.keys()-after.keys()),
               sum(after[i] != before[i] for i in before.keys() & after.keys()))
