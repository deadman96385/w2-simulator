"""One W2 Link file at a time. No receiver privileges survive service shutdown."""
import hashlib
import os
from pathlib import Path
import shutil
import stat
import struct
import tempfile
import threading
import time

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_delivery import Request, TYPES, RESERVE, filename, validate, destination_folder
from w2_records import require

LIMIT = 512 * 1024
HEADER = struct.Struct('>cII')
STATUS = struct.Struct('>cIIB')
OFFER = struct.Struct('>I32s')
REASONS = ('', 'Low battery', 'Watch busy', 'Need space', 'Name in use', 'Invalid file',
           'File mismatch', 'Storage error', 'Timed out', 'Phone offline', 'Cancelled', 'Paused')
FINISHED = ('C', 'E', 'X')


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def request(raw):
    size, checksum = OFFER.unpack_from(raw)
    name = filename(raw[OFFER.size:].decode('utf8'))
    require(0 < size <= LIMIT and len(name) <= 64)
    for kind, (suffix, limit, _) in TYPES.items():
        if name.endswith(suffix):
            label = name[:-len(suffix)].strip()
            return Request(kind, name, label, min(LIMIT, limit), 'Local',
                           sha256=checksum.hex(), estimated=size)
    raise ValueError('Unsupported file')


def destination(spec):
    folder = destination_folder(spec.kind)
    return folder/('phone-'+spec.source)


def saved_files():
    """List phone-prefixed items without opening data or following links."""
    found = []
    free = shutil.disk_usage(Path.home()).free
    for kind, (suffix, limit, _) in TYPES.items():
        try:
            folder = destination_folder(kind)
            for path in folder.glob('phone-*'+suffix):
                info = path.lstat()
                if (stat.S_ISREG(info.st_mode) and 0 < info.st_size <= min(LIMIT, limit)
                        and path.name.endswith(suffix)):
                    found.append((info.st_mtime_ns, path.name, kind, info.st_size, info.st_ino))
        except (OSError, ValueError):
            continue
    return free, sorted(found, reverse=True)


def inspect_saved(row):
    modified, name, kind, size, inode = row
    path = destination_folder(kind)/name
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_size == size and
            (modified, inode) == (info.st_mtime_ns, info.st_ino))
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        data = stream.read(size+1)
    require(len(data) == size)
    spec = request(OFFER.pack(size, hashlib.sha256(data).digest())+name[6:].encode())
    require(spec.kind == kind and destination(spec) == path)
    validate(spec, path, time.time())
    return spec


def verified_file(spec):
    """Only hand off the received version, never a replacement at the same name."""
    path = destination(spec)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size == spec.estimated <= LIMIT)
        require(hashlib.sha256(stream.read(spec.estimated+1)).hexdigest() == spec.sha256)
    return path


