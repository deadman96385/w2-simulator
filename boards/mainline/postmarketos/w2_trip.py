"""Local trip references. Validate the content with its offline reader before counting it."""
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image, ImageOps

from w2_records import documents, read_bytes, INVALID
from w2_routes import load_route
from w2_services import save

LIMIT = 24
INDEX = '.w2-trip.json'
KINDS = ('Phrase', 'Departure', 'Tides', 'Ticket', 'Map')
FOLDERS = 8
INDEX_BYTES = 98304
DEFAULT = 'My trip'


@dataclass
class Item:
    name: str
    title: str
    kind: str
    state: str
    content: object = None
    valid_until: float = math.inf
    service: dict | None = None
    source: dict | None = None

    @property
    def ready(self):
        return self.content is not None


def check(valid):
    if not valid:
        raise ValueError('Invalid trip file')


def string(value, limit=96):
    check(isinstance(value, str) and value.isprintable() and 0 < len(value.strip()) <= limit)
    return value.strip()


def local(name):
    name = string(name, 220)
    check(Path(name).name == name and not name.startswith('.') and '/' not in name and '\\' not in name)
    return documents()/name


def read_index():
    path = Path.home()/INDEX
    if not path.exists() and not path.is_symlink():
        return {'version': 1, 'pins': [], 'stars': []}
    return validate_index(json.loads(read_bytes(path, INDEX_BYTES)))


def active(index):
    return index.get('active', DEFAULT)


def groups(index):
    return {active(index): index['pins'], **index.get('folders', {})}


def validate_index(index):
    check(type(index['version']) is int and index['version'] in (1, 2))
    if index['version'] == 1:
        check('active' not in index and 'folders' not in index)
    else:
        check(isinstance(index['folders'], dict) and index['active'] not in index['folders'])
    trips = groups(index)
    check(1 <= len(trips) <= FOLDERS)
    check(all(string(name, 22) == name for name in trips))
    check(len({name.casefold() for name in trips}) == len(trips))
    for names in [index['stars'], *trips.values()]:
        check(type(names) is list and len(set(names)) == len(names) <= LIMIT)
        for name in names:
            check(local(name).name == name)
    return index


def commit(previous, index):
    text = json.dumps(validate_index(index), ensure_ascii=False)
    check(len(text.encode()) <= INDEX_BYTES and previous == read_index())
    save(Path.home()/INDEX, text)
    return index


def folder(index, action, selected=None, value=None):
    # Keep pins as the active view for face fields, briefing and existing clients.
    trips = groups(index)
    current = active(index)
    if action != 'new':
        check(selected in trips)
    if action in ('new', 'rename'):
        name = string(value, 22)
        if action == 'new':
            check(name not in trips)
            trips[name] = []
            current = name
        else:
            check(name == selected or name not in trips)
            trips[name] = trips.pop(selected)
            if selected == current:
                current = name
    elif action == 'use':
        current = selected
    elif action == 'delete':
        check(len(trips) > 1)
        del trips[selected]
        if selected == current:
            current = next(iter(trips))
    else:
        raise ValueError('Unknown trip action')
    pins = trips.pop(current)
    return commit(index, dict(index, version=2, active=current, pins=pins, folders=trips))


def change(index, name=None, key='pins'):
    check(key in ('pins', 'stars'))
    values = index[key].copy()
    if name is None:
        values.clear()
    elif name in values:
        values.remove(name)
    else:
        local(name)
        check(len(values) < LIMIT)
        values.append(name)
    return commit(index, {**index, key: values})


def phrase(data):
    return {k: string(data[k], 22 if k in ('from', 'to') else 180)
            for k in ('from', 'to', 'original', 'translation', 'pronunciation')
            if k != 'pronunciation' or data.get(k)}


def new_phrase(data):
    row = phrase(data)
    folder = documents()
    folder.mkdir(mode=0o700, exist_ok=True)
    name = 'phrase-'+uuid4().hex+'.card.json'
    save(local(name), json.dumps(dict(row, kind='Phrase', version=1, title=row['original'][:40]),
                                 ensure_ascii=False))
    return name


def remove_phrase(item):
    path = local(item.name)
    data = json.loads(read_bytes(path, 32768))
    check(item.name.startswith('phrase-') and item.name.endswith('.card.json')
          and data['kind'] == 'Phrase' and phrase(data) == item.content)
    index = read_index()
    check(not any(item.name in pins for pins in index.get('folders', {}).values()))
    result = {key: [name for name in index[key] if name != item.name] for key in ('pins', 'stars')}
    commit(index, dict(index, **result))
    path.unlink()


