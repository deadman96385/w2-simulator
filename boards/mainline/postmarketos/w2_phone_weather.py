"""Receive one city-first AsteroidOS weather batch on an approved session."""
from datetime import date
import struct
import time

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic, SUFFIX
from w2_outlook import CONDITIONS, MAX_DAYS, Outlook, city_name
from w2_records import require

WEATHER = '00008071'+SUFFIX
PARTS = ('city', 'codes', 'lows', 'highs')


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class WeatherOffer:
    """No wire batch ID exists. One grant, one peer, one city and one write per field."""
    def __init__(self):
        self.fields = {}
        self.until = self.peer = self.sample = None
        self.line = 0
        self.error = ''

    def allow(self):
        if self.until is None:
            self.error = ''
            self.until = elapsed()+120

    def clear(self, error=''):
        self.fields.clear()
        self.until = self.peer = self.sample = None
        self.line = 0
        self.error = error

    def expire(self):
        if self.until is not None and not 0 < self.until-elapsed() <= 120:
            self.clear('Incomplete forecast' if self.fields else 'Preview expired')
            return True
        return False

    def add(self, peer, key, raw):
        if key == 'city':
            require(not self.fields and 0 < len(raw) <= 240)
            # A single trailing NUL is optional. Embedded controls are invalid.
            self.fields[key] = city_name(raw.removesuffix(b'\0').decode('utf8'))
            self.peer = peer
            self.until = elapsed()+20
        else:
            require(peer == self.peer and 'city' in self.fields and key not in self.fields)
            # Gadgetbridge derives its array length from the phone weather source.
            count, remainder = divmod(len(raw), 2)
            require(not remainder and 1 <= count <= MAX_DAYS)
            require(all(len(v) == count for k,v in self.fields.items() if k != 'city'))
            values = struct.unpack(f'>{count}H', raw)
            require(all(v in CONDITIONS if key == 'codes' else 150 <= v <= 360 for v in values))
            self.fields[key] = values
        if len(self.fields) == len(PARTS):
            stamp = int(time.time())
            self.sample = Outlook(received=stamp, start=date.fromtimestamp(stamp).isoformat(), **self.fields)
            self.fields.clear()
            self.until = elapsed()+120


class WeatherChannel(Characteristic):
    def __init__(self, link, path, key):
        uuid = f'0000800{PARTS.index(key)+1}'+SUFFIX
        super().__init__(link, path, uuid, ['write', 'encrypt-authenticated-write'])
        self.key = key

    @method()
    @track_errors('weather')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        link = self.link
        link.check(options)
        if not link.gadgetbridge or link.weather_channels.get(self.key) is not self:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Wrong weather service')
        offer = link.weather_offer
        if offer.expire():
            link.watch.dirty = True
        if offer.until is None or offer.sample:
            raise DBusError('org.bluez.Error.NotPermitted', 'Allow one weather update')
        try:
            offer.add(link.allowed, self.key, bytes(value))
        except (ValueError, OSError, OverflowError) as exc:
            offer.clear('Invalid forecast')
            link.watch.dirty = True
            raise DBusError('org.bluez.Error.InvalidArguments', 'Send one complete forecast') from exc
        if offer.sample:
            link.note('weather')
        else:
            link.watch.dirty = True
