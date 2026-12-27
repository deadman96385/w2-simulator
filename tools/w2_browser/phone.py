"""Local phone transport. No Android, host D-Bus, Bluetooth or network access."""
import json
import math
from types import SimpleNamespace

from dbus_next.constants import MessageType
from dbus_next.errors import DBusError
from dbus_next.signature import Variant
import w2_companion as companion
from w2_asteroid import LEVEL, UPDATE, SUFFIX
from w2_backup_pages import KINDS
from w2_design import APPLIED, REVIEW, snapshot
from w2_design_pages import SCOPES
from w2_phone_time import TIME_SET

ADAPTER = '/org/bluez/hci0'
PEER = ADAPTER + '/dev_02_00_00_00_00_42'
OPTIONS = {'device': Variant('o', PEER), 'mtu': Variant('q', 250)}


class LocalBus:
    """Give Companion one virtual adapter and collect its actual exported services."""
    def __init__(self, bus_type):
        self.connected = False
        self.channels = {}

    async def connect(self):
        self.connected = True
        return self

    def disconnect(self):
        self.connected = False

    def add_message_handler(self, handler):
        # No physical adapter changes to report.
        pass

    async def call(self, message):
        body = []
        if message.member == 'GetManagedObjects':
            adapter = {key: {} for key in companion.MANAGERS}
            adapter[companion.ADAPTER] = {'Powered': Variant('b', True)}
            body = [{ADAPTER: adapter}]
        elif message.member == 'Get' and message.body == [companion.ADAPTER, 'Powered']:
            body = [Variant('b', True)]
        elif message.member not in ('AddMatch', 'RegisterAgent', 'RequestDefaultAgent',
                                    'RegisterApplication', 'RegisterAdvertisement'):
            raise DBusError('org.bluez.Error.NotSupported', 'Unavailable on the simulated phone')
        return SimpleNamespace(body=body, sender=':1.42', message_type=MessageType.METHOD_RETURN)

    def export(self, path, interface):
        if interface.name == 'org.bluez.GattCharacteristic1':
            self.channels[interface.UUID] = interface


class Phone:
    def __init__(self, watch):
        self.watch = watch
        self.link = watch.link
        companion.MessageBus = LocalBus
        self.serial = 0

    @property
    def state(self):
        link = self.link
        return json.dumps({
            'profile': 'gb' if link.gadgetbridge else 'w2',
            'connected': bool(link.active and link.allowed == PEER and link.connected),
            'serial': self.serial,
            'ringing': link.find.ringing,
        })

    async def connect(self, profile):
        link = self.link
        if link.pending or link.allowed or link.attempt and not link.active:
            raise ValueError('Finish the current connection first.')
        gadget = profile == 'gb'
        if link.active and link.gadgetbridge != gadget:
            link.stop()
        if not link.active:
            self.watch.opts['gadgetbridge'] = link.gadgetbridge = gadget
            await link.begin()
        if not link.active:
            raise ValueError(link.failure or 'Could not start simulated Bluetooth.')
        # This peer exists only in this worker. Keep the actual watch's pairing flow unchanged.
        link.consent.prepare()
        if not link.consent.approve(PEER, connected=True):
            raise ValueError('Could not connect the simulated phone.')
        self.serial += 1
        if gadget:
            link.media.controls.StartNotify()
        self.watch.dirty = True
        return self.serial

    def disconnect(self):
        self.link.stop()

    def show(self, page):
        w = self.watch
        if w.dimmed:
            w.key(w.board.power)
        if w.page != page:
            w.go('home')
            if page != 'home':
                w.push(page)
        w.dirty = True

    def start_read(self, key, option):
        """Prepare one phone-initiated transfer, never its subsequent polling reads."""
        w, link = self.watch, self.link
        if key == '9':
            self.show('phoneapps')
            link.app_access.end()
            link.app_access.begin(PEER)
        elif key == '8':
            scope = int(option)
            if scope not in SCOPES:
                raise ValueError('Unknown settings section.')
            link.design.reset()
            link.design.scope = scope
            link.design.allow()
        elif key == '7':
            self.show('screenshot')
            link.shot.clear()
            link.shot.start_live()
        elif key == '5':
            link.find.arm()
        elif key == '3':
            self.show('phonefile')
            link.close_files()
            link.files.open()
        elif key == 'a':
            if option not in KINDS:
                raise ValueError('Unknown backup section.')
            self.show('backupsend')
            w.section = option
            w.backup_peer = PEER
            link.backup_out.clear()
            link.backup_out.offer(PEER, w.prepare_backup(option).text.encode())

    def before_write(self, key):
        link = self.link
        if key in ('time', '4'):
            self.show('phonetime')
            link.clear_preview()
            self.allow_preview(link.preview)
        elif key == '2':
            self.show('phoneturn')
            link.turns.enabled = True
        elif key == 'find':
            link.find.arm()
        elif key == '00008001':
            link.weather_offer.clear()
            self.allow_preview(link.weather_offer)

    @staticmethod
    def allow_preview(offer):
        offer.allow()
        # The worker can grant and consume on the same browser clock tick.
        # Round down so (deadline - now) cannot exceed the watch's 120 s limit.
        offer.until = math.nextafter(offer.until, 0)

    def after_write(self, key, packet):
        w, link = self.watch, self.link
        if key == '8' and link.design.phase == REVIEW:
            design = link.design
            design.review_snapshot = snapshot(w, design.scope)
            design.reviewed.update(design.changes())
            if design.check():
                design.apply(replace=design.checked != design.base)
            if design.phase == REVIEW:
                raise ValueError(design.error or 'Could not apply settings.')
            if design.phase == APPLIED:
                self.show('home')
        elif key == '3' and link.files.state == 'A':
            link.files.accept(link)
        elif key == 'a' and link.backup_out.result == 'Phone confirmed':
            self.show('home')
        elif key == '5' and packet.startswith(b'P'):
            self.show('findphone')
            link.find.start_phone()
        elif key == '00008004':
            forecast = link.weather_offer.sample
            if not forecast:
                raise ValueError('Incomplete forecast.')
            self.show('weather')
            w.save_weather(phone=forecast, use_phone=True)
            link.weather_offer.clear()
        elif key == '00007004':
            self.show('musicphone')
            w.remote_request()

    def exchange(self, serial, key, data, start=None):
        link = self.link
        if not link.active or serial != self.serial or not link.allowed:
            raise ValueError('Reconnect to W2 first.')
        # The phone can only use the characteristics of the advertised profile.
        if link.gadgetbridge:
            uuid = {'battery': LEVEL, 'alert': UPDATE, 'find': UPDATE, 'time': TIME_SET}.get(key, key + SUFFIX)
        else:
            if len(key) != 1 or key not in '12345789ab':
                raise ValueError('Unsupported W2 Link feature.')
            uuid = companion.UUID[:-1] + key
        channel = link.bus.channels.get(uuid)
        if not channel:
            raise ValueError('Characteristic unavailable.')
        if data is None:
            if start and not link.gadgetbridge:
                self.start_read(key, start)
            return json.dumps(list(channel.ReadValue.__wrapped__(channel, OPTIONS)))
        packet = bytes(json.loads(data))
        self.before_write(key)
        channel.WriteValue(packet, OPTIONS)
        self.after_write(key, packet)
        return 'null'

    def take_command(self):
        media = self.link.media
        if media.last:
            command = media.last[0]
            media.last = b''
            return command
