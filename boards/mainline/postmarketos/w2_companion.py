"""Opt-in W2 GATT peripheral. A confirmed phone can use the enabled sharing features."""

import asyncio
from w2_bt_power import ready
from w2_access import AppAccess, AppChannel
from w2_design import Design, DesignChannel
from w2_backup_link import BackupOut, BackupChannel
from w2_asteroid_media import MEDIA, PhoneMedia
from w2_screenshot import ScreenShare, ScreenChannel
from w2_remote_control import RemoteChannel, RemoteControl
from w2_find import Finder, FindChannel
from w2_home_link import HomeSession, HomeChannel
from w2_turns import Directions, TurnChannel
from w2_transfer import FileChannel, Receiver
from w2_phone_weather import WeatherChannel, WeatherOffer, WEATHER, PARTS
from w2_phone_time import PhoneTime, Preview, TIME_SERVICE, TIME_SET
from w2_asteroid import DISCOVERY, ALERTS, BATTERY, AlertChannel, BatteryLevel
from w2_link_activity import track_errors, Activity
from w2_link_consent import Consent
from w2_link_control import ControlChannel
from w2_mirror import Mirrors
from w2_pager import Pager, PageBus, HID
from w2_notifications import policy
from w2_phone_switch import PhoneSwitch, SwitchChannel, SERVICE_ID
from dbus_next import BusType, DBusError, Message, MessageType
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, dbus_property, method, PropertyAccess
from time import monotonic

START_LIMIT = 20
ADAPTER = 'org.bluez.Adapter1'
MANAGERS = {'org.bluez.GattManager1', 'org.bluez.LEAdvertisingManager1'}


class LinkUnavailable(Exception):
    """Short, local diagnostics safe to show on a watch face."""


ROOT = '/com/allcall/watch'
SERVICE = ROOT + '/service0'
AGENT = '/com/allcall/agent'
AD = '/com/allcall/advert'
UUID = 'be048fb0-8291-4ce2-96b5-c19ea12c4400'
CHAR = UUID[:-1] + '1'
TURN_CHAR = UUID[:-1] + '2'
FILE_CHAR = UUID[:-1] + '3'
CLOCK_CHAR = UUID[:-1] + '4'
FIND_CHAR = UUID[:-1] + '5'
REMOTE_CHAR = UUID[:-1] + '6'
SCREEN_CHAR = UUID[:-1] + '7'
DESIGN_CHAR = UUID[:-1] + '8'
APP_CHAR = UUID[:-1] + '9'
BACKUP_CHAR = UUID[:-1] + 'a'
MIRROR_CHAR = UUID[:-1] + 'b'
HOME_CHAR = UUID[:-1] + 'c'
CONTROL_CHAR = UUID[:-1] + 'd'
READ = PropertyAccess.READ


class WatchService(ServiceInterface):
    def __init__(self, uuid=UUID):
        self.uuid = uuid
        super().__init__('org.bluez.GattService1')

    @dbus_property(access=READ)
    def UUID(self) -> 's':
        return self.uuid

    @dbus_property(access=READ)
    def Primary(self) -> 'b':
        return True


class Advert(ServiceInterface):
    def __init__(self, uuid=UUID, released=None):
        self.uuid = uuid
        self.released = released
        super().__init__('org.bluez.LEAdvertisement1')

    @dbus_property(access=READ)
    def Type(self) -> 's':
        return 'peripheral'

    @dbus_property(access=READ)
    def ServiceUUIDs(self) -> 'as':
        return [HID, UUID] if self.uuid == HID else [self.uuid]

    @dbus_property(access=READ)
    def LocalName(self) -> 's':
        return 'W2 Pages' if self.uuid == HID else 'W2'

    @method()
    def Release(self):
        if self.released:
            asyncio.get_running_loop().call_soon(self.released)


