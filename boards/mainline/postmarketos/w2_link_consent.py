"""Review pairing choices and remember one W2 Link phone for bonded reconnects."""
import asyncio

from dbus_next import Message, MessageType

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, face
from w2_bluetooth import devices
from w2_link_pages import peer_label
from w2_text import shorten


CHOICES = (('messages', 'Messages in'), ('charge', 'Battery out'))
REVIEW = ('linkbonds', 'linkreview', 'linkrevoke')


class Consent:
    def __init__(self, link):
        self.link = link
        self.session = None
        self.task = None
        self.clear()

    def clear(self):
        if self.task and self.task != asyncio.current_task():
            self.task.cancel()
        self.task = self.selected = self.revoking = None
        self.peers = {}
        self.draft = {}
        self.note = ''

    def leave(self, old, page):
        if old not in REVIEW or old == page:
            return
        if old == 'linkbonds' and page == 'linkreview':
            return
        if old == 'linkreview' and page == 'linkbonds' and not self.task:
            self.selected = None
            self.draft.clear()
            return
        self.clear()

    def prepare(self):
        self.draft = {key: not self.link.pager and self.link.watch.opts.get('share_'+key, True)
                      for key, _ in CHOICES}

    def change(self, key):
        if not self.task and key in self.draft:
            self.draft[key] = not self.draft[key]
            self.link.watch.dirty = True

    def remember(self):
        link = self.link
        if link.allowed and not link.gadgetbridge and not link.pager:
            link.watch.opts['link_phone'] = dict(path=link.allowed,
                **{key: bool(link.enabled(key)) for key, _ in CHOICES})

    def forget(self, path):
        saved = self.link.watch.opts.get('link_phone', {})
        if path and saved.get('path') == path:
            self.link.watch.opts['link_phone'] = {}

    def approve(self, path, connected=None):
        link = self.link
        if not link.active or link.allowed or not self.draft:
            return False
        self.session = self.draft.copy()
        self.draft.clear()
        link.allowed = path
        link.connected = connected
        self.remember()
        link.failure = ''
        link.activity.reset()
        link.watch.dirty = True
        return True

    def manage(self):
        link = self.link
        if not link.active or link.pending:
            return
        self.clear()
        if link.allowed:
            self.revoking = link.message_session
            link.watch.push('linkrevoke')
        else:
            link.watch.push('linkbonds')
            self.check()

    def revoke(self):
        link = self.link
        if link.allowed and self.revoking is link.message_session:
            link.lost(True)
            link.activity.reset('Access revoked')
        link.watch.back()

    def review(self, peer):
        if not self.task and self.peers.get(peer.path) == peer:
            self.selected = peer
            self.prepare()
            self.link.watch.push('linkreview')

    def invalidate(self, path):
        if path not in self.peers:
            return
        del self.peers[path]
        if self.selected and self.selected.path == path:
            self.clear()
        self.note = 'Device changed'
        self.link.watch.dirty = True

    def check(self):
        w = self.link.watch
        if (self.task or w.dimmed or w.concealed or w.page not in ('linkbonds', 'linkreview')
                or not self.link.active or self.link.allowed or self.link.pending
                or not w.registry.supports('bluetooth')):
            return
        if not self.selected:
            self.peers.clear()
        self.note = ''
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.note = 'Check Bluetooth'
            return
        self.task = loop.create_task(self.read(w.page_generation))
        w.dirty = True

    async def read(self, generation):
        """Read the advertising adapter twice. Never scan, pair, trust or connect here."""
        link = self.link
        w = link.watch
        bus, owner, adapter = link.bus, link.owner, link.adapter
        try:
            if not bus or not owner or not adapter:
                raise ValueError
            msg = Message(destination=owner, path='/', interface='org.freedesktop.DBus.ObjectManager',
                          member='GetManagedObjects')
            reply = await asyncio.wait_for(bus.call(msg), 6)
            if (self.task != asyncio.current_task() or generation != w.page_generation
                    or not link.active or link.pending or link.allowed or w.dimmed or w.concealed
                    or link.bus != bus or link.owner != owner or link.adapter != adapter):
                return
            if reply.message_type != MessageType.METHOD_RETURN or reply.sender != owner:
                raise ValueError
            current = {d.path: d for d in devices(reply.body[0], adapter)
                       if d.connected and d.paired and d.bonded and not d.blocked and d.role != 'Bike sensor'}
            if w.page == 'linkbonds':
                self.peers = current
            elif w.page == 'linkreview' and self.selected:
                if current.get(self.selected.path) != self.selected:
                    self.invalidate(self.selected.path)
                elif self.approve(self.selected.path, True):
                    w.go('pager' if link.pager else 'linkinfo')
        except (asyncio.TimeoutError, OSError, ValueError, EOFError, IndexError):
            if self.task == asyncio.current_task():
                self.note = 'Check Bluetooth'
        finally:
            if self.task == asyncio.current_task():
                self.task = None
                w.dirty = True


