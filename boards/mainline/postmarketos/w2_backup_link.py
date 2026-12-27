"""One approved copy to the current W2 Link peer. No filesystem access here."""
import struct
import zlib

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_find import elapsed, token
from w2_screenshot import INFO, DATA, COMMAND

LIMIT = 256*1024


class BackupOut:
    def __init__(self, link):
        self.link = link
        self.clear()

    def clear(self, reason=''):
        self.direct = False
        self.data = b''
        self.peer = None
        self.sid = self.seq = self.offset = self.crc = self.until = self.limit = 0
        self.progress = 0
        self.state = ''
        self.result = reason
        self.link.watch.dirty = True

    @property
    def available(self):
        link = self.link
        w = link.watch
        return bool(link.find.online and not link.pending and not link.gadgetbridge
                    and not link.shot.phase and not link.control.phase and not link.find.ringing
                    and not w.ringing and not w.recording and not w.concealed and not w.mode_dim
                    and not w.speech.curtain and not w.cover_due())

    def offer(self, peer, data, *, direct=False):
        if (not self.available or (not direct and self.link.watch.page != 'backupsend')
                or not peer or peer != self.link.allowed or self.state
                or not isinstance(data, bytes) or not 0 < len(data) <= LIMIT):
            raise ValueError('Check connection')
        self.clear()
        self.direct = direct
        self.peer = peer
        self.sid = token()
        self.data = data
        self.crc = zlib.crc32(data)
        self.state = 'offer'
        self.until = elapsed()+60

    def tick(self):
        if not self.state:
            return
        if (not self.direct and self.link.watch.page != 'backupsend') or not self.available or self.peer != self.link.allowed:
            self.clear('Session ended')
        elif elapsed() >= self.until:
            self.clear('Timed out')

    def read(self, mtu):
        self.tick()
        if self.state == 'offer':
            return INFO.pack(b'I', self.sid, len(self.data), self.crc)
        if self.state != 'sending':
            return b'-'
        n = min(510, max(23, mtu)-2)-DATA.size
        block = self.data[self.offset:self.offset+n]
        result = DATA.pack(b'D', self.sid, self.seq)+block
        self.seq += 1
        self.offset += len(block)
        self.until = min(self.limit, elapsed()+12)
        percent = self.offset*100//len(self.data)
        if percent != self.progress:
            self.progress = percent
            self.link.watch.dirty = True
        if self.offset == len(self.data):
            self.state = 'confirm'
            self.until = elapsed()+120
        return result

    def write(self, raw):
        self.tick()
        op, sid, value = COMMAND.unpack(raw)
        if not self.state or not sid or sid != self.sid:
            raise ValueError
        if op == b'X':
            self.clear('Phone cancelled')
        elif op == b'B' and self.state == 'offer' and value == len(self.data):
            self.state = 'sending'
            self.limit = elapsed()+900
            self.until = elapsed()+12
            self.link.watch.dirty = True
        elif op == b'C' and self.state == 'confirm' and value == self.crc:
            self.clear('Phone confirmed')
            self.link.note('backup')
        else:
            raise ValueError


class BackupChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def check(self, options):
        self.link.check(options)
        if self.link.backup_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')

    @method()
    @track_errors('backup')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        self.check(options)
        return self.link.backup_out.read(options['mtu'].value if 'mtu' in options else 23)

    @method()
    @track_errors('backup')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.check(options)
        try:
            self.link.backup_out.write(bytes(value))
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'No matching backup') from exc
