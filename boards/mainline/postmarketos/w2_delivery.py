"""Bounded readers and staged activation for explicitly requested offline files."""
from dataclasses import dataclass
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import wave

from w2_records import read_bytes, require
from w2_routes import parse_route
from w2_trip import departure, epoch, string


BLOCK = 256 * 1024
RESERVE = 8 * 1024 * 1024
TYPES = {
    'Map': ('.w2map', 4*1024*1024+32768, 'Documents'),
    'Departure': ('.card.json', 32768, 'Documents'),
    'Route': ('.gpx', 1024*1024, 'Documents'),
    'Sync': ('.w2sync', 128*1024, 'Documents/Collections'),
    'Guide': ('.txt', 16384, 'Documents'),
    'Backup': ('.w2backup', 256*1024, 'Documents/Backups'),
    'Face': ('.w2face', 256*1024, 'Documents/Faces'),
    'Picture': ('.png', 4*1024*1024, 'Pictures'),
    'Photo': ('.jpg', 4*1024*1024, 'Pictures'),
    'Audio': ('.wav', 16*1024*1024, 'Music'),
}


def destination_folder(kind):
    folder = Path.home()
    for part in Path(TYPES[kind][2]).parts:
        folder = folder/part
        require(not folder.is_symlink())
    return folder


def size_label(n):
    return f'{n / 1048576:.1f} MiB' if n >= 1048576 else f'{(n+1023)//1024} KiB'


def inbox():
    folder = Path.home()/'Inbox'
    require(not folder.is_symlink())
    return folder


def filename(name):
    require(string(name, 180) == name and not name.startswith('.') and Path(name).name == name
            and '\\' not in name)
    return name


def endpoint(url):
    require(string(url, 512) == url and url.isascii() and ' ' not in url)
    u = urlsplit(url)
    require(u.scheme == 'https' and u.hostname and u.port in (443, None)
            and not u.fragment and not u.query and '?' not in url and '#' not in url
            and re.fullmatch(r'[A-Za-z0-9.-]{1,160}(:443)?', u.netloc))
    return u


@dataclass(frozen=True)
class Request:
    kind: str
    source: str
    label: str
    limit: int
    network: str
    earliest: int = 0
    expires: int = 0
    sha256: str = ''
    estimated: int = 0

    def __post_init__(self):
        require(self.kind in (*TYPES, 'Weather') and self.network in ('Wi-Fi', 'Local'))
        require(string(self.label, 48) == self.label)
        require(type(self.limit) is int and 0 < self.limit <= (
            1048576 if self.kind == 'Weather' else TYPES[self.kind][1]))
        require(type(self.estimated) is int and 0 <= self.estimated <= self.limit)
        require(self.network == 'Local' or not self.estimated)
        require(type(self.earliest) is int and type(self.expires) is int
                and 0 <= self.earliest < 2**33 and (not self.expires or self.earliest < self.expires < 2**33))
        require(re.fullmatch(r'(?:[0-9a-f]{64})?', self.sha256))
        if self.kind == 'Weather':
            require(self.network == 'Wi-Fi' and string(self.source, 80) == self.source)
        elif self.network == 'Local':
            require(filename(self.source).lower().endswith(TYPES[self.kind][0]))
        else:
            endpoint(self.source)
            require(self.sha256 and self.expires)

    @property
    def ident(self):
        # A new source has a separate checkpoint and destination even if its label is identical.
        return hashlib.sha256(json.dumps([self.kind, self.network, self.source]).encode()).hexdigest()[:24]

    @property
    def origin(self):
        if self.kind == 'Weather':
            return 'Open-Meteo'
        return 'Inbox' if self.network == 'Local' else endpoint(self.source).hostname

    def paths(self):
        suffix = TYPES[self.kind][0]
        folder = destination_folder(self.kind)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        base = 'offline-'+self.ident
        return folder/('.'+base+'.part'), folder/(base+suffix)


def candidates():
    result, invalid = [], 0
    for p in inbox().glob('*'):
        if p.name.startswith('.') or not p.is_file() or p.is_symlink():
            continue
        try:
            if p.name.endswith('.update.json'):
                d = json.loads(read_bytes(p, 4096))
                require(d.pop('version') == 1 and d['kind'] in TYPES)
                result.append(Request(network='Wi-Fi', **d))
            else:
                for kind, (suffix, limit, _) in TYPES.items():
                    if p.name.lower().endswith(suffix):
                        end = p.name[:-len(suffix)].strip()
                        size = p.stat().st_size
                        require(size > 0)
                        result.append(Request(kind, p.name, end[:48].strip(), limit, 'Local', estimated=size))
                        break
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            invalid += 1
        if len(result)+invalid >= 64:
            break
    return sorted(result, key=lambda s: s.label.casefold()), invalid


