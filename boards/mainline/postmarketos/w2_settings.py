"""Round settings lists, wear events and timekeeping. No polling hidden menus."""

from copy import deepcopy
from w2_design import valid_plan
from w2_notifications import MODES as FORWARD_MODES
from w2_schedule import next_event
from w2_backup import Backup
from w2_automations import ACTIONS, TIMES, Automations
from w2_briefing import Briefing
from w2_actions import COMMANDS
from w2_wake import Wake, RETURN, COVER, LIVE
from w2_travel import Travel
from w2_clock import Clock, MODES, alarm_due as alarm_due
import datetime as dt
import json
import os
from pathlib import Path
import time
import errno
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from w2_art import CARD, INK, TEXT, SOFT, MINT, BLUE, PINK, GOLD, LILAC, ACCENTS, glyph, dial, face
from w2_services import preferences_directory, save
from w2_diagnostics import firmware
from w2_text import shorten
from w2_words import LANGUAGES
from w2_device import control, battery_sample, performance
from w2_haptics import Haptics, ENGINES
from w2_energy import Energy, THRESHOLDS, PROFILES
from w2_beat import Beat
from w2_controls import SHORTCUTS, sanitize, clean_order
from w2_preference_pages import PreferencePages
from w2_settings_devices import SettingsDevices

CITIES = (
    'UTC',
    'America/New_York',
    'America/Chicago',
    'America/Denver',
    'America/Los_Angeles',
    'America/Sao_Paulo',
    'Europe/London',
    'Europe/Paris',
    'Africa/Cairo',
    'Asia/Kolkata',
    'Asia/Shanghai',
    'Asia/Tokyo',
    'Australia/Sydney',
    'Pacific/Auckland',
)
PREFS = dict(
    forward_M='On', forward_C='On', forward_R='On', phone_clears=True,
    schema=1,
    mini_apps={},
    mag_cal={},
    level_zero={},
    stopwatch={},
    lap_key=False,
    bpm=90,
    beats_per_bar=4,
    beat_accent=True,
    beat_motor=True,
    beat_step=5,
    routine=[25, 5, 4],
    focus_quiet=False,
    custom_intervals=[],
    design_undo={},
    minute_goal=30,
    move_goal=10,
    sun_city='',
    wallet_pin='',
    wallet_hidden=[],
    reverse=False,
    large=False,
    contrast=False,
    focus_keys=False,
    explore_keys=False,
    favorite_action='',
    tea_id='',
    favorite='timer',
    digital_live={},
    analog_live={},
    use_dial=False,
    face_buttons=True,
    ticks='All',
    muted=[],
    grouped=False,
    swipe_dismiss=True,
    today_focus=False,
    controls={},
    control_order=[],
    briefing_hour=-1,
    briefing_day='',
    briefing_note='',
    briefing_trips=False,
    mode_plans={},
    mode_alarms=[],
    mode_quiet=['Theater', 'Sleep'],
    private=False,
    count_only=False,
    zone='UTC',
    haptic='Medium',
    taps=False,
    night=True,
    charge_notice=False,
    low_threshold=15,
    auto_paused=False,
    plans=[],
    Charger_enabled=False,
    Charger_window=TIMES[0],
    Charger_action=ACTIONS[0],
    Workout_enabled=False,
    Workout_window=TIMES[0],
    Workout_action=ACTIONS[1],
    ambient=False,
    wake=True,
    return_clock=-1,
    return_apps={},
    return_live=list(LIVE),
    cover_after=-1,
    engine='Motor',
    chime=False,
    private_audio=False,
    stations=[],
    fm_station=9850,
    fm_step=10,
    alarm=420,
    repeat='Off',
    label='Wake up',
    snooze_at=0.0,
    fired='',
    alarms=[],
    rule_id='',
    alarm_zone='Local',
    mask=31,
    snooze_min=5,
    reminders=[],
    missed=[],
    seen=[],
    skip_dates=[],
    alarm_state={},
    timers=[],
    timer_id='',
    gadgetbridge=False,
    link_phone={},  # Last approved W2 Link bond and its sharing choices. Never exported.
    share_charge=True,
    share_messages=True,
    accent=0,
    shortcut='Torch',
    analog=False,
    upper='calendar',
    lower='power',
    face_zone='UTC',
    date_travel=False,
    world_pin='',
    contact_photos={},
    photo_favorites=[],
    last_photo='',
    guide_positions={},
    document_pages={},
    pinned_notes=[],
    note_revisions={},
    recent_documents=[],
    guide_large=False,
    podcast_positions={},
    podcast_marks={},
    podcast_versions={},
    music_queue=[],
    music_stars=[],
    music_lists={},
    music_repeat='Off',
    music_last='',
    last_episode='',
    glances=[],
    packs=[],
    tallies=[],
    tally_pin='',
    tally_buzz=False,
    die_count=2,
    die_sides=6,
    twelve=False,
    timeout=45,
    quiet=False,
    t9=False,
    t9_language='en',
    level=50,
)
MENUS = {
    'prefresults', 'prefgroups', 'prefchanged',
    'wifiscan', 'wifisaved', 'wifiprefs',
    'modeplans',
    'instruments',
    'minis', 'miniconfig', 'minipins', 'minitimes',
    'smsoptions', 'smssource',
    'weatherplaces',
    'musicqueue', 'musiclibrary', 'musiclists', 'musiccollection', 'musicsong',
    'musicadd', 'musicmanage', 'musicinfo', 'podmarks',
    'tallies', 'tallyadd', 'tallyoptions', 'dicelog', 'listcopy',
    'docpages', 'docmarks',
    'noteoptions', 'notebooks',
    'beatoptions',
    'wallet', 'walletpictures', 'suncities', 'suntimes',
    'quickedit', 'quicksize', 'quickpin',
    'allapps',
    'packs',
    'pack',
    'packpick',
    'packfiles',
    'stations',
    'fmresults',
    'fmreplace',
    'settings',
    'display',
    'alerts',
    'haptics',
    'patterns',
    'senders',
    'favorites',
    'accesslist',
    'access',
    'connections',
    'energy',
    'personal',
    'faceconfig',
    'facestyle',
    'studio',
    'studiofiles',
    'facemore',
    'liveitems',
    'liveorder',
    'tasks',
    'alarm',
    'timers',
    'timeradd',
    'alarmoptions',
    'alarmzones',
    'ringlist',
    'schedulelist',
    'reminders',
    'missed',
    'missedday',
    'glanceadd',
    'fields',
    'facezones',
    'wakeapps',
    'briefnote',
    'datetime',
    'device',
    'zones',
    'world',
    'shortcuts',
    'gestures',
    'labs',
    'profiles',
    'laplist',
    'systemaction',
    'firmware',
}


