"""On-demand BlueZ central. One sensor session, independent of the phone service."""
import asyncio
from w2_bt_power import ready
from dataclasses import dataclass
import time

from dbus_next import BusType, Message, MessageType, Variant
from dbus_next.aio import MessageBus

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_csc import ADDRESS, DEFAULT_MM, Stream, profiles, update_profile

ADAPTER = 'org.bluez.Adapter1'
DEVICE = 'org.bluez.Device1'
SERVICE = 'org.bluez.GattService1'
CHAR = 'org.bluez.GattCharacteristic1'
BATTERY = 'org.bluez.Battery1'
CSC = '00001816-0000-1000-8000-00805f9b34fb'
MEASUREMENT = '00002a5b-0000-1000-8000-00805f9b34fb'
DBUS = 'org.freedesktop.DBus'
STORAGE_ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError)


def clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def unwrap(props):
    return {k: v.value for k, v in props.items()}


@dataclass
class Sensor:
    address: str
    name: str
    path: str = ''
    rssi: int | None = None
    battery: int | None = None
    paired: bool | None = None
    connected: bool = False


def candidates(objects, adapter):
    for path, obj in objects.items():
        props = unwrap(obj.get(DEVICE, {}))
        addr = props.get('Address', '')
        if (props.get('Adapter') != adapter or CSC not in props.get('UUIDs', ())
                or not ADDRESS.fullmatch(addr)):
            continue
        name = props.get('Name') or props.get('Alias') or 'CSC'
        name = ''.join(c for c in name if c.isprintable()).strip()[:48] or 'CSC'
        yield Sensor(addr, name, path, props.get('RSSI'), unwrap(obj.get(BATTERY, {})).get('Percentage'),
                     props.get('Paired'), props.get('Connected', False))


def measurement(objects, device):
    for path, obj in objects.items():
        char = unwrap(obj.get(CHAR, {}))
        if char.get('UUID') != MEASUREMENT or 'notify' not in char.get('Flags', ()):
            continue
        service = unwrap(objects.get(char.get('Service'), {}).get(SERVICE, {}))
        if service.get('Device') == device and service.get('UUID') == CSC:
            return path


