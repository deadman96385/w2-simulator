"""W2 Link editing with phone or watch review, conflict checks and persistent Undo."""

from copy import deepcopy
import json
import struct
import time

from w2_link_activity import track_errors
from dbus_next import DBusError
from dbus_next.service import method

from w2_minis import FIELD_IDS
from w2_notifications import MODES as FORWARD
from w2_alert_views import LEVELS
from w2_asteroid import Characteristic
from w2_find import elapsed, token
from w2_services import durable_preferences, save

FACE, PLAN, BOTH = 1, 2, 3
SWITCH, ON_OFF = (False, True), ('Off', 'On')
MANAGE = {
    # Keep the existing scopes and byte assignments stable for saved presets.
    4: (
        ('timeout', 'Dim after', (15,45,90), ('15 sec','45 sec','90 sec')),
        ('return_clock', 'Return to clock', (-1,0,15,60,300), ('Resume','At once','15 sec','1 min','5 min')),
        ('ambient', 'Dim clock', SWITCH, ON_OFF),
        ('wake', 'Tap wake', SWITCH, ON_OFF),
        ('night', 'Nightstand', SWITCH, ON_OFF),
        ('large', 'Large text', SWITCH, ON_OFF),
        ('contrast', 'High contrast', SWITCH, ON_OFF),
        ('focus_keys', 'Key focus', SWITCH, ON_OFF),
        ('guide_large', 'Large reader text', SWITCH, ON_OFF),
        ('lap_key', 'Lap key', SWITCH, ON_OFF),
    ),
    8: (
        ('grouped', 'Group alerts', SWITCH, ON_OFF),
        ('swipe_dismiss', 'Swipe dismiss', SWITCH, ON_OFF),
        ('haptic', 'Haptic strength', ('Light','Medium','Strong'), ('Light','Medium','Strong')),
        ('taps', 'Tap feedback', SWITCH, ON_OFF),
        ('chime', 'Chime', SWITCH, ON_OFF),
        ('charge_notice', 'Charge alert', SWITCH, ON_OFF),
        ('low_threshold', 'Low battery', (0,5,10,15,20,25,30), ('Off','5%','10%','15%','20%','25%','30%')),
        ('today_focus', 'Today · Next up', SWITCH, ON_OFF),
        ('focus_quiet', 'Focus Quiet', SWITCH, ON_OFF),
        ('beat_motor', 'Beat vibration', SWITCH, ON_OFF),
    ),
    16: (
        ('auto_paused', 'Pause all rules', SWITCH, ON_OFF),
        ('Charger_enabled', 'Charger rule', SWITCH, ON_OFF),
        ('Charger_window', 'Charger time', ('Any time','After 21:00','Before 21:00'), ('Any time','After 21:00','Before 21:00')),
        ('Charger_action', 'Charger action', ('Open Nightstand','Show summary','Start Quiet'), ('Open Nightstand','Show summary','Start Quiet')),
        ('Workout_enabled', 'Workout rule', SWITCH, ON_OFF),
        ('Workout_window', 'Workout time', ('Any time','After 21:00','Before 21:00'), ('Any time','After 21:00','Before 21:00')),
        ('Workout_action', 'Workout action', ('Open Nightstand','Show summary','Start Quiet'), ('Open Nightstand','Show summary','Start Quiet')),
        ('minute_goal', 'Active minutes', range(5,181,5), (5,10,15,20,25,30,35,40,45,50,55,60,65,70,75,80,85,90,95,100,105,110,115,120,125,130,135,140,145,150,155,160,165,170,175,180)),
        ('move_goal', 'Move hours', range(1,25), (1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24)),
        ('briefing_hour', 'Briefing', range(-1,24), ('Off',)+tuple(f'{h:02d}:00' for h in range(24))),
    ),
    32: (
        ('forward_M', 'Messages', FORWARD, FORWARD),
        ('forward_C', 'Calendar', FORWARD, FORWARD),
        ('forward_R', 'Reminders', FORWARD, FORWARD),
        ('phone_clears', 'Phone dismissals', SWITCH, ON_OFF),
        ('preview_level', 'Alert previews', LEVELS, ('Full preview','Sender only','Count only')),
        ('cover_after', 'Privacy cover', (-1,0,15,60,300), ('Off','At dim','15 sec','1 min','5 min')),
        ('quiet', 'Manual Quiet', SWITCH, ON_OFF),
    ),
}
CLOSED, EDITING, REVIEW, APPLIED, KEPT, EXPIRED, UNDONE = range(7)
FIELDS = ('calendar', 'power', 'timer', 'weather', 'music', 'world', 'alarm',
          'sensors', 'workout', 'inbox', 'today', 'schedule') + FIELD_IDS
TICKS = ('All', 'Hours', 'Off')
STATUS = struct.Struct('>BBBBIH10B')
PROPOSAL = struct.Struct('>BBI10B')
EMPTY = (0,)*5
DEFAULT_PLAN = (5, 4, 8, 4, 3)
LIMITS = ((0, 30), (1, 60), (1, 60), (1, 20), (0, 30))


