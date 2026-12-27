"""Experimental Gadgetbridge adapter. See wiki.asteroidos.org/index.php/BLE_profiles."""
from collections import deque
import re
from time import monotonic
import xml.etree.ElementTree as xml

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import ServiceInterface, dbus_property, method, PropertyAccess

from w2_notifications import display_fields, policy

READ = PropertyAccess.READ
SUFFIX = '-0000-0000-0000-00a57e401d05'
DISCOVERY = '00000000' + SUFFIX
ALERTS = '00009071' + SUFFIX
UPDATE = '00009001' + SUFFIX
BATTERY = '0000180f-0000-1000-8000-00805f9b34fb'
LEVEL = '00002a19-0000-1000-8000-00805f9b34fb'


def notification(payload):
    if not 1 <= len(payload) <= 512:
        raise ValueError('Expected one XML message')
    data = bytes(payload).decode('utf-8')
    if '<!' in data or '\x00' in data:
        raise ValueError('Unsupported markup')
    # Gadgetbridge's AsteroidOSNotification concatenates unescaped text.
    # Preserve XML entities from other senders as well as literal ampersands.
    data = re.sub(r'&(?!(?:amp|lt|gt|apos|quot|#[0-9]+|#x[0-9A-Fa-f]+);)', '&amp;', data)
    root = xml.fromstring(data)
    children = {c.tag: c.text or '' for c in root}
    if (root.tag not in ('insert', 'removed') or len(root) != len(children)
            or any(len(c) for c in root) or root.attrib):
        raise ValueError('Unknown notification structure')
    key = children.get('id', '')
    # Call and Find IDs are signed Java String.hashCode() results. Keep
    # them distinct from positive IDs supplied by unsigned producers.
    if not re.fullmatch(r'(?:[0-9]{1,10}|-[1-9][0-9]{0,9})', key) or not -0x80000000 <= int(key) <= 0xffffffff:
        raise ValueError('Missing or invalid ID')
    return int(key), children if root.tag == 'insert' else None


class Characteristic(ServiceInterface):
    def __init__(self, link, path, uuid, flags):
        super().__init__('org.bluez.GattCharacteristic1')
        self.link, self.path, self.uuid, self.flags = link, path, uuid, flags

    @dbus_property(access=READ)
    def UUID(self) -> 's':
        return self.uuid

    @dbus_property(access=READ)
    def Service(self) -> 'o':
        return self.path

    @dbus_property(access=READ)
    def Flags(self) -> 'as':
        return self.flags


class AlertChannel(Characteristic):
    def __init__(self, link, path):
        super().__init__(link, path, UPDATE, ['write', 'encrypt-authenticated-write'])
        # Instance identity isolates a newly advertised service from earlier sessions.
        self.session = object()
        self.received = deque(maxlen=12)

    @method()
    @track_errors('messages')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):
        self.link.check(options)
        self.link.require('messages')
        now = monotonic()
        if len(self.received) == self.received.maxlen and now - self.received[0] < 1:
            self.link.fail('Too many messages')
            raise DBusError('org.bluez.Error.NotPermitted', 'Too many messages')
        self.received.append(now)
        try:
            key, fields = notification(value)
        except (ValueError, xml.ParseError) as exc:
            self.link.fail('Over 512 bytes' if len(value) > 512 else 'Unreadable alert')
            raise DBusError('org.bluez.Error.InvalidArguments', 'Over 512 bytes' if len(value) > 512 else 'Unreadable alert') from exc
        w = self.link.watch
        source = ('asteroid', self.session, self.link.allowed, key)
        old = next((n for n in w.inbox.current() if n.source == source), None)
        ident = old.id if old else 0
        if fields is None:
            if ident and (getattr(w, 'opts', {}).get('phone_clears', True)
                          or old is getattr(self.link.find, 'notice', None)):
                w.inbox.close(ident, 3, source)
        else:
            name = fields.get('an') or 'Phone'
            ring = fields.get('vb') == 'ringtone'
            repeat = ring and self.link.gadgetbridge and self.link.find.armed
            content = display_fields('Phone · ' + name, fields.get('su') or name, fields.get('bo', ''))
            # Replays must not buzz, reopen a dismissed item or reset unread.
            # A live Find ringtone is a separate one-shot control.
            mode = policy(w, 'M')
            if mode == 'Off' and not repeat:
                return
            if (old and (old.offline or not ring) and
                    content == (old.app, old.title, old.body)):
                old.offline = False
            else:
                w.inbox.post(*content, replaces=ident, source=source,
                             silent=repeat or mode == 'Quiet' or fields.get('vb') == 'none')
                if repeat:
                    self.link.find.start_watch(w.inbox.items[0])
        self.link.find.tick()
        self.link.note('messages', 'Received')
        w.dirty = True


class BatteryLevel(Characteristic):
    def __init__(self, link, path):
        super().__init__(link, path, LEVEL, ['read', 'notify', 'encrypt-authenticated-read'])
        self.enabled = False
        self.last = b''

    def sample(self):
        raw = self.link.watch.power[0]
        if str(raw).isascii() and str(raw).isdigit() and 0 <= int(raw) <= 100:
            return bytes([int(raw)])
        return b''

    @dbus_property(access=READ)
    def Value(self) -> 'ay':
        return self.last

    @method()
    @track_errors('charge')
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        self.link.check(options)
        self.link.require('charge')
        value = self.sample()
        if not value:
            self.last = b''
            self.link.fail('No battery sample')
            raise DBusError('org.bluez.Error.Failed', 'No battery sample')
        self.link.note('charge', 'Read')
        return value

    @method()
    def StartNotify(self):
        if not self.link.active or not self.link.allowed or self.link.connected is False:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Confirm phone first')
        self.link.require('charge')
        self.enabled = True
        self.link.watch.dirty = True
        self.update()

    @method()
    def StopNotify(self):
        self.enabled = False
        self.last = b''
        self.link.watch.dirty = True

    def update(self):
        if (self.enabled and self.link.active and self.link.allowed and self.link.connected is not False
                and self.link.enabled('charge')):
            value = self.sample()
            if not value:
                # A failed explicit read can precede the polling tick. Invalidate
                # the cached value even when that error is already visible.
                self.last = b''
                if self.link.activity.issues.get('charge') != 'No battery sample':
                    self.link.activity.issues['charge'] = 'No battery sample'
                    self.link.watch.dirty = True
                return
            if value != self.last:
                self.last = value
                self.emit_properties_changed({'Value': value})
                self.link.note('charge', 'Emitted')
