"""Match an explicit phone occurrence to a watch rule. Never edit the rule."""
from collections import OrderedDict, deque
from hashlib import blake2s
import re
import time

from dbus_next import DBusError
from dbus_next.service import method
from w2_asteroid import Characteristic
from w2_link_activity import track_errors
from w2_schedule import GRACE, next_event

from w2_notifications import KINDS, policy


def occurrence_code(row, stamp):
    data = (row['rule_id'] + ' ' + stamp).encode()
    return blake2s(data, digest_size=6).hexdigest()


def local_match(watch, code, wall):
    for row in getattr(watch, 'rules', ()):
        for stamp in (*row['seen'], row['fired']):
            if stamp and code == occurrence_code(row, stamp):
                return True
        if row['repeat'] == 'Off':
            continue
        # The tick may still be queued. Include the just-due civil minute
        # and the next preview, even during a snooze or DST jump.
        rule = dict(row, snooze_at=0)
        for start in (wall - GRACE, wall):
            due = next_event(rule, start, watch.clock_zone)
            if not due:
                break
            if code == occurrence_code(row, due[1]):
                return True
            if due[0] >= wall:
                break
    return False


def parse_frame(value):
    if not 14 <= len(value) <= 256:
        raise ValueError
    header, sep, text = bytes(value).decode().partition('\n')
    if not re.fullmatch('[+?-][MCR][0-9a-f]{12}', header):
        raise ValueError
    title, _, body = text.partition('\n')
    if header[0] == '+':
        if not title.strip() or '\x00' in text:
            raise ValueError
    elif sep:
        raise ValueError
    return header[0], header[1:], title, body


class Mirrors(Characteristic):
    """Per-approval retry history. No phone text or local alarm state in replies."""
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                            'encrypt-authenticated-write'])
        self.received = deque(maxlen=12)
        self.ids = OrderedDict()
        self.reset()

    def reset(self, forget=False):
        self.grant = None
        self.dismissed = set()
        self.query = ''
        if forget:
            self.ids.clear()
            self.received.clear()

    def check(self, options):
        if self is not self.link.mirror_channel:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Session ended')
        self.link.check(options)
        self.link.require('messages')

    @method()
    @track_errors('messages')
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        self.check(options)
        if not self.query:
            return b'-'
        state = 'D' if self.grant and self.query in self.dismissed else 'K'
        return (state + self.query).encode()

    @method()
    @track_errors('messages')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):
        self.check(options)
        now = time.monotonic()
        if len(self.received) == self.received.maxlen and now - self.received[0] < 1:
            raise DBusError('org.bluez.Error.NotPermitted', 'Too many messages')
        self.received.append(now)
        self.query = ''
        try:
            op, key, title, body = parse_frame(value)
        except ValueError as exc:
            raise DBusError('org.bluez.Error.InvalidArguments', 'Unreadable alert') from exc
        link = self.link
        w = link.watch
        source = ('w2link', link.message_session, link.allowed)
        w.inbox.expire(now)
        old = next((n for n in w.inbox.current() if n.source == source and n.mirror == key), None)
        if op == '?':
            self.query = key
        elif op == '-':
            if old and w.opts.get('phone_clears', True):
                w.inbox.close(old.id, 3, source)
        elif old:
            old.offline = False
        elif key not in self.ids:
            kind = key[0]
            mode = policy(w, kind)
            if mode != 'Off':
                if len(self.ids) >= 64:
                    expired, _ = self.ids.popitem(last=False)
                    self.dismissed.discard(expired)
                self.ids[key] = None
                if kind == 'M' or not local_match(w, key[1:], time.time()):
                    name = 'Phone' if kind == 'M' else 'Phone · ' + KINDS[kind]
                    ident = w.inbox.post(name, title, body, silent=mode == 'Quiet', source=source)
                    self.ids[key] = ident
                    item = w.inbox.items[0]
                    item.mirror = key
                    if self.grant:
                        grant = self.grant

                        def cleared():
                            if self.grant is grant and self.ids.get(key) == ident:
                                self.dismissed.add(key)
                        item.on_dismiss = cleared
        link.note('messages', 'Received')
        w.dirty = True
