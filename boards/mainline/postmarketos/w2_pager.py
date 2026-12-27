"""Opt-in, foreground two-button HID over GATT peripheral."""
import asyncio
import socket
import time

from dbus_next import BusType, DBusError, Message, MessageType
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, dbus_property, method

from w2_asteroid import BATTERY, READ, Characteristic, BatteryLevel
from w2_bluetooth import devices
from w2_find import elapsed


def uuid(code):
    return '0000'+code+'-0000-1000-8000-00805f9b34fb'


HID = uuid('1812')
PAGES = ('pager', 'pairing', 'linkbonds', 'linkreview')
# Application Keyboard, report 1. Two variable bits for Page Up and Page Down.
# The GATT Report Reference carries the ID. There is no free-form key array.
MAP = bytes.fromhex('05 01 09 06 a1 01 85 01 05 07 09 4b 09 4e 15 00 25 01 '
                    '75 01 95 02 81 02 95 06 81 03 c0')
PRESS = {'Previous': b'\x01', 'Next': b'\x02'}
UP = b'\x00'


def require(ok):
    if not ok:
        raise DBusError('org.bluez.Error.NotAuthorized', 'Page control unavailable')


class PageBus(MessageBus):
    """Keep the BlueZ socket endpoint alive only until D-Bus sends its fd."""
    def __init__(self, pager):
        super().__init__(bus_type=BusType.SYSTEM, negotiate_unix_fd=True)
        self.pager = pager

    def send(self, msg):
        other = self.pager.pending
        if other is None or other.fileno() not in msg.unix_fds:
            return super().send(msg)
        self.pager.pending = None
        try:
            future = super().send(msg)
        except Exception:
            other.close()
            raise
        future.add_done_callback(lambda _: other.close())
        return future


class Field(Characteristic):
    def __init__(self, pager, path, code, data):
        flags = ['read', 'encrypt-authenticated-read']
        super().__init__(pager.link, path, uuid(code), flags)
        self.pager, self.data = pager, data

    @method()
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        return self.pager.read(self.data, options)


class Reference(ServiceInterface):
    def __init__(self, pager, path):
        super().__init__('org.bluez.GattDescriptor1')
        self.pager, self.path = pager, path

    @dbus_property(access=READ)
    def UUID(self) -> 's':
        return uuid('2908')

    @dbus_property(access=READ)
    def Characteristic(self) -> 'o':
        return self.path

    @dbus_property(access=READ)
    def Flags(self) -> 'as':
        return ['read', 'encrypt-authenticated-read']

    @method()
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        return self.pager.read(b'\x01\x01', options)


class Control(Characteristic):
    def __init__(self, pager, path):
        super().__init__(pager.link, path, uuid('2a4c'), ['write-without-response', 'encrypt-authenticated-write'])
        self.pager = pager

    @method()
    def WriteValue(self, value: 'ay', options: 'a{sv}'):
        self.link.check(options)
        require(self.link.pager is self.pager and value in (b'\x00', b'\x01'))
        if value == b'\x00':
            self.pager.finish('Host suspended')


class Input(Field):
    def __init__(self, pager, path):
        super().__init__(pager, path, '2a4d', UP)
        self.flags += ['notify', 'encrypt-authenticated-notify']

    @dbus_property(access=READ)
    def NotifyAcquired(self) -> 'b':
        return self.pager.sock is not None

    @method()
    def AcquireNotify(self, options: 'a{sv}') -> 'hq':
        return self.pager.acquire(options)

    @method()
    def StartNotify(self):
        # Shared notifications have no target identity. Never broadcast input.
        raise DBusError('org.bluez.Error.NotSupported', 'Use a per-device channel')

    @method()
    def StopNotify(self):
        pass


