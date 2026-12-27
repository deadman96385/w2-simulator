"""Per-app return policy, live task identity and a local privacy curtain."""
from dataclasses import dataclass
import time

from w2_art import BLUE, CARD, INK, MINT, SOFT, TEXT

RETURN = {-1: 'Resume', 0: 'At once', 15: '15 sec', 60: '1 min', 300: '5 min'}
COVER = {**RETURN, -1: 'Off', 0: 'At dim'}
LIVE = {'training': 'Workout', 'navigation': 'Navigation', 'stop': 'Stopwatch', 'audio': 'Playback'}
ALERTS = ('ring', 'ringlist')
OWNER = {'trailguide': 'gps', 'routemap': 'gps', 'phoneturn': 'companion',
         'musicphone': 'music', 'audiocenter': 'music', 'laplist': 'stop',
         'workoutsensors': 'workout', 'workoutlock': 'workout', 'finishworkout': 'workout', 'detail': 'inbox', 'alertoptions': 'inbox'}
SENSITIVE = {'plans', 'planedit', 'planminutes', 'planeffect', 'planwhen', 'contextreview', 'planremove','inbox', 'detail', 'alertoptions', 'today', 'schedule', 'calendar', 'agenda', 'tasks',
             'workout', 'workoutsensors', 'workoutlock', 'finishworkout', 'app', 'widgets', 'audiocenter'}


def elapsed():
    # A grace period continues through system sleep and ignores wall-clock changes.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


@dataclass(frozen=True)
class Sleep:
    at: float
    page: str
    app: str
    private: bool
    task: tuple | None


def destination(delay, age, original, current, live):
    if original:
        # Never reopen controls for a different job, even with Resume selected.
        if not current or original[0] != current[0] or original[1] is not current[1]:
            return 'home'
        if original[0] in live:
            return 'resume'
    return 'home' if 0 <= delay <= age else 'resume'