class Receipt:
    """The worker publishes with no replacement. Cancellation and publication serialize."""
    def __init__(self):
        self.lock = threading.Lock()
        self.cancelled = self.published = False

    def cancel(self):
        with self.lock:
            self.cancelled = True
            return self.published

    def save(self, spec, data):
        if len(data) != spec.estimated or hashlib.sha256(data).hexdigest() != spec.sha256:
            return 6
        try:
            target = destination(spec)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if shutil.disk_usage(target.parent).free < RESERVE+len(data):
                return 3
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.w2-link-') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
                path = Path(stream.name)
                try:
                    validate(spec, path, time.time())
                except Exception:
                    # Decoders use different exception families. Never activate on a reader error.
                    return 5
                with self.lock:
                    if self.cancelled:
                        return 10
                    os.link(path, target)
                    self.published = True
            fd = os.open(target.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            return 0
        except FileExistsError:
            return 4
        except (OSError, ValueError):
            return 7


class Receiver:
    def __init__(self):
        self.state = '-'
        self.token = self.offset = self.reason = self.free = 0
        self.spec = self.peer = self.receipt = None
        self.metadata = b''
        self.data = bytearray()
        self.until = self.checked = 0
        self.line = 0
        self.last_draw = -1
        self.direct = False
        self.paused = self.confirming = False

    def open(self, *, direct=False):
        if self.state in ('-', 'R'):
            self.direct = direct
            self.state = 'R'
            self.until = elapsed()+120

    def finish(self, state, reason=0):
        if self.receipt and self.receipt.cancel() and reason in (8, 10):
            state, reason = 'C', 0
        self.state, self.reason = state, reason
        self.data = bytearray()
        self.metadata = b''
        self.until = elapsed()+120

    def check_space(self):
        try:
            target = destination(self.spec)
            self.free = shutil.disk_usage(target.parent if target.parent.exists() else Path.home()).free
            if target.exists() or target.is_symlink():
                return 4
            return 3 if self.free < RESERVE+self.spec.estimated else 0
        except (ValueError, OSError):
            return 7

    def refresh(self, link, force=False):
        if self.state == '-':
            return
        now = elapsed()
        if now >= self.until:
            if self.state in FINISHED:
                link.close_files()
            else:
                self.finish('E', 8)
            link.watch.dirty = True
            return
        if self.state not in ('S', 'P'):
            return
        w = link.watch
        level, status = w.power[:2]
        reason = 0
        if self.paused or self.confirming:
            reason = 11
        elif link.connected is False:
            reason = 9
        elif status not in ('Full', 'Charging') and (not str(level).isdigit() or not 15 < int(level) <= 100):
            reason = 1
        elif (w.update_priority() or w.inbox.banner_until > time.monotonic()
              or time.monotonic()-link.history.get('turns', -10) < 2 or 'receive' in w.jobs):
            reason = 2
        elif self.reason == 3 and now < self.checked and not force:
            reason = 3
        elif force or now >= self.checked or self.state == 'P':
            self.checked = now+2
            reason = self.check_space()
        state = 'P' if reason else 'S'
        if (state, reason) != (self.state, self.reason):
            if reason in (4, 7):
                self.finish('E', reason)
            else:
                self.state, self.reason = state, reason
            w.dirty = True

    def accept(self, link):
        if self is not link.files or self.state != 'A':
            return
        self.state = 'S'
        self.until = elapsed()+300
        self.refresh(link, True)
        link.watch.dirty = True

    def write(self, link, packet):
        require(HEADER.size <= len(packet) <= 180)
        op, token, offset = HEADER.unpack_from(packet)
        body = packet[HEADER.size:]
        require(token and (not self.token or (token == self.token and self.peer == link.allowed)))
        if op == b'X':
            require(self.token and not body and not offset and self.state not in FINISHED)
            self.finish('X', 10)
        elif op in (b'M', b'O'):
            require(self.state in ('R', 'H') and offset == len(self.metadata)
                    and body and offset+len(body) <= OFFER.size+96)
            raw = self.metadata+body
            if op == b'O':
                self.spec = request(raw)
                reason = self.check_space()
                self.state = 'A'
                if reason:
                    self.finish('E', reason)
            else:
                self.state = 'H'
                self.metadata = raw
            self.token, self.peer = token, link.allowed
            if self.direct and self.state == 'A':
                self.accept(link)
        else:
            require(op == b'D' and self.state == 'S' and body and offset == self.offset
                    and offset+len(body) <= self.spec.estimated)
            self.data.extend(body)
            self.offset += len(body)
            self.until = elapsed()+300
            if self.offset == self.spec.estimated:
                self.state = 'V'
                self.receipt = Receipt()
                def complete(reason):
                    if self.state == 'V':
                        self.finish('C' if reason == 0 else 'E', 7 if reason is None else reason)
                link.watch.submit('receive', self.receipt.save, (self.spec, self.data), complete)
        if self.state != 'S' or elapsed()-self.last_draw >= .4:
            link.note('files')
            self.last_draw = elapsed()


class FileChannel(Characteristic):
    def __init__(self, link, service, uuid):
        super().__init__(link, service, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                              'encrypt-authenticated-write'])

    def receiver(self, options):
        link = self.link
        link.check(options)
        if link.gadgetbridge or self is not link.file_channel:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')
        link.files.refresh(link)
        r = link.files
        if r.state == '-' or (r.peer and r.peer != link.allowed):
            raise DBusError('org.bluez.Error.NotPermitted', 'Open Receive on watch')
        return r

    @method()
    @track_errors('files')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        r = self.receiver(options)
        return STATUS.pack(r.state.encode(), r.token, r.offset, r.reason)

    @method()
    @track_errors('files')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        r = self.receiver(options)
        try:
            r.write(self.link, value)
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.InvalidArguments', 'Check file and progress') from exc