def flag(v):
    return 'On' if v else 'Off'


def city(zone):
    return zone.split('/')[-1].replace('_', ' ')


def world_name(zone):
    return 'Delhi' if zone == 'Asia/Kolkata' else city(zone)


def world_time(zone, stamp):
    try:
        return dt.datetime.fromtimestamp(stamp, ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError):
        return None


def world_day(local, stamp):
    if not local:
        return 'Unavailable'
    diff = (local.date() - dt.date.fromtimestamp(stamp)).days
    return {-1: 'Yesterday', 0: 'Today', 1: 'Tomorrow'}.get(diff, local.strftime('%a %d'))


class Settings(SettingsDevices, PreferencePages, Haptics, Beat, Clock, Backup, Travel, Briefing, Automations, Wake, Energy):
    def preference_choices(self):
        return dict(
            forward_M=FORWARD_MODES, forward_C=FORWARD_MODES, forward_R=FORWARD_MODES,
            zone=CITIES,
            bpm=range(40, 181),
            beats_per_bar=range(2, 9),
            beat_step=(1, 5, 10),
            Charger_action=ACTIONS,
            Workout_action=ACTIONS,
            Charger_window=TIMES,
            Workout_window=TIMES,
            minute_goal=range(5, 181, 5),
            move_goal=range(1, 25),
            face_zone=CITIES,
            world_pin=('', *CITIES),
            upper=self.registry.fields,
            lower=self.registry.fields,
            favorite=self.registry.index,
            favorite_action=('', *COMMANDS),
            ticks=('All', 'Hours', 'Off'),
            repeat=MODES,
            timeout=(15, 45, 90),
            low_threshold=THRESHOLDS,
            return_clock=RETURN,
            cover_after=COVER,
            fm_step=(5, 10, 20),
            alarm=range(1440),
            level=range(1, 101),
            accent=range(len(ACCENTS)),
            engine=ENGINES,
            haptic=('Light', 'Medium', 'Strong'),
            shortcut=tuple(SHORTCUTS),
            t9_language=tuple(LANGUAGES),
            briefing_hour=range(-1, 24),
        )

    def init_settings(self):
        self.init_finder(PREFS)
        self.init_settings_devices()
        self.init_trip()
        self.init_backup()
        self.clock_zone = None
        # A physical trial has a small, private settings volume. Keep large
        # downloads and recordings in RAM so they cannot fill the bond store.
        self.prefs_file = preferences_directory() / '.w2-settings.json'
        self.prefs_written = None
        self.prefs_error = ''
        self.opts = {**deepcopy(PREFS), 'level': self.level}
        self.target = Path('/usr/local/sbin/w2-control').exists()
        self.compatible = True
        if self.target:
            try:
                data = json.loads(self.prefs_file.read_text())
                if data.get('schema', 1) != 1:
                    self.compatible = False
                    self.inbox.post('Settings', 'Newer version', 'Preferences left unchanged')
                    data = {}
                else:
                    self.prefs_written = self.prefs_file.stat().st_mtime
                for k, v in self.opts.items():
                    value = data.get(k)
                    if type(value) is type(v):
                        self.opts[k] = value
            except (ValueError, AttributeError, OSError):
                pass
        self.init_minis()
        for key, choices in self.preference_choices().items():
            if self.opts[key] not in choices:
                self.opts[key] = PREFS[key]
        if not valid_plan(self.opts['custom_intervals']):
            self.opts['custom_intervals'] = []
        limits = (range(5, 61, 5), range(1, 16), range(1, 7))
        if len(self.opts['routine']) != 3 or not all(type(n) is int and n in choices
                for n, choices in zip(self.opts['routine'], limits)):
            self.opts['routine'] = PREFS['routine'].copy()
        self.init_previews()
        self.init_wake()
        self.brief_services = ()
        self.brief_draft = None
        self.brief_status = ''
        note = self.opts['briefing_note']
        if len(note) > 80 or not note.isprintable():
            self.opts['briefing_note'] = ''
        self.quick_selection = 'light'
        self.opts['controls'] = sanitize(self.opts['controls'])
        self.opts['control_order'] = clean_order(self.opts['control_order'])
        self.swap_key = None
        self.swap_layout = self.opts['controls'].copy()
        self.swap_order = self.opts['control_order'].copy()
        self.widgets = self.registry.order(self.opts['glances'])
        self.opts['glances'] = list(self.widgets)
        self.field_slot = 'upper'
        self.opts['muted'] = [n[:64] for n in self.opts['muted'][:64] if isinstance(n, str)]
        self.inbox.muted = self.opts['muted']
        self.inbox.quiet = self.opts['quiet']
        self.inbox_filter = None
        self.keys.t9 = self.opts['t9']
        for k in ('twelve', 'timeout', 'analog', 'level'):
            setattr(self, k, self.opts[k])
        self.init_energy()
        if self.target:
            self.brightness(self.level)
            self.set_zone(self.opts['zone'])
        saved_timers = self.opts['timers']
        self.init_timers()
        self.init_clock()
        self.stored = deepcopy(self.opts)
        # Recovery replaces deadlines from a previous boot. Persist those changes
        # on the next tick even when the user makes no other edits.
        if saved_timers:
            self.stored['timers'] = saved_timers
        self.retry_save = 0
        self.last_buzz = -100
        self.last_serial = 0
        self.init_automations()
        self.init_plans()
        self.resume_at = {}
        self.init_beat()
        self.init_haptics()
        self.world_cities = ('America/New_York', 'Europe/London', 'Asia/Kolkata')
        self.world_zone = self.world_cities[0]
        self.world_shift = 0
        self.data = {}
        self.next_stats = 0
        self.action = ''
        self.setup_extras()
        from w2_toolwatch import reference
        for key in ('level_zero', 'mag_cal'):
            if not reference(self.opts[key], key == 'mag_cal', self.simulated_iio, time.time()):
                self.opts[key] = {}

    def set_zone(self, name):
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            self.inbox.post('Clock', 'Zone unavailable', name)
            return
        self.clock_zone = name
        self.opts['zone'] = name
        os.environ['TZ'] = name
        time.tzset()

    def settings_saved(self):
        self.prefs_written = time.time()
        self.prefs_error = ''
        self.retry_save = 0
        if self.page in ('space', 'spacesaves'):
            self.dirty = True

    def capture_settings(self):
        if self.last_wall and self.alert_changes() != self.alert_key:
            self.remember_alerts(self.last_wall)
        self.opts.update(
            level=self.level,
            quiet=self.inbox.quiet,
            analog=self.analog,
            timeout=self.timeout,
            twelve=self.twelve,
            t9=getattr(self, 'pre_wifi_t9', self.keys.t9),
        )

    def persist(self):
        self.capture_settings()
        if self.target and self.compatible and (self.prefs_error or self.stored != self.opts) and time.monotonic() >= self.retry_save:
            try:
                save(self.prefs_file, json.dumps(self.opts))
                self.stored = deepcopy(self.opts)
                self.settings_saved()
            except OSError as error:
                self.prefs_error = 'Storage full' if error.errno in (errno.ENOSPC, errno.EDQUOT) else 'Check storage'
                self.dirty = True
                self.retry_save = time.monotonic() + 30
                if self.page != 'spacesaves':
                    self.inbox.post('Settings', 'Cannot save preferences')

    def cycle(self, key, values=(False, True)):
        self.opts[key] = values[(values.index(self.opts[key]) + 1) % len(values)]

    def dock(self):
        if self.cover_due():
            self.hide_content()
        self.sleep_record = None
        self.docked = True
        self.dimmed = False
        self.brightness(min(12, self.level))
        self.go('night')

    def notice_feedback(self):
        if self.inbox.serial == self.last_serial:
            return
        last, self.last_serial = self.last_serial, self.inbox.serial
        if not self.inbox.items or self.inbox.is_quiet:
            return
        notice = self.inbox.items[0]
        if notice.source[0] == 'countdown':
            # When several timers finish in one tick, signal once. A visual-only
            # timer must not suppress the requested feedback for another one.
            batch = [n for n in self.inbox.items if n.order > last and n.source[0] == 'countdown'
                     and not n.silent and n.app not in self.inbox.muted]
            if batch:
                self.buzz('timer',allow_chime=any(n.allow_chime for n in batch))
        elif (notice.order > last and notice.app != 'Alarm' and not notice.silent and not notice.offline
              and notice.app not in self.inbox.muted):
            self.buzz('timer' if notice.app == 'Timer' else 'notice')

    def settings_tick(self, now):
        self.haptics_tick(now)
        self.notice_feedback()
        wall = time.time()
        if (self.recheck_clock or int(wall) != self.last_wall or self.alert_changes() != self.alert_key or
                any(s['due'] <= now+self.slept for s in self.sleep_targets.values())):
            self.recheck_clock = False
            self.alarm_tick(now, wall)
            if self.visible_page in ('home', 'recorder') and self.take and not self.dimmed:
                self.dirty = True
        self.beat_tick(now)
        if self.docked and not self.charging:
            self.go('home')
        if now >= self.next_stats and not self.dimmed:
            self.settings_devices_tick(now)
            if self.page in ('usb', 'usbinfo'):
                self.usb_refresh()
                self.next_stats = now + 3
            if self.page in ('wifiwork', 'wifistatus') and not self.wifi_busy() and 'wifi-check' not in self.jobs:
                self.wifi_refresh()
                self.next_stats = now + 6
            if self.page in (
                'currenthistory',
                'battery',
                'performance',
                'speedinfo',
                'boost',
                'sensors',
                'bluetooth',
                'wifi',
            ):
                self.request_stats()
                period = {'battery': 2, 'currenthistory': 2,
                          'performance': 1, 'speedinfo': 2, 'boost': 1, 'sensors': 2}.get(self.page, 6)
                self.next_stats = now + period
        self.extras_tick(now)
        self.refresh_today(now)
        self.persist()

    def request_stats(self):
        key = 'battery' if self.page == 'currenthistory' else self.page
        if key in ('speedinfo', 'boost'):
            key = 'performance'
        fn = {'battery': battery_sample, 'performance': performance}.get(key)
        if fn:
            extended = key != 'performance' or self.page == 'speedinfo'
            self.submit(key, fn, (extended,), lambda info: self.data.update({key: info or {}}))
        else:
            self.refresh_hardware(key)

    def dial_menu(self, title, items, *, more=True, action=False, value_colors=None):
        self.header(title, action=action)
        self.scroll_window(len(items), 4)
        accent = ACCENTS[self.opts['accent']]
        for i, (icon, name, value, fn) in enumerate(items[self.scroll : self.scroll + 4]):
            y = 131 + 56 * i
            x = self.panel.row_inset((63, 44, 48, 75)[i])
            w = 400 - 2*x
            self.d.rounded_rectangle((x, y - 25, 400 - x, y + 25), 23, CARD)
            glyph(self.im, x + 27, y, icon, accent if i % 2 == 0 else BLUE, 25)
            # Measure the right-aligned value. The old fixed column clipped
            # Feedbackd, but reserved too much space for narrow status glyphs.
            reserve = min(104, int(face(15).getlength(value)) + 1) if value else 0
            room = w - 73 - reserve
            # A (label, suffix) row keeps its distinguishing ID even on the
            # shortest chord of the round display. Trim only the free text.
            if isinstance(name, tuple):
                title_part, suffix = name
                measure = face(15).getlength
                name = shorten(title_part, room - measure(suffix), measure) + suffix
            size = 22 if self.opts['large'] else 18
            while size > 15 and face(size).getlength(name) > room:
                size -= 1
            self.text(x + 49, y, name, size, TEXT, anchor='lm', width=room)
            if value:
                color = (value_colors or {}).get(value, accent if value != 'Off' else SOFT)
                self.text(383 - x, y, value, 15, color, anchor='rm', width=reserve)
            if fn:
                self.button((x, y - 25, 400 - x, y + 25), fn, name, '' if value == '›' else value,
                            role='switch' if value in ('On', 'Off') and self.page not in
                            ('prefchanged', 'prefresults') else 'menuitem')
        if more and self.max_scroll and self.page == 'settings':
            square = self.panel.square
            self.chip(127 if square else 168, 353, 166 if square else 90,
                      'More  ↓' if self.scroll < self.max_scroll else 'Top  ↑',
                      self.more_rows, CARD, accent, 40, 16)
            self.chip(295 if square else 249, 353, 154 if square else 64,
                      'Find', lambda: self.push('prefhub'), CARD, BLUE, 40, 16)
        elif more and self.max_scroll:
            self.chip(
                200,
                355,
                136,
                'More  ↓' if self.scroll < self.max_scroll else 'Top  ↑',
                self.more_rows,
                CARD,
                accent,
                40,
                16,
            )

    def links(self, title, items, *, action=False):
        self.dial_menu(
            title, [(icon, label, '›', lambda p=page: self.push(p)) for icon, label, page in items if self.registry.available(page)],
            action=action,
        )

    def draw_settings(self, now):
        self.links(
            'Settings',
            [
                ('sun', 'Display', 'display'),
                ('bell', 'Sound & haptics', 'alerts'),
                ('web', 'Connections', 'connections'),
                ('power', 'Power', 'energy'),
                ('sliders', 'Personalize', 'personal'),
                ('clock', 'Date & time', 'datetime'),
                ('hand', 'Gestures', 'gestures'),
                ('info', 'System', 'device'),
                ('grid', 'Automations', 'automations'),
            ], action=True,
        )
        self.icon(self.panel.action_x,75,'plus',MINT,lambda:self.push('minis'),22,title='Mini apps')

    def draw_display(self, now):
        o = self.opts
        self.dial_menu(
            'Display',
            [
                ('sun', 'Brightness', f'{self.level}%', lambda: self.push('light')),
                ('clock', 'Dim after', f'{self.timeout}s', self.delay),
                ('moon', 'Nightstand', flag(o['night']), lambda: self.cycle('night')),
                ('clock', 'Dim clock', flag(o['ambient']), lambda: self.cycle('ambient')),
                ('hand', 'Tap wake', flag(o['wake']), lambda: self.cycle('wake')),
                ('hand', 'Wrist', 'Right' if o['reverse'] else 'Left', lambda: self.cycle('reverse')),
                ('sliders', 'Accessibility', '›', lambda: self.push('access')),
                ('sun', 'Briefing', 'Off' if o['briefing_hour'] < 0 else f"{o['briefing_hour']:02d}:00",
                 lambda: self.push('briefsettings')),
                ('clock', 'On wake', RETURN[o['return_clock']], lambda: self.push('wakerules')),
            ], action=True,
        )
        self.icon(self.panel.action_x, 75, 'clock', self.action_accent, lambda: self.push('wakerules'), 22)

    def draw_access(self, now):
        self.dial_menu('Access', [
            ('notes', 'Large text', flag(self.opts['large']), lambda: self.cycle('large')),
            ('sun', 'High contrast', flag(self.opts['contrast']), lambda: self.cycle('contrast')),
            ('hand', 'Key focus', flag(self.opts['focus_keys']), lambda: self.cycle('focus_keys')),
            ('clock', 'Haptic time', '›', lambda: self.push('touchclock')),
            ('hand', 'Explore', flag(self.opts['explore_keys']), lambda: self.push('explorekeys')),
        ], action=self.registry.supports('bluetooth'))
        if self.registry.supports('bluetooth'):
            self.icon(self.panel.action_x, 75, 'phone', BLUE, lambda: self.push('phoneapps'), 22,
                      title='Phone apps')

    def draw_touchclock(self, now):
        self.header('Haptic time')
        self.text(200, 126, 'Tap a digit to feel it', 18, SOFT)
        for i, ch in enumerate(time.strftime('%H%M')):
            self.chip(83 + i * 78, 199, 70, ch,
                      lambda n=int(ch): self.preview('tap', n), height=82, size=36)
        self.text(200, 277, 'One pulse per count', 18)
        self.text(200, 306, 'Long pulse for zero', 16, SOFT)

    def draw_light(self, now):
        def change(n):
            self.set_level(max(5, min(100, self.level + n)))

        self.header('Brightness')
        if self.light_error:
            self.text(200, 222, 'Brightness unavailable', 16, GOLD)
            self.row_chip(330, 156, 'Retry', lambda: self.set_level(self.level), height=44)
        elif self.mode_dim or self.profile == 'Saver':
            self.text(200, 222, f'Effective · {self.effective_light(self.level)}%', 16, SOFT)
        dial(self.d, 0 if self.light_error else self.level / 100, GOLD, square=self.panel.square)
        self.text(200, 174, '—' if self.light_error else str(self.level) + '%', 62, GOLD)
        for x, v in ((129, -5), (271, 5)):
            self.chip(x, 268, 110, f'{v:+}', lambda n=v: change(n), size=27)

    def draw_alerts(self, now):
        o = self.opts
        self.dial_menu(
            'Alerts',
            [
                ('sound', 'Speaker', '›', lambda: self.push('sound')),
                ('moon', 'Quiet', flag(self.inbox.is_quiet), self.quiet),
                ('hand', 'Haptics', '›', lambda: self.push('haptics')),
                ('bell', 'Alert tone', flag(o['chime']), lambda: self.cycle('chime')),
                ('message', 'Group by app', flag(o['grouped']), lambda: self.cycle('grouped')),
                ('back', 'Swipe dismiss', flag(o['swipe_dismiss']), lambda: self.cycle('swipe_dismiss')),
                ('moon', 'Previews', self.preview_level, lambda: self.push('previews')),
                ('bell', 'App alerts', '›', lambda: self.push('senders')),
            ],
            action=self.registry.supports('bluetooth'),
        )
        if self.registry.supports('bluetooth'):
            self.icon(self.panel.action_x, 75, 'phone', BLUE, lambda: self.push('phonealerts'), 22,
                      title='Phone alerts')

    def draw_senders(self, now):
        muted = self.inbox.muted

        names = sorted(set(muted) | {n.app for n in self.inbox.items})
        self.dial_menu(self.sender_error or 'App alerts', [
            ('bell', name or 'Watch', flag(name not in muted),
             lambda key=name: self.set_sender_mute(key, key not in muted)) for name in names])
        if not names:
            self.text(200, 185, 'No recent senders', 19, SOFT)

    def draw_connections(self, now):
        self.links(
            'Connections',
            [
                ('wifi', 'Wi-Fi', 'wifi'),
                ('bt', 'Bluetooth', 'bluetooth'),
                ('phone', 'Phone companion', 'companion'),
                ('gps', 'GPS', 'gps'),
                ('grid', 'USB network', 'usb'),
                ('moon', 'Airplane mode', 'airplane'),
            ],
        )

    def draw_energy(self, now):
        self.links(
            'Power',
            [
                ('power', 'Battery manager', 'battery'),
                ('graph', 'Performance', 'performance'),
                ('sliders', 'Power profiles', 'profiles'),
                ('moon', 'Nightstand', 'night'),
                ('info', 'Idle counters', 'idle'),
                ('download', 'Updates', 'updates'),
            ],
        )

    def draw_personal(self, now):
        self.dial_menu(
            'Personalize',
            [
                (
                    'clock',
                    'Watch face',
                    'Analog' if self.analog else 'Digital',
                    lambda: self.push('faces'),
                ),
                (
                    'sun',
                    'Accent',
                    str(1 + self.opts['accent']),
                    lambda: self.cycle('accent', range(len(ACCENTS))),
                ),
                ('keyboard', 'Keyboard', 'T9' if self.keys.t9 else 'QWERTY', self.switch_keys),
                (
                    'sliders',
                    'Quick tile',
                    self.opts['shortcut'],
                    lambda: self.cycle('shortcut', tuple(SHORTCUTS)),
                ),
                ('keyboard', 'T9 words', LANGUAGES[self.opts['t9_language']], lambda: self.push('wordlists')),
            ],
        )

    def draw_wordlists(self, now):
        def select(code):
            self.opts['t9_language'] = code
            self.back()
        rows = [('keyboard', language, '✓' if self.opts['t9_language'] == code else '›',
                 lambda choice=code: select(choice)) for code, language in LANGUAGES.items()]
        self.dial_menu('T9 words', rows)

    def switch_keys(self):
        self.keys.t9 = not self.keys.t9

    def draw_datetime(self, now):
        busy = 'set-time' in self.jobs
        sync = self.sync_result or ('Unknown' if self.sync_state == 'Unavailable' else self.sync_state)
        self.dial_menu(
            'Date & time',
            [
                ('clock', 'Time format', '12 h' if self.twelve else '24 h', self.clock_mode),
                ('web', 'Time zone', city(self.opts['zone']), lambda: self.push('zones')),
                (
                    'clock',
                    'Set time',
                    'Working' if busy else self.clock_result or time.strftime('%H:%M'),
                    None if busy else lambda: self.edit('HHMM', '', 4, self.set_clock, numeric=True),
                ),
                ('web', 'Sync time', 'Wait' if busy else sync, None if busy else self.run_time_change),
                ('clock', 'World clock', '›', lambda: self.push('world')),
                ('bell', 'Alarm', '›', lambda: self.push('alarm')),
                ('calendar', 'Schedule', '›', lambda: self.push('schedule')),
                ('moon', 'Modes', '›', lambda: self.push('modes')),
            ],
        )

    def draw_zones(self, now):
        self.dial_menu(
            'Time zone',
            [
                ('web', city(z), '✓' if z == self.opts['zone'] else '', lambda n=z: self.preview_zone(n))
                for z in CITIES
            ],
        )

    def world_order(self):
        return list(dict.fromkeys(z for z in (self.opts['world_pin'], 'America/New_York',
                                              'Europe/London', 'Asia/Kolkata', *CITIES) if z))

    def open_world_city(self, zone):
        self.world_zone = zone
        self.push('worldcity')

    def draw_world(self, now):
        self.header('World clock', action=True)
        self.icon(self.panel.action_x, 75, 'gps', BLUE, self.open_trip, 22)
        zones = self.world_order()
        self.scroll_window(len(zones), 3)
        visible = zones[self.scroll:self.scroll+3]
        instant = time.time()
        for i, zone in enumerate(visible):
            local = world_time(zone, instant)
            y = 137 + i*65
            x = self.panel.row_inset(63)
            box = (x, y-29, 400-x, y+29)
            self.d.rounded_rectangle(box, 24, CARD)
            on = local and 8 <= local.hour < 20
            glyph(self.im, x+27, y, 'sun' if on else 'moon', GOLD if on else LILAC, 24)
            name = world_name(zone) + (' ★' if self.opts['world_pin'] == zone else '')
            self.text(x+47, y-10, name, 16, self.action_accent, anchor='lm', width=263-2*x)
            self.text(x+47, y+12, world_day(local, instant), 14, SOFT, anchor='lm')
            self.text(385-x, y, local.strftime('%H:%M') if local else '—', 22, anchor='rm')
            self.button(box, lambda z=zone: self.open_world_city(z))

        def compare():
            self.world_cities = tuple(visible)
            self.world_shift = 0
            self.push('worldcompare')

        self.chip(200, 329, 166, 'Compare', compare, CARD, self.action_accent, 48)

    def draw_worldcity(self, now):
        zone = self.world_zone
        at = time.time() + (self.world_shift*60 if self.parents.get('worldcity') == 'worldcompare' else 0)
        local = world_time(zone, at)
        self.header(world_name(zone))
        if not local:
            self.text(200, 184, 'Zone unavailable', 19, SOFT)
            return
        pinned = zone == self.opts['world_pin']
        offset = local.strftime('%z')
        self.text(200, 149, local.strftime('%H:%M'), 52)
        self.text(200, 205, local.strftime('%a %d %b')+'   UTC'+offset[:3]+':'+offset[3:], 18, SOFT)
        self.text(200, 246, 'Awake · 08–20' if 8 <= local.hour < 20 else 'Quiet · 20–08',
                  19, self.action_accent)

        def pin():
            self.opts['world_pin'] = '' if pinned else zone
            self.resume_at['world'] = 0
            self.back()

        self.chip(200, 309, 172, 'Unpin' if pinned else 'Pin city', pin, self.action_accent, INK, 49)

    def shift_world(self, x):
        self.set_world_step(round((x-200)/(7 if self.panel.square else 5)))

    def set_world_step(self, step):
        self.world_shift = 30 * max(-24, min(24, step))

    def draw_worldcompare(self, now):
        self.header('Find a time')
        base = time.time()
        # All three rails share one absolute timeline, even through DST changes.
        pitch = 7 if self.panel.square else 5
        edge = 200 - 24*pitch
        awake = True
        missing = False
        for i, zone in enumerate(self.world_cities):
            y = 121 + i*54
            local = world_time(zone, base + self.world_shift*60)
            day = (local.date() - dt.date.fromtimestamp(base)).days if local else 0
            name = world_name(zone) + (f' {day:+d}' if day else '')
            self.text(edge, y, name, 17, anchor='lm', width=318-2*edge)
            self.text(400-edge, y, local.strftime('%H:%M') if local else '—', 20, anchor='rm')
            self.button((edge-9, y-18, 409-edge, y+30), lambda z=zone: self.open_world_city(z))
            missing |= local is None
            on = local is not None and 8 <= local.hour < 20
            awake &= on
            for step in range(48):
                t = world_time(zone, base + (step-24)*1800)
                color = (self.action_accent if on else BLUE) if t and 8 <= t.hour < 20 else CARD
                self.d.rectangle((edge+pitch*step, y+16, edge+pitch*(step+1)-1, y+23), color)
            x = 200 + self.world_shift//30*pitch
            self.d.ellipse((x-5, y+14, x+5, y+24), TEXT)
        self.d.rounded_rectangle((edge, 281, 400-edge, 289), 4, SOFT)
        x = 200 + self.world_shift//30*pitch
        self.d.ellipse((x-12, 273, x+12, 297), self.action_accent)
        status = 'No zone data' if missing else 'All awake' if awake else 'Outside 08–20'
        if self.world_shift:
            hours, minutes = divmod(abs(self.world_shift), 60)
            sign = '+' if self.world_shift > 0 else '−'
            status = f'{sign}{hours}:{minutes:02} · {status}'
        self.text(200, 311, status, 16, self.action_accent if awake else GOLD)
        # The rail handles direct drags. Buttons also support key focus and
        # single half-hour steps without aiming at a five-pixel interval.
        step = self.world_shift // 30
        for i, (title, target) in enumerate((('−30m', step-1), ('Now', 0), ('+30m', step+1))):
            x, width = self.panel.columns(i, 3) if self.panel.square else (140+60*i, 56)
            action = (lambda to=target: self.set_world_step(to)) if abs(target) <= 24 else None
            self.chip(x, 346, width, title, action, CARD, self.action_accent, 46, 16 if self.panel.square else 14)

    def draw_device(self, now):
        self.links(
            'System',
            [
                ('info', 'About this W2', 'system'),
                ('info', 'Firmware files', 'firmware'),
                ('graph', 'Toolwatch', 'sensors'),
                ('grid', 'Hardware tools', 'labs'),
                ('notes', 'Storage', 'storage'),
                ('sliders', 'Power options', 'systemaction'),
            ],
        )

    def draw_firmware(self, now):
        self.dial_menu('Firmware files', [('info', label, state, None) for label, state in firmware()])

    def draw_systemaction(self, now):
        def confirm(act):
            self.action = act
            self.push('powerconfirm')

        self.dial_menu(
            'System power',
            [
                ('power', 'Restart', '›', lambda: confirm('reboot')),
                ('moon', 'Shut down', '›', lambda: confirm('poweroff')),
            ],
        )

    def draw_powerconfirm(self, now):
        self.header('Confirm')
        self.text(200, 152, 'Unsaved RAM data will be lost', 18, PINK)
        self.row_chip(218, 214, self.action.title(), lambda: self.action_job(self.action), PINK, INK)
        self.chip(200, 293, 160, 'Cancel', self.back)

    def action_job(self, name, *args):
        if name in ('bt-off', 'airplane'):
            self.bt.cancel()
            self.link.stop()
            self.bike.stop()

        def done(result):
            self.next_stats = 0
            if name in ('bt-on', 'bt-off'):
                # The wearer can leave before bluetoothctl finishes. Never
                # put controller output or an address in a notification.
                if result and result[0]:
                    self.data['bluetooth'] = 'Powered' if name == 'bt-on' else 'Off'
                    if (name == 'bt-on' and self.link.status == 'BLE unavailable'
                            and self.link.failure == 'Bluetooth is off'):
                        self.link.status = 'Ready to retry'
                        self.link.failure = ''
                        self.dirty = True
                else:
                    self.inbox.post('Settings', 'Bluetooth unavailable', 'Check the radio and try again.')
                return
            if name in ('steps-on', 'steps-off'):
                self.providers.invalidate('steps')
                if result and result[0]:
                    self.daily_gap('Sensor off' if name == 'steps-off' else 'New sensor')
                    if self.training and hasattr(self.training, 'baseline') and self.training.baseline is not None:
                        self.training.baseline = None
                        self.training.partial = True
                    if self.page == 'steps' and not self.dimmed:
                        # Live readback confirms the change without covering Back or Trip.
                        return
            if name == 'airplane' and result and (result[0] or (
                    'Could not verify' in result[1] and 'gps-off' not in result[1])):
                self.gps_enabled = False
                self.gps_owners.clear()
                self.providers.invalidate('gps')
            if name in PROFILES:
                self.profile_result(name, result)
                return
            self.inbox.post(
                'Settings',
                'Applied' if result and result[0] else 'Unavailable',
                result[1] if result else name,
            )

        self.submit('control', control, (name, *args), done)


    def draw_night(self, now):
        t = time.localtime()
        amber, warm = '#ffb579', '#f5d1a0'
        for y in range(252):
            self.d.line((0, y, 399, y), (17+y//5, 15+y//12, 28+y//12))
        for j in range(1, 46):
            x, y = j*127 % 399, 33+j*59 % 170
            if y < 105 or x < 40 or x > 360:
                self.d.ellipse((x-1, y-1, x+1, y+1), '#ab856a')
        self.d.polygon([(0, 200), (50, 214), (79, 201), (174, 239), (253, 207), (278, 218),
                        (350, 181), (400, 190), (400, 400), (0, 400)], '#361c23')
        self.d.polygon([(0, 227), (55, 217), (141, 260), (195, 244), (223, 252),
                        (400, 201), (400, 400), (0, 400)], '#23131c')
        self.d.polygon([(0, 232), (125, 274), (243, 254), (400, 219), (400, 400), (0, 400)], '#130f17')
        status = 'Quiet' if self.inbox.is_quiet else time.strftime('%a  %d %b', t)
        if self.twelve:
            status += time.strftime('  ·  %p', t)
        self.text(200, 80, status, 20, warm)
        self.button((64, 77, 336, 226), self.back, 'Exit Nightstand', time.strftime('%H:%M', t))
        stamp = time.strftime('%I:%M' if self.twelve else '%H:%M', t)
        self.text(200, 165 + (t.tm_min % 3 - 1)*3, stamp, 110 if self.panel.square else 102, amber)
        # Keep the instant through policy lookup. A naive local datetime can
        # map to the wrong fold or to the host zone in a board preview.
        wall = time.time()
        next_alarm = min(((event[0],index) for index,row in enumerate(self.alarms)
                          if (event := next_event(row,wall,self.clock_zone))),default=None)
        title = 'No alarm'
        if next_alarm:
            at,index = next_alarm
            when = dt.datetime.fromtimestamp(at,ZoneInfo(self.clock_zone) if self.clock_zone else None)
            title = when.strftime('%I:%M %p' if self.twelve else '%H:%M')
            if self.alarm_blocker(at,wall,now+self.slept):
                title = 'Muted · ' + title
        self.d.rounded_rectangle((84, 234, 316, 290), 28, '#39221e')
        glyph(self.im, 115, 262, 'bell', warm, 24)
        self.text(216, 262, title, 19, warm, width=167)
        self.button((84, 234, 316, 290), (lambda: self.select_alarm(index))
                    if next_alarm else lambda: self.push('alarm'), 'Alarms', title)
        label = '80% reached' if self.charge_announced and self.opts['charge_notice'] else self.charge_label()
        self.chip(200, 326, 166, label, lambda: self.push('nightcharge'), '#130f17', MINT, 48, 19)

    def draw_nightcharge(self, now):
        self.header('Charging')
        self.text(200, 160, self.charge_label(), 56, MINT)
        self.text(200, 221, self.power[1], 20, SOFT, width=280)
        self.row_chip(289, 252, 'Notify at 80% · ' + flag(self.opts['charge_notice']),
                  lambda: self.cycle('charge_notice'), CARD, MINT, 52, 17)
