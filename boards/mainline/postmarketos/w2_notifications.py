"""The watch's freedesktop notification server and bounded local history."""
from dataclasses import dataclass
import time

from w2_text import prefix
from dbus_next.service import ServiceInterface, method, signal


KINDS = {'M': 'Messages', 'C': 'Calendar', 'R': 'Reminders'}
MODES = ('On', 'Quiet', 'Off')


def policy(watch, kind):
    mode = getattr(watch, 'opts', {}).get('forward_' + kind)
    return mode if mode in MODES else 'On'


@dataclass
class Notice:
    id: int
    app: str
    title: str
    body: str
    stamp: str
    unread: bool = True
    silent: bool = False
    actions: tuple = ()
    source: tuple = ('watch',)
    revision: int = 1
    order: int = 0
    local_action: object = None
    allow_chime: bool = True
    offline: bool = False
    action_lost: bool = False
    slot: int = 1
    mirror: str = ""
    on_dismiss: object = None

    @property
    def group_key(self):
        # Phone IDs distinguish messages, not senders. Internal producers
        # (including multiple countdowns) share one app group on this watch.
        if self.source[0] == 'asteroid':
            return self.app, self.source[:-1]
        if self.source[0] in ('desktop', 'w2link'):
            return self.app, self.source
        return self.app or 'Watch'


def display_fields(app, title, body):
    return tuple(' '.join(prefix(text, limit).split())
                 for text, limit in ((app, 64), (title, 128), (body, 512)))


class Inbox(ServiceInterface):
    def __init__(self):
        super().__init__('org.freedesktop.Notifications')
        self.items = []
        self.pending = []
        self.until = 0
        self.serial = 0
        self.quiet = False
        self.mode_quiet = False
        self.focus_quiet = False
        self.rule_quiet = False
        self.muted = []
        self.banner_until = 0
        self.changed = True

    @property
    def is_quiet(self):
        return self.quiet or self.mode_quiet or self.focus_quiet or self.rule_quiet

    def current(self):
        return self.items + self.pending

    def group_label(self, item):
        # Disambiguate display names without revealing a peer path or bus ID.
        name = item.app or 'Watch'
        if any(n.app == item.app and n.slot != item.slot for n in self.current()):
            return f'#{item.slot} {name}'
        return name

    def retire_sender(self, sender):
        retired = False
        for item in self.current():
            if item.source == ('desktop', sender) and item.actions:
                item.actions = ()
                item.action_lost = True
                self.changed = retired = True
        return retired

    def disconnect_phone(self):
        # Only one peer is approved at a time. Retain history, including an
        # item temporarily hidden for Undo. A new connection proves nothing
        # about whether any particular notification is still on the phone.
        for item in self.current():
            if item.source[0] in ('asteroid', 'w2link') and not item.offline:
                item.offline = True
                if self.items and self.items[0] is item:
                    self.banner_until = 0
                self.changed = True

    def hide(self, selection, now):
        # Defer D-Bus closure briefly, allowing Undo without reconstructing an action.
        self.expire(float('inf'))
        ids = {id(n) for n in selection}
        self.pending = [n for n in self.items if id(n) in ids]
        self.items = [n for n in self.items if id(n) not in ids]
        self.until = now + 6
        self.banner_until = 0
        self.changed = True

    def expire(self, now):
        if self.pending and now >= self.until:
            for item in list(self.pending):
                self.close(item.id)
                if item.on_dismiss:
                    item.on_dismiss()

    def undo(self):
        self.expire(time.monotonic())
        self.items = sorted(self.current(), key=lambda item: -item.order)
        self.pending = []
        self.changed = True

    def post(self, app, title, body='', replaces=0, timeout=-1, *, silent=False, actions=(), source=('watch',), local_action=None, allow_chime=True):
        self.expire(time.monotonic())
        self.serial += 1
        previous = next((n for n in self.current() if n.id == replaces and n.source == source), None)
        ident = previous.id if previous else self.serial
        revision = previous.revision + 1 if previous else 1
        if previous:
            self.items = [n for n in self.items if n is not previous]
            self.pending = [n for n in self.pending if n is not previous]
        if len(self.current()) == 20:
            self.close(min(self.current(), key=lambda n: n.order).id, 1)
        clean = lambda text: ' '.join(text.split())
        pairs = tuple((key, prefix(clean(label), 32)) for key, label in zip(actions[::2], actions[1::2])
                      if key and label.strip() and len(key) <= 128)[:4]
        self.items.insert(0, Notice(ident, *display_fields(app, title, body),
                                    time.strftime('%H:%M'), silent=silent, actions=pairs,
                                    source=source, revision=revision, order=self.serial, local_action=local_action,
                                    allow_chime=allow_chime))
        fresh = self.items[0]
        peers = [n for n in self.current()[1:] if n.app == fresh.app]
        if previous and previous.group_key == fresh.group_key:
            fresh.slot = previous.slot
        else:
            # Undo holds a slot until it expires. No mapping survives eviction.
            used = {n.slot for n in peers}
            same = next((n for n in peers if n.group_key == fresh.group_key), None)
            fresh.slot = same.slot if same else next(i for i in range(1, len(used)+2) if i not in used)
        self.banner_until = 0 if self.is_quiet or self.items[0].app in self.muted else time.monotonic() + (
            min(10, timeout / 1000) if timeout > 0 else 4)
        self.changed = True
        return ident

    def close(self, ident, reason=2, source=None):
        for item in self.current():
            owner = item.source if isinstance(source, tuple) else item.source[0]
            if item.id != ident or (source and owner != source):
                continue
            if self.items and item is self.items[0]:
                self.banner_until = 0
            (self.pending if item in self.pending else self.items).remove(item)
            if item.source[0] == 'desktop':
                self.NotificationClosed(ident, reason)
            self.changed = True
            break

    @method()
    def GetCapabilities(self) -> 'as':
        return ['body', 'persistence', 'actions']

    @method()
    def GetServerInformation(self) -> 'ssss':
        return ['W2', 'AllCall W2 watch shell', '1.0', '1.2']

    @method()
    def Notify(self, app: 's', replaces: 'u', icon: 's', summary: 's', body: 's',
               actions: 'as', hints: 'a{sv}', timeout: 'i') -> 'u':
        return self.post(app, summary, body, replaces, timeout, actions=actions, source=('desktop', app[:64]))

    @method()
    def CloseNotification(self, ident: 'u'):
        self.close(ident, 3, 'desktop')

    def invoke(self, item, key):
        if not any(n is item for n in self.items) or key not in dict(item.actions):
            return False
        if item.local_action is not None:
            # Only in-process producers can supply handlers. Consume before dispatch.
            self.close(item.id)
            item.local_action(key)
        else:
            self.ActionInvoked(item.id, key)
            self.close(item.id)
        return True

    @signal()
    def ActionInvoked(self, ident, key) -> 'us':
        return [ident, key]

    @signal()
    def NotificationClosed(self, ident, reason) -> 'uu':
        return [ident, reason]
