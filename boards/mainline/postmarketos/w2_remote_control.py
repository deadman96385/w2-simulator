"""Foreground W2 Link camera and slide commands, with no persistent queue."""

import math
import struct

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_find import elapsed, token

CAMERA, SLIDES = 1, 2
PAGES = {CAMERA: 'phonecamera', SLIDES: 'phoneslides'}
OFF, ARMED, OPEN, PENDING, SENT = range(5)
SHUTTER, FLIP, PREVIOUS, NEXT = range(1, 5)
PREVIEW, SWITCH = 4, 8
STATUS = struct.Struct('>BBBBIII')
EVENT = struct.Struct('>cIIIBHH')
FRAME = struct.Struct('>cIHB')
WIDTH, HEIGHT = 48, 32
FRAME_SIZE = WIDTH*HEIGHT//8


def require(ok):
    if not ok:
        raise ValueError()


class RemoteControl:
    def __init__(self, link):
        self.link = link
        self.phase = self.mode = self.sid = self.seq = self.op = self.ticket = 0
        self.index = self.total = self.flags = self.delay = self.due = 0
        self.until = self.seen = self.started = self.read_at = self.deadline = 0
        self.label_until = 0
        self.result = ''
        self.signature = None
        self.reset_preview()

    def reset_preview(self):
        self.frame = None
        self.partial = bytearray()
        self.frame_number = self.rendered = self.began = 0

    def eligible(self, mode):
        w = self.link.watch
        return (self.link.find.online and not self.link.gadgetbridge and w.page == PAGES.get(mode)
                and not w.ringing and not self.link.find.ringing and not w.mode_dim
                and (mode == SLIDES or not w.dimmed))

    def end(self, reason='Ended'):
        if self.phase == OFF:
            return
        self.result = 'Result unknown' if self.phase == SENT else reason
        if self.phase == SENT:
            self.link.activity.issues['remote'] = self.result
        self.phase = self.mode = self.sid = self.seq = self.ticket = self.op = self.due = 0
        self.flags = self.index = self.total = self.delay = 0
        self.reset_preview()
        self.link.watch.dirty = True

    def arm(self, mode):
        if self.phase or mode not in PAGES or not self.eligible(mode) or self.link.watch.dimmed:
            return
        self.sid = token()
        self.mode, self.phase = mode, ARMED
        self.result = ''
        self.until = elapsed()+60
        self.link.watch.dirty = True

    def cycle(self):
        if self.mode == CAMERA and self.phase == OPEN and not self.due:
            self.delay = {0: 3, 3: 10, 10: 0}[self.delay]

    def cancel(self):
        self.due = 0
        self.result = 'Cancelled'
        self.link.watch.dirty = True

    def request(self, op):
        self.tick()
        if self.phase != OPEN or self.due or self.link.watch.dimmed:
            return
        if self.mode == CAMERA:
            if op not in (SHUTTER, FLIP) or (op == FLIP and not self.flags & SWITCH):
                return
            if op == SHUTTER and self.delay:
                self.due = elapsed()+self.delay
                self.result = ''
                self.link.watch.dirty = True
                return
        elif not ((op == PREVIOUS and self.index > 1) or (op == NEXT and self.index < self.total)):
            return
        self.queue(op, elapsed())

    def queue(self, op, now):
        self.seq += 1
        self.op, self.phase, self.deadline = op, PENDING, now+3
        self.result = ''
        self.link.watch.dirty = True

    def tick(self):
        if not self.phase:
            return
        w = self.link.watch
        now = elapsed()
        if not self.eligible(self.mode):
            self.end()
            return
        if now >= self.until or (self.phase != ARMED and now-self.seen >= 4):
            self.end('Session expired')
            return
        if self.phase in (PENDING, SENT) and now >= self.deadline:
            self.end('Not sent')
            return
        if self.due and now >= self.due:
            if now-self.due > 1:
                self.cancel()
            else:
                self.due = 0
                self.queue(SHUTTER, now)
        if self.partial and now-self.began >= 3:
            self.partial.clear()
        if self.frame and now-self.rendered >= 4:
            self.frame = None
            w.dirty = True
        signature = (self.phase, int(now-self.started), math.ceil(self.due-now) if self.due else 0,
                     max(0, int(10*(self.label_until-now))))
        if signature != self.signature:
            self.signature = signature
            if not w.dimmed:
                w.dirty = True

    def status(self):
        self.tick()
        self.ticket, self.read_at = token(), elapsed()
        return STATUS.pack(1, self.mode, self.phase, self.op, self.sid, self.seq, self.ticket)

    def fragment(self, data, now):
        _, sid, number, offset = FRAME.unpack_from(data)
        chunk = data[FRAME.size:]
        require(self.mode == CAMERA and self.phase in (OPEN, PENDING) and self.flags & PREVIEW
                and sid == self.sid and 1 <= len(chunk) <= 12 and offset+len(chunk) <= FRAME_SIZE)
        if offset == 0:
            require(number > self.frame_number)
            self.frame_number, self.began = number, now
            self.partial.clear()
        require(number == self.frame_number and offset == len(self.partial) and now-self.began < 3)
        self.partial.extend(chunk)
        if len(self.partial) == FRAME_SIZE:
            self.frame, self.rendered = bytes(self.partial), now
            self.partial.clear()
            self.link.watch.dirty = True

    def event(self, data):
        self.tick()
        now = elapsed()
        if data[:1] == b'F':
            self.fragment(data, now)
            return
        op, sid, seq, ticket, flags, index, total = EVENT.unpack(data)
        require(self.phase and sid == self.sid and ticket and ticket == self.ticket and now-self.read_at < 2)
        self.ticket = 0
        if op == b'X':
            self.end('Phone stopped')
            return
        if self.mode == CAMERA:
            require(not index and not total and flags <= 15 and flags & 3 != 3)
        else:
            require(flags == 0 and 1 <= index <= total <= 100)
        if op == b'O':
            require(self.phase == ARMED and not seq)
            self.phase = OPEN
            self.started = now
            self.until = now+(600 if self.mode == CAMERA else 3600)
            self.label_until = now+1.5
        elif op == b'H':
            require(self.phase in (OPEN, PENDING) and seq <= self.seq)
            require((flags, index, total) == (self.flags, self.index, self.total))
        elif op == b'C':
            require(self.phase == PENDING and seq == self.seq)
            require((flags, index, total) == (self.flags, self.index, self.total))
            self.phase = SENT
            self.deadline = now+4
        else:
            require(op in (b'Y', b'N') and self.phase == SENT and seq == self.seq)
            expected = self.index
            if op == b'Y' and self.mode == SLIDES:
                expected += 1 if self.op == NEXT else -1
            require(index == expected and total == self.total)
            if self.op != FLIP or op == b'N':
                require(flags == self.flags)
            else:
                require(flags & PREVIEW == self.flags & PREVIEW)
                self.reset_preview()
                self.label_until = now+1.5
            self.result = ('Failed' if op == b'N' else
                           'Photo ready' if self.op == SHUTTER else 'Confirmed')
            self.phase, self.op = OPEN, 0
        self.flags, self.index, self.total = flags, index, total
        self.seen = now
        if op != b'H':
            self.link.note('remote')
            if op == b'N':
                self.link.activity.issues['remote'] = 'Phone reported failure'


class RemoteChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def check(self, options):
        self.link.check(options)
        if self.link.remote_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')

    @method()
    @track_errors('remote')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        self.check(options)
        return self.link.control.status()

    @method()
    @track_errors('remote')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.check(options)
        try:
            self.link.control.event(bytes(value))
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'Stale or invalid remote event') from exc