class PhoneAdvert(Advert):
    """Keep the phone profile visible during short Android discovery scans."""

    # These apply only to this LE advertisement while sharing is enabled.
    # Leave adapter discovery, pairing permissions and the HID profile alone.
    @dbus_property(access=READ)
    def Discoverable(self) -> 'b':
        return True

    @dbus_property(access=READ)
    def MinInterval(self) -> 'u':
        # Gadgetbridge runs classic discovery during its LE scan. The Trek
        # received very few LE packets during those simultaneous scans.
        return 30 if self.uuid == DISCOVERY else 100

    @dbus_property(access=READ)
    def MaxInterval(self) -> 'u':
        return 40 if self.uuid == DISCOVERY else 160


class Channel(ServiceInterface):
    def __init__(self, link):
        super().__init__('org.bluez.GattCharacteristic1')
        self.link = link
        self.last = -5

    @dbus_property(access=READ)
    def UUID(self) -> 's':
        return CHAR

    @dbus_property(access=READ)
    def Service(self) -> 'o':
        return SERVICE

    @dbus_property(access=READ)
    def Flags(self) -> 'as':
        return ['read', 'write', 'encrypt-authenticated-read', 'encrypt-authenticated-write']

    def check(self, options):
        self.link.check(options)

    @method()
    @track_errors('charge')
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        self.check(options)
        self.link.require('charge')
        level = str(self.link.watch.power[0])
        if not level.isascii() or not level.isdigit() or not 0 <= int(level) <= 100:
            self.link.fail('No battery sample')
            raise DBusError('org.bluez.Error.Failed', 'No battery sample')
        self.link.note('charge', 'Read')
        return (level + '%').encode()

    @method()
    @track_errors('messages')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):
        self.check(options)
        self.link.require('messages')
        if not 1 <= len(value) <= 256 or monotonic() - self.last < 1:
            raise DBusError('org.bluez.Error.NotPermitted', 'Send 1–256 bytes once per second')
        self.link.note('messages', 'Received')
        self.last = monotonic()
        title, _, text = value.decode('utf8', 'replace').partition('\n')
        w = self.link.watch
        mode = policy(w, 'M')
        if mode != 'Off':
            w.inbox.post('Phone', title, text, silent=mode == 'Quiet',
                         source=('w2link', self.link.message_session, self.link.allowed))
        w.dirty = True


class Pairing(ServiceInterface):
    def __init__(self, link):
        super().__init__('org.bluez.Agent1')
        self.link = link

    @method()
    async def RequestConfirmation(self, device: 'o', passkey: 'u'):
        link = self.link
        if link.watch.page == 'linkswitch':
            return await link.switch.pair(device, passkey)
        if (not link.active or link.pending or link.allowed or link.watch.concealed or link.watch.cover_due()
                or not link.adapter or not device.startswith(link.adapter+'/dev_')):
            raise DBusError('org.bluez.Error.Rejected', 'Pairing unavailable')
        link.pending_device = device
        link.pending = asyncio.get_running_loop().create_future()
        link.code = f'{passkey:06d}'
        w = link.watch
        w.sleep_record = None
        w.dimmed = False
        w.brightness(w.level)
        w.last = monotonic()
        w.go('pairing')
        link.consent.prepare()
        try:
            if (await asyncio.wait_for(link.pending, 22) and link.pending_device == device
                    and w.page == 'pairing' and not w.dimmed and not w.concealed
                    and link.consent.approve(device)):
                return
        except asyncio.TimeoutError:
            pass
        finally:
            link.pending = link.pending_device = None
            link.code = ''
            link.consent.draft.clear()
            if w.page == 'pairing':
                w.go('pager' if link.pager else 'companion')
        raise DBusError('org.bluez.Error.Rejected', 'Not confirmed')

    @method()
    def Cancel(self):
        self.link.switch.answer(False)
        self.link.answer(False)

    @method()
    def Release(self):
        self.link.switch.answer(False)
        self.link.answer(False)