def valid_plan(values):
    return (isinstance(values, (list, tuple)) and len(values) == 5 and
            all(type(v) is int and a <= v <= b for v, (a, b) in zip(values, LIMITS)))


def intervals(plan):
    if not valid_plan(plan):
        raise ValueError('Invalid interval plan')
    warm, run, walk, rounds, cool = plan
    work = (('Run', run*15), ('Walk', walk*15))*rounds
    return ((('Warm up', warm*60),) if warm else ()) + work + ((('Cool down', cool*60),) if cool else ())


def duration(plan):
    return sum(n for _, n in intervals(plan))


def snapshot(w, scope):
    o = w.opts
    if scope in MANAGE:
        fields = MANAGE[scope]
        return tuple(values.index(w.preview_level if key == 'preview_level' else w.pref_value(key))
                     for key, _, values, _ in fields) + (0,)*(10-len(fields))
    face = (int(w.analog) | (int(w.twelve) << 1) | (int(o['face_buttons']) << 2),
            o['accent'], TICKS.index(o['ticks']), FIELDS.index(o['upper']), FIELDS.index(o['lower']))
    plan = o['custom_intervals']
    return (face if scope & FACE else EMPTY) + (tuple(plan) if scope & PLAN and valid_plan(plan) else EMPTY)


def valid(w, scope, values):
    if (type(scope) is not int or scope not in (FACE, PLAN, BOTH, *MANAGE) or len(values) != 10
            or any(type(n) is not int or n < 0 for n in values)):
        return False
    if scope in MANAGE:
        fields = MANAGE[scope]
        return not any(values[len(fields):]) and all(n < len(row[2]) for n,row in zip(values,fields))
    flags, accent, ticks, a, b = values[:5]
    if scope & FACE:
        if (flags > 7 or accent > 5 or ticks >= len(TICKS) or
                any(i >= len(FIELDS) or FIELDS[i] not in w.registry.fields for i in (a, b))):
            return False
    elif any(values[:5]):
        return False
    return valid_plan(values[5:]) if scope & PLAN and any(values[5:]) else not any(values[5:])


def update(w, scope, values, undo):
    """Save a complete preferences snapshot before publishing either section."""
    if not w.compatible or not valid(w, scope, values):
        raise ValueError('Settings unavailable')
    w.capture_settings()
    draft = deepcopy(w.opts)
    if scope in MANAGE:
        for index, (key, _, choices, _) in zip(values,MANAGE[scope]):
            if key == 'preview_level':
                draft.update(private=choices[index] != 'Full', count_only=choices[index] == 'Count')
            else:
                draft[key] = choices[index]
    if scope & FACE:
        flags, accent, ticks, upper, lower = values[:5]
        draft.update(use_dial=False, analog=bool(flags & 1), twelve=bool(flags & 2), face_buttons=bool(flags & 4),
                     accent=accent, ticks=TICKS[ticks], upper=FIELDS[upper], lower=FIELDS[lower])
    if scope & PLAN:
        draft['custom_intervals'] = list(values[5:]) if any(values[5:]) else []
    draft['design_undo'] = undo
    warning = False
    if w.target:
        text = json.dumps(draft)
        try:
            save(w.prefs_file, text)
        except OSError:
            # Directory sync can fail after the rename. Follow the actual published file.
            if w.prefs_file.read_text() != text:
                raise
            warning = True
        w.stored = draft
        if warning:
            w.prefs_error = 'Check storage'
            w.retry_save = time.monotonic() + 30
        else:
            w.settings_saved()
    # Keep unrelated, shared containers (for example the muted app list) alive.
    if scope & FACE:
        for key in ('analog', 'twelve', 'face_buttons', 'accent', 'ticks', 'upper', 'lower'):
            w.opts[key] = draft[key]
        if w.opts.get('use_dial'):
            w.native_face()
        w.analog, w.twelve = draft['analog'], draft['twelve']
    if scope & PLAN:
        w.opts['custom_intervals'] = draft['custom_intervals'].copy()
        if w.plan == 'Custom' and not draft['custom_intervals']:
            w.plan = 'Free'
    if scope in MANAGE:
        for key, *_ in MANAGE[scope]:
            if key == 'preview_level':
                w.opts.update(private=draft['private'], count_only=draft['count_only'])
                w.senders_revealed = False
            else:
                w.opts[key] = draft[key]
        if scope == 4:
            w.timeout = draft['timeout']
        elif scope == 8:
            w.low = False
            w.last_power = 0
        elif scope == 32:
            w.inbox.quiet = draft['quiet']
            w.inbox.banner_until = 0
    w.opts['design_undo'] = deepcopy(undo)
    w.dirty = True
    return warning


def previous(w):
    item = w.opts.get('design_undo')
    if not isinstance(item, dict):
        return
    scope, old, new = (item.get(k) for k in ('scope', 'before', 'after'))
    if (isinstance(old, list) and isinstance(new, list) and valid(w, scope, old)
            and valid(w, scope, new) and tuple(new) == snapshot(w, scope)):
        return scope, tuple(old)


