"""One foreground W2 Link grant for three phone-selected lights or scenes."""
import struct

from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_find import elapsed, token
from w2_link_activity import track_errors

PAGES = ('smart', 'smartlight', 'smartscene')
OFF, ARMED, READY, QUEUED, SENT = range(5)
ON, RUN, REFRESH = 101, 102, 103
UNAVAILABLE, SWITCH_OFF, SWITCH_ON, NO_LEVEL = 255, 254, 253, 252
STATUS = struct.Struct('>BBIIBB')
EVENT = struct.Struct('>cII')


def require(condition):
    if not condition:
        raise ValueError('Invalid home event')


def describe(state):
    if state == UNAVAILABLE:
        return 'Unavailable'
    if state in (SWITCH_OFF, 0):
        return 'Off'
    if state in (SWITCH_ON, NO_LEVEL):
        return 'On'
    return f'On · {state}%'


class HomeSession:
    def __init__(self, link):
        self.link = link
        self.phase = self.sid = self.seq = self.op = self.slot = 0
        self.until = self.deadline = self.last = 0
        self.peer = None
        self.names = []
        self.states = ()
        self.notice = ''
        self.revision = 0

    def eligible(self):
        w = self.link.watch
        return (self.link.find.online and self.link.connected is True and self.link.home_channel
                and not self.link.gadgetbridge and w.page in PAGES
                and not (w.dimmed or w.concealed or w.ringing or w.mode_dim or self.link.find.ringing))

    def changed(self):
        self.revision += 1
        self.link.watch.dirty = True

    def end(self, reason='Ended'):
        if self.phase == SENT and self.op != REFRESH:
            reason = 'Result unknown'
            self.link.activity.issues['smart'] = reason
        self.phase = self.sid = self.seq = self.op = self.slot = 0
        self.peer = None
        self.names.clear()
        self.states = ()
        self.notice = reason
        self.changed()

    def arm(self):
        if self.phase or not self.eligible() or self.link.watch.page != 'smart':
            return
        self.peer = self.link.allowed
        self.sid = token()
        self.phase = ARMED
        self.until = elapsed()+90
        self.notice = ''
        self.changed()

    def tick(self):
        if not self.phase:
            return
        now = elapsed()
        if not self.eligible() or self.peer != self.link.allowed:
            self.end('Link closed')
        elif now >= self.until:
            self.end('Session expired')
        elif self.phase in (QUEUED, SENT) and now >= self.deadline:
            self.end('Timed out')
        elif self.phase == READY and now >= self.deadline:
            self.end('Phone offline')

    def request(self, index, op, revision):
        self.tick()
        if self.phase != READY or self.revision != revision or not 0 <= index < len(self.states):
            return
        state = self.states[index]
        scene = self.names[index][1]
        if op != REFRESH:
            if state == UNAVAILABLE or scene != (op == RUN) or not 0 <= op <= RUN:
                return
            if state in (SWITCH_ON, SWITCH_OFF, NO_LEVEL) and 0 < op <= 100:
                return
            if elapsed()-self.last >= 45:
                self.notice = 'Refresh first'
                self.changed()
                return
        self.seq += 1
        self.op, self.slot = op, index
        self.phase = QUEUED
        self.deadline = elapsed()+5
        self.notice = 'Waiting for phone'
        self.changed()

    def status(self):
        self.tick()
        if self.phase == READY:
            self.deadline = elapsed()+9
        packet = STATUS.pack(1, self.phase, self.sid, self.seq, self.slot, self.op)
        if self.phase == QUEUED:
            # The command appears on exactly one read. Lost acknowledgements
            # never trigger a replay, even when the phone polls a second time.
            self.phase = SENT
            self.deadline = elapsed()+16
            self.notice = 'Reading…' if self.op == REFRESH else 'Sent · checking'
            self.changed()
        return packet

    def event(self, data):
        self.tick()
        require(self.phase and EVENT.size <= len(data) <= 20)
        kind, sid, seq = EVENT.unpack_from(data)
        require(sid == self.sid and seq == self.seq)
        payload = data[EVENT.size:]
        if kind == b'X':
            require(not payload)
            self.end('Phone ended')
            return
        if kind == b'N':
            require(self.phase == ARMED and len(self.names) < 3 and len(payload) >= 2 and payload[0] <= 1)
            label = payload[1:].decode()
            require(label.isprintable() and label.strip() == label and label and
                    label.casefold() not in (name.casefold() for name, _ in self.names))
            self.names.append((label, bool(payload[0])))
            return
        if kind == b'R':
            require(self.phase == SENT and self.names and len(payload) == len(self.names)+1)
            outcome, readings = payload[0], payload[1:]
            require(outcome in (0, 1, 2))
        else:
            require(kind == b'O' and self.phase == ARMED and self.names and len(payload) == len(self.names))
            outcome, readings = 0, payload
        for (_, scene), value in zip(self.names, readings):
            require(value == UNAVAILABLE or (value == RUN if scene else
                    value <= 100 or value in (NO_LEVEL, SWITCH_ON, SWITCH_OFF)))
        if kind == b'O':
            self.until = elapsed()+300
        if outcome:
            self.notice = 'Not applied' if outcome == 1 else 'Result unknown'
        elif self.op in (0, ON) and kind == b'R' and (readings[self.slot] in (0, SWITCH_OFF)) != (self.op == 0):
            self.notice = 'Check state'
        elif self.op == RUN:
            self.notice = 'Scene accepted'
        elif self.op not in (REFRESH, ON, 0) and abs(readings[self.slot]-self.op) > 1:
            self.notice = 'Check level'
        else:
            self.notice = 'Updated'
        if kind == b'R' and readings[self.slot] == UNAVAILABLE and self.op != REFRESH and outcome == 0:
            self.notice = 'Check state'
        self.phase, self.states = READY, tuple(readings)
        self.last = elapsed()
        self.deadline = self.last+9
        self.changed()


class HomeChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def session(self, options):
        self.link.check(options)
        if self.link.home_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')
        return self.link.home

    @method()
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        return self.session(options).status()

    @method()
    @track_errors('smart')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        try:
            home = self.session(options)
            home.event(bytes(value))
            if value[:1] in (b'O', b'R'):
                self.link.note('smart', 'Favorites' if value[:1] == b'O' else 'Readback')
                if home.notice not in ('Updated', 'Scene accepted'):
                    self.link.activity.issues['smart'] = home.notice
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'Check home session') from exc
