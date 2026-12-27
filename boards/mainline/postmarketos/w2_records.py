"""Local session catalogue. Explicit imports and exports run in the watch worker."""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET

from w2_activity import MAX_POINTS, distance, utc
from w2_atomic import save
from w2_sports import MANUAL
from w2_training_log import log_rows

SPORTS = ('Walk', 'Run', 'Cycle') + MANUAL
BASE_FIELDS = ('source', 'id', 'revision', 'title', 'sport', 'method', 'start', 'start_offset_min',
          'end', 'end_offset_min', 'active_seconds', 'elapsed_seconds', 'steps', 'partial_steps',
          'metres', 'simulated', 'reps', 'paused_seconds', 'transition_seconds', 'race_seconds')
FIELDS = BASE_FIELDS + ('wheel_metres', 'crank_turns')
MEDIA = {'Photo': ('Pictures', {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}),
         'Memo': ('Recordings', {'.wav'})}
MAX_MEDIA = 16 * 1024 * 1024
MAX_MARKS = 32
RESERVE = 2 * 1024 * 1024


def require(condition):
    if not condition:
        raise ValueError('Invalid record')


def documents():
    folder = Path.home() / 'Documents'
    require(not folder.is_symlink())
    return folder


def read_bytes(path, limit):
    require(path.is_file() and not path.is_symlink())
    with path.open('rb') as f:
        data = f.read(limit+1)
    require(len(data) <= limit)
    return data


