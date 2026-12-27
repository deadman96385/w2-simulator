"""An approved phone may choose one app while the watch displays the grant."""
from math import ceil
import struct

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_actions import open_app
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_asteroid import Characteristic
from w2_find import elapsed, token
from w2_find_pages import target


# Stable bit positions for protocol 1. Never send an arbitrary route, UI text or a callback.
PAGES = ('timer', 'stop', 'calc', 'power', 'battery', 'performance', 'system', 'haptics')
OFFER = struct.Struct('>BBBI')
PICK = struct.Struct('>BBI')
STOP = 255


def choices(w):
    for index, page in enumerate(PAGES):
        app = w.registry.index.get(page)
        if app and app.page == page and (not app.requires or w.registry.supports(app.requires)):
            yield index, open_app(page, app.title, app.requires)


def revision(w):
    # Keep identity and deadlines local. A changing display value does not change the task.
    return (w.page_generation, w.timer['id'], tuple((t['id'], t['due'], t['left']) for t in w.timers),
            w.stop_session, w.started, id(w.training), id(w.player.job), id(w.pod_job),
            id(w.native.app), w.mpd_playing, w.radio.fd, w.beating, id(w.link.media_session),
            tuple(route for _, _, route in w.ongoing()))


class AppAccess:
    def __init__(self, link):
        self.link = link
        self.peer = self.initial = None
        self.until = self.sid = self.left = self.mask = 0
        self.status = ''

    def eligible(self):
        link = self.link
        w = link.watch
        return (w.page == 'phoneapps' and w.registry.supports('bluetooth') and link.find.online
                and not link.gadgetbridge and not link.pending and not w.alerts_private
                and not w.ringing and not w.dimmed and not w.concealed and not w.mode_dim
                and not link.find.ringing and not w.recording and not link.control.phase
                and not link.shot.phase)

    def begin(self, peer):
        if self.sid or not self.eligible() or peer != self.link.allowed:
            return
        w = self.link.watch
        self.mask = sum(1 << i for i, _ in choices(w))
        if not self.mask:
            return
        self.status = ''
        self.peer = self.link.allowed
        w.focus = -1
        w.buttons = []
        self.initial = revision(w)
        self.sid = token()
        self.left = min(60, w.timeout)
        self.until = elapsed()+self.left
        w.dirty = True

    def end(self, message='Stopped'):
        if self.sid:
            self.status = message
            w = self.link.watch
            if w.page == 'phoneapps':
                w.focus = -1
                w.buttons = []
            w.dirty = True
        self.peer = self.initial = None
        self.sid = self.mask = self.left = self.until = 0

    def tick(self):
        if not self.sid:
            return
        w = self.link.watch
        remaining = ceil(self.until-elapsed())
        if (not self.eligible() or self.link.allowed != self.peer or revision(w) != self.initial
                or self.mask != sum(1 << i for i, _ in choices(w))):
            self.end('Session ended')
        elif remaining <= 0:
            self.end('Expired')
        elif self.left != remaining:
            self.left = remaining
            w.dirty = True

    def read(self):
        self.tick()
        return OFFER.pack(1, self.left, self.mask, self.sid)

    def select(self, raw):
        self.tick()
        version, index, sid = PICK.unpack(raw)
        if version != 1 or not self.sid or self.sid != sid:
            raise ValueError()
        if index == STOP:
            self.end('Phone stopped')
            return
        w = self.link.watch
        action = dict(choices(w)).get(index)
        if not action or not self.mask & (1 << index) or action.effect != 'open':
            raise ValueError()
        self.end('')
        self.link.note('apps')
        w.go('home')
        w.push(action.owner)


class AppChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def check(self, options):
        self.link.check(options)
        if self.link.app_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')

    @method()
    @track_errors('apps')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        self.check(options)
        return self.link.app_access.read()

    @method()
    @track_errors('apps')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.check(options)
        try:
            self.link.app_access.select(bytes(value))
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'Check the watch') from exc


class AppAccessPages:
    def draw_phoneapps(self, now):
        session = self.link.app_access
        session.tick()
        self.header('Phone apps')
        self.text(200, 126, target(self.link), 19, BLUE, width=245)
        if session.sid:
            self.text(200, 173, 'Choose on phone', 22, MINT)
            self.text(200, 217, f'{session.left} s', 34)
            self.text(200, 257, 'Ends when dimmed', 17, SOFT)
            self.row_chip(313, 174, 'Stop', session.end, RED, INK, 50, 19)
            return
        self.text(200, 166, 'Open one watch app', 21, MINT)
        self.text(200, 197, 'No screen contents sent', 17, SOFT)
        self.row_chip(242, 233, 'Review apps', lambda: self.push('accesslist'), CARD, BLUE, 45, 18)
        if session.eligible():
            peer = self.link.allowed
            self.row_chip(309, 194, 'Allow once', lambda: session.begin(peer), MINT, INK, 47, 18)
            self.text(200, 350, session.status or f'Up to {min(self.timeout, 60)} s', 15, GOLD)
        else:
            status = 'Connect W2 Link' if not self.link.find.online or self.link.gadgetbridge else 'Unavailable'
            self.text(200, 307, status, 18, GOLD)

    def draw_accesslist(self, now):
        self.dial_menu('Allowed apps', [(self.registry.index[spec.owner].icon, spec.name, '', None)
                                        for _, spec in choices(self)])
