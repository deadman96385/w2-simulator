"""Phone-initiated W2 Link operations. Keep payloads on their existing channels."""
import asyncio
import time

from dbus_next.constants import MessageType
from dbus_next.errors import DBusError
from dbus_next.message import Message
from dbus_next.service import method

from w2_asteroid import Characteristic
from w2_backup_pages import KINDS
from w2_bluetooth import devices
from w2_design import EDITING, REVIEW
from w2_design_pages import SCOPES
from w2_link_consent import CHOICES
from w2_remote_control import PAGES
from w2_screenshot import PUBLIC, READY
from w2_transfer import FINISHED


def require(ok):
    if not ok:
        raise ValueError()


class ControlChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])
        self.verified = None
        self.revision = 0

    def invalidate(self):
        self.verified = None
        self.revision += 1

    def current(self):
        link = self.link
        return (link.commands is self and link.active and not link.gadgetbridge and not link.pager
                and not link.pending and not link.switch.busy)

    @method()
    async def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        """Only restore the selected phone, never an arbitrary paired accessory."""
        link = self.link
        bus, owner, adapter = link.bus, link.owner, link.adapter
        saved = link.watch.opts.get('link_phone', {})
        revision = self.revision
        try:
            path = options['device'].value
            require(self.current() and bus and owner and adapter and path
                    and not ('offset' in options and options['offset'].value)
                    and path == (link.allowed or saved.get('path')))
            msg = Message(destination=owner, path='/', interface='org.freedesktop.DBus.ObjectManager',
                          member='GetManagedObjects')
            reply = await asyncio.wait_for(bus.call(msg), 6)
            require(self.current() and self.revision == revision and bus is link.bus
                    and owner == link.owner and adapter == link.adapter and reply.sender == owner
                    and reply.message_type == MessageType.METHOD_RETURN)
            require(any(d.path == path and d.connected and d.paired and d.bonded and not d.blocked
                        and d.role != 'Bike sensor' for d in devices(reply.body[0], adapter)))
            if not link.allowed:
                require(saved is link.watch.opts.get('link_phone') and saved.get('path') == path
                        and not link.consent.task and not link.consent.selected)
                link.consent.draft = {key: saved.get(key) is True for key, _ in CHOICES}
                require(link.consent.approve(path, True))
            link.check(options)
            link.connected = True
            if self.verified is not link.message_session:
                self.verified = link.message_session
                if link.mirror_channel and link.enabled('messages') and not link.mirror_channel.grant:
                    link.mirror_channel.grant = object()
            link.watch.dirty = True
            return bytes([1, int(link.enabled('messages')), int(link.enabled('charge'))])
        except (asyncio.TimeoutError, OSError, EOFError, ValueError, KeyError, TypeError,
                AttributeError, IndexError) as exc:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Check W2 Link pairing') from exc

    @method()
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.link.check(options)
        if not self.current() or self.verified is not self.link.message_session:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Reconnect W2 Link')
        try:
            version, feature, option = value
            require(version == 1 and (not option or feature in (6, 8, 10)))
            self.start(feature, option)
        except (ValueError, OSError) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'Watch busy or request unavailable') from exc

    def start(self, feature, option):
        link = self.link
        w = link.watch
        if feature == 2:
            link.turns.enabled = link.turns.direct = True
        elif feature == 3:
            link.files.refresh(link)
            if link.files.state in FINISHED:
                link.close_files()
            require(link.files.state in ('-', 'R'))
            link.files.open(direct=True)
        elif feature == 4:
            link.preview.allow()
        elif feature == 5:
            link.find.arm()
            require(link.find.armed)
        elif feature == 8:
            d = link.design
            d.tick()
            require(option in SCOPES and d.phase != REVIEW and (d.phase != EDITING or d.direct))
            d.reset()
            d.scope = option
            d.allow(direct=True)
            require(d.phase == EDITING)
        elif feature == 10:
            out = link.backup_out
            out.tick()
            require(option < len(KINDS) and out.available and (not out.state or out.direct))
            data = w.prepare_backup(KINDS[option]).text.encode()
            out.clear()
            out.offer(link.allowed, data, direct=True)
        elif feature == 7 and link.shot.phase == READY and not link.shot.live:
            # A locally shared still takes precedence over starting live view.
            require(link.shot.allowed)
        else:
            self.foreground(feature, option)
        w.dirty = True

    def foreground(self, feature, option):
        link = self.link
        w = link.watch
        page = {6: PAGES.get(option), 7: 'screenshot', 9: 'phoneapps', 12: 'smart'}.get(feature)
        require(page and not (w.ringing or w.recording or w.concealed or w.cover_due()
                              or w.speech.curtain or w.speech.armed or w.speech.entering
                              or w.mode_dim or w.workout_locked or link.find.ringing
                              or link.control.phase or link.home.phase or link.shot.phase
                              or link.backup_out.state))
        require(w.page not in ('editor', 'app', 'linkswitch', 'linkrevoke', 'ring', 'calls', 'torch'))
        if feature == 7:
            require(w.page in PUBLIC or w.page in ('companion', 'linkinfo', 'remotes', 'screenshot',
                                                  'linkstatus', 'phoneapps', 'phoneslides', 'phonecamera',
                                                  'smart', 'phoneturn', 'phonetime', 'phonefile'))
        if w.dimmed:
            w.resume_display()
        w.last = time.monotonic()
        link.app_access.end()
        w.push(page)
        if feature == 6:
            link.control.arm(option)
            require(link.control.phase)
        elif feature == 7:
            link.shot.start_live()
            require(link.shot.live)
        elif feature == 9:
            link.app_access.begin(link.allowed)
            require(link.app_access.sid)
        else:
            link.home.arm()
            require(link.home.phase)