def timestamp(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(result.tzinfo == timezone.utc)
    return result


def title(value):
    value = ' '.join(value.split())
    require(1 <= len(value) <= 48 and value.isprintable() and value[0] not in '=+-@')
    return value


def normalise(data, source):
    """Keep older v1 files readable. Never infer a past zone from today's zone."""
    require(data['version'] == 1 and re.fullmatch('[a-f0-9]{32}', data['id']))
    require(data.get('source', 'watch') == source and data['sport'] in SPORTS)
    start = timestamp(data['start'])
    data.setdefault('source', source)
    data.setdefault('revision', 1)
    data.setdefault('method', 'unknown')
    data.setdefault('edits', [])
    data['title'] = title(data.get('title', data['sport']))
    require(type(data['revision']) is int and 1 <= data['revision'] < 2**31)
    require(data['method'] in ('manual', 'timer', 'sensor', 'unknown'))
    require(isinstance(data['edits'], list))
    for key in ('active_seconds', 'elapsed_seconds', 'metres', 'steps', 'reps', 'paused_seconds',
                'transition_seconds', 'race_seconds', 'wheel_metres', 'crank_turns'):
        value = data.get(key)
        if value is not None:
            require(type(value) in (float, int) and 0 <= value <= 10**9)
    require(0 <= data['active_seconds'] <= data['elapsed_seconds'])
    if data['sport'] != 'Cycle':
        require(data.get('wheel_metres') is None and data.get('crank_turns') is None)
    require(data.get('crank_turns') is None or type(data['crank_turns']) is int)
    require(data.get('steps') is None or type(data['steps']) is int)
    for flag in ('simulated', 'partial_steps'):
        require(type(data.setdefault(flag, False)) is bool)
    if 'end' not in data:
        data['end'] = utc((start + timedelta(seconds=data['elapsed_seconds'])).timestamp())
    timestamp(data['end'])
    for key in ('start_offset_min', 'end_offset_min'):
        v = data.get(key)
        require(v is None or (type(v) is int and abs(v) <= 840))
    return data


def record(path):
    require(path.parent == documents())
    phone = path.name.startswith('phone-')
    data = normalise(json.loads(read_bytes(path, 262144)), 'phone' if phone else 'watch')
    prefix = 'phone' if phone else ('sim-' if data['simulated'] else '') + data['sport'].lower()
    require(path.name == prefix + '-' + data['id'] + '.json')
    return data


INVALID = (ValueError, AttributeError, TypeError, KeyError, OverflowError, RecursionError, OSError)


def catalogue():
    entries = []
    for path in documents().glob('*-*.json'):
        if not re.fullmatch(r'((sim-)?[a-z]+)-[a-f0-9]{32}\.json', path.name):
            continue
        try:
            data = record(path)
            entries.append((path, {k: data[k] for k in ('start', 'title', 'source', 'simulated')}))
        except INVALID:
            continue
    return sorted(entries, key=lambda e: e[1]['start'], reverse=True)


def amendment(data, value, revision):
    old = data['title']
    data.update(title=title(value), revision=revision)
    data['edits'] = (data['edits'] + [dict(previous=old, revision=revision,
                                            at=utc(datetime.now().timestamp()))])[-32:]


def rename(path, revision, value):
    data = record(path)
    require(data['source'] == 'watch' and data['revision'] == revision)
    if data['title'] != title(value):
        amendment(data, value, revision+1)
        save(path, json.dumps(data, indent=2))
    return details(path)


def incoming():
    """One explicit local interchange slot. Only title corrections are supported."""
    raw = json.loads(read_bytes(documents()/'Incoming.json', 8192))
    require(set(raw) <= set(FIELDS) | {'version'} and raw['source'] == 'phone')
    require(all(key in raw for key in ('revision', 'title', 'end', 'method')))
    data = normalise(raw, 'phone')
    data['units'] = dict(time='s', distance='m')
    path = documents()/('phone-' + data['id'] + '.json')
    if not path.exists() and not path.is_symlink():
        return path, data, 'New'
    old = record(path)
    if data['revision'] < old['revision']:
        return path, old, 'Older'
    for key in set(FIELDS) - {'revision', 'title'}:
        require(old.get(key) == data.get(key))
    if data['revision'] == old['revision']:
        require(old['title'] == data['title'])
        return path, old, 'Current'
    amendment(old, data['title'], data['revision'])
    return path, old, 'Correct title'


def accept(preview):
    path, data, state = incoming()
    require(state in ('New', 'Correct title') and preview[0] == path and preview[2] == state)
    require(all(data.get(k) == preview[1].get(k) for k in FIELDS))
    save(path, json.dumps(data, indent=2))
    return details(path)


def sidecar(path):
    require(path.parent == documents() and re.fullmatch(r'[a-z-]+[a-f0-9]{32}\.json', path.name))
    folder = path.parent/'.journal'
    require(not folder.is_symlink())
    return folder/path.name


def store_marks(path, marks):
    require(len(marks) <= MAX_MARKS)
    target = sidecar(path)
    target.parent.mkdir(mode=0o700, exist_ok=True)
    save(target, json.dumps(marks))


def location(point):
    a, b = point
    require(-90 <= a <= 90 and -180 <= b <= 180)
    return [a, b]


def media_files(kind):
    folder, types = MEDIA[kind]
    root = Path.home()/folder
    require(not root.is_symlink())
    return sorted((p.name for p in root.glob('*') if p.suffix.lower() in types
                   and p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_MEDIA), reverse=True)


def media(kind, name):
    folder, types = MEDIA[kind]
    root = Path.home()/folder
    require(not root.is_symlink() and Path(name).name == name and Path(name).suffix.lower() in types)
    data = read_bytes(root/name, MAX_MEDIA)
    warning = 'Original metadata'
    if kind == 'Photo':
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            require(im.width*im.height <= 16000000)
            if 34853 in im.getexif():
                warning = 'GPS in EXIF'
    else:
        require(data[:4] == b'RIFF' and data[8:12] == b'WAVE')
    return hashlib.sha256(data).hexdigest(), warning, data


def create_mark(stamp, label, point, kind, value):
    item = dict(id=uuid4().hex, at=stamp, kind=kind, label=label if point else 'Time only',
                point=location(point) if point else None)
    if kind == 'Note':
        require(0 < len(value.strip()) <= 120)
        item['text'] = value.strip()
    else:
        key, warning, _ = media(kind, value)
        item.update(media_id=key, name=value, warning=warning)
    return item


def read_marks(path):
    target = sidecar(path)
    if not target.exists():
        return []
    return validate_marks(json.loads(read_bytes(target, 131072)))


def validate_marks(marks):
    require(isinstance(marks, list) and len(marks) <= MAX_MARKS)
    for mark in marks:
        timestamp(mark['at'])
        require(re.fullmatch('[0-9a-f]{32}', mark['id']) and isinstance(mark['label'], str))
        if mark['point'] is not None:
            location(mark['point'])
        if mark['kind'] == 'Note':
            require(isinstance(mark['text'], str))
        else:
            require(mark['kind'] in MEDIA and isinstance(mark['name'], str)
                    and isinstance(mark['warning'], str) and isinstance(mark['media_id'], str))
    return marks


def update_marks(path, previous, marks):
    record(path)
    require(read_marks(path) == previous)
    store_marks(path, marks)
    return marks


def track(path):
    """Rebuild a track from timed points only. Exclude other tags and extensions."""
    raw = read_bytes(path.with_suffix('.gpx'), 1024*1024)
    require(b'<!' not in raw and b'\0' not in raw)
    root = ET.fromstring(raw.decode('utf8'))
    ns = '{http://www.topografix.com/GPX/1/1}'
    require(root.tag == ns+'gpx')
    clean = ET.Element('gpx', version='1.1', creator='W2', xmlns=ns[1:-1])
    trk = ET.SubElement(clean, 'trk')
    segments = []
    total = 0
    for group in root.findall(ns+'trk/'+ns+'trkseg'):
        seg = ET.SubElement(trk, 'trkseg')
        count = 0
        for point in group.findall(ns+'trkpt'):
            total += 1
            require(total <= MAX_POINTS)
            lat, lon = location((float(point.get('lat')), float(point.get('lon'))))
            stamp = timestamp(point.findtext(ns+'time'))
            pt = ET.SubElement(seg, 'trkpt', lat=str(lat), lon=str(lon))
            ET.SubElement(pt, 'time').text = utc(stamp.timestamp())
            count += 1
        require(count)
        segments.append(count)
    require(total)
    return segments, ET.tostring(clean, encoding='unicode', xml_declaration=True)


def details(path):
    data = record(path)
    segments, digest = [], None
    if data['source'] == 'watch' and path.with_suffix('.gpx').exists():
        try:
            segments, xml = track(path)
            digest = hashlib.sha256(xml.encode()).digest()
        except INVALID + (ET.ParseError,):
            pass
    return path, data, read_marks(path), segments, digest


RADII = (0, 100, 250, 500, 1000)


def filter_track(preview, radii):
    """Drop every sample near either original endpoint. Never join across a cut."""
    require(isinstance(radii, tuple) and len(radii) == 2 and
            all(type(v) is int and v in RADII for v in radii))
    path, _, _, segments, digest = preview
    sizes, xml = track(path)
    require(sizes == segments and hashlib.sha256(xml.encode()).digest() == digest)
    if not any(radii):
        return sizes, xml

    root = ET.fromstring(xml)
    ns = '{http://www.topografix.com/GPX/1/1}'
    source = root.find(ns+'trk')
    def position(point):
        return float(point.attrib['lat']), float(point.attrib['lon'])
    ends = (position(source[0][0]), position(source[-1][-1]))
    zones = [(p, radius) for p, radius in zip(ends, radii) if radius]
    out = ET.Element('gpx', version='1.1', creator='W2', xmlns=ns[1:-1])
    trk = ET.SubElement(out, 'trk')
    sizes = []
    for group in source:
        segment = None
        for point in group:
            here = position(point)
            if any(distance(here, centre) <= metres for centre, metres in zones):
                segment = None
                continue
            if segment is None:
                segment = ET.SubElement(trk, 'trkseg')
                sizes.append(0)
            sizes[-1] += 1
            target = ET.SubElement(segment, 'trkpt', point.attrib)
            ET.SubElement(target, 'time').text = point.findtext(ns+'time')
    return sizes, ET.tostring(out, encoding='unicode', xml_declaration=True)


def preview_track(preview, radii):
    return filter_track(preview, radii)[0]


def export(preview, with_track=False, mark_id=None, with_log=False, radii=(0,0)):
    """Each confirmation creates a new bundle. Never reuse a directory with private files."""
    path, data, marks, segments, digest = preview
    require(record(path) == data)
    require(with_track or radii == (0,0))
    table = io.StringIO()
    writer = csv.DictWriter(table, FIELDS if data['sport'] == 'Cycle' else BASE_FIELDS, extrasaction='ignore')
    writer.writeheader()
    writer.writerow(data)
    root = documents()/'Exports'
    require(not root.is_symlink())
    root.mkdir(mode=0o700, exist_ok=True)
    require(shutil.disk_usage(root).free >= RESERVE+16384)
    dest = root/(data['source']+'-'+data['id'][:8]+'-'+uuid4().hex[:8])
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        save(folder/'summary.csv', table.getvalue())
        if with_log:
            rows = log_rows(data)
            require(rows and not mark_id and not with_track)
            detail = io.StringIO()
            output = csv.DictWriter(detail, ('source', 'id', 'revision', 'sport', *rows[0]))
            output.writeheader()
            for row in rows:
                output.writerow(dict(source=data['source'], id=data['id'], revision=data['revision'],
                                     sport=data['sport'], **row))
            payload = detail.getvalue()
            require(shutil.disk_usage(root).free >= RESERVE+len(payload.encode()))
            save(folder/'training.csv', payload)
        if with_track:
            require(not mark_id)
            sizes, xml = filter_track(preview, radii)
            require(sizes)
            require(shutil.disk_usage(root).free >= RESERVE+len(xml))
            save(folder/'route.gpx', xml)
        if mark_id:
            require(read_marks(path) == marks)
            mark = next(m for m in marks if m['id'] == mark_id)
            public = {k: mark[k] for k in ('kind', 'at', 'label', 'point', 'text') if k in mark}
            if mark['kind'] != 'Note':
                key, _, raw = media(mark['kind'], mark['name'])
                require(key == mark['media_id'] and shutil.disk_usage(root).free >= RESERVE+len(raw))
                output = folder/('original'+Path(mark['name']).suffix.lower())
                with output.open('xb') as f:
                    os.fchmod(f.fileno(), 0o600)
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
            save(folder/'entry.json', json.dumps(public))
        folder.rename(dest)
    return dest.name