class Pager:
    def __init__(self, link):
        self.link = link
        self.sock = self.pending = self.task = self.loop = None
        self.peer = self.target = None
        self.until = elapsed()+120
        self.closing = self.armed = False
        self.last = -1
        self.note = ''
        self.revision = 0

    def export(self, root, service):
        bus = self.link.bus
        path = root+'/service1'
        bus.export(path, service(HID))
        bus.export(path+'/char0', Field(self, path, '2a4a', b'\x11\x01\x00\x02'))
        bus.export(path+'/char1', Field(self, path, '2a4b', MAP))
        bus.export(path+'/char2', Control(self, path))
        self.input = Input(self, path)
        bus.export(path+'/char3', self.input)
        bus.export(path+'/char3/desc0', Reference(self, path+'/char3'))
        info = root+'/service2'
        bus.export(info, service(uuid('180a')))
        # Experimental board, no assigned company/product number.
        bus.export(info+'/char0', Field(self, info, '2a50', b'\x01\x00\x00\x00\x00\x01\x00'))
        battery = root+'/service3'
        bus.export(battery, service(BATTERY))
        self.link.battery = BatteryLevel(self.link, battery)
        bus.export(battery+'/char0', self.link.battery)

    def device(self, options):
        c = self.link
        dev = options.get('device')
        require(c.pager is self and c.active and c.adapter and dev
                and dev.value.startswith(c.adapter+'/dev_')
                and (not c.allowed or c.allowed == dev.value)
                and ('link' not in options or options['link'].value == 'LE'))
        return dev.value

    def read(self, data, options):
        self.device(options)
        offset = options['offset'].value if 'offset' in options else 0
        if not 0 <= offset <= len(data):
            raise DBusError('org.bluez.Error.InvalidOffset', 'Invalid offset')
        return data[offset:]

    def acquire(self, options):
        dev = self.device(options)
        mtu = options.get('mtu')
        require(not self.sock and not self.pending and mtu and 23 <= mtu.value <= 517
                and not ('offset' in options and options['offset'].value))
        self.loop = asyncio.get_running_loop()
        self.sock, self.pending = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.sock.setblocking(False)
        self.peer = dev
        self.loop.add_reader(self.sock, self.hangup)
        self.change()
        return [self.pending.fileno(), mtu.value]

    def hangup(self):
        if self.sock:
            self.finish('Disconnected' if self.closing else 'Link lost')

    def change(self):
        self.revision += 1
        self.link.watch.dirty = True

    def close(self):
        if self.sock:
            if not self.loop.is_closed():
                self.loop.remove_reader(self.sock)
            self.sock.close()
        if self.pending:
            self.pending.close()
        if self.task and not self.task.done() and self.task is not asyncio.current_task():
            self.task.cancel()
        self.sock = self.pending = self.task = self.target = None
        self.armed = False
        self.change()

    def finish(self, result):
        if self.link.pager is self:
            self.link.stop()
            self.link.pager_result = result

    def visible(self):
        c = self.link
        w = c.watch
        return (c.pager is self and not w.dimmed and not w.concealed and not w.ringing
                and not c.find.ringing and not w.cover_due() and w.page in PAGES
                and elapsed() < self.until)

    def tick(self):
        if not self.visible():
            self.finish('Session ended')
        elif self.peer and self.link.allowed and self.peer != self.link.allowed:
            self.finish('Target changed')

    def ready(self):
        c = self.link
        return (self.visible() and c.active and c.watch.page == 'pager' and c.allowed
                and c.connected is not False and not c.pending and self.sock
                and self.peer == c.allowed and not c.switch.busy)

    def action(self, name):
        if self.closing or not self.visible() or self.link.watch.page != 'pager':
            return
        if name == 'Disconnect':
            if not self.link.allowed:
                self.finish('Stopped')
                return
            self.closing = True
            if self.task:
                self.task.cancel()
            self.armed = False
        elif self.task or not self.ready() or self.link.watch.inbox.banner_until > time.monotonic():
            return
        elif name in PRESS:
            if not self.armed or elapsed()-self.last < .3:
                return
        elif name not in ('Check', 'Allow') or self.armed or (name == 'Allow' and not self.target):
            return
        self.task = asyncio.create_task(self.perform(name))
        self.change()

    async def perform(self, name):
        c = self.link
        peer, bus, owner = c.allowed, c.bus, c.owner
        task = asyncio.current_task()
        try:
            if name == 'Disconnect':
                msg = Message(destination=owner, path=peer, interface='org.bluez.Device1', member='Disconnect')
                reply = await asyncio.wait_for(bus.call(msg), 4)
                ok = reply.message_type == MessageType.METHOD_RETURN and reply.sender == owner
                self.finish('Disconnected' if ok else 'Check Bluetooth')
                return
            # Revalidate the bond, target identity and input subscription for each tap.
            msg = Message(destination=owner, path='/', interface='org.freedesktop.DBus.ObjectManager',
                          member='GetManagedObjects')
            reply = await asyncio.wait_for(bus.call(msg), .8 if name in PRESS else 4)
            if self.task is not task or not self.ready() or c.bus is not bus or c.allowed != peer:
                return
            if reply.message_type != MessageType.METHOD_RETURN or reply.sender != owner:
                raise ValueError
            current = next((d for d in devices(reply.body[0], c.adapter) if d.path == peer
                            and d.connected and d.paired and d.bonded and not d.blocked), None)
            if not current or self.target and current != self.target:
                self.finish('Target changed')
                return
            self.target = current
            c.connected = True
            if name == 'Allow':
                self.armed = True
                self.until = elapsed()+300
                self.note = 'Page controls on'
            elif name in PRESS and self.armed:
                if c.watch.inbox.banner_until > time.monotonic():
                    return
                self.last = elapsed()
                try:
                    self.sock.sendall(PRESS[name])
                finally:
                    self.sock.sendall(UP)
                self.note = name+' sent'
        except (asyncio.TimeoutError, OSError, EOFError, ValueError, IndexError):
            if self.task is task:
                self.finish('Result unknown' if name in PRESS else 'Check Bluetooth')
        finally:
            if self.task is task:
                self.task = None
                self.change()
