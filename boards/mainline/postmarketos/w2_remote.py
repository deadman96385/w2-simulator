"""Explicit, view-scoped controls for the confirmed phone's BlueZ media player."""
import asyncio
from dataclasses import dataclass
from time import monotonic

from dbus_next import Message, MessageType
from w2_art import BLUE, CARD, GOLD, INK, SOFT

PLAYER = 'org.bluez.MediaPlayer1'
COMMANDS = ('Play', 'Pause', 'Previous', 'Next')


@dataclass(frozen=True)
class RemoteTrack:
    path: str
    status: str
    title: str
    artist: str


def value(properties, key):
    field = properties.get(key)
    return field.value if field is not None else None


def label(properties, key):
    text = value(properties, key)
    return ' '.join(text.split())[:96] if isinstance(text, str) else ''


def addressed_player(objects, device):
    """Use the addressed player, or the sole player belonging to this peer."""
    interfaces = objects.get(device, {})
    info = interfaces.get('org.bluez.Device1', {})
    if value(info, 'Paired') is not True or value(info, 'Connected') is not True:
        return None
    addressed = value(interfaces.get('org.bluez.MediaControl1', {}), 'Player')
    choices = []
    for path, services in objects.items():
        player = services.get(PLAYER)
        if (not player or not path.startswith(device+'/') or value(player, 'Device') != device
                or addressed and path != addressed):
            continue
        data = value(player, 'Track')
        data = data if isinstance(data, dict) else {}
        choices.append(RemoteTrack(path, label(player, 'Status'), label(data, 'Title'),
                                   label(data, 'Artist') or label(player, 'Name')))
    return choices[0] if len(choices) == 1 else None


class PhoneMusic:
    def init_remote(self):
        self.remote_owner = self.remote_track = self.remote_task = None
        self.remote_status = ''
        self.remote_due = 0

    def close_remote(self):
        if self.remote_task:
            self.remote_task.cancel()
        self.init_remote()
        self.dirty = True

    def phone_peer(self):
        link = self.link
        if link.active and link.allowed and link.bus and link.owner and link.connected is not False:
            return link.bus, link.owner, link.allowed, link.media_session

    def remote_tick(self, now):
        if not self.remote_owner:
            return
        if self.page != 'musicphone' or self.dimmed or self.phone_peer() != self.remote_owner:
            self.close_remote()
        elif not self.remote_task and self.remote_track and now >= self.remote_due:
            self.remote_request()

    def remote_allowed(self, command):
        return command == 'Pause' or (not self.media_busy() and not self.ringing and not self.opts['private_audio'])

    def remote_request(self, command=None):
        if self.remote_task or self.page != 'musicphone' or self.dimmed:
            return
        owner = self.phone_peer()
        if not owner or self.remote_owner and self.remote_owner != owner:
            self.close_remote()
            return
        if command and (command not in COMMANDS or not self.remote_track or not self.remote_allowed(command)):
            return
        media = self.link.media
        current = media.track()
        if current or (self.remote_track and self.remote_track.path == 'asteroid'):
            self.remote_owner = owner if current else None
            if command and self.remote_track:
                if not self.remote_allowed(command) or current != self.remote_track:
                    self.remote_status = 'Changed · try again'
                elif media.send(command,self.remote_track):
                    self.remote_status = 'Command sent'
                else:
                    self.remote_status = 'Controls unavailable'
            else:
                self.remote_status = '' if current else 'Refresh player'
            self.remote_track = current
            self.remote_due = monotonic()+2
            self.dirty = True
            return
        self.remote_owner = owner
        self.remote_task = asyncio.get_running_loop().create_task(self.remote_exchange(owner, command))
        self.dirty = True

    async def remote_exchange(self, owner, command):
        bus, service, device, _ = owner
        old = self.remote_track
        def current():
            return (self.page == 'musicphone' and not self.dimmed and self.remote_owner == owner
                    and self.phone_peer() == owner and self.remote_task is asyncio.current_task())
        async def call(path, interface, member):
            if not current():
                raise asyncio.CancelledError()
            request = Message(destination=service, path=path, interface=interface, member=member)
            reply = await asyncio.wait_for(bus.call(request), 4)
            if reply.message_type != MessageType.METHOD_RETURN or reply.sender != service:
                raise RuntimeError('Player unavailable')
            return reply.body
        async def read():
            objects, = await call('/', 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
            return addressed_player(objects, device)

        try:
            track = await read()
            status = ''
            if not track:
                status = 'No phone player'
            elif command:
                if old != track or not self.remote_allowed(command):
                    status = 'Changed · try again'
                else:
                    await call(track.path, PLAYER, command)
                    await asyncio.sleep(.45)
                    track = await read()
                    status = 'No phone player' if not track else 'No change reported' if old == track else ''
            if current():
                self.remote_track = track
                self.remote_status = status
        except (OSError, EOFError, RuntimeError, ValueError, asyncio.TimeoutError):
            if current():
                self.remote_track = None
                self.remote_status = 'Result unknown' if command else 'Cannot read player'
        finally:
            if self.remote_task is asyncio.current_task():
                valid = current()
                self.remote_task = None
                self.remote_due = monotonic()+4
                if not valid:
                    self.init_remote()
                self.dirty = True

    def draw_musicphone(self, now):
        self.header('Phone music')
        if not self.phone_peer():
            self.text(200, 158, 'No confirmed phone', 20, GOLD)
            self.text(200, 201, 'Connect in Companion', 17, SOFT)
            self.row_chip(276, 192, 'Companion', lambda: self.push('companion'), CARD, BLUE)
            return
        track = self.remote_track if self.remote_owner == self.phone_peer() else None
        if not track:
            self.text(200, 140, self.remote_status or 'Phone playback', 21, GOLD)
            self.text(200, 181, 'Read title and artist', 17)
            self.text(200, 211, 'while this page is open', 16, SOFT)
            self.row_chip(280, 193, 'Checking…' if self.remote_task else 'Read player',
                          None if self.remote_task else self.remote_request, self.action_accent, INK)
            return
        self.text(200, 124, track.title or 'Unknown title', 21, width=310 if self.panel.square else 275)
        self.text(200, 155, track.artist or 'Phone', 16, SOFT, width=310)
        self.text(200, 189, self.remote_status or track.status.capitalize() or 'State unknown', 17, BLUE)
        active = track.status in ('playing', 'forward-seek', 'reverse-seek')
        for x, command, text in ((90, 'Previous', '|‹'), (200, 'Pause' if active else 'Play', 'Pause' if active else 'Play'),
                                 (310, 'Next', '›|')):
            enabled = (not self.remote_task and self.remote_allowed(command)
                       and track.status in ('playing', 'paused', 'stopped', 'forward-seek', 'reverse-seek'))
            self.chip(x, 246, 120 if x == 200 else 80, text,
                      (lambda c=command: self.remote_request(c)) if enabled else None,
                      self.action_accent if x == 200 else CARD, INK if x == 200 else BLUE)
        self.text(200, 300, 'Phone controls' if self.remote_allowed('Play') else 'Check watch audio', 15, SOFT)
        self.chip(200, 344, 152, 'End control', self.close_remote, CARD, BLUE, 45, 16)
