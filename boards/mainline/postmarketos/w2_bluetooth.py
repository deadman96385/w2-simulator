"""On-demand BlueZ management. Only Companion can grant phone access."""
import asyncio
from dataclasses import dataclass
import time

from dbus_next import BusType, Message, MessageType, Variant
from dbus_next.aio import MessageBus

from w2_bike import ADAPTER, CSC, DBUS, DEVICE, unwrap
from w2_bt_power import ready
from w2_csc import ADDRESS

AGENT = '/w2/accessory'
MANAGER = 'org.bluez.AgentManager1'
PAGES = ('btdevices', 'btdevice', 'btoptions', 'btconfirm')
RESULT = {'Connect': 'Connected', 'Disconnect': 'Disconnected', 'Pair': 'Paired',
          'Trust': 'Service trust on', 'Untrust': 'Service trust off',
          'Forget': 'Forgotten', 'Revoke': 'Phone access removed'}


@dataclass(frozen=True)
class Peer:
    path: str
    address: str
    name: str
    role: str
    connected: bool
    paired: bool
    bonded: bool | None
    trusted: bool
    blocked: bool

    def matches(self, action):
        return {'Connect': self.connected, 'Disconnect': not self.connected,
                'Pair': self.paired, 'Trust': self.trusted,
                'Untrust': not self.trusted}.get(action, False)


def devices(objects, adapter):
    for path, obj in objects.items():
        props = unwrap(obj.get(DEVICE, {}))
        addr = props.get('Address', '').upper()
        if (props.get('Adapter') != adapter or not ADDRESS.fullmatch(addr)
                or path != adapter + '/dev_' + addr.replace(':', '_')):
            continue
        role = 'Accessory'
        if CSC in props.get('UUIDs', ()):
            role = 'Bike sensor'
        elif (props.get('Icon') == 'phone' or props.get('Class', 0) & 0x1f00 == 0x200
              or props.get('Appearance', 0) >> 6 == 1):
            role = 'Phone'
        raw = props.get('Alias') or props.get('Name') or role
        name = ''.join(c for c in raw if c.isprintable()).strip()[:48]
        if name.upper().replace('-', ':') == addr:
            name = role
        yield Peer(path, addr, name or role, role, props.get('Connected', False),
                   props.get('Paired', False), props.get('Bonded'),
                   props.get('Trusted', False), props.get('Blocked', False))


class Unavailable(Exception):
    pass