class Wake:
    def init_wake(self):
        o = self.opts
        o['return_apps'] = {k: v for k, v in o['return_apps'].items()
                            if k in self.registry.index and type(v) is int and v in RETURN}
        o['return_live'] = [k for k in LIVE if k in o['return_live']]
        self.sleep_record = self.saved_position = self.cover_task = None
        self.concealed = False
        self.wake_app = 'notes' if 'notes' in self.registry.index else next(iter(self.registry.index))

    def wake_owner(self):
        page = self.visible_page
        if page == 'app' and self.native.app:
            if self.native.document:
                return 'reader'
            return 'terminal' if self.native.app.name == 'Terminal' else 'tools'
        seen = set()
        while page and page not in seen:
            seen.add(page)
            if page in self.registry.index:
                return page
            if page in OWNER:
                return OWNER[page]
            page = self.parents.get(page)
        return ''

    def wake_task(self):
        page = self.visible_page
        if page in ('workout', 'workoutsensors', 'workoutlock', 'finishworkout') and self.training:
            return 'training', self.training
        if page in ('stop', 'laplist') and self.started is not None:
            return 'stop', self.stop_session
        if page == 'trailguide' and self.trail:
            return 'navigation', self.trail
        if page == 'routemap' and self.map_view:
            return 'navigation', self.map_view
        if page == 'phoneturn' and self.link.turns.card:
            from w2_turns import TTL
            if 0 <= elapsed()-self.link.turns.card.received < TTL:
                return 'navigation', self.link.media_session
        if (page == 'musicphone' and self.remote_owner and self.remote_track
                and self.phone_peer() == self.remote_owner):
            return 'audio', self.remote_owner
        if page in ('music', 'mpd', 'fm', 'podcasts', 'podmarks', 'audiocenter', 'audio', 'recorder'):
            source = self.source()
            if (source and source.token is not None
                    and (page in ('audiocenter', 'audio', source.page)
                         or (page == 'podmarks' and source.page == 'podcasts'))):
                return 'audio', source.token

    def return_delay(self, app):
        return self.opts['return_apps'].get(app, self.opts['return_clock'])

    def private_wake(self):
        if self.page == 'home':
            return (self.opts['date_travel'] or bool(self.opts['plans']) or self.opts['upper'] != 'calendar'
                    or self.opts['lower'] != 'power' or bool(self.ongoing()))
        return (self.cover_on_dim() or self.page == 'widgets' or self.visible_page in SENSITIVE
                or self.wake_owner() in SENSITIVE or self.page.startswith('event')
                or self.page in ('monthday', 'terminal', 'recentdocs', 'notebooks'))

    def start_dim(self):
        if self.page.startswith('smart'):
            self.link.home.end('Screen dimmed')
            if self.page != 'smart':
                self.go('smart')
        if self.page == 'editor' and self.parents.get('editor', '').startswith('wallet'):
            self.go('wallet')
        if self.page.startswith('wallet'):
            self.wallet_hide()
        if self.page in ('ringgoal', 'dayerase', 'dayexport', 'daystart', 'focusstop', 'focusclear'):
            self.back()
        if self.page == 'liveplace':
            self.back()
        if self.page in ('studioreview', 'studioview', 'studiodim'):
            self.go('studio')
        if self.page == 'clockconfirm':
            self.back()
        if self.page in ('prefreview', 'prefconfirm'):
            self.go('prefgroups')
        if self.page == 'usbconfirm':
            self.go('usb')
        if self.page == 'pairing':
            self.link.answer(False)
            self.link.code = ''
        if self.page in ('linkbonds', 'linkreview', 'linkrevoke', 'linkswitch'):
            self.link.consent.clear()
            self.go('linkinfo')
        if self.bt.action in ('Pair', 'Connect', 'Read', 'Scan'):
            self.bt.cancel()
        self.senders_revealed = False
        if self.page == 'editor' and self.parents.get('editor') == 'inbox':
            self.go('inbox')
        if self.page == 'alertoptions' or (self.page == 'detail' and self.hidden_titles):
            self.go('inbox')
        self.stop_instruments()
        if self.page == 'buzzpreview':
            self.stop_preview()
        self.sleep_record = Sleep(elapsed(), self.page, self.wake_owner(), self.private_wake(), self.wake_task())
        self.focus = -1
        self.buttons = []
        self.face_press = None
        self.brightness(3)
        self.dimmed = True
        self.page_generation += 1
        self.dirty = True

    def cover_due(self):
        record = self.sleep_record
        delay = self.opts['cover_after']
        return bool(record and record.private and 0 <= delay <= elapsed()-record.at)

    def resume_display(self, deliberate=False):
        record = self.sleep_record
        cover = self.concealed or self.cover_due()
        self.dimmed = False
        self.last = time.monotonic()
        self.brightness(self.level)
        self.sleep_record = None
        self.dirty = True
        self.buttons = []
        self.focus = -1
        self.page_generation += 1
        if record and self.page == record.page and self.page not in ('home', 'night', 'pairing', *ALERTS):
            result = destination(self.return_delay(record.app), elapsed()-record.at, record.task,
                                 self.wake_task(), self.opts['return_live'])
            if result == 'home':
                if self.scroll and self.max_scroll and self.page not in ('editor', 'app'):
                    self.saved_position = self.page, self.scroll
                # Use normal lifecycle handling, including Notes and SMS draft commits.
                self.go('home')
        if cover:
            self.hide_content()
        elif self.page == 'briefplan':
            self.load_brief_services()
        elif deliberate:
            self.wake_briefing()

    def hide_content(self):
        if not self.concealed:
            self.cover_task = self.wake_task()
        self.concealed = True
        self.focus = -1
        self.buttons = []
        self.face_press = None
        self.inbox.banner_until = 0
        self.page_generation += 1
        self.dirty = True

    def reveal_content(self, home=False):
        if self.cover_task:
            current = self.wake_task()
            home = home or destination(-1, 0, self.cover_task, current, ()) == 'home'
        self.cover_task = None
        self.concealed = False
        self.buttons = []
        self.focus = -1
        self.inbox.banner_until = 0
        self.page_generation += 1
        if home:
            self.go('home')
        elif self.page == 'briefplan':
            self.load_brief_services()
        self.dirty = True

    def paint_cover(self):
        self.text(200, 139, time.strftime('%I:%M' if self.twelve else '%H:%M'), 52)
        self.text(200, 194, 'Content hidden', 18, SOFT)
        self.row_chip(249, 198, 'Reveal', self.reveal_content, MINT, INK, 48, 18)
        self.row_chip(310, 178, 'Watch face', lambda: self.reveal_content(True), CARD, BLUE, 45, 17)

    def draw_wakerules(self, now):
        o = self.opts
        self.dial_menu('On wake', [
            ('clock', 'Return to clock', RETURN[o['return_clock']], lambda: self.cycle('return_clock', tuple(RETURN))),
            ('grid', 'By app', str(len(o['return_apps'])), lambda: self.push('wakeapps')),
            ('graph', 'Live tasks', str(len(o['return_live'])), lambda: self.push('wakelive')),
            ('moon', 'Privacy', COVER[o['cover_after']], lambda: self.push('wakeprivacy')),
        ])
        self.chip(200, 355, 142, 'Preview', lambda: self.push('wakepreview'), CARD, MINT, 42, 17)

    def draw_wakeapps(self, now):
        def select(key):
            self.wake_app = key
            self.push('wakepreview')
        apps = sorted(self.registry.index.items(), key=lambda x: x[1].title.casefold())
        self.dial_menu('By app', [
            (app.icon, app.title, RETURN.get(self.opts['return_apps'].get(key), 'Default'),
             lambda k=key: select(k)) for key, app in apps
        ])

    def draw_wakelive(self, now):
        enabled = self.opts['return_live']
        def toggle(key):
            if key in enabled:
                enabled.remove(key)
            else:
                enabled.append(key)
        self.dial_menu('Keep active', [
            (icon, LIVE[k], 'On' if k in enabled else 'Off', lambda key=k: toggle(key))
            for k, icon in zip(LIVE, ('graph', 'gps', 'stop', 'music'))
        ])
        self.text(200, 351, 'While running', 15, SOFT)

    def draw_wakeprivacy(self, now):
        self.header('Privacy')
        self.text(200, 126, 'After private pages dim', 18, MINT)
        self.row_chip(178, 211, 'Cover · '+COVER[self.opts['cover_after']],
                      lambda: self.cycle('cover_after', tuple(COVER)), CARD, TEXT, 48, 18)
        self.text(200, 230, 'Hides content on wake.', 17)
        self.text(200, 258, 'Anyone can tap Reveal.', 17, SOFT)
        self.row_chip(314, 176, 'Hide now', self.hide_content, CARD, BLUE, 46, 17)

    def draw_wakepreview(self, now):
        key = self.wake_app
        self.header('Preview')
        overrides = self.opts['return_apps']
        def change():
            choices = (None, *RETURN)
            value = choices[(choices.index(overrides.get(key))+1) % len(choices)]
            if value is None:
                overrides.pop(key, None)
            else:
                overrides[key] = value

        delay = self.return_delay(key)
        label = self.registry.index[key].title
        self.row_chip(130, 223, label+' ›', lambda: self.push('wakeapps'), CARD, BLUE, 45, 17)
        self.row_chip(184, 245, 'Return · '+RETURN.get(overrides.get(key), 'Default'),
                      change, CARD, MINT, 45, 17)
        self.text(200, 230, f'Dim after {self.timeout} sec', 17)
        text = 'Resume this app' if delay < 0 else 'Wake to clock' if not delay else f'Clock after {RETURN[delay]} dim'
        self.text(200, 258, text, 18, TEXT, width=298)
        live = {'stop': 'stop', 'workout': 'training', 'gps': 'navigation', 'companion': 'navigation',
                'music': 'audio', 'recorder': 'audio', 'fm': 'audio'}.get(key)
        if live and live in self.opts['return_live']:
            self.text(200, 287, 'Keep active task', 16, MINT)
        self.text(200, 320, 'Privacy · '+COVER[self.opts['cover_after']], 15, SOFT, width=212)
