"""One-shot, foreground companion alerts. All deadlines include suspend."""

import math
import secrets
import struct
import time

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic

OFF, READY, ACTIVE, QUIET, EXPIRED, STOPPED, BUSY, REQUEST, VISUAL, STOPPING, LOST = range(11)
LIVE = (REQUEST, ACTIVE, VISUAL, STOPPING)
GRANT, RING, LEASE = 300, 12, 4
REPORT = struct.Struct('>BBBBBIII')
COMMAND = struct.Struct('>cII')


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def token():
    return secrets.randbits(32) or 1


class Finder:
    def __init__(self, link):
        self.link = link
        self.watch = self.phone = OFF
        self.wid = self.pid = self.ticket = 0
        self.wend = self.pend = self.pulse = self.seen = self.read_at = 0
        self.notice = None
        self.shown = None

    @property
    def online(self):
        return self.link.active and self.link.allowed and self.link.connected is not False

    @property
    def armed(self):
        self.tick()
        return self.watch == READY

    @property
    def ringing(self):
        return self.watch == ACTIVE

    def dismiss(self):
        if self.watch in (READY, ACTIVE):
            self.set_watch(STOPPED)

    def set_watch(self, state):
        w = self.link.watch
        if ACTIVE in (state, self.watch):
            w.face_press = None
            w.inbox.banner_until = 0
            w.buttons = []
        self.watch = state
        if state != ACTIVE:
            self.notice = None
        w.dirty = True

    def clear(self):
        self.set_watch(LOST if self.watch in (ACTIVE, READY) else OFF)
        self.phone = LOST if self.phone in (READY, *LIVE) else OFF
        self.ticket = self.wid = self.pid = 0
        self.link.watch.dirty = True

    def arm(self):
        if self.online and self.watch not in (ACTIVE, READY):
            self.wid = token()
            self.wend = elapsed()+GRANT
            self.set_watch(READY)

    def blocked(self):
        w = self.link.watch
        if w.inbox.is_quiet or w.mode_dim or (self.notice and self.notice.app in w.inbox.muted):
            return QUIET
        if w.ringing or w.recording or w.page in ('torch', 'calls', 'ring', 'ringlist') or self.link.pending:
            return BUSY
        if self.notice and (not self.link.enabled('messages') or
                            not any(n is self.notice for n in w.inbox.items)):
            return STOPPED

    def start_watch(self, notice=None):
        self.tick()
        if self.watch != READY or not self.online:
            return
        self.notice = notice
        self.wend = elapsed()+RING
        self.pulse = 0
        self.set_watch(self.blocked() or ACTIVE)
        self.tick()

    def start_phone(self):
        self.tick()
        if self.online and self.phone == READY:
            self.phone = REQUEST
            self.pend = elapsed()+RING
            self.link.watch.dirty = True

    def stop_phone(self):
        if self.phone in LIVE and self.phone != STOPPING:
            self.phone = STOPPING
            self.link.watch.dirty = True

    def seconds(self, watch):
        return max(0, math.ceil((self.wend if watch else self.pend)-elapsed()))

    def tick(self):
        if self.watch not in (READY, ACTIVE) and self.phone not in (READY, *LIVE):
            return
        if not self.online:
            self.clear()
            return
        w = self.link.watch
        now = elapsed()
        if self.phone in (READY, *LIVE):
            if now-self.seen >= LEASE:
                self.phone = LOST
            elif now >= self.pend:
                self.phone = EXPIRED
        if self.watch in (READY, ACTIVE) and now >= self.wend:
            self.set_watch(EXPIRED)
        if self.watch == ACTIVE:
            reason = self.blocked()
            if reason:
                self.set_watch(reason)
            elif now >= self.pulse:
                self.pulse = now+2.5
                if 'vibration' not in w.jobs:
                    w.buzz('notice')
        shown = self.watch, self.phone, self.seconds(True), self.seconds(False)
        if self.shown != shown:
            self.shown = shown
            if self.watch == ACTIVE or w.page in ('findwatch', 'findphone', 'finddevices'):
                w.dirty = True

    def report(self):
        self.tick()
        self.ticket = token()
        self.read_at = elapsed()
        return REPORT.pack(1, self.watch, self.phone,
                           self.seconds(True) if self.watch == ACTIVE else 0,
                           self.seconds(False) if self.phone in LIVE else 0,
                           self.wid, self.pid, self.ticket)

    def command(self, data):
        self.tick()
        op, ident, ticket = COMMAND.unpack(data)
        now = elapsed()
        if not ticket or ticket != self.ticket or now-self.read_at >= LEASE:
            raise ValueError()
        self.ticket = 0
        if op == b'P' and ident and self.phone not in (READY, *LIVE) and ident != self.pid:
            self.pid, self.phone = ident, READY
            self.pend = now+GRANT
            self.seen = now
        elif op == b'W' and ident == self.wid and self.watch == READY:
            self.start_watch()
        elif op == b'X' and ident == self.wid and self.watch == ACTIVE:
            self.set_watch(STOPPED)
        elif ident == self.pid and self.phone in (READY, *LIVE):
            if op == b'D':
                self.phone = STOPPED
            elif op in (b'A', b'S') and self.phone == REQUEST:
                self.phone = ACTIVE if op == b'A' else VISUAL
            elif op != b'L':
                raise ValueError()
            self.seen = now
        else:
            raise ValueError()
        if op != b'L':
            self.link.note('find')


class FindChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def check(self, options):
        self.link.check(options)
        if self.link.find_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')

    @method()
    @track_errors('find')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        self.check(options)
        return self.link.find.report()

    @method()
    @track_errors('find')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.check(options)
        try:
            self.link.find.command(bytes(value))
        except (struct.error, ValueError) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'Refresh Find status') from exc
