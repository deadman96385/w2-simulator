"""Short-lived phone clock comparisons. These values never set the system or alarm clock."""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
import struct
import time

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_asteroid import Characteristic, SUFFIX

TIME_SERVICE = '00005071'+SUFFIX
TIME_SET = '00005001'+SUFFIX
PACKET = struct.Struct('>B6BhB')
WINDOW = 120


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def difference(seconds):
    sign = '+' if seconds >= 0 else '−'
    seconds = abs(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    if days:
        return f'{sign}{days} d {hours} h'
    return f'{sign}{hours:02}:{minutes:02}:{seconds:02}'


def percent(n):
    return f'{int(n)}%' if str(n).isascii() and str(n).isdigit() and 0 <= int(n) <= 100 else '—'


@dataclass(frozen=True)
class Comparison:
    phone: datetime
    watch: datetime
    delta: int
    level: int | None

    @property
    def zone(self):
        if self.phone.tzinfo is None:
            return 'Zone unknown · Local gap'
        zone = self.phone.strftime('%z')
        return 'UTC'+zone[:3]+':'+zone[3:]+' · Clock gap'


def compare(raw, asteroid, stamp):
    zone = level = None
    if asteroid:
        if len(raw) != 6:
            raise ValueError
        year, month, day, hour, minute, second = raw
    else:
        if len(raw) != PACKET.size:
            raise ValueError
        version, year, month, day, hour, minute, second, offset, level = PACKET.unpack(raw)
        if version != 1 or abs(offset) > 840 or (level != 255 and level > 100):
            raise ValueError
        if level == 255:
            level = None
        zone = timezone(timedelta(minutes=offset))
    phone = datetime(1900+year, month+1, day, hour, minute, second, tzinfo=zone)
    watch = datetime.fromtimestamp(int(stamp))
    # The AsteroidOS format has no zone. Its wall time cannot determine an instant.
    reference = watch if asteroid else datetime.fromtimestamp(int(stamp), timezone.utc)
    return Comparison(phone, watch, int((phone-reference).total_seconds()), level)


class Preview:
    def __init__(self):
        self.sample = self.until = None
        self.expired = False

    def allow(self):
        self.sample = None
        self.expired = False
        self.until = elapsed()+WINDOW

    def expire(self):
        if self.until is not None and not 0 < self.until-elapsed() <= WINDOW:
            self.sample = self.until = None
            self.expired = True
            return True
        return False


class PhoneTime(Characteristic):
    def __init__(self, link, path, uuid):
        self.asteroid = uuid == TIME_SET
        flags = ['write', 'encrypt-authenticated-write']
        if not self.asteroid:
            flags += ['read', 'encrypt-authenticated-read']
        super().__init__(link, path, uuid, flags)

    @method()
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        link = self.link
        link.check(options)
        if (self is not link.time_channel or self.asteroid or link.gadgetbridge
                or link.preview.expire() or not link.preview.sample):
            raise DBusError('org.bluez.Error.NotPermitted', 'Compare clocks first')
        return difference(link.preview.sample.delta).encode()

    @method()
    @track_errors('time')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        link = self.link
        link.check(options)
        if self is not link.time_channel or self.asteroid != link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Wrong service')
        preview = link.preview
        if preview.expire():
            link.watch.dirty = True
        if preview.until is None or preview.sample:
            raise DBusError('org.bluez.Error.NotPermitted', 'Allow one clock preview')
        try:
            sample = compare(value, self.asteroid, time.time())
        except (ValueError, OSError, OverflowError) as exc:
            raise DBusError('org.bluez.Error.InvalidArguments', 'Invalid phone time') from exc
        preview.sample = sample
        preview.until = elapsed()+WINDOW
        link.note('time')


class PhoneClockPages:
    def draw_phonetime(self, now):
        self.header('Phone time')
        link = self.link
        preview = link.preview
        preview.expire()
        sample = preview.sample
        if preview.until is None:
            self.text(200, 134, 'Preview expired' if preview.expired else 'Compare clocks', 23, MINT)
            self.text(200, 182, 'Watch time stays set', 19)
            self.text(200, 219, 'One reading · 2 minutes', 17, SOFT)
            self.text(200, 251, 'No zone from phone' if link.gadgetbridge else 'Optional phone battery', 16, SOFT)
            if link.active:
                self.chip(200, 310, 172, 'Allow once', preview.allow, MINT, INK)
            else:
                self.text(200, 310, 'Start BLE first', 18, GOLD)
            return

        def end():
            if preview is link.preview:
                link.clear_preview()

        if sample is None:
            self.text(200, 143, 'Waiting for phone', 22, GOLD)
            self.text(200, 192, 'Send a time update' if link.gadgetbridge else 'Tap Compare in W2 Link', 18)
            self.text(200, 231, 'Preview only', 17, SOFT)
            self.chip(200, 309, 164, 'Cancel', end, CARD, RED)
            return
        self.text(200, 120, 'Phone · '+percent(sample.level), 17, BLUE)
        self.text(200, 150, sample.phone.strftime('%Y-%m-%d   %H:%M:%S'), 20)
        self.text(200, 187, 'Watch · '+percent(self.power[0]), 17, MINT)
        self.text(200, 216, sample.watch.strftime('%Y-%m-%d   %H:%M:%S'), 20)
        self.text(200, 252, sample.zone, 16, SOFT)
        self.text(200, 281, difference(sample.delta), 20, GOLD)
        self.chip(200, 332, 148, 'Dismiss', end, CARD, MINT, 44, 17)
