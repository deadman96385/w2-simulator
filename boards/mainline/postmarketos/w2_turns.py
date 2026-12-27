"""W2 Link phone directions. One volatile card, independent of notification sharing."""
from dataclasses import dataclass
import json
import re
from time import CLOCK_BOOTTIME, clock_gettime

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, face
from w2_asteroid import Characteristic
from w2_routes import length
from w2_text import measured_lines

TURNS = {'left': 'Turn left', 'right': 'Turn right', 'straight': 'Straight',
         'uturn': 'U-turn', 'slight-left': 'Bear left', 'slight-right': 'Bear right',
         'reroute': 'Rerouting', 'arrive': 'Arrived'}
TTL = 30


@dataclass(frozen=True)
class Turn:
    direction: str
    street: str
    metres: int
    eta: str
    received: float


class Directions:
    def __init__(self):
        self.sequence = self.cue = 0
        self.end()

    def end(self):
        self.enabled = self.expired = self.direct = False
        self.line = 0
        self.card = None

    def expire(self, now):
        if self.card and not 0 <= now-self.card.received < TTL:
            self.card = None
            self.expired = True
            return True
        return False

    def accept(self, raw, now):
        """True is a new cue. False is a silent edit. None is a duplicate."""
        if not self.enabled or not 1 <= len(raw) <= 256:
            raise ValueError
        item = json.loads(raw.decode('utf8'))
        if not isinstance(item, dict):
            raise ValueError

        def number(field, low, high):
            value = item.get(field)
            if type(value) is not int or not low <= value <= high:
                raise ValueError
            return value

        seq = number('seq', 1, 2**53-1)
        if seq <= self.sequence:
            return
        if item.get('turn') == 'stop' and set(item) == {'seq', 'turn'}:
            self.sequence = seq
            self.end()
            return False
        if set(item) != {'seq', 'cue', 'turn', 'street', 'metres', 'eta', 'age'}:
            raise ValueError
        cue = number('cue', 1, 2**53-1)
        if cue < self.cue:
            return
        age = number('age', 0, 86400)
        metres = number('metres', 0, 1000000)
        street, eta, turn = item['street'], item['eta'], item['turn']
        if not (isinstance(turn, str) and turn in TURNS and isinstance(street, str)
                and street.isprintable() and street.strip() and len(street) <= 80
                and isinstance(eta, str) and re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', eta)):
            raise ValueError
        self.sequence = seq
        if age >= TTL:
            self.card = None
            self.expired = True
            return False
        self.expired = False
        if not self.card or street.strip() != self.card.street or self.cue != cue:
            self.line = 0
        self.card = Turn(turn, street.strip(), metres, eta, now-age)
        changed = cue != self.cue
        self.cue = cue
        return changed


class TurnChannel(Characteristic):
    def __init__(self, link, service, uuid):
        super().__init__(link, service, uuid, ['write', 'encrypt-authenticated-write'])
        self.last = -1

    @method()
    @track_errors('turns')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F821,F722 - D-Bus signature
        link = self.link
        link.check(options)
        if not link.turns.enabled or link.gadgetbridge or self is not link.turn_channel:
            raise DBusError('org.bluez.Error.NotPermitted', 'Enable Phone turns on the watch')
        now = clock_gettime(CLOCK_BOOTTIME)
        if now-self.last < 1:
            raise DBusError('org.bluez.Error.NotPermitted', 'One update per second')
        try:
            changed = link.turns.accept(value, now)
        except (ValueError, RecursionError) as exc:
            raise DBusError('org.bluez.Error.InvalidArguments', 'Invalid turn') from exc
        if changed is None:
            return
        self.last = now
        link.note('turns')
        w = link.watch
        if changed and not (w.ringing or w.recording or w.inbox.is_quiet):
            w.buzz('turn')
            if (link.turns.direct and w.page in ('companion', 'home', 'linkinfo', 'linkstatus')
                    and not (w.dimmed or w.concealed or w.mode_dim or w.workout_locked
                             or link.shot.live or link.find.ringing)):
                w.push('phoneturn')


class TurnPages:
    def draw_phoneturn(self, now):
        self.header('Phone turns')
        link = self.link
        feed = link.turns
        now = clock_gettime(CLOCK_BOOTTIME)
        feed.expire(now)
        c = feed.card
        if not feed.enabled:
            self.text(200, 137, 'W2 Link', 24, MINT)
            self.text(200, 185, 'One card from your phone', 18)
            self.text(200, 222, 'Vibrates on a new cue', 17, SOFT)
            self.text(200, 253, 'Clears on disconnect', 17, SOFT)
            ready = link.active and not link.gadgetbridge
            if ready:
                self.chip(200, 313, 174, 'Allow turns', lambda: setattr(feed, 'enabled', True), MINT, INK)
            else:
                self.text(200, 310, 'Start W2 Link first', 18, GOLD)
            return
        if c:
            self.text(200, 130, TURNS[c.direction], 31, MINT, width=300)
            if c.direction != 'reroute':
                lines = [s for _, s in measured_lines(c.street, 300, face(21).getlength)]
                if len(lines) > 1:
                    self.text(200, 173, lines[feed.line]+' ›', 21, BLUE, width=330)
                    self.button((36, 151, 364, 195), lambda: setattr(feed, 'line', (feed.line+1) % len(lines)))
                else:
                    self.text(200, 173, c.street, 21, width=330)
                self.text(200, 216, length(c.metres) if c.direction != 'arrive' else 'Destination', 24, BLUE)
            else:
                self.text(200, 190, 'Waiting for a new route', 19, SOFT)
            self.text(200, 259, f'ETA {c.eta} · {int(now-c.received)}s old', 18, SOFT)
        else:
            self.text(200, 159, 'Update expired' if feed.expired else 'Waiting for phone', 22, GOLD)
            self.text(200, 208, 'No current instruction', 17, SOFT)
        self.chip(200, 316, 164, 'End', feed.end, CARD, RED, 50)