def epoch(value):
    stamp = datetime.fromisoformat(string(value, 36).replace('Z', '+00:00'))
    check(stamp.tzinfo is not None)
    return stamp.timestamp()


def local_time(t, zone):
    return datetime.fromtimestamp(t, zone).strftime('%d %b %H:%M %Z')


def departure(data, now):
    zone = ZoneInfo(string(data['zone']))
    status = string(data.get('status', 'Scheduled'))
    scheduled = epoch(data['scheduled'])
    service = string(data['service_day'])
    datetime.strptime(service, '%Y-%m-%d')
    lines = [string(data['agency'])+' · '+string(data['route']), string(data['direction']),
             string(data['stop']), 'Service '+service, 'Scheduled '+local_time(scheduled, zone)]
    # The timestamp belongs to this trip update. A fresh feed header proves nothing about it.
    age = now-epoch(data['updated']) if data.get('updated') else None
    fresh = age is not None and 0 <= age <= 90
    canceled = status.lower() in ('cancelled', 'canceled')
    if canceled:
        lines.insert(0, 'Cancelled · last report')
    elif fresh and data.get('predicted'):
        lines.insert(0, 'Expected '+local_time(epoch(data['predicted']), zone))
    if not canceled and status.casefold() != 'scheduled':
        lines.append('Status · '+status)
    if fresh and not canceled and data.get('platform'):
        lines.insert(0, 'Platform '+string(data['platform'], 24))
    if not fresh:
        lines.insert(0, 'Update stale' if age is not None else 'Schedule only')
    if age is not None:
        lines.append('Updated '+local_time(now-age, zone))
    if 'vehicle' in data:
        vehicle = data['vehicle']
        check(isinstance(vehicle, dict))
        at = epoch(vehicle['at']) if vehicle.get('at') else None
        if at is None or not 0 <= now-at <= 90:
            lines.append('Vehicle position stale')
        elif not canceled:
            where = string(vehicle['location'])
            lines.extend(['Vehicle · '+where, 'Position '+local_time(at, zone)])
    if data.get('alert'):
        lag = now-epoch(data['alert_at']) if data.get('alert_at') else math.inf
        lines.append(('Alert · ' if 0 <= lag <= 600 else 'Old alert · ')+string(data['alert'], 240))
    return 'Cancelled' if canceled else 'Ready' if fresh else 'Schedule', '\n'.join(lines)


def coast(data, now):
    zone = ZoneInfo(string(data['zone']))
    until = epoch(data['expires'])
    unit = data['unit']
    check(unit in ('m', 'ft'))
    lines = [string(data['station']), 'Datum '+string(data['datum'])]
    events = {}
    check(isinstance(data['events'], list) and len(data['events']) <= 128)
    for event in data['events']:
        t, kind, height = epoch(event['at']), event['type'], event['height']
        check(kind in ('High', 'Low') and type(height) in (int, float) and math.isfinite(height))
        if now <= t <= until and (kind not in events or t < events[kind][0]):
            events[kind] = t, height
    if len(events) < 2:
        return 'Incomplete', None
    for kind, (t, h) in sorted(events.items(), key=lambda pair: pair[1][0]):
        lines.extend([f'{kind} {h:g} {unit}', local_time(t, zone)])
    lines += ['Through '+local_time(until, zone), 'Predictions only', 'No navigation guidance']
    return 'Ready', '\n'.join(lines)