class Bike:
    def __init__(self, watch, simulated=False):
        self.watch = watch
        self.simulated = simulated
        self.selected = self.task = self.stream = None
        self.stopping = False
        self.found = {}
        self.status = 'Choose a sensor'
        self.saved = {}
        self.warning = ''
        try:
            self.saved = profiles()
        except STORAGE_ERRORS:
            self.warning = 'Check sensor file'

    @property
    def mm(self):
        if self.selected and self.selected.address in self.saved:
            return self.saved[self.selected.address]['mm']
        return DEFAULT_MM

    def store(self, mm):
        item = self.selected
        try:
            self.saved = update_profile(item.address, item.name if mm else None, mm)
            self.warning = ''
            return True
        except STORAGE_ERRORS:
            self.warning = 'Could not save'
            return False

    def set_status(self, status):
        self.status = status
        self.watch.dirty = True

    def stop(self):
        if self.task and not self.stopping:
            self.stopping = True
            self.task.cancel()
            self.set_status('Stopping')

    def start(self, item=None):
        if self.task:
            return
        self.selected = item
        self.stream = None
        if not item:
            self.found = {}
        self.set_status('Connecting' if item else 'Scanning')
        self.task = asyncio.create_task(self.run(item))
        self.task.add_done_callback(self.finished)

    def finished(self, task):
        self.task = self.stream = None
        self.stopping = False
        if task.cancelled():
            self.set_status('Disconnected' if self.selected else 'Scan stopped')
        elif task.exception():
            self.set_status('Link failed' if self.selected else 'Scan failed')

    def sample(self, raw):
        if self.stream is None or self.stopping:
            return
        stamp = clock()
        delta = self.stream.receive(raw, stamp)
        run = self.watch.training
        if delta and run and run.sport == 'Cycle' and run.running:
            run.sample_bike(self.stream, raw, stamp, self.simulated)

    async def run(self, item):
        """Close our private bus on every exit, including discovery or notify timeouts."""
        bus = MessageBus(bus_type=BusType.SYSTEM)
        owner = 'org.bluez'
        owned = scanning = False
        char = adapter = None
        lost = asyncio.Event()

        async def call(path, iface, member, signature='', body=None, timeout=6):
            nonlocal owner
            reply = await asyncio.wait_for(bus.call(Message(
                destination=DBUS if iface == DBUS else owner, path=path, interface=iface,
                member=member, signature=signature, body=body or [])), timeout)
            if reply.message_type == MessageType.ERROR:
                raise RuntimeError(reply.error_name)
            if member == 'GetManagedObjects':
                owner = reply.sender
                return reply.body[0]

        async def objects():
            return await call('/', DBUS+'.ObjectManager', 'GetManagedObjects')

        async def cleanup(path, iface, member):
            try:
                await call(path, iface, member, timeout=3)
            except (RuntimeError, OSError, EOFError, TimeoutError):
                pass

        def receive(msg):
            if msg.message_type != MessageType.SIGNAL:
                return
            if msg.sender == DBUS and msg.member == 'NameOwnerChanged' and msg.body[:2] == ['org.bluez', owner]:
                lost.set()
            if msg.sender != owner or lost.is_set():
                return
            if msg.member == 'InterfacesAdded' and msg.body[0] == item.path and BATTERY in msg.body[1]:
                item.battery = unwrap(msg.body[1][BATTERY]).get('Percentage')
            if msg.member == 'InterfacesRemoved' and msg.body[0] in (item.path, char):
                if DEVICE in msg.body[1] or CHAR in msg.body[1]:
                    lost.set()
                if BATTERY in msg.body[1]:
                    item.battery = None
            if msg.interface != DBUS+'.Properties' or msg.member != 'PropertiesChanged':
                return
            iface, changes, invalid = msg.body
            fields = unwrap(changes)
            if msg.path == char and iface == CHAR and 'Value' in fields:
                self.sample(fields['Value'])
            elif msg.path == item.path and iface == DEVICE:
                if fields.get('Connected') is False or fields.get('ServicesResolved') is False:
                    lost.set()
                item.paired = fields.get('Paired', item.paired)
                item.rssi = fields.get('RSSI', item.rssi)
            elif msg.path == item.path and iface == BATTERY:
                item.battery = None if 'Percentage' in invalid else fields.get('Percentage', item.battery)

        try:
            await asyncio.wait_for(bus.connect(), 6)
            tree = await objects()
            adapter = next((p for p, o in tree.items() if ready(o.get(ADAPTER, {}))), None)
            if not adapter:
                self.set_status('Enable Bluetooth')
                return
            devices = {s.address: s for s in candidates(tree, adapter)}
            if not item or item.address not in devices:
                await call(adapter, ADAPTER, 'SetDiscoveryFilter', 'a{sv}',
                           [{'Transport': Variant('s', 'le'), 'UUIDs': Variant('as', [CSC])}])
                await call(adapter, ADAPTER, 'StartDiscovery')
                scanning = True
                await asyncio.sleep(6)
                devices = {s.address: s for s in candidates(await objects(), adapter)}
                await call(adapter, ADAPTER, 'StopDiscovery')
                scanning = False
                self.found = devices
                if not item:
                    self.set_status('Select sensor' if devices else 'None found')
                    return
                if item.address not in devices:
                    self.set_status('Out of range')
                    return
            current = devices[item.address]
            if current.rssi is None:
                current.rssi = item.rssi
            self.selected = item = current
            if not item.connected:
                owned = True
                await call(item.path, DEVICE, 'Connect', timeout=18)
            bus.add_message_handler(receive)
            for rule in (f"sender='{owner}',member='PropertiesChanged',path_namespace='{item.path}'",
                         f"sender='{owner}',member='InterfacesAdded'",
                         f"sender='{owner}',member='InterfacesRemoved'",
                         "sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.bluez'"):
                await call('/org/freedesktop/DBus', DBUS, 'AddMatch', 's', ["type='signal',"+rule])
            deadline = clock()+10
            while not lost.is_set():
                tree = await objects()
                obj = tree.get(item.path, {})
                props = unwrap(obj.get(DEVICE, {}))
                if not props.get('Connected') or clock() >= deadline:
                    self.set_status('No sensor data')
                    return
                if props.get('ServicesResolved'):
                    char = measurement(tree, item.path)
                    item.battery = unwrap(obj.get(BATTERY, {})).get('Percentage', item.battery)
                    item.paired = props.get('Paired')
                    break
                await asyncio.sleep(.4)
            if not char:
                self.set_status('No CSC service')
                return
            self.stream = Stream(self.mm)
            await call(char, CHAR, 'StartNotify')
            if item.address not in self.saved or self.saved[item.address]['name'] != item.name:
                self.store(self.mm)
            self.set_status('Listening')
            # Losing the bus must not leave a phantom subscription behind.
            disconnect = asyncio.create_task(bus.wait_for_disconnect())
            dropped = asyncio.create_task(lost.wait())
            try:
                await asyncio.wait((disconnect, dropped), return_when=asyncio.FIRST_COMPLETED)
            finally:
                dropped.cancel()
                if disconnect.done() and not disconnect.cancelled():
                    disconnect.exception()
            self.set_status('Link lost')
        except (OSError, RuntimeError, EOFError, TimeoutError):
            self.set_status('Link failed' if item else 'Scan failed')
        finally:
            self.stream = None
            try:
                if bus.connected:
                    if scanning:
                        await cleanup(adapter, ADAPTER, 'StopDiscovery')
                    if char:
                        await cleanup(char, CHAR, 'StopNotify')
                    if owned and not lost.is_set():
                        await cleanup(item.path, DEVICE, 'Disconnect')
            finally:
                bus.disconnect()


