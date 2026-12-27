"""AsteroidOS media service. Phone metadata is volatile and never broadcast."""
from time import monotonic

from dbus_next import DBusError
from dbus_next.service import dbus_property, method

from w2_asteroid import Characteristic, SUFFIX, READ
from w2_remote import RemoteTrack

MEDIA = '00007071'+SUFFIX
KEYS = ('title','album','artist','playing','command','volume')
COMMAND = {'Previous':0,'Next':1,'Play':2,'Pause':3}


class PhoneMedia:
    def __init__(self, link):
        self.link = link
        self.controls = None
        self.clear()

    def clear(self):
        self.fields = {}
        self.peer = self.subscriber = None
        self.last = b''
        self.received = self.sent = -1000
        self.version = 0

    def online(self):
        link = self.link
        return (link.active and link.allowed and link.gadgetbridge and link.connected is not False
                and link.media is self)

    def track(self):
        if (not self.online() or self.peer != self.link.allowed or monotonic()-self.received > 900
                or not self.fields.get('title')):
            return
        playing = self.fields.get('playing')
        status = 'unknown' if playing is None else 'playing' if playing else 'paused'
        return RemoteTrack('asteroid',status,self.fields['title'],
                           self.fields.get('artist') or self.fields.get('album',''))

    def receive(self, key, raw):
        if not self.online() or len(raw)>512:
            raise ValueError
        if key in ('volume','playing'):
            if len(raw)!=1 or raw[0] > (1 if key=='playing' else 100):
                raise ValueError
            value = raw[0]
        else:
            # Gadgetbridge represents an absent title, album or artist as "".
            value = '' if raw == b'""' else ' '.join(raw.decode('utf8').split())
            if not value.isprintable() and value:
                raise ValueError
        if self.peer and self.peer != self.link.allowed:
            self.clear()
        self.peer = self.link.allowed
        if key=='title' and not value:
            self.fields.clear()
        if self.fields.get(key) != value:
            self.version += 1
        self.fields[key] = value
        self.received = monotonic()
        if self.link.watch.page == 'musicphone':
            self.link.watch.dirty = True

    def send(self, command, expected):
        if (not self.track() or self.track() != expected or self.subscriber != self.peer
                or not self.controls or command not in COMMAND or monotonic()-self.sent < .5):
            return False
        self.last = bytes([COMMAND[command]])
        self.sent = monotonic()
        self.controls.emit_properties_changed({'Value': self.last})
        return True

    def export(self, bus, path):
        for i,key in enumerate(KEYS,1):
            uuid = f'0000700{i}'+SUFFIX
            if key=='command':
                channel = self.controls = Commands(self.link,path,uuid,['notify'])
                channel.media = self
            else:
                channel = Field(self.link,path,uuid,['write','write-without-response','encrypt-authenticated-write'])
                channel.media,channel.key = self,key
            bus.export(f'{path}/char{i}',channel)


class Field(Characteristic):
    @method()
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.link.check(options)
        try:
            self.media.receive(self.key,bytes(value))
        except ValueError as exc:
            raise DBusError('org.bluez.Error.NotPermitted','Invalid media value') from exc


class Commands(Characteristic):
    @dbus_property(access=READ)
    def Value(self) -> 'ay':
        return self.media.last

    @method()
    def StartNotify(self):
        if not self.media.online():
            raise DBusError('org.bluez.Error.NotPermitted','Confirm the phone first')
        self.media.subscriber = self.link.allowed

    @method()
    def StopNotify(self):
        self.media.subscriber = None
        self.media.last = b''