def file_version(path):
    require(not path.is_symlink() and path.is_file())
    stat = path.stat()
    return f'{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}'


class Local:
    def __init__(self, spec):
        self.path = inbox()/filename(spec.source)

    def metadata(self):
        version = file_version(self.path)
        return version, self.path.stat().st_size

    def read(self, version, start, count, total):
        require(file_version(self.path) == version)
        with self.path.open('rb') as stream:
            stream.seek(start)
            block = stream.read(count)
        require(file_version(self.path) == version)
        return block


class Remote:
    """No redirects, cookies, ambient credentials or unverified TLS."""
    def __init__(self, spec):
        self.url = endpoint(spec.source)

    def connect(self):
        return http.client.HTTPSConnection(self.url.hostname, port=443, timeout=6)

    def metadata(self):
        conn = self.connect()
        try:
            conn.request('HEAD', self.url.path or '/', headers={'Accept-Encoding':'identity'})
            response = conn.getresponse()
            tag = response.getheader('ETag', '')
            require(response.status == 200 and re.fullmatch(r'"[!#-~]{1,180}"', tag))
            return tag, int(response.getheader('Content-Length', '-1'))
        finally:
            conn.close()

    def read(self, version, start, count, total):
        conn = self.connect()
        try:
            last = start+count-1
            conn.request('GET', self.url.path or '/', headers={
                'Range':f'bytes={start}-{last}', 'If-Match':version, 'Accept-Encoding':'identity'})
            response = conn.getresponse()
            require(response.getheader('ETag') == version and
                    response.getheader('Content-Encoding', 'identity') == 'identity')
            if response.status == 206:
                require(response.getheader('Content-Range') == f'bytes {start}-{last}/{total}')
            else:
                require(response.status == 200 and start == 0 and count == total)
            require(int(response.getheader('Content-Length', '-1')) == count)
            return response.read(count)
        finally:
            conn.close()


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda: f.read(65536), b''):
            h.update(b)
    return h.hexdigest()


class Expired(ValueError):
    pass


def validate(spec, path, now):
    kind = spec.kind
    if kind == 'Route':
        parse_route(read_bytes(path, spec.limit))
    elif kind == 'Map':
        from w2_trip_map import read_map
        read_map(path, now)
    elif kind == 'Departure':
        data = json.loads(read_bytes(path, spec.limit))
        require(data['version'] == 1 and data['kind'] == kind and string(data['title']))
        state, _ = departure(data, now)
        instant = data.get('predicted') if state == 'Ready' else None
        if epoch(instant or data['scheduled']) <= now or (data.get('expires') and epoch(data['expires']) <= now):
            raise Expired('Departed')
    elif kind == 'Sync':
        import w2_collections as sync
        sync.validate(sync.decode(read_bytes(path, spec.limit)))
    elif kind == 'Backup':
        from w2_backup import check_incoming
        check_incoming(read_bytes(path, spec.limit).decode('utf8'))
    elif kind == 'Face':
        from w2_board import display_board
        from w2_templates import compile_face, parse
        compile_face(parse(read_bytes(path, spec.limit)), display_board().panel)
    elif kind == 'Guide':
        text = read_bytes(path, spec.limit).decode('utf-8-sig').strip()
        require(text and '\x00' not in text)
    elif kind in ('Photo', 'Picture'):
        from PIL import Image
        with Image.open(path) as image:
            require(image.format == ('JPEG' if kind == 'Photo' else 'PNG')
                    and image.width*image.height <= 4000000)
            image.load()
    elif kind == 'Audio':
        with wave.open(str(path), 'rb') as sound:
            count = sound.getnframes()
            size = sound.getsampwidth()*sound.getnchannels()
            require(0 < count*size <= spec.limit and sound.getnchannels() in (1, 2))
            while count:
                n = min(count, 8192)
                require(len(sound.readframes(n)) == n*size)
                count -= n
    else:
        raise ValueError('Unknown reader')


def append(path, offset, block):
    flags = os.O_WRONLY | os.O_NOFOLLOW
    flags |= os.O_APPEND if offset else os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(path, flags, 0o600), 'wb') as stream:
        st = os.fstat(stream.fileno())
        require(st.st_nlink == 1 and st.st_size == offset)
        stream.write(block)
        stream.flush()
        os.fsync(stream.fileno())


def publish(part, target):
    os.replace(part, target)
    fd = os.open(target.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