def reading(value, digits=0):
    return '—' if value is None else f'{value:.{digits}f}'


class BikePages:
    def bike_tick(self):
        if not self.bike.task:
            return
        ride = self.training and self.training.sport == 'Cycle'
        setup = self.page == 'workout' and self.sport == 'Cycle'
        if not (ride and self.bike.selected) and (self.dimmed or not (self.page.startswith('bike') or setup)):
            self.bike.stop()

    def draw_bike(self, now):
        bike = self.bike
        item = bike.selected
        active = bool(bike.task)
        if not item:
            def find():
                self.scroll = 0
                bike.start()

            rows = [('gps', 'Stop scan' if active else 'Scan for CSC',
                     '' if active else 'Retry' if bike.status == 'Scan failed' else '›',
                     bike.stop if active else find)]
            choices = dict(bike.found)
            for addr, profile in bike.saved.items():
                choices.setdefault(addr, Sensor(addr, profile['name']))
            for sensor in choices.values():
                label = (sensor.name, ' · ' + sensor.address[-5:])
                state = 'Saved' if sensor.address in bike.saved else 'Found'
                rows.append(('bt', label, state, None if active else lambda s=sensor: bike.start(s)))
            self.dial_menu('Bike sensors', rows)
            if len(rows) > 1 and len(rows) < 5 and bike.status in ('None found', 'Scan failed', 'Enable Bluetooth'):
                self.text(200, 348, bike.status, 16, GOLD, width=192)
            if len(rows) == 1:
                hint = bike.warning or (bike.status if bike.status != 'Choose a sensor' else 'Speed and cadence')
                self.text(200, 209, hint, 23, BLUE, width=314)
                self.text(200, 250, 'Spin a wheel or crank to wake', 17, SOFT, width=308)
                self.text(200, 284, 'the sensor before scanning.', 17, SOFT, width=270)
            return

        def choose():
            bike.selected = None
            self.scroll = 0
            bike.set_status('Choose a sensor')

        self.header('Bike sensor')
        stamp = clock()
        speed, rpm = bike.stream.values(stamp) if bike.stream else (None, None)
        label = bike.stream.status(stamp) if bike.stream else bike.status
        self.text(200, 118, item.name, 21, BLUE, width=281)
        self.text(200, 150, ('Simulated · ' if bike.simulated else '')+label, 17,
                  MINT if speed is not None or rpm is not None else GOLD, width=315)
        for i, (value, unit) in enumerate(((reading(speed, 1), 'km/h'), (reading(rpm), 'rpm'))):
            x = 122+156*i
            self.text(x, 197, value, 36, width=144)
            self.text(x, 232, unit, 17, SOFT)
        self.pair_chip(127, 277, 135, 'Details', lambda: self.push('bikeinfo'), height=47)
        self.pair_chip(273, 277, 135, 'Stop' if active else 'Retry',
                       bike.stop if active else lambda: bike.start(item), GOLD if active else MINT, INK, 47)
        if active:
            self.text(200, 333, bike.warning or f'Wheel · {bike.mm} mm', 16, SOFT, width=231)
        else:
            self.chip(200, 333, 176, 'Choose sensor', choose, height=43, size=17)

    def draw_bikeinfo(self, now):
        self.header('Sensor info')
        bike = self.bike
        item = bike.selected
        if not item:
            return
        saved = item.address in bike.saved
        level = 'Battery —' if item.battery is None else f'Battery {item.battery}%'
        signal = 'RSSI —' if item.rssi is None else f'{item.rssi} dBm'
        bond = 'Pairing unknown' if item.paired is None else 'Paired' if item.paired else 'Unpaired'
        self.text(200, 119, item.address, 18, BLUE)
        self.text(200, 154, f'{bond} · {"Saved" if saved else "Unsaved"}', 17, SOFT)
        self.text(200, 191, f'{level} · {signal}', 20, MINT, width=343)
        last = bike.stream.last if bike.stream else None
        self.text(200, 226, bike.warning or ('Last sample · %ds ago' % (clock()-last)
                  if last is not None else 'Cycling speed / cadence'), 17, SOFT)

        def wheel():
            self.wheel_mm = bike.mm
            self.push('bikewheel')

        self.row_chip(272, 245, f'Wheel · {bike.mm} mm', wheel if saved else None, height=46)
        self.chip(200, 329, 200, 'Stop to forget' if bike.task else 'Forget…',
                  None if bike.task or not saved else lambda: self.push('bikeforget'), CARD, RED, 44, 17)

    def draw_bikewheel(self, now):
        self.header('Wheel size')
        self.text(200, 122, 'Circumference in mm', 17, SOFT)
        self.text(200, 166, str(self.wheel_mm), 36, MINT)

        def change(amount):
            self.wheel_mm = min(3500, max(500, self.wheel_mm+amount))

        for i, inc in enumerate((100, 10, 1)):
            for sign in (1, -1):
                self.chip(100+i*100, 246-sign*27, 92, f'{sign*inc:+}',
                          lambda n=sign*inc: change(n), CARD, BLUE if sign > 0 else SOFT, 46)

        def apply():
            if self.bike.store(self.wheel_mm) and self.bike.stream:
                self.bike.stream = Stream(self.wheel_mm)
            self.back()

        self.chip(200, 332, 167, 'Save', apply, MINT, INK, 45)

    def draw_bikeforget(self, now):
        self.header('Forget?')
        self.text(200, 136, 'Remove saved wheel size', 19, width=286)
        self.text(200, 172, 'and sensor from this app?', 19)
        self.text(200, 212, 'Bluetooth pairing stays intact.', 16, SOFT)

        def forget():
            if self.bike.store(None):
                self.bike.found.clear()
                self.bike.selected = None
                self.bike.set_status('Forgotten')
                self.go('bike')
            else:
                self.back()

        self.row_chip(264, 221, 'Forget', forget, RED, INK, 47)
        self.chip(200, 323, 167, 'Cancel', self.back, height=46)