class Design:
    def __init__(self, link):
        self.link = link
        self.scope = FACE
        self.reset()

    def reset(self, phase=CLOSED):
        self.direct = False
        self.review_snapshot = None
        self.reviewed = set()
        self.phase = phase
        self.base = self.draft = self.checked = self.peer = None
        self.until = self.selected = 0
        if phase not in (APPLIED, KEPT, EXPIRED, UNDONE):
            self.ident = 0
        self.error = ''
        self.link.watch.dirty = True

    @property
    def online(self):
        return self.link.find.online and not self.link.gadgetbridge

    def allow(self, *, direct=False):
        w = self.link.watch
        if not self.online or not w.compatible or self.phase in (EDITING, REVIEW):
            return
        self.reset(EDITING)
        self.direct = direct
        self.ident = token()
        self.peer = self.link.allowed
        self.until = elapsed()+300
        self.base = snapshot(w, self.scope)

    def tick(self):
        if self.phase in (EDITING, REVIEW):
            if not self.online or self.peer != self.link.allowed:
                self.reset()
            elif elapsed() >= self.until:
                self.reset(EXPIRED)

    def report(self):
        self.tick()
        w = self.link.watch
        flags = mask = 0
        if self.phase == EDITING:
            mask = sum(1 << i for i, key in enumerate(FIELDS) if key in w.registry.fields)
            flags = (int(w.panel.square) | int(w.opts['reverse']) << 1 |
                     int(w.weather_book.fahrenheit) << 2 | int(durable_preferences()) << 3)
        return STATUS.pack(1, self.phase, self.scope if self.ident else 0, flags,
                           self.ident, mask, *(self.base if self.phase == EDITING else EMPTY*2))

    def receive(self, raw):
        self.tick()
        version, scope, ident, *values = PROPOSAL.unpack(raw)
        if (version != 1 or self.phase != EDITING or ident != self.ident or scope != self.scope
                or not valid(self.link.watch, scope, values) or tuple(values) == self.base):
            raise ValueError()
        self.draft = tuple(values)
        self.phase = REVIEW
        self.until = elapsed()+300
        if self.direct:
            # The phone reviewed this exact base. Never replace a concurrent watch edit.
            self.checked = self.base
            self.apply()
            if self.phase != APPLIED:
                self.reset(KEPT)
                raise ValueError('Reload settings')
        self.link.note('design')

    def changes(self):
        if self.phase != REVIEW:
            return ()
        current = snapshot(self.link.watch, self.scope)
        return tuple(i for i, (a, b, c) in enumerate(zip(self.base, current, self.draft))
                     if a != c or b != c)

    def check(self):
        self.tick()
        if self.phase == REVIEW:
            if self.scope in MANAGE and (self.review_snapshot != snapshot(self.link.watch,self.scope)
                    or any(i not in self.reviewed for i in self.changes())):
                return False
            self.checked = snapshot(self.link.watch, self.scope)
            self.error = ''
            return True
        return False

    def apply(self, replace=False):
        self.tick()
        if self.phase != REVIEW or self.checked is None:
            return
        w = self.link.watch
        latest = snapshot(w, self.scope)
        if latest != self.checked:
            self.checked = None
            self.error = 'Changed · review again'
            return
        if (latest != self.base) != replace:
            return
        if latest == self.draft:
            self.reset(KEPT)
            return
        undo = dict(scope=self.scope, before=list(latest), after=list(self.draft))
        try:
            warning = update(w, self.scope, self.draft, undo)
        except (ValueError, OSError):
            self.error = 'Cannot save · retry'
            return
        self.reset(APPLIED)
        if warning:
            self.error = 'Check storage'

    def undo(self):
        w = self.link.watch
        item = previous(w)
        if not item or self.phase in (EDITING, REVIEW):
            return
        try:
            warning = update(w, *item, {})
        except (ValueError, OSError):
            self.error = 'Cannot undo · retry'
            return
        self.reset(UNDONE)
        if warning:
            self.error = 'Check storage'


class DesignChannel(Characteristic):
    def __init__(self, link, path, uuid):
        super().__init__(link, path, uuid, ['read', 'write', 'encrypt-authenticated-read',
                                           'encrypt-authenticated-write'])

    def check(self, options):
        self.link.check(options)
        if self.link.design_channel is not self or self.link.gadgetbridge:
            raise DBusError('org.bluez.Error.NotAuthorized', 'Start W2 Link')

    @method()
    @track_errors('design')
    def ReadValue(self, options: 'a{sv}') -> 'ay':  # noqa: F722,F821
        self.check(options)
        return self.link.design.report()

    @method()
    @track_errors('design')
    def WriteValue(self, value: 'ay', options: 'a{sv}'):  # noqa: F722,F821
        self.check(options)
        try:
            self.link.design.receive(bytes(value))
        except (ValueError, struct.error) as exc:
            raise DBusError('org.bluez.Error.NotPermitted', 'Refresh watch editor') from exc