class ConsentPages:
    def consent_choices(self, consent):
        for y, (key, label) in zip((191, 244), CHOICES):
            on = consent.draft.get(key, False)
            self.row_chip(y, 266, label + (' · On' if on else ' · Off'),
                          None if consent.task else lambda k=key: consent.change(k),
                          CARD, MINT if on else SOFT, 46, 17)

    def draw_pairing(self, now):
        link = self.link
        self.header('Match code?')
        if link.gadgetbridge or link.pager:
            self.text(200, 133, link.code, 39, BLUE)
        else:
            self.text(200, 114, link.code, 34, BLUE)
            self.text(200, 149, 'Trust phone for W2 controls', 16, GOLD)
        self.consent_choices(link.consent)
        self.pair_chip(133, 304, 124, 'Decline', lambda: link.answer(False), CARD, RED, 49, 17)
        self.pair_chip(267, 304, 124, 'Match', lambda: link.answer(True), MINT, INK, 49, 17)

    def draw_linkbonds(self, now):
        c = self.link.consent
        if c.peers and self.link.active:
            items = [('phone', (peer.name, ' · '+peer.address[-5:]), 'Review',
                      lambda p=peer: c.review(p)) for peer in c.peers.values()]
            items.append(('bt', 'Check again', '›', c.check))
            self.dial_menu('Saved devices', items)
            return
        self.header('Saved devices')
        self.text(200, 140, c.note or ('Checking…' if c.task else 'None connected'), 21, GOLD)
        self.text(200, 187, 'Connect a bonded phone', 18)
        self.text(200, 219, 'or pair from the phone.', 18, SOFT)
        if self.link.active:
            self.row_chip(293, 202, 'Check again', None if c.task else c.check, CARD, MINT, 48)
        else:
            self.row_chip(293, 202, 'Companion', lambda: self.go('companion'), height=48)

    def draw_linkreview(self, now):
        c = self.link.consent
        self.header('Allow phone?' if self.link.gadgetbridge or self.link.pager else 'Trust phone?')
        if not c.selected or not self.link.active:
            self.text(200, 184, 'Device changed', 22, GOLD)
            self.row_chip(274, 200, 'Back', self.back, height=48)
            return
        name = shorten(c.selected.name, 272, face(18).getlength)
        self.text(200, 119, c.note or name, 18, GOLD if c.note else BLUE)
        self.text(200, 147, c.selected.address, 16, SOFT)
        self.consent_choices(c)
        self.pair_chip(133, 304, 124, 'Cancel', self.back, CARD, SOFT, 49, 17)
        self.pair_chip(267, 304, 124, 'Checking…' if c.task else 'Allow',
                       None if c.task else c.check, MINT, INK, 49, 17)

    def draw_linkrevoke(self, now):
        link = self.link
        self.header('Revoke?')
        if not link.allowed or link.consent.revoking is not link.message_session:
            self.text(200, 180, 'Approval ended', 22, GOLD)
            self.row_chip(274, 200, 'Back', self.back, height=48)
            return
        self.text(200, 131, peer_label(link, self.alerts_private or self.charging), 20, BLUE)
        self.text(200, 175, 'End access to all features?', 19)
        self.text(200, 214, 'The Bluetooth bond stays.', 17, SOFT)
        self.row_chip(269, 204, 'Revoke', link.consent.revoke, RED, INK, 48)
        self.chip(200, 325, 159, 'Cancel', self.back, height=44)
