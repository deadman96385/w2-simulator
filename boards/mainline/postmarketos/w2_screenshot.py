"""One locally captured, approved W2 Link PNG, with no file or notification broadcast."""
from copy import copy
import io
import struct
import time
import zlib

from PIL import Image, ImageDraw
from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_find import elapsed, token

# Add a page only after checking its entire drawing path, including subpages.
# Home has its own reduced drawing path. Glances, native windows and overlays
# never pass through this list, even if their visible title matches.
PUBLIC = frozenset(('home', 'launcher', 'directory', 'tools', 'power', 'stop', 'settings',
                    'display', 'access', 'light', 'haptics', 'energy', 'connections', 'performance'))
OFF, PICK, REVIEW, READY, SENDING, LIVE = range(6)
LIMIT = 96*1024
INFO = struct.Struct('>cIII')
DATA = struct.Struct('>cIH')
COMMAND = struct.Struct('>cII')


class Capped(io.BytesIO):
    def write(self, data):
        if self.tell()+len(data) > LIMIT:
            raise ValueError('PNG too large')
        return super().write(data)


def encode(image, square):
    if image.size != (400, 400) or image.mode != 'RGB':
        raise ValueError('Unexpected frame')
    clean = Image.new('RGB', image.size, 'black')
    mask = None
    if not square:
        mask = Image.new('1', image.size)
        ImageDraw.Draw(mask).ellipse((0, 0, 399, 399), fill=1)
    clean.paste(image, mask=mask)
    with Capped() as out:
        clean.save(out, format='PNG', compress_level=3)
        return clean, out.getvalue()


class ScreenShare:
    def __init__(self, link):
        self.link = link
        self.clear()

    def clear(self, result=''):
        self.live = False
        self.last_frame = None
        self.refresh = 0
        self.phase = OFF
        self.peer = self.image = None
        self.data = b''
        self.sid = self.offset = self.sequence = self.until = self.checksum = self.deadline = 0
        self.progress = -1
        self.zoom = False
        self.result = result
        self.link.watch.dirty = True

    @property
    def allowed(self):
        return bool(self.peer and self.link.find.online and self.peer == self.link.allowed)

    @property
    def available(self):
        w = self.link.watch
        return (self.link.active and not self.link.gadgetbridge and not w.mode_dim and not w.recording
                and not w.speech.curtain
                and not w.ringing and not self.link.find.ringing and not self.link.pending
                and not self.link.control.phase)

    def pick(self):
        w = self.link.watch
        if w.page != 'screenshot' or w.dimmed or not self.available:
            return
        self.clear()
        self.peer = self.link.allowed if self.link.find.online else None
        self.phase = PICK
        self.until = elapsed()+60
        w.go('home')

    def start_live(self):
        w = self.link.watch
        if (w.page != 'screenshot' or w.dimmed or w.concealed or not self.available
                or not self.link.find.online or self.phase != OFF or w.workout_locked):
            return
        self.clear()
        self.peer = self.link.allowed
        self.live = True
        self.phase = LIVE
        self.sid = token()
        self.until = self.deadline = elapsed()+120
        w.go('home')

    def frame(self):
        # Draw into an isolated surface. Never read the framebuffer, overlays,
        # notification banner, custom clock fields or the local hit targets.
        if elapsed() < self.refresh:
            return b'W'
        self.refresh = elapsed()+.8
        w = copy(self.link.watch)
        try:
            _, data = encode(w.draw(time.monotonic(), sharing=True), w.panel.square)
        except (OSError, ValueError):
            self.clear('Image unavailable')
            return b'-'
        crc = zlib.crc32(data)
        if crc == self.last_frame:
            return b'W'
        self.data = data
        self.checksum = crc
        self.phase = READY
        self.offset = self.sequence = 0
        self.until = min(self.deadline,elapsed()+8)
        return INFO.pack(b'L',self.sid,len(data),crc)

    def capture(self):
        self.tick()
        w = self.link.watch
        if self.phase != PICK or w.page not in PUBLIC:
            return
        try:
            self.image, self.data = encode(w.draw(time.monotonic(), sharing=True), w.panel.square)
        except (OSError, ValueError):
            self.clear('Image unavailable')
        else:
            self.phase = REVIEW
            self.until = elapsed()+60
        w.push('shotreview')

    def approve(self):
        self.tick()
        if self.phase == REVIEW and not self.zoom and self.allowed:
            self.sid = token()
            self.checksum = zlib.crc32(self.data)
            self.image = None
            self.phase = READY
            self.until = elapsed()+60
            self.link.watch.dirty = True

    def tick(self):
        if self.phase == OFF:
            return
        w = self.link.watch
        if not self.available or (self.peer and not self.allowed):
            self.clear('Session ended')
        elif self.live:
            if (w.page not in PUBLIC or w.visible_page != w.page or w.workout_locked
                    or w.concealed or w.dimmed or elapsed() >= min(self.until,self.deadline)):
                self.clear('Live view ended')
        elif self.phase == PICK and w.page not in PUBLIC:
            self.clear()
        elif self.phase != PICK and w.page != 'shotreview':
            self.clear()
        elif elapsed() >= self.until or (w.dimmed and self.phase != SENDING):
            self.clear('Expired')

    def read(self, mtu):
        self.tick()
        if self.phase == LIVE and self.allowed:
            return self.frame()
        if self.phase not in (READY, SENDING) or not self.allowed:
            return b'-'
        if self.phase == READY:
            return INFO.pack(b'L' if self.live else b'I', self.sid, len(self.data), self.checksum)
        if self.offset == len(self.data):
            return b'-'
        # Never fill an entire ATT response. No continuation at a nonzero attribute offset.
        maximum = min(510, max(23, mtu)-2)-DATA.size
        chunk = self.data[self.offset:self.offset+maximum]
        reply = DATA.pack(b'D', self.sid, self.sequence)+chunk
        self.offset += len(chunk)
        self.sequence += 1
        percent = 100*self.offset//len(self.data)
        if not self.live and self.progress != percent:
            self.progress = percent
            if not self.link.watch.dimmed:
                self.link.watch.dirty = True
        self.until = min(self.deadline, elapsed()+8)
        return reply

    def write(self, raw):
        self.tick()
        op, sid, value = COMMAND.unpack(raw)
        if not self.allowed or not sid or sid != self.sid:
            raise ValueError()
        if op == b'X' and self.phase in (LIVE, READY, SENDING):
            self.clear('Phone cancelled')
        elif op == b'B' and self.phase == READY and value == len(self.data):
            self.phase = SENDING
            if not self.live:
                self.deadline = elapsed()+240
            self.until = min(self.deadline,elapsed()+8)
            self.progress = 0
            self.link.watch.dirty = True
        elif (op == b'C' and self.phase == SENDING and self.offset == len(self.data)
              and value == self.checksum):
            if self.live:
                if self.last_frame is None:
                    self.link.note('screenshot')
                self.last_frame = self.checksum
                self.phase = LIVE
                self.data = b''
                self.until = self.deadline
            else:
                self.clear('Phone confirmed')
                self.link.note('screenshot')
        else:
            raise ValueError()


class ScreenChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def check(self, options):
        self.link.check(options)
        if self.link.screen_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')

    @method()
    @track_errors('screenshot')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        self.check(options)
        return self.link.shot.read(options['mtu'].value if 'mtu' in options else 23)

    @method()
    @track_errors('screenshot')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.check(options)
        try:
            self.link.shot.write(bytes(value))
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'No matching screenshot') from exc