def load_item(name, now=None, *, departure_only=False):
    now = time.time() if now is None else now
    kind, title = 'File', Path(name).stem
    try:
        path = local(name)
        if not path.exists():
            return Item(name, title, kind, 'Missing')
        check(not path.is_symlink())
        if departure_only:
            check(name.endswith('.card.json'))
        if name.lower().endswith('.w2map'):
            from w2_trip_map import read_map
            return read_map(path,now)
        if name.lower().endswith('.gpx'):
            kind = 'Route'
            route = load_route(path)
            return Item(name, route.title, kind, 'Ready', route)
        if name.lower().endswith('.txt'):
            kind = 'Guide'
            text = read_bytes(path, 16384).decode('utf-8-sig').strip()
            check(text and '\0' not in text)
            return Item(name, title, kind, 'Ready', text)
        check(name.endswith('.card.json'))
        d = json.loads(read_bytes(path, 32768))
        check(d['version'] == 1 and d['kind'] in KINDS)
        kind, title = d['kind'], string(d['title'])
        if departure_only:
            check(kind == 'Departure')
        until = epoch(d['expires']) if d.get('expires') else math.inf
        if until <= now:
            return Item(name, title, kind, 'Expired')
        if kind == 'Phrase':
            return Item(name, title, kind, 'Ready', phrase(d))
        if kind in ('Ticket', 'Map'):
            if kind == 'Ticket':
                epoch(d['expires'])
            else:
                from w2_trip_map import Sheet
                Sheet.validate(d)
            img = local(d['file'])
            check(img.suffix.lower() in ('.png', '.jpg', '.jpeg'))
            if not img.exists():
                return Item(name, title, kind, 'Missing')
            check(img.is_file() and not img.is_symlink() and img.stat().st_size <= 4*1024*1024)
            with Image.open(img) as original:
                check(original.width*original.height <= 4000000 and original.format in ('PNG', 'JPEG'))
                original.load()
                image = ImageOps.exif_transpose(original).convert('RGB')
                if kind == 'Map':
                    return Item(name, title, kind, 'Ready', Sheet(image, d, img.stat().st_size), until)
                image.thumbnail((224, 212))
            return Item(name, title, kind, 'Ready', image, until)
        status, body = departure(d, now) if kind == 'Departure' else coast(d, now)
        if kind == 'Tides':
            until = min(epoch(e['at']) for e in d['events'] if now <= epoch(e['at']) <= until) if body else until
        else:
            until = next_change(d, now)
        service = None
        if kind == 'Departure':
            service = dict(scheduled=epoch(d['scheduled']), zone=ZoneInfo(d['zone']),
                           updated=epoch(d['updated']) if d.get('updated') else None,
                           predicted=epoch(d['predicted']) if d.get('predicted') and status == 'Ready' else None,
                           platform=string(d['platform'], 24) if d.get('platform') else '',
                           stop=string(d['stop']), expires=epoch(d['expires']) if d.get('expires') else math.inf)
        return Item(name, title, kind, status, body, until, service, d if kind == 'Departure' else None)
    except INVALID + (ZoneInfoNotFoundError, Image.DecompressionBombError, SyntaxError):
        return Item(name, title, kind, 'Unreadable')


def next_change(data, now):
    until = epoch(data['expires']) if data.get('expires') else math.inf
    for stamp, limit in ((data.get('updated'), 90), (data.get('alert_at'), 600),
                         (data.get('vehicle', {}).get('at'), 90)):
        if stamp and 0 <= now-epoch(stamp) <= limit:
            until = min(until, epoch(stamp)+limit+1)
    return until


def refresh_departure(card, now):
    # Retire old vehicle and alert data independently, preserving cancellations.
    if card.source and now >= card.valid_until and now < card.service['expires']:
        card.state, card.content = departure(card.source, now)
        card.valid_until = next_change(card.source, now)


def next_service(departures, now):
    choices = []
    for name, title, status, item in departures:
        fresh = item['updated'] is not None and 0 <= now - item['updated'] <= 90
        predicted = item['predicted'] if fresh else None
        moment = predicted or item['scheduled']
        if now >= item['expires'] or moment < now:
            continue
        if status == 'Cancelled':
            note = 'Cancelled · last report'
        elif fresh:
            note = 'Expected' if predicted else 'Scheduled'
            if item['platform']:
                note += ' · Platform ' + item['platform']
        else:
            note = 'Schedule · Check platform'
        local = datetime.fromtimestamp(moment, item['zone'])
        choices.append((moment, name, title, local.strftime('%H:%M'), note, local.strftime('%d %b · %Z')))
    return min(choices, default=None)


def inspect_trip(library=False, include_services=False):
    index = read_index()
    names = index['pins']
    if library:
        choices = []
        for path in documents().glob('*'):
            if (not path.name.startswith('.') and not path.is_symlink() and path.is_file()
                    and (path.suffix.lower() in ('.gpx', '.txt', '.w2map') or path.name.endswith('.card.json'))):
                choices.append(path.name)
        names = sorted(choices, key=lambda n: (n not in index['stars'], n.casefold()))[:128]
    results, services = [], []
    for name in names:
        # Never retain ticket images or phrase content in the folder listing.
        item = load_item(name)
        results.append((name, item.title, item.kind, item.state, item.ready))
        if include_services and not library and item.service:
            services.append((name, item.title, item.state, item.service))
    return (index, results, services) if include_services else (index, results)
