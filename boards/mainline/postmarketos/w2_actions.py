"""Local action descriptions, key/touch exploration and reversible watch-face commands."""
from dataclasses import dataclass, replace
from gettext import translation
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, SOFT, TEXT, face
from w2_pocket import MAX_VALUE
from w2_speech import Reader
from w2_text import shorten
from w2_timers import countdown, MAX_TIMERS

_ = translation('w2', fallback=True).gettext
DIM = [base + (n-base)//5 for base in (8, 12, 18) for n in range(256)]
TEA = 'timer.tea'
COUNT = 'tallies.add'
COMMANDS = {TEA: ('timer', _('Tea · 3 min')), COUNT: ('graph', _('Count +1'))}
# Direct manipulation, private editors, prompts and alarms keep their normal input.
EXPLORE = frozenset(('home', 'launcher', 'settings', 'display', 'access', 'explorekeys',
                     'prefhub', 'prefresults', 'prefchanged', 'prefgroups', 'prefreview', 'prefdone',
                     'faces', 'faceconfig', 'facemore', 'favorites', 'actionsetup',
                     'goalrings', 'ringgoal', 'daylog', 'dayweek', 'daytotals', 'daydetail',
                     'focustimer', 'focusedit', 'focustoday', 'focusstop',
                     'inbox', 'detail', 'previews', 'alertoptions', 'senders',
                     'devices', 'phonefile', 'savedfiles', 'smart', 'smartlight', 'smartscene',
                     'wallet', 'walletmanage', 'walletpictures', 'walletimport', 'walletdate', 'walletreview',
                     'walletpass', 'walletdetails', 'walletproblem', 'walletremove',
                     'daylight', 'suncities', 'sundate', 'suntimes', 'sunevent', 'suncityerror',
                     'dayoptions', 'daycare', 'daywater', 'daysleep', 'daystart', 'daytrip', 'dayexport',
                     'facefields', 'livesettings', 'liveoptions', 'liveitems', 'liveorder', 'liveplace',
                     'facestatus', 'studio', 'studiofiles', 'studioreview', 'studioexport',
                     'actionresult', 'timer', 'timers', 'wakerules', 'wakelive', 'wakeprivacy'))


@dataclass(frozen=True)
class Action:
    key: str
    name: str
    owner: str
    role: str = 'button'
    value: str = ''
    reason: str = ''
    permission: str = 'local'
    effect: str = 'activate'
    undo: str = ''

    @property
    def enabled(self):
        return not self.reason

    @property
    def caption(self):
        hint = _('Tap again to open') if self.effect == 'open' else _('Tap again to use')
        return self.reason or self.value or hint


@dataclass
class Target:
    """Pair metadata with the local callback. Never deserialize a callback or export a private label."""
    action: Action
    run: object
    generation: int

    def __call__(self, x, y):
        self.run()


def open_app(page, name, permission=''):
    return Action('open.'+page, _(name), page, 'link', permission=permission or 'local', effect='open')


@dataclass
class Receipt:
    command: str
    title: str
    detail: str
    undo: object = None
    until: float = 0


class Actions:
    def init_actions(self):
        self.speech = Reader()
        self.action_choice = TEA
        self.receipt = None
        self.focus_stamp = None
        self.focus_caption = ''

    def action_target(self, fn, name, value='', role='button', action=None):
        if action is None:
            owner = self.visible_page
            # Positional IDs are local to the current view. Only explicit IDs can be portable.
            key = f'{owner}.{self.scroll}.{len(self.buttons)}'
            action = Action(key, _(str(name or _('Control'))), owner, role, str(value))
        return Target(action, fn, self.page_generation)

    def exploring(self):
        return (self.opts['explore_keys'] and self.page in EXPLORE and not self.concealed
                and not self.dimmed and not self.link.find.ringing and not self.ringing)

    def link_targets(self):
        if self.page.startswith('smart'):
            return self.link.home.revision
        if self.page in ('companion', 'linkinfo', 'linkstatus', 'linkfeature', 'linkreview', 'linkrevoke', 'linkswitch', 'phoneclears', 'pager'):
            return self.link.control_stamp

    def target_stamp(self, index):
        if not 0 <= index < len(self.buttons):
            return
        rect, target = self.buttons[index]
        if isinstance(target, Target) and target.generation == self.page_generation:
            # Countdown text changes every second. Preserve its snapshot until requested again.
            spec = target.action
            if self.page in ('timers', 'timer', 'focustimer') or self.mini_timer_visible():
                spec = replace(spec, value='')
            return (target.generation, self.visible_page, self.scroll, rect, spec, self.timer_targets(), self.alert_targets(), self.link_targets())

    def mark_action(self, index):
        self.focus = index
        self.focus_stamp = self.target_stamp(index)
        self.focus_caption = self.buttons[index][1].action.caption if self.focus_stamp else ''
        self.focus_until = self.last + (8 if self.exploring() else 5)
        if self.focus_stamp:
            self.speech.inspect(self, self.buttons[index][1].action)

    def paint_focus(self):
        if not 0 <= self.focus < len(self.buttons):
            return
        if self.focus_stamp is not None and self.focus_stamp != self.target_stamp(self.focus):
            self.focus = -1
            return
        rect, target = self.buttons[self.focus]
        self.d.rounded_rectangle(rect, 14, outline=GOLD, width=4)
        if not self.exploring() or not isinstance(target, Target) or time.monotonic() < self.inbox.banner_until:
            return
        # Preserve the selected target and redraw active sensor indicators above the scrim.
        y = 274 if rect[1]+rect[3] < 400 else 126
        selected = self.im.crop((rect[0], rect[1], rect[2]+1, rect[3]+1))
        self.im.paste(self.im.point(DIM))
        self.im.paste(selected, rect[:2])
        self.indicators(passive=True)
        self.d.rounded_rectangle((60, y-41, 340, y+41), 23, INK, GOLD, 2)
        title = shorten(target.action.name, 249, face(21).getlength)
        detail = shorten(self.focus_caption, 247, face(17).getlength)
        self.text(200, y-15, title, 21, TEXT)
        self.text(200, y+15, detail, 17, MINT)
        if target.action.value or target.action.reason:
            hint_y = 337 if y == 274 else 64
            self.d.rounded_rectangle((85, hint_y-13, 315, hint_y+13), 13, INK)
            self.text(200, hint_y, _('Tap again or press Power'), 15, SOFT)

    def draw_explorekeys(self, now):
        self.header(_('Explore'), action=True)
        self.chip(self.panel.action_x, 75, 46, 'Aa', lambda: self.push('textsample'),
                  CARD, BLUE, 44, 17)
        self.text(200, 128, _('Tap to read a control'), 20, MINT)
        self.text(200, 161, _('Tap again to use it'), 18)
        self.row_chip(215, 218, _('Spoken labels'), lambda: self.push('spoken'),
                      CARD, BLUE, 48, 18)
        self.text(200, 264, _('Other pages use one tap'), 16, BLUE)
        state = _('Turn off') if self.opts['explore_keys'] else _('Turn on')
        self.row_chip(313, 182, state, lambda: self.cycle('explore_keys'), MINT, INK, 50)

    def draw_spoken(self, now):
        reader = self.speech
        self.header(_('Spoken labels'))
        if reader.armed or reader.entering:
            self.text(200, 139, _('Press Power') if reader.armed else _('Starting curtain'), 22, MINT)
            self.text(200, 183, _('Check the exit key first'), 17)
            self.text(200, 213, _('Press again to show screen'), 17, SOFT)
            self.row_chip(286, 208, _('Cancel'), reader.cancel, CARD, BLUE, 52)
            return
        if reader.route:
            self.text(200, 125, _('Explore speech on'), 21, MINT)
            self.text(200, 159, _('Curtain hides the screen'), 17)
            self.text(200, 185, _('Power or Back reveals it'), 17, SOFT)
            self.row_chip(240, 250, _('Curtain · 30 seconds'), lambda: reader.arm(self), CARD, BLUE, 50, 17)
            self.row_chip(309, 203, _('Stop speech'), lambda: reader.off(self), MINT, INK, 50)
            return
        self.text(200, 124, _('Watch speaker only'), 20, MINT)
        self.text(200, 158, _('Public labels in English'), 17)
        self.text(200, 184, _('Turns on Explore'), 17, SOFT)
        busy = reader.sound or reader.pending
        self.text(200, 224, reader.status or _('Check volume first'), 18, GOLD, width=302)
        if reader.ready:
            self.pair_chip(130, 288, 129, _('Retry'), lambda: reader.test(self), CARD, BLUE, 52, 17)
            self.pair_chip(270, 288, 129, _('I heard it'), lambda: reader.enable(self), MINT, INK, 52, 17)
        elif reader.status == 'Check speaker':
            self.pair_chip(130, 288, 129, _('Volume'), lambda: self.push('sound'), CARD, BLUE, 52, 17)
            self.pair_chip(270, 288, 129, _('Retry'), lambda: reader.test(self), MINT, INK, 52, 17)
        elif busy:
            self.row_chip(288, 198, _('Cancel'), lambda: reader.off(self), CARD, BLUE, 52)
        else:
            self.row_chip(288, 211, _('Test speaker'), lambda: reader.test(self), MINT, INK, 52)

    def draw_textsample(self, now):
        from w2_shaping import SAMPLES, coverage
        self.header(_('Text test'), action=True)
        self.chip(self.panel.action_x, 75, 46, 'T9', lambda: self.push('wordlists'),
                  CARD, BLUE, 44, 16)
        counts = coverage()
        for i, sample in enumerate(SAMPLES):
            def try_text(value=sample):
                self.edit(_('Try text'), value, 64, lambda _: None)
            self.row_chip(126+46*i, 324, sample, try_text, CARD, TEXT, 42,
                          21 if self.opts['large'] else 19)
        complete = counts is not None and not any(counts)
        self.text(200, 349, _('Try editing') if complete else _('Font missing'), 15, MINT if complete else GOLD)

    def tea_row(self):
        return next((row for row in self.timers if row['id'] == self.opts['tea_id']
                     and row['name'] == 'Tea' and row['preset'] == 180 and not row['loop']), None)

    def command_description(self, key):
        if key == TEA:
            row = self.tea_row()
            reason = ''
            if row:
                if row['due'] is not None:
                    reason = _('Tea already running')
                elif row['uncertain'] or self.timer_paused(row):
                    reason = _('Check Tea in Timers')
            elif len(self.timers) >= MAX_TIMERS:
                reason = _('Timer list full')
            return Action(key, _('Start tea timer'), 'timer', value=_('3 minutes'), reason=reason,
                          effect='start', undo='timer.undo')
        if key == COUNT:
            row = self.pinned_counter()
            reason, value = '', _('Pinned counter')
            if not row:
                reason = _('Pin a counter first')
            elif row['value'] >= MAX_VALUE:
                reason = _('Counter at limit')
            elif not self.alerts_private:
                value = _('Current count')+' · '+str(row['value'])
            return Action(key, _('Add one to counter'), 'tallies', value=value, reason=reason,
                          effect='increment', undo='tallies.undo')
        raise ValueError('Unknown watch command')

    def favorite_target(self):
        key = self.opts['favorite_action']
        if key in COMMANDS:
            icon, title = COMMANDS[key]
            if key == TEA:
                title = _('Tea 3 min')
            return icon, title, self.command_description(key), lambda: self.run_favorite(key)
        app = self.registry.index[self.opts['favorite']]
        return app.icon, app.title, open_app(app.page, app.title, app.requires), lambda: self.push(app.page)

    def draw_actionsetup(self, now):
        key = self.action_choice
        spec = self.command_description(key)
        self.header(_('Favorite'))
        self.text(200, 130, spec.name, 21, MINT)
        self.text(200, 169, spec.value, 19, width=293)
        self.text(200, 205, _('From the watch face'), 17, SOFT)
        self.text(200, 232, _('Undo for 6 seconds'), 17, SOFT)
        if spec.reason:
            self.text(200, 265, spec.reason, 17, GOLD)

        def choose():
            self.opts['favorite_action'] = key
            self.go('facemore')

        self.row_chip(313, 192, _('Use on face'), choose, MINT, INK, 50)

    def start_tea(self):
        row = self.tea_row()
        created = row is None
        previous = self.opts['tea_id']
        if created:
            row = countdown('Tea', 180)
            self.timers.append(row)
            self.opts['tea_id'] = row['id']
        before = row.copy()
        self.invalidate_timer_alert(row)
        row.update(boot=self.boot_id, due=time.clock_gettime(time.CLOCK_BOOTTIME)+180)
        started = row.copy()

        def undo():
            if self.tea_row() is not row or started != row or time.clock_gettime(time.CLOCK_BOOTTIME) >= row['due']:
                return False
            if created:
                if self.timer is row:
                    return False
                self.detach_mini_timer(row)
                self.timers.remove(row)
                self.opts['tea_id'] = previous
            else:
                row.update(before)
            return True

        return _('Tea started'), _('3 minutes'), undo

    def add_one(self):
        row = self.pinned_counter()
        before = row.copy()
        history = self.tally_history.get(row['name'], []).copy()
        self.counter_change(1, row)
        after = self.tally_history[row['name']].copy()

        def undo():
            if (self.pinned_counter() is not row or row['name'] != before['name']
                    or row['value'] != before['value']+1 or self.tally_history.get(row['name']) != after):
                return False
            row.update(before)
            self.tally_history[row['name']] = history
            return True

        return _('Added one'), str(row['value']), undo

    def run_favorite(self, key):
        if (self.page not in ('home', 'actionresult') or self.concealed or self.dimmed
                or self.ringing or self.link.find.ringing or key != self.opts['favorite_action']
                or key not in COMMANDS):
            return
        if self.page == 'actionresult' and (not self.receipt or self.receipt.undo or self.receipt.command != key):
            return
        spec = self.command_description(key)
        if not spec.enabled:
            self.receipt = Receipt(key, spec.name, spec.reason)
        else:
            title, message, undo = self.start_tea() if key == TEA else self.add_one()
            self.receipt = Receipt(key, title, message, undo, time.monotonic()+6)
        if self.page != 'actionresult':
            self.push('actionresult')
        else:
            self.page_generation += 1
            self.focus = -1
            self.dirty = True

    def draw_actionresult(self, now):
        result = self.receipt
        self.header(_('Favorite'))
        if result is None:
            self.text(200, 194, _('No recent action'), 18, SOFT)
            return
        success = result.undo is not None
        self.text(200, 143, result.title, 23, MINT if success else GOLD, width=296)
        detail = _('Counter updated') if success and result.command == COUNT and self.alerts_private else result.detail
        self.text(200, 188, detail, 20)
        def handle():
            if self.page != 'actionresult' or self.receipt is not result:
                return
            if not success:
                self.run_favorite(result.command)
            elif time.monotonic() >= result.until or result.undo():
                self.back()
            else:
                self.receipt = Receipt(result.command, _('Action changed'), _('Check the app'))
                self.page_generation += 1
                self.focus = -1

        title = _('Undo') if success else _('Retry')
        spec = self.command_description(result.command)
        command = Action(spec.undo if success else 'retry.'+spec.key, title, spec.owner,
                         effect='undo' if success else 'retry')
        self.row_chip(248, 205, title, handle, MINT, INK, 51, spec=command)
        if success:
            self.row_chip(311, 174, _('Done'), self.back, CARD, BLUE, 45, 18)
        else:
            page = 'timers' if result.command == TEA else 'tallies'
            self.row_chip(311, 184, _('Timers') if page == 'timers' else _('Counters'),
                          lambda: self.push(page), CARD, BLUE, 45, 18)

    def action_tick(self, now):
        if (self.page == 'actionresult' and self.receipt and self.receipt.until
                and now >= self.receipt.until and not self.concealed and not self.dimmed):
            self.back()