class Bluetooth:
    def __init__(self, watch):
        self.watch = watch
        self.peers = {}
        self.selection = self.owner = self.adapter = None
        self.task = self.pending = self.code = None
        self.stopping = False
        self.message = self.action = self.retry = ''
        self.next_read = 0

    @property
    def selected(self):
        return self.peers.get(self.selection)

    def protected(self, peer):
        w = self.watch
        if w.bike.task and w.bike.selected and w.bike.selected.path == peer.path:
            return 'In use by Bike'
        if peer.path == w.link.pending_device:
            return 'Phone approval pending'
        return ''

    def answer(self, accept):
        if self.pending:
            bus, msg = self.pending
            self.pending = self.code = None
            if bus.connected:
                bus.send(Message.new_method_return(msg) if accept and self.visible()
                         else Message.new_error(msg, 'org.bluez.Error.Rejected', 'Declined'))
            self.watch.dirty = True

    def visible(self):
        w = self.watch
        return w.page == 'btdevice' and not w.dimmed and not w.concealed

    def agent(self, bus, msg):
        # Only answer our initiating bus's BlueZ owner for the selected device.
        if msg.message_type != MessageType.METHOD_CALL or msg.path != AGENT:
            return
        if (msg.sender == self.owner and msg.interface == 'org.bluez.Agent1'
                and self.action == 'Pair' and not self.stopping and self.visible()):
            if msg.member in ('Cancel', 'Release'):
                self.answer(False)
                self.code = None
                self.watch.dirty = True
                return Message.new_method_return(msg)
            if not self.pending and msg.body[:1] == [self.selection]:
                if (msg.member, msg.signature) in (('RequestConfirmation', 'ou'), ('RequestAuthorization', 'o')):
                    self.code = f'{msg.body[1]:06}' if len(msg.body) == 2 else ''
                    self.pending = bus, msg
                    self.watch.dirty = True
                    return True
                if (msg.member, msg.signature) == ('DisplayPasskey', 'ouq'):
                    self.code = f'{msg.body[1]:06}'
                    self.watch.dirty = True
                    return Message.new_method_return(msg)
        return Message.new_error(msg, 'org.bluez.Error.Rejected', 'Not authorized')

    def cancel(self):
        self.answer(False)
        self.code = None
        if self.task and not self.stopping:
            self.stopping = True
            self.task.cancel()

    def tick(self):
        w = self.watch
        if w.page not in PAGES or w.dimmed or w.concealed:
            if self.action == 'Pair':
                self.cancel()
            return
        if w.page in PAGES[:2] and not self.task and time.monotonic() >= self.next_read:
            self.start('Read')

    def start(self, action):
        w = self.watch
        if self.action == 'Read' and action != 'Read':
            self.cancel()
            self.task = None
        if (self.task or 'control' in w.jobs or not w.registry.supports('bluetooth')
                or w.dimmed or w.concealed or w.page not in PAGES[:2]):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if action != 'Read':
            self.message = self.retry = ''
        self.action = action
        self.stopping = False
        self.origin = w.page_generation
        self.task = loop.create_task(self.run(action))
        self.task.add_done_callback(self.finished)
        w.dirty = True

    def finished(self, task):
        if task != self.task:
            if not task.cancelled():
                task.exception()
            return
        action = self.action
        self.task = self.code = self.pending = None
        self.action = ''
        self.stopping = False
        self.next_read = time.monotonic() + 3
        if self.origin != self.watch.page_generation:
            if not task.cancelled():
                task.exception()
            self.next_read = 0
            if self.watch.page not in PAGES:
                self.peers.clear()
            self.watch.dirty = True
            return
        if task.cancelled():
            self.next_read = 0
            if action != 'Read':
                self.message = 'Cancelled · check state'
        elif error := task.exception():
            if action == 'Read':
                self.peers.clear()
            else:
                self.next_read = 0
            self.message = str(error) if isinstance(error, Unavailable) else 'Bluetooth unavailable'
            self.retry = action
        elif action == 'Read':
            if self.message in ('Connected', 'Disconnected', 'Paired') or self.retry == 'Read':
                self.retry = self.message = ''
        elif action == 'Scan':
            self.message = 'No devices found' if not self.peers else ''
        else:
            self.message = RESULT[action]
            if action == 'Forget' and self.visible() and self.selection:
                self.watch.back()
                self.message = RESULT[action]
        self.watch.dirty = True

    async def run(self, action):
        bus = MessageBus(bus_type=BusType.SYSTEM)
        owner = 'org.bluez'
        w = self.watch
        previous = self.selected

        async def call(path, iface, member, signature='', body=None, timeout=6):
            nonlocal owner
            msg = Message(destination=owner, path=path, interface=iface,
                          member=member, signature=signature, body=body or [])
            reply = await asyncio.wait_for(bus.call(msg), timeout)
            if reply.message_type == MessageType.ERROR:
                raise Unavailable({'Pair': 'Pairing failed', 'StartDiscovery': 'Scan failed',
                                   'Connect': 'Connect failed', 'Disconnect': 'Disconnect failed',
                                   'RemoveDevice': 'Forget failed', 'Set': 'Permission denied'
                                   }.get(member, 'Bluetooth unavailable'))
            if member == 'GetManagedObjects':
                owner = reply.sender
                return reply.body[0]

        async def refresh():
            objects = await call('/', DBUS+'.ObjectManager', 'GetManagedObjects')
            adapter = next((p for p, obj in objects.items()
                            if ADAPTER in obj and ready(obj[ADAPTER])), None)
            if not adapter:
                self.peers.clear()
                raise Unavailable('Check radio power')
            if self.selection and (self.owner, self.adapter) != (owner, adapter):
                self.peers.clear()
                raise Unavailable('Select device again')
            self.owner, self.adapter = owner, adapter
            self.peers = {d.path: d for d in sorted(devices(objects, adapter), key=lambda d: d.address)}
            return self.selected

        async def cleanup(path, iface, member):
            try:
                await call(path, iface, member, timeout=3)
            except (Unavailable, EOFError, OSError, TimeoutError):
                pass

        try:
            await asyncio.wait_for(bus.connect(), 6)
            peer = await refresh()
            if action == 'Read':
                return
            if action == 'Scan':
                await call(self.adapter, ADAPTER, 'StartDiscovery')
                try:
                    await asyncio.sleep(6)
                finally:
                    await cleanup(self.adapter, ADAPTER, 'StopDiscovery')
                await refresh()
                return
            if not peer or not previous or peer.address != previous.address:
                raise Unavailable('Select device again')
            reason = self.protected(peer)
            if reason:
                raise Unavailable(reason)
            if peer.blocked and action not in ('Forget', 'Untrust', 'Revoke', 'Disconnect'):
                raise Unavailable('Blocked by system')
            if peer.matches(action):
                return
            if action == 'Revoke':
                if w.link.allowed != peer.path:
                    raise Unavailable('Check phone access')
                w.link.lost(True)
                return
            if action in ('Trust', 'Untrust'):
                if action == 'Trust' and not peer.paired:
                    raise Unavailable('Pair first')
                await call(peer.path, DBUS+'.Properties', 'Set', 'ssv',
                           [DEVICE, 'Trusted', Variant('b', action == 'Trust')])
            elif action == 'Forget':
                await call(self.adapter, ADAPTER, 'RemoveDevice', 'o', [peer.path])
            elif action == 'Pair':
                bus.add_message_handler(lambda msg: self.agent(bus, msg))
                await call('/org/bluez', MANAGER, 'RegisterAgent', 'os', [AGENT, 'DisplayYesNo'])
                try:
                    await call(peer.path, DEVICE, 'Pair', timeout=30)
                except (asyncio.CancelledError, TimeoutError):
                    await cleanup(peer.path, DEVICE, 'CancelPairing')
                    raise
            elif action in ('Connect', 'Disconnect'):
                try:
                    await call(peer.path, DEVICE, action, timeout=18)
                except (asyncio.CancelledError, TimeoutError):
                    if action == 'Connect':
                        await cleanup(peer.path, DEVICE, 'Disconnect')
                    raise
            else:
                raise Unavailable('Unknown action')
            current = await refresh()
            if action == 'Forget' and current is None:
                w.link.consent.forget(peer.path)
                if w.link.allowed == peer.path:
                    w.link.lost(True)
                return
            if not current or not current.matches(action):
                raise Unavailable('Change unconfirmed')
            if action == 'Disconnect' and w.link.allowed == peer.path and w.link.connected:
                w.link.lost()
        except TimeoutError:
            raise Unavailable('Timed out · check state') from None
        finally:
            if action == 'Pair':
                self.answer(False)
            bus.disconnect()
