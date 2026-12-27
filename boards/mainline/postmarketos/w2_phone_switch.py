"""Foreground phone replacement. The setup channel can never read private data."""
import asyncio
import re
import secrets
from time import CLOCK_BOOTTIME, clock_gettime

from dbus_next import DBusError, Message, MessageType
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_bluetooth import devices
from w2_link_consent import CHOICES

SERVICE_ID = 'be048fb0-8291-4ce2-96b5-c19ea12c4410'
CHANNEL_ID = SERVICE_ID[:-1]+'1'
STATES = {'compare': b'?', 'matched': b'W', 'checking': b'W', 'permissions': b'W',
          'finish': b'F', 'activating': b'W', 'done': b'D'}


def elapsed():
    return clock_gettime(CLOCK_BOOTTIME)


def require(ok):
    if not ok:
        raise DBusError('org.bluez.Error.NotAuthorized', 'Open phone setup on the watch')


class PhoneSwitch:
    def __init__(self, link):
        self.link = link
        self.task = self.question = self.original = None
        self.phase = self.error = ''
        self.clear()

    def show(self, phase):
        self.phase = phase
        self.revision = object()
        self.link.watch.dirty = True

    @property
    def busy(self):
        return self.original is not None

    def visible(self):
        w = self.link.watch
        return self.link.active and w.page == 'linkswitch' and not w.dimmed and not w.concealed and not w.cover_due()

    def clear(self, reason=''):
        link = self.link
        if self.busy and self.original == (link.message_session, link.allowed):
            link.connected = self.online
        self.original = None
        task, self.task = self.task, None
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
        if self.question and not self.question.done():
            self.question.set_result(False)
        self.question = self.candidate = self.peer = None
        self.deadline = 0
        self.seconds = 0
        self.packet = b''
        self.draft = {}
        self.error = reason
        self.show('ended' if reason else '')

    def open(self):
        link = self.link
        if not link.active or link.pending or self.busy or link.watch.page != 'linkinfo':
            return
        self.clear()
        link.watch.push('linkswitch')
        self.show('intro')

    def begin(self):
        link = self.link
        if not self.visible() or self.phase != 'intro' or link.pending:
            return
        online = link.connected
        # End outstanding operations and stop all subscriptions. Retain the
        # original approval only for rollback. Never resurrect a pending action.
        link.lost()
        link.close_files()
        self.original = (link.message_session, link.allowed)
        self.online = online
        self.seconds = 90
        self.deadline = elapsed()+self.seconds
        self.show('waiting')

    def tick(self):
        if self.phase == 'waiting':
            seconds = max(0, int(self.deadline-elapsed()+0.999))
            if self.seconds != seconds:
                self.seconds = seconds
                self.link.watch.dirty = True
        if self.deadline and (not self.visible() or elapsed() >= self.deadline):
            if self.phase == 'done':
                self.clear()
                self.show('complete')
            else:
                self.clear('Setup expired' if self.busy else '')

    def eligible(self, path):
        link = self.link
        return (link.adapter and path and path != link.allowed and
                re.fullmatch(re.escape(link.adapter)+r'/dev_(?:[0-9A-Fa-f]{2}_){5}[0-9A-Fa-f]{2}', path))

    async def pair(self, path, passkey):
        self.tick()
        require(self.phase == 'waiting' and self.eligible(path) and not self.candidate)
        self.candidate = path
        self.packet = f'{passkey:06d}'.encode()
        future = self.question = asyncio.get_running_loop().create_future()
        self.show('pair')
        try:
            ok = await asyncio.wait_for(future, 22)
        except asyncio.TimeoutError:
            ok = False
        if self.question is not future:
            require(False)
        self.question = None
        if not ok or not self.visible() or elapsed() >= self.deadline:
            self.clear('Pairing ended')
            require(False)
        # Bluetooth pairing is not permission to use any feature.
        self.packet = b''
        self.show('waiting')

    def answer(self, yes):
        if self.question and not self.question.done():
            self.question.set_result(yes)

    def drop(self, path):
        if path and path == self.candidate:
            self.clear('Phone disconnected' if self.busy else '')

    def read(self, path):
        self.tick()
        require(self.visible() and path and path == self.candidate and self.phase in STATES)
        return STATES[self.phase]+self.packet

    def write(self, path, value):
        self.tick()
        require(self.visible() and self.busy and self.eligible(path))
        if self.phase == 'waiting' and re.fullmatch(b'B[0-9a-f]{12}', value):
            require(self.candidate in (None, path))
            self.candidate = path
            self.packet = value[1:]+f'{secrets.randbelow(1000000):06d}'.encode()
            self.show('compare')
            return
        require(path == self.candidate and self.packet and value[1:] == self.packet)
        if value[:1] == b'-':
            self.clear('Phone cancelled')
        elif value[:1] == b'+' and self.phase == 'compare':
            self.show('matched')
        elif value[:1] == b'!' and self.phase == 'finish':
            self.check()
        else:
            require(False)

    def change(self, key):
        if self.phase == 'permissions' and key in self.draft:
            self.draft[key] = not self.draft[key]
            self.show('permissions')

    def confirm(self):
        self.tick()
        if self.phase == 'permissions':
            # Wait for a fresh response from the same foreground phone.
            self.deadline = min(self.deadline, elapsed()+12)
            self.show('finish')

    def check(self):
        self.tick()
        if self.phase not in ('matched', 'finish') or self.task:
            return
        final = self.phase == 'finish'
        self.show('activating' if final else 'checking')
        self.task = asyncio.get_running_loop().create_task(self.validate(final))

    async def validate(self, final):
        link = self.link
        bus, owner, adapter = link.bus, link.owner, link.adapter
        try:
            if not bus or not owner or not adapter:
                raise ValueError
            msg = Message(destination=owner, path='/', interface='org.freedesktop.DBus.ObjectManager',
                          member='GetManagedObjects')
            reply = await asyncio.wait_for(bus.call(msg), 6)
            if self.task is not asyncio.current_task():
                return
            if (reply.message_type != MessageType.METHOD_RETURN or reply.sender != owner
                    or bus is not link.bus or owner != link.owner or adapter != link.adapter
                    or not self.visible() or elapsed() >= self.deadline or link.pending
                    or self.original != (link.message_session, link.allowed)):
                raise ValueError
            peer = next((d for d in devices(reply.body[0], adapter) if d.path == self.candidate
                         and d.paired and d.bonded and d.connected and not d.blocked and d.role != 'Bike sensor'), None)
            if not peer or (final and peer != self.peer):
                self.clear('Check phone bond')
                return
            if final:
                self.activate()
            else:
                self.peer = peer
                self.draft = {key: False for key, _ in CHOICES}
                self.show('permissions')
        except (OSError, EOFError, asyncio.TimeoutError, ValueError, TypeError, IndexError, AttributeError):
            if self.task is asyncio.current_task():
                self.clear('Check Bluetooth')
        finally:
            if self.task is asyncio.current_task():
                self.task = None

    def activate(self):
        # No await between final peer validation and changing the active grant.
        link = self.link
        self.original = None
        link.lost(True)
        inbox = link.watch.inbox
        for item in inbox.current():
            if item.source[0] in ('w2link', 'asteroid'):
                inbox.close(item.id, source=item.source)
        link.consent.draft = self.draft
        self.draft = {}
        link.consent.approve(self.candidate, True)
        self.deadline = elapsed()+15
        self.show('done')


class SwitchChannel(Characteristic):
    def __init__(self, link, path):
        super().__init__(link, path, CHANNEL_ID,
                         ['read', 'write', 'encrypt-authenticated-read', 'encrypt-authenticated-write'])

    def path_for(self, options):
        require(self is self.link.setup_channel and self.link.active and 'device' in options
                and not ('offset' in options and options['offset'].value))
        return options['device'].value

    @method()
    def ReadValue(self, options: 'a{sv}') -> 'ay':
        return self.link.switch.read(self.path_for(options))

    @method()
    def WriteValue(self, value: 'ay', options: 'a{sv}'):
        self.link.switch.write(self.path_for(options), bytes(value))