class Companion:
    def __init__(self, watch):
        self.watch = watch
        self.pager = None
        self.pager_result = ''
        self.find = Finder(self)
        self.control = RemoteControl(self)
        self.home = HomeSession(self)
        self.shot = ScreenShare(self)
        self.media = PhoneMedia(self)
        self.backup_out = BackupOut(self)
        self.design = Design(self)
        self.app_access = AppAccess(self)
        self.turns = Directions()
        self.weather_channels = {}
        self.weather_offer = WeatherOffer()
        self.turn_channel = self.file_channel = self.time_channel = None
        self.commands = self.home_channel = None
        self.find_channel = self.remote_channel = self.screen_channel = self.design_channel = self.app_channel = self.backup_channel = None
        self.preview = Preview()
        self.files = Receiver()
        self.bus = self.pending = self.allowed = None
        self.message_session = object()
        self.active = False
        self.status = 'Off'
        self.task = self.attempt = None
        self.gadgetbridge = getattr(watch, 'opts', {}).get('gadgetbridge', False)
        self.battery = self.alerts = None
        self.pending_device = self.connected = self.owner = None
        self.history = {}
        self.activity = Activity(self)
        self.adapter = None
        self.code = ''
        self.consent = Consent(self)
        self.setup_channel = None
        self.mirror_channel = None
        self.switch = PhoneSwitch(self)
        self.media_session = object()
        self.failure = ''

    @property
    def state(self):
        if self.pending:
            return 'Pairing'
        if not self.allowed:
            return self.status
        if self.connected is False:
            return 'Disconnected'
        if self.connected is True:
            return 'Connected'
        return 'Phone confirmed'

    def enabled(self, feature):
        if self.allowed and self.consent.session is not None and feature in self.consent.session:
            return self.consent.session[feature]
        return self.watch.opts.get('share_'+feature, True)

    def toggle_feature(self, feature):
        if self.allowed and self.connected is False and not self.enabled(feature):
            return
        self.activity.forget(feature)
        if self.allowed:
            if self.consent.session is None:
                self.consent.session = {}
            self.consent.session[feature] = not self.enabled(feature)
            self.consent.remember()
        else:
            self.watch.opts['share_'+feature] = not self.enabled(feature)
        if not self.enabled(feature):
            self.history.pop(feature, None)
            if feature == 'messages':
                if self.mirror_channel:
                    self.mirror_channel.reset()
                self.watch.inbox.disconnect_phone()
                if self.gadgetbridge:
                    self.find.dismiss()
            if feature == 'charge' and self.battery:
                self.battery.StopNotify()
        self.watch.dirty = True

    def fail(self, message):
        self.failure = message
        self.watch.dirty = True

    def require(self, feature):
        if not self.enabled(feature):
            self.fail('Charge sharing off' if feature == 'charge' else 'Messages off')
            raise DBusError('org.bluez.Error.NotPermitted', self.failure)

    def note(self, feature, kind='Exchange'):
        self.history[feature] = monotonic()
        self.activity.record(feature, kind)
        if kind != 'Emitted':
            self.connected = True
        self.failure = ''
        self.watch.dirty = True

    def clear_preview(self):
        self.preview = Preview()
        self.history.pop('time', None)
        self.watch.dirty = True

    def close_files(self):
        self.files.finish('X', 10)
        self.files = Receiver()
        self.watch.dirty = True

    def lost(self, removed=False, *, forgotten=False):
        if self.commands:
            self.commands.invalidate()
        if self.pager:
            self.pager.finish('Disconnected' if self.pager.closing else 'Link lost')
            return
        if self.mirror_channel:
            self.mirror_channel.reset(forget=removed)
        if self.switch.busy:
            if removed:
                self.switch.clear('Approval ended')
            else:
                self.switch.online = False
        self.watch.inbox.disconnect_phone()
        self.find.clear()
        self.control.end('Disconnected')
        if self.home.phase:
            self.home.end('Disconnected')
        self.media.clear()
        self.shot.clear('Disconnected')
        self.backup_out.clear('Disconnected')
        self.history.pop('backup', None)
        self.design.reset()
        self.app_access.end('Disconnected')
        self.history.pop('apps', None)
        self.history.pop('design', None)
        self.history.pop('screenshot', None)
        self.history.pop('remote', None)
        self.history.pop('smart', None)
        self.history.pop('find', None)
        self.weather_offer = WeatherOffer()
        self.history.pop('weather', None)
        self.clear_preview()
        self.media_session = object()
        if removed or self.files.state in ('R', 'H', 'A', 'V'):
            self.close_files()
        self.turns = Directions()
        self.history.pop('turns', None)
        if self.battery:
            self.battery.StopNotify()
        self.connected = False
        self.activity.disconnect()
        if removed:
            self.consent.forget(self.allowed)
            self.consent.session = None
            self.activity.reset('Device removed' if forgotten else 'Approval lost')
            self.message_session = object()
            self.allowed = None
            if self.alerts:
                self.alerts.session = object()
                self.alerts.received.clear()
            self.history.clear()
            self.fail('Phone approval lost')
        self.watch.dirty = True

    @property
    def control_stamp(self):
        return (self.attempt, self.message_session, self.active, self.status, self.gadgetbridge,
                bool(self.allowed), self.connected, self.switch.revision,
                self.pager.revision if self.pager else None)

    def unavailable(self, reason):
        self.stop()
        self.status = 'BLE unavailable'
        self.fail(reason)

    def observe(self, message):
        if (message.message_type == MessageType.METHOD_CALL and message.sender != self.owner
                and message.interface in ('org.bluez.Agent1', 'org.bluez.GattCharacteristic1', 'org.bluez.GattDescriptor1',
                                          'org.bluez.LEAdvertisement1')):
            return Message.new_error(message, 'org.bluez.Error.NotAuthorized', 'BlueZ only')
        if message.message_type != MessageType.SIGNAL:
            return
        if (message.sender == 'org.freedesktop.DBus' and message.member == 'NameOwnerChanged'
                and message.body[:2] == ['org.bluez', self.owner]):
            self.unavailable('Bluetooth restarted')
            return
        if not self.owner or message.sender != self.owner:
            return
        if (message.member == 'PropertiesChanged' and message.path == self.adapter
                and message.body[0] == ADAPTER):
            changed, invalid = message.body[1:]
            if 'Powered' in invalid or 'PowerState' in invalid:
                self.unavailable('Check Bluetooth')
            elif 'Powered' in changed and not changed['Powered'].value:
                self.unavailable('Bluetooth is off')
            elif 'PowerState' in changed and changed['PowerState'].value != 'on':
                self.unavailable('Check Bluetooth')
            return
        if (message.member == 'InterfacesRemoved' and message.body[0] == self.adapter
                and (MANAGERS | {ADAPTER}).intersection(message.body[1])):
            self.unavailable('Adapter removed')
            return
        device = self.allowed or self.pending_device or (self.pager and self.pager.peer)
        if (message.member == 'InterfacesRemoved' and message.interface == 'org.freedesktop.DBus.ObjectManager'
                and 'org.bluez.Device1' in message.body[1]):
            path = message.body[0]
            self.consent.forget(path)
            self.switch.drop(path)
            self.consent.invalidate(path)
            if path == device:
                self.pending_device = None
                self.answer(False)
                self.lost(True, forgotten=True)
        elif (message.member == 'PropertiesChanged' and message.interface == 'org.freedesktop.DBus.Properties'
              and message.body[0] == 'org.bluez.Device1'):
            path = message.path
            props, invalid = message.body[1:]
            revoked = (any(key in invalid or (key in props and not props[key].value)
                           for key in ('Paired', 'Bonded')) or 'Blocked' in invalid
                       or ('Blocked' in props and props['Blocked'].value))
            if {'Paired', 'Connected', 'Bonded', 'Blocked'} & (set(props) | set(invalid)):
                self.consent.invalidate(path)
            if revoked or 'Connected' in invalid or ('Connected' in props and not props['Connected'].value):
                if revoked:
                    self.consent.forget(path)
                self.switch.drop(path)
                if path == device:
                    self.pending_device = None
                    self.answer(False)
                    self.lost(revoked)
                elif self.commands and path == self.watch.opts.get('link_phone', {}).get('path'):
                    self.commands.invalidate()
            elif path == device and 'Connected' in props:
                if self.switch.busy:
                    self.switch.online = True
                else:
                    self.connected = True
                self.watch.dirty = True

    async def observe_bluez(self):
        bus = self.bus

        def receive(message):
            if self.bus is bus:
                return self.observe(message)
            if message.message_type == MessageType.METHOD_CALL:
                return Message.new_error(message, 'org.bluez.Error.Rejected', 'Session closed')

        bus.add_message_handler(receive)
        for rule in (f"type='signal',sender='{self.owner}',member='PropertiesChanged',arg0='org.bluez.Device1'",
                     f"type='signal',sender='{self.owner}',member='PropertiesChanged',arg0='{ADAPTER}'",
                     f"type='signal',sender='{self.owner}',member='InterfacesRemoved'",
                     "type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='org.bluez'"):
            reply = await self.wait_start(self.bus.call(Message(destination='org.freedesktop.DBus',
                path='/org/freedesktop/DBus', interface='org.freedesktop.DBus', member='AddMatch',
                signature='s', body=[rule])), 5)
            if reply.message_type == MessageType.ERROR:
                raise RuntimeError('BLE status unavailable')

    def check(self, options):
        device = options.get('device')
        if self.switch.busy or not self.active or self.connected is False or not device or device.value != self.allowed:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Confirm this phone on the watch')
        if 'offset' in options and options['offset'].value:
            self.fail('Split writes unsupported')
            raise DBusError('org.bluez.Error.InvalidOffset', 'One message per write')

    async def wait_start(self, operation, limit):
        # A stalled service must not consume a fresh timeout for each registration.
        token = self.attempt
        remaining = self.deadline - monotonic()
        reply = await asyncio.wait_for(operation, min(remaining, limit))
        if token is not self.attempt:
            raise asyncio.CancelledError
        if monotonic() >= self.deadline:
            raise asyncio.TimeoutError
        return reply

    async def call(self, path, interface, member, signature='', body=None):
        msg = Message(
            destination=self.owner or 'org.bluez',
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body or [],
        )
        reply = await self.wait_start(self.bus.call(msg), 10)
        if reply.message_type == MessageType.ERROR:
            if member.startswith(('Register', 'Request')):
                raise LinkUnavailable('Registration failed')
            raise LinkUnavailable('Check Bluetooth')
        if self.owner and reply.sender != self.owner:
            raise LinkUnavailable('Bluetooth restarted')
        if member == 'GetManagedObjects':
            self.owner = reply.sender
        return reply.body

    def answer(self, ok):
        if self.pending and not self.pending.done():
            self.pending.set_result(ok)

    def stop(self):
        if self.pager:
            self.pager.close()
            self.pager = None
        self.attempt = None
        self.switch.clear()
        if self.mirror_channel:
            self.mirror_channel.reset(forget=True)
        self.setup_channel = None
        self.mirror_channel = None
        self.consent.clear()
        self.consent.session = self.adapter = None
        self.code = ''
        self.watch.inbox.disconnect_phone()
        self.find.clear()
        self.control.end('Disconnected')
        if self.home.phase:
            self.home.end('Disconnected')
        self.media.clear()
        self.shot.clear('Disconnected')
        self.backup_out.clear('Disconnected')
        self.history.pop('backup', None)
        self.design.reset()
        self.app_access.end('Disconnected')
        self.history.pop('apps', None)
        self.history.pop('design', None)
        self.history.pop('screenshot', None)
        self.history.pop('remote', None)
        self.history.pop('smart', None)
        self.media_session = object()
        self.turns = Directions()
        self.weather_channels = {}
        self.weather_offer = WeatherOffer()
        self.turn_channel = self.file_channel = self.time_channel = None
        self.commands = self.home_channel = None
        self.find_channel = self.remote_channel = self.screen_channel = self.design_channel = self.app_channel = self.backup_channel = None
        self.preview = Preview()
        self.close_files()
        self.pending_device = None
        self.answer(False)
        task, self.task = self.task, None
        if task and not task.done() and task != asyncio.current_task():
            task.cancel()
        if self.battery:
            self.battery.StopNotify()
        self.history.clear()
        self.activity.reset()
        self.connected = self.owner = None
        self.failure = ''
        if self.bus:
            self.bus.disconnect()
            self.bus = None
        self.active = False
        self.status = 'Off'
        self.allowed = None
        self.message_session = object()
        self.battery = self.alerts = None
        self.watch.dirty = True

    def begin(self, *, pages=False):
        if self.active or self.attempt:
            return
        if pages:
            w = self.watch
            if (self.gadgetbridge or w.page != 'pager' or not w.registry.supports('bluetooth')
                    or w.dimmed or w.concealed or w.ringing or w.cover_due()):
                return
            self.pager = Pager(self)
        self.pager_result = ''
        self.attempt = object()
        self.status = 'Starting…'
        self.failure = ''
        self.watch.dirty = True
        self.deadline = monotonic() + START_LIMIT
        self.task = asyncio.get_running_loop().create_task(self._start(self.attempt))
        return self.task

    async def start(self):
        task = self.begin()
        if task:
            await task

    async def _start(self, token):
        def released():
            if self.attempt is token:
                self.unavailable('Advertising ended')

        try:
            self.bus = PageBus(self.pager) if self.pager else MessageBus(bus_type=BusType.SYSTEM)
            await self.wait_start(self.bus.connect(), 8)
            objects = (await self.call('/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects'))[0]
            capable = [p for p, o in objects.items() if MANAGERS.issubset(o) and ADAPTER in o]
            powered = [p for p in capable if 'Powered' in objects[p][ADAPTER]]
            path = next((p for p in powered if ready(objects[p][ADAPTER])), None)
            if not path:
                if any(objects[p][ADAPTER]['Powered'].value for p in powered):
                    raise LinkUnavailable('Check Bluetooth')
                if powered or any('Powered' in o.get(ADAPTER, {}) and not o[ADAPTER]['Powered'].value
                                  for o in objects.values()):
                    raise LinkUnavailable('Bluetooth is off')
                raise LinkUnavailable('Check Bluetooth' if capable else 'No LE adapter')
            self.adapter = path
            await self.observe_bluez()
            # Close the discovery-to-subscription gap before exporting services.
            power = await self.call(path, 'org.freedesktop.DBus.Properties', 'Get', 'ss', [ADAPTER, 'Powered'])
            if not power[0].value:
                raise LinkUnavailable('Bluetooth is off')
            if 'PowerState' in objects[path][ADAPTER]:
                state = await self.call(path, 'org.freedesktop.DBus.Properties', 'Get', 'ss', [ADAPTER, 'PowerState'])
                if state[0].value != 'on':
                    raise LinkUnavailable('Check Bluetooth')
            if self.pager:
                self.pager.export(ROOT, WatchService)
                self.bus.export(SERVICE, WatchService())
                self.bus.export(SERVICE + '/char0', Channel(self))
            elif self.gadgetbridge:
                media_path = ROOT + '/service5'  # service4 belongs to phone setup in both profiles.
                self.media = PhoneMedia(self)
                self.bus.export(media_path, WatchService(MEDIA))
                self.media.export(self.bus,media_path)
                path1 = ROOT + '/service1'
                self.alerts = AlertChannel(self, SERVICE)
                self.battery = BatteryLevel(self, path1)
                self.bus.export(SERVICE, WatchService(ALERTS))
                self.bus.export(SERVICE + '/char0', self.alerts)
                self.bus.export(path1, WatchService(BATTERY))
                self.bus.export(path1 + '/char0', self.battery)
                path2 = ROOT + '/service2'
                self.time_channel = PhoneTime(self, path2, TIME_SET)
                self.bus.export(path2, WatchService(TIME_SERVICE))
                self.bus.export(path2 + '/char0', self.time_channel)
                path3 = ROOT + '/service3'
                self.bus.export(path3, WatchService(WEATHER))
                for index, key in enumerate(PARTS):
                    characteristic = WeatherChannel(self, path3, key)
                    self.weather_channels[key] = characteristic
                    self.bus.export(f'{path3}/char{index}', characteristic)
            else:
                self.bus.export(SERVICE, WatchService())
                self.bus.export(SERVICE + '/char0', Channel(self))
                self.turn_channel = TurnChannel(self, SERVICE, TURN_CHAR)
                self.bus.export(SERVICE + '/char1', self.turn_channel)
                self.file_channel = FileChannel(self, SERVICE, FILE_CHAR)
                self.bus.export(SERVICE + '/char2', self.file_channel)
                self.time_channel = PhoneTime(self, SERVICE, CLOCK_CHAR)
                self.bus.export(SERVICE + '/char3', self.time_channel)
                self.find_channel = FindChannel(self, SERVICE, FIND_CHAR)
                self.bus.export(SERVICE + '/char4', self.find_channel)
                self.remote_channel = RemoteChannel(self, SERVICE, REMOTE_CHAR)
                self.bus.export(SERVICE + '/char5', self.remote_channel)
                self.screen_channel = ScreenChannel(self, SERVICE, SCREEN_CHAR)
                self.bus.export(SERVICE + '/char6', self.screen_channel)
                self.design_channel = DesignChannel(self, SERVICE, DESIGN_CHAR)
                self.bus.export(SERVICE + '/char7', self.design_channel)
                self.app_channel = AppChannel(self, SERVICE, APP_CHAR)
                self.bus.export(SERVICE + '/char8', self.app_channel)
                self.backup_channel = BackupChannel(self, SERVICE, BACKUP_CHAR)
                self.bus.export(SERVICE + '/char9', self.backup_channel)
                self.mirror_channel = Mirrors(self, SERVICE, MIRROR_CHAR)
                self.bus.export(SERVICE + '/char10', self.mirror_channel)
                self.home_channel = HomeChannel(self, SERVICE, HOME_CHAR)
                self.bus.export(SERVICE + '/char11', self.home_channel)
                self.commands = ControlChannel(self, SERVICE, CONTROL_CHAR)
                self.bus.export(SERVICE + '/char12', self.commands)
            if not self.pager:
                setup = ROOT + '/service4'
                self.setup_channel = SwitchChannel(self, setup)
                self.bus.export(setup, WatchService(SERVICE_ID))
                self.bus.export(setup + '/char0', self.setup_channel)
            profile = HID if self.pager else DISCOVERY if self.gadgetbridge else UUID
            advert = Advert if self.pager else PhoneAdvert
            self.bus.export(AD, advert(profile, released))
            self.bus.export(AGENT, Pairing(self))
            await self.call(
                '/org/bluez', 'org.bluez.AgentManager1', 'RegisterAgent', 'os', [AGENT, 'DisplayYesNo']
            )
            await self.call(
                '/org/bluez', 'org.bluez.AgentManager1', 'RequestDefaultAgent', 'o', [AGENT]
            )
            await self.call(path, 'org.bluez.GattManager1', 'RegisterApplication', 'oa{sv}', [ROOT, {}])
            await self.call(
                path, 'org.bluez.LEAdvertisingManager1', 'RegisterAdvertisement', 'oa{sv}', [AD, {}]
            )
            self.active = True
            self.status = 'Advertising W2'
        except asyncio.CancelledError:
            if self.attempt is token:
                self.stop()
            raise
        except Exception as error:
            if self.attempt is token:
                reason = 'Link timed out' if isinstance(error, asyncio.TimeoutError) else (
                    str(error) if isinstance(error, LinkUnavailable) else 'Check Bluetooth')
                self.unavailable(reason)
        self.watch.dirty = True
