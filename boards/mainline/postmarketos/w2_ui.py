"""Touch shell for the 400x400 W2. Navigation and rendering also run on the host."""

import calendar
import math
import time

from PIL import Image, ImageDraw
from w2_apps import Native
from w2_tools import ToolPages
from w2_screenshot import PICK, PUBLIC
from w2_art import (
    INK,
    CARD,
    SLATE,
    TEXT,
    SOFT,
    MINT,
    BLUE,
    ORANGE,
    LILAC,
    PINK,
    RED,
    GOLD,
    ACCENTS,
    label,
    glyph,
    dial,
    dots,
    face,
)
from w2_notifications import Inbox
from w2_pages import Pages
from copy import copy
from w2_packs import LauncherPacks
from w2_mini_pages import MiniPages
from w2_modes import Modes
from w2_alert_views import AlertViews
from w2_glances import Glances
from w2_settings import Settings, MENUS
from w2_stopwatch import Stopwatch
from w2_extras import Extras, SCROLLABLE
from w2_board import W2, configured
from w2_faces import FaceEditor, HOLD_SECONDS, HOLD_HINT
from w2_timers import Timers
from w2_workout import Workouts
from w2_audio import Audio
from w2_controls import Controls
from w2_planner import Planner
from w2_media import Media
from w2_focus import FocusPages
from w2_daylight import SunPages
from w2_wallet import WalletPages
from w2_pager import PAGES as PAGER_PAGES
from w2_actions import Actions, open_app


class Watch(MiniPages, AlertViews, Actions, ToolPages, Stopwatch, Media, Planner, Controls, Audio, Workouts, Timers, FaceEditor, Glances, Settings, Extras,
            LauncherPacks, FocusPages, SunPages, WalletPages, Modes, Pages):
    def __init__(self, brightness=lambda level: None, level=50, registry=None, *, board=W2):
        self.set_backlight = brightness
        self.light_error = False
        self.active_mode = ''
        self.torch_color = 'white'
        self.alert_rows = []
        self.level = level
        self.inbox = Inbox()
        self.search_term = ''
        self.native = Native(board.panel.client_size)
        self.board = board
        self.panel = board.panel
        self.registry = copy(registry) if registry else configured(board)
        self.page = 'home'
        self.launch_page = self.widget = self.month = self.scroll = 0
        self.last = time.monotonic()
        self.timeout = 45
        self.twelve = self.dimmed = False
        self.buttons = []
        self.focus = -1
        self.focus_until = 0
        self.dirty = True
        self.started = None
        self.elapsed = 0
        self.note = None
        self.init_pages()
        self.init_event_pages()
        self.start_planner()
        self.signature = None
        self.last_power = 0
        self.low = False
        self.power = ('—', '—', '—')
        self.registry.validate(self)
        self.entries = self.registry.entries()
        self.init_actions()
        self.init_tools()
        self.init_settings()
        self.init_daily()
        self.init_focus()
        self.init_sun()
        self.init_wallet()
        self.link.gadgetbridge = self.opts['gadgetbridge']
        self.init_face_editor()
        self.init_modes()
        self.init_packs()
        self.init_workout()
        self.init_audio()
        self.init_media()
        self.slept = self.suspend_delta()
        self.init_stopwatch()

    @staticmethod
    def suspend_delta():
        # Monotonic excludes system sleep. Count it in an active elapsed timer.
        return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()

    @property
    def active(self):
        return self.meter is not None or self.page == 'app' or (self.page == 'stop' and self.started is not None)

    def go(self, page):
        self.focus = -1
        if page in self.registry.catalog and page not in self.registry.minis:
            page = 'minis'
        old = self.page
        if self.link.pager and page not in PAGER_PAGES:
            self.link.pager.finish('Stopped')
        if old == 'liveplace' and page != old:
            self.move_original = None
        if old in ('prefreview', 'prefconfirm') and page not in ('prefreview', 'prefconfirm'):
            self.pref_plan = ()
            self.pref_error = ''
        if page in ('settings', 'home'):
            self.pref_query = ''
        if old == 'clockconfirm':
            self.manual_time = None
        if page == 'gestures':
            self.gesture_values = ('Reading', 'Reading')
            self.gesture_note = ''
        if page == 'datetime' and old not in ('editor', 'clockconfirm'):
            self.clock_result = ''
            self.sync_result = ''
        if old != page:
            self.sender_error = ''
        if page not in ('inbox', 'detail', 'alertoptions') and not (page == 'editor' and old == 'inbox'):
            self.senders_revealed = False
        if old != page and old in ('magcal', 'optics'):
            self.stop_instruments()
        if old == 'fmprogress' and page != old and self.fm_task:
            self.fm_task.cancel.set()
        if old == 'buzzpreview' and page != old:
            self.stop_preview()
        self.leave_backup(page)
        if old in ('studioreview', 'studioview', 'studiodim') and page not in ('studioreview', 'studioview', 'studiodim'):
            self.face_candidate = None
        if page == 'home' or (old == 'actionresult' and page not in ('actionresult', 'timers', 'tallies')):
            self.receipt = None
        if old == 'toolfailure' and page != old:
            self.tool_error = None
        if old != page and page in ('toolsession', 'toolclose', 'toolfailure'):
            self.tool_name_page = 0
        if old == 'phoneapps' and page != old:
            self.link.app_access.end()
        if old == 'reminderdate' and page != old:
            self.event_proposal = None
        if page == 'timeroptions' and old != 'editor':
            self.timer_feedback = ''
        if old == 'timerreset' and page != old:
            self.timer_reset_request = None
        if old == 'timerremove' and page != old:
            self.timer_removal = None
        if old == 'weatherfetch' and page != old:
            self.leave_forecast_request()
        if old == 'browser' and page != old and 'web' in self.jobs:
            self.browser.cancel(self)
        if old == 'webqr' and page != old:
            self.browser.qr = None
        if old == 'webitem' and page not in ('webclear', 'webqr'):
            self.browser.selection = ''
        if page == 'webmenu':
            self.browser.status = ''
        if old == 'output' and page != old:
            self.cancel_check()
        if 'monitor' in (old, page) and page != old:
            self.reset_cpu()
        if old == 'app' and page != 'app':
            # Never send a pending word or modifier to another X client.
            self.keys.reset()
        if old == 'shotreview' and old != page:
            self.link.shot.clear()
        elif (self.link.shot.phase == PICK or self.link.shot.live) and page not in PUBLIC:
            self.link.shot.clear()
        if old in ('phonecamera', 'phoneslides') and old != page:
            self.link.control.end()
        if page in ('phonecamera', 'phoneslides') and old != page:
            self.link.control.result = ''
        if old == 'findphone' and old != page:
            self.link.find.stop_phone()
        if old == 'musicphone' and old != page:
            self.close_remote()
        if old == 'notesync' and page != old:
            self.note_transfer = None
        if old == 'focustimer':
            self.focus_flip = None
        if page == 'daylight' and old not in ('suntimes', 'suncities', 'sundate', 'sunevent', 'suncityerror'):
            self.sun_preview = None
        self.wallet_enter(old, page)
        if page == 'contacts' and old != 'editor' and not old.startswith('contact'):
            self.load_contacts()
            self.contact_filter = ''
        if old == 'contactedit' and page not in ('editor', 'contactedit'):
            self.contact_draft = None
        if old == 'contactimport' and page not in ('contactpreview', 'contactimport'):
            self.import_book.clear()
            self.import_checked.clear()
        if old == 'daybreath' and old != page:
            self.breath_started = None
        if page == 'dayweek' and old not in ('daydetail', 'daytotals'):
            self.daily_date = None
        if page == 'dayexport':
            self.review_daily_export()
        if page == 'dayerase':
            self.erase_error = ''
        if old.startswith('smart') and not page.startswith('smart'):
            self.link.home.end('')
            self.home_slot = 0
        if old.startswith('region') and not page.startswith('region'):
            self.region_card = self.region_route = self.region_run = None
        leaving_map = old in ('region','regionmenu','regioninfo') and page not in ('region','regionmenu','regioninfo')
        if leaving_map or (old in ('routemap', 'trailguide') and page != old):
            if 'route' in self.gps_owners:
                self.location('route', False)
            if old == 'trailguide':
                self.trail = None
        if page == 'workout' and not self.training:
            import w2_checkpoint
            self.copy_stamp = w2_checkpoint.stamp()
        if old == 'workoutlock' and page != old:
            self.lock_offer = None
        if old == 'workout' and page != old:
            self.lock_owner = None
            self.metrics_started = None
        if old == 'meter' and page != old:
            self.stop_meter()
        self.page_generation += 1
        if page == 'home':
            self.search_term = ''
            self.inbox_filter = None
            self.parents.clear()
            self.resume_at.clear()
        if old == 'pairing' and page != 'pairing':
            self.link.answer(False)
        if old == 'linkswitch' and page != old:
            self.link.switch.clear()
        self.link.consent.leave(old, page)
        if old in ('night', 'nightcharge') and page not in ('night', 'nightcharge'):
            self.docked = False
            self.last = time.monotonic()
        if old in ('ring', 'ringlist') and page not in ('ring', 'ringlist'):
            self.cancel_cues(lambda c: c.event == 'alarm' and not c.preview)
            self.ringing = 0
            self.ring_group = []
            self.ring_stamps.clear()
        if page == 'ring' and self.beating:
            self.stop_beat()
        elif old in ('beat', 'beatoptions') and page not in ('beat', 'beatoptions'):
            if not self.beating or not self.beat_background:
                self.stop_beat()
        if old == 'editor' and self.editor and self.editor.title == 'Wi-Fi key':
            self.editor.value = ''
            self.editor.pos = 0
            self.keys.reset()
            self.keys.t9 = getattr(self, 'pre_wifi_t9', False)
            self.__dict__.pop('pre_wifi_t9', None)
        if self.parents.get(page) == old:
            self.resume_at[old] = self.scroll
        self.next_stats = 0
        if self.page == 'editor' and self.editor and page != 'editor':
            self.keys.commit(self.emit, self.editor)
            if self.editor.done == self.draft_sms:
                if page != self.parents.get('editor') and self.editor.value.strip():
                    self.keep_sms(self.editor.value)
                self.editor = None
            elif self.editor.title == 'Notes':
                self.draft(self.editor.value)
                self.note_editor = self.editor
            elif self.editor.title == 'Briefing note':
                self.brief_draft = self.editor if page != self.parents.get('editor') else None
                self.editor = None
            elif self.editor.title in ('Search or URL', 'Find setting', 'Find') or self.parents.get('editor', '').startswith('wallet'):
                self.editor = None
        if page == 'home':
            self.sms_review = None
            self.message = ''
            self.incoming = None
            self.sms_thread = []
        if page == 'briefing':
            self.calendar_state = 'Loading…'
        if old == 'briefplan':
            self.brief_services = ()
        if page == 'schedule':
            self.schedule_paused = None
        if page == 'calendar' and old not in ('openings', 'focusbooking', 'agenda'):
            self.start_planner()
        # finish_edit delivers the draft after returning here. Reloading first
        # would silently accept a concurrent change as the draft's base.
        if page == 'notes' and old != 'editor':
            self.load_notes()
        elif page == 'music':
            self.refresh_music()
        elif page in ('sound', 'fm', 'audiocenter', 'quick'):
            self.next_volume = 0
        elif page in ('calls', 'messages', 'contact'):
            self.next_phone = 0
        self.max_scroll = 0
        self.page = page
        if old == 'torch' and page != old:
            self.brightness(self.level)
        if old in ('night', 'nightcharge') and page not in ('night', 'nightcharge'):
            self.brightness(self.level)
        self.speech.leave(self, page)
        self.scroll = self.resume_at.pop(page, 0) if self.parents.get(old) == page else 0
        if self.saved_position and self.saved_position[0] == page:
            self.scroll = self.saved_position[1]
            self.saved_position = None
        self.today_generation += 1
        self.today_refresh = 0
        self.enter_extra(page)
        if old.startswith('usb') or page.startswith('usb'):
            self.usb_enter(old, page)
        if old.startswith('bt') or page.startswith('bt'):
            self.bt_enter(old, page)
        if old.startswith('wifi') or page.startswith('wifi'):
            self.wifi_enter(old, page)
        if page == 'briefplan':
            self.load_brief_services()
        if page in ('trip', 'tripfolder') and old == 'triplibrary':
            self.open_trip()
        if page == 'home':
            self.trip_card = None
            self.trip_rows = []
            self.trip_services = []
            self.phrase_fields = {}
        self.inbox.banner_until = 0
        self.dirty = True

    def back(self):
        if self.page.startswith('collection'):
            self.collection_notice = ''
            if self.page == 'collectionreceipt':
                self.open_collections()
                return
        if self.page == 'editor' and self.editor and self.editor.editing:
            self.editor.editing = False
            self.dirty = True
        elif self.page == 'recorder' and self.recording and self.live_marks:
            self.flip_memo()
            self.dirty = True
        elif self.page == 'inbox' and self.inbox_filter:
            self.inbox_filter = None
            self.scroll = 0
            self.dirty = True
        elif self.page == 'inbox' and self.search_term:
            self.search_term = ''
            self.scroll = 0
            self.dirty = True
        elif self.page == 'disk' and self.disk_stack:
            self.disk_node, self.scroll = self.disk_stack.pop()
            self.dirty = True
        elif self.page == 'torch':
            self.go('quick')
        elif self.page == 'detail':
            self.go('inbox')
        elif self.page == 'app' and self.native.keyboard:
            self.keyboard()
        elif self.page == 'app' and self.native.document:
            self.exit_app()
        elif self.page in ('app', 'toolfailure'):
            self.go(self.return_to)
        elif self.page in self.parents:
            self.go(self.parents[self.page])
        elif self.page in self.registry.index and self.page not in (
            'timer', 'stop', 'system', 'power', 'calendar', 'inbox'
        ):
            self.go('launcher')
        else:
            self.go('home')

    def cover_on_dim(self):
        if self.page.startswith('region') or self.page in (
                'runmaps','plans','planedit','planminutes','planeffect','planwhen','contextreview','planremove'):
            return True
        if self.page in ('liveorder', 'liveplace', 'liveitems', 'studiofiles', 'studioreview',
                         'studioview', 'studiodim', 'studioexport', 'facepreview'):
            return True
        if self.page.startswith('collection'):
            return True
        if self.page in ('linkbonds', 'linkreview', 'linkrevoke', 'linkswitch', 'linkstatus', 'pairing', 'companion'):
            return True
        if self.page in ('inbox', 'detail', 'alertoptions', 'senders', 'bluetooth', 'phonealerts', 'phoneclears', 'mirrorcode', 'pager', 'linkinfo', 'linkoffline', 'linkfeatures', 'linkfeature') or self.page.startswith(('wifi', 'bt')):
            return True
        if self.visible_page in self.registry.minis or self.page.startswith('mini'):
            return True
        if self.page.startswith('space') or self.page in ('disk', 'storage'):
            return True
        if self.page == 'restore' or self.page.startswith(('backup', 'contact')) or self.page in ('voicesource', 'app', 'toolsession', 'toolclose', 'toolfailure'):
            return True
        if self.visible_page in ('actionresult', 'agenda', 'today', 'monthday', 'reminders', 'reminderdate', 'alarmedit',
                                 'item_detail', 'schedulelist', 'alarmdates', 'alarmskip', 'rulepreview',
                                 'missed', 'missedday') or self.page.startswith('event'):
            return True
        if self.page.startswith('web') or self.page in ('browser', 'history', 'bookmarks'):
            return True
        # This follows the editor and map back to their private parent.
        if self.page in ('output', 'gps', 'routes', 'routemap', 'routeinfo', 'routepoints', 'routedetail',
                         'messages', 'reply', 'sms', 'smsoptions', 'smssource', 'smsactions',
                         'confirm', 'contact', 'contacts', 'calls', 'delete', 'contactphotos', 'editor'):
            return True
        return (self.page.startswith(('weather', 'phoneweather', 'find')) or self.page in ('devices', 'smart', 'smartlight', 'smartscene', 'trailguide', 'phoneturn', 'phonefile', 'savedfiles', 'phonetime', 'phoneapps', 'accesslist', 'phonedesign', 'designdiff', 'designconfirm', 'designundo', 'screenshot', 'shotreview', 'remotes', 'phonecamera', 'phoneslides', 'docpages', 'docmarks', 'guide', 'guidecontents', 'recentdocs', 'reader',
                              'notes', 'notelist', 'notebooks', 'noteoptions', 'notediscard', 'notesync',
                              'gallery', 'photogrid', 'photoface', 'photocrop', 'phototools',
                              'recorder', 'recordings', 'memoinfo', 'memomarks', 'memoexport', 'delete_memo')
                or self.page.startswith(('tally', 'tallies', 'music', 'pod'))
                or self.page.startswith(('trip', 'field', 'session', 'update', 'download', 'wallet', 'goalrings'))
                or self.page in ('ringgoal', 'focustimer', 'focusstop', 'focustoday', 'focusclear', 'focusedit')
                or (self.page.startswith('day') and self.page != 'daylight')
                or self.page in ('newphrase', 'phraseremove', 'phonewalk', 'briefing', 'briefplan', 'briefoptions', 'briefnote'))

    def key(self, code):
        self.face_press = None
        if self.speech.armed or self.speech.entering:
            if code in (self.board.power, self.board.back):
                self.speech.confirm_key(self, code)
            return
        if self.speech.curtain:
            if code in (self.board.power, self.board.back):
                self.speech.escape(self)
            return
        if self.link.find.ringing:
            if code in (self.board.back, self.board.power):
                self.link.find.dismiss()
            return
        if self.workout_lock_key(code):
            return
        if code == self.board.wake and (self.active_mode == 'Theater' or
                                (self.dimmed and self.cover_on_dim())):
            return
        self.last = time.monotonic()
        self.dirty = True
        if self.dimmed:
            self.screen_wakes['Key' if code != self.board.wake else 'Wake'] += 1
            self.resume_display(code != self.board.wake)
        elif code == self.board.wake:
            return
        elif self.opts['focus_keys'] and code == self.board.back and self.buttons:
            self.mark_action((self.focus + 1) % len(self.buttons))
        elif (code == self.board.power and (self.opts['focus_keys'] or self.exploring())
              and self.last < self.focus_until
              and 0 <= self.focus < len(self.buttons)):
            if self.focus_stamp is not None and self.target_stamp(self.focus) != self.focus_stamp:
                self.focus = -1
                return
            (x1, y1, x2, y2), action = self.buttons[self.focus]
            self.focus = -1
            action((x1+x2)//2, (y1+y2)//2)
        elif self.concealed and self.page != 'ring':
            if code == self.board.back:
                self.reveal_content(True)
            elif code == self.board.power:
                self.start_dim()
        elif code == self.board.back and self.page == 'stop' and self.started is not None and self.lap_key:
            self.lap()
        elif code == self.board.back:  # KEY_BACK
            self.back()
        elif self.page == 'home':  # KEY_POWER
            self.start_dim()
        else:
            if self.page != 'torch':
                self.brightness(self.level)
            self.go('home')

    def tick(self, now, *, after_input=False):
        if self.face_press is not None:
            self.face_hold_tick(now)
        if self.focus >= 0 and now >= self.focus_until:
            self.focus = -1
            self.dirty = True
        slept = self.suspend_delta()
        if slept - self.slept > 0.05:
            if self.started is not None:
                self.started -= slept - self.slept
            self.slept = slept
            self.resumes += 1
            self.reset_cpu()
            self.providers.reset()
            if self.trail:
                self.trail.lost('Sample gap')
            self.next_stats = 0
            self.last_power = 0
        if (after_input and self.page == 'editor' and self.last_power and
                now - self.last_power >= 15 and not self.dimmed):
            # Finish this keystroke before synchronous gauge I/O. Zero forces
            # the next pass even if more input arrives. Never defer resume.
            self.last_power = 0
        elif now - self.last_power >= 15 or not self.last_power:
            self.sample_power()
            self.last_power = now
        self.mode_tick(now)
        self.inbox.expire(now)
        self.timer_tick(now)
        self.action_tick(now)
        self.calendar_tick(now)
        self.plans_tick(time.time())
        self.focus_tick(now)
        self.audio_tick(now)
        self.settings_tick(now)
        if self.note and not any(item is self.note for item in self.inbox.items):
            self.note = None
            if self.page in ('detail', 'alertoptions'):
                self.go('inbox')
        if self.inbox.changed:
            self.dirty = True
            self.inbox.changed = False
            if self.workout_locked:
                self.inbox.banner_until = 0
            if (now < self.inbox.banner_until and self.page != 'torch' and not self.concealed
                    and not (self.dimmed and (self.cover_on_dim() or
                             (self.opts['cover_after'] >= 0 and self.private_wake())))):
                self.last = now
                if self.dimmed:
                    banner = self.inbox.banner_until
                    if self.inbox.items:
                        self.wake_banner = self.inbox.items[0].order
                    self.screen_wakes['Alert'] += 1
                    self.resume_display()
                    self.inbox.banner_until = banner
        if not self.dimmed and self.page not in ('night', 'nightcharge') and now - self.last > self.dim_timeout:
            charger_rule = self.opts['Charger_enabled'] and self.opts['Charger_action'] == 'Open Nightstand'
            if self.charging and self.opts['night'] and self.page == 'home' and not charger_rule:
                self.dock()
                return True
            if self.page == 'torch':
                self.go('home')
            self.start_dim()
        if self.dimmed and self.page == 'webqr':
            self.back()
        expired_map = self.page in ('region','regionmenu','regioninfo') and (
            not self.region_card or time.time() >= self.region_card.valid_until)
        if (self.dimmed or expired_map) and 'route' in self.gps_owners:
            self.location('route', False)
        if self.dimmed and self.page == 'phonecamera':
            self.link.control.end()
        self.remote_tick(now)
        if self.page.startswith('wallet'):
            self.wallet_tick()
        if self.page.startswith('smart'):
            self.link.home.tick()
        self.pages_tick(now)
        self.instrument_tick(now)
        self.speech.tick(self, now)
        self.daily_tick(now)
        self.trail_tick(now)
        self.meter_tick()
        self.workout_tick(now)
        self.poll_client(now)
        if self.opts['date_travel'] or self.field_revision is not None:
            self.field_tick(time.time())
        # Keep faster redraws local to the visible activity.
        clock = int(time.time() // 60)
        # These screens have no wall clock. Explicit changes, banners and
        # live GPS still invalidate them. Dim and cover views show the time.
        if self.page in ('editor', 'routemap', 'music') and not self.dimmed and not self.concealed:
            clock = None
        if self.visible_page in ('power', 'currenthistory', 'powerstats', 'battery', 'coverage') and not self.dimmed:
            clock = int(now)
        elif self.page.startswith('smart') and not self.dimmed:
            clock = int(now), self.link.home.revision
        elif self.page.startswith('bike') and self.bike.task and not self.dimmed:
            clock = int(now)
        elif self.page == 'focustimer' and not self.dimmed:
            clock = int(now*30) if self.focus_flip is not None else math.ceil(self.routine.remaining(now+self.slept))
        elif self.page == 'wallet' and not self.dimmed:
            clock = tuple(row.expires <= time.time() for row in self.wallet_rows)
        if self.page == 'daybreath' and self.breath_started is not None and not self.dimmed:
            clock = int(now*8)
        elif self.page == 'recorder' and self.take and not self.dimmed:
            clock = int(now * 15) if self.pulse_memo else int(now)
        elif (self.page in ('home', 'facepreview') and not self.dimmed and not self.concealed
              and not self.live['icons'] and any(key in ('stop', 'recorder', 'focustimer') for _, key in self.face_targets)):
            clock = int(now)
        elif self.pod_job and self.page in ('podcasts', 'podmarks') and not self.dimmed:
            clock = self.pod_position(now)
        elif self.page == 'workout' and self.metrics_started is not None and not self.dimmed:
            clock = int(now * 30)
        elif self.page == 'briefplan' and self.brief_services and not self.dimmed:
            clock = self.brief_departure(time.time())
        elif self.page == 'trip' and self.trip_services and not self.dimmed:
            clock = int(time.time())
        elif self.page == 'tripview' and self.trip_card and not self.dimmed:
            clock = time.time() >= self.trip_card.valid_until
        elif self.page == 'phoneturn' and self.link.turns.card and not self.dimmed:
            clock = int(now)
        elif self.page == 'wifiscan' and self.networks and not self.dimmed:
            clock = int(now)
        elif self.page in ('companion', 'linkstatus', 'linkfeature') and self.link.activity.last and not self.dimmed:
            clock = int(now)
        elif not self.dimmed and ((self.page == 'gps' and self.gps_enabled)
                or (self.page in ('routemap', 'trailguide', 'region') and 'route' in self.gps_owners)):
            clock = int(now)
        elif self.sleep_at and self.page == 'audiocenter' and not self.dimmed:
            clock = int(now)
        elif self.training and not self.dimmed and (self.page in (
                'workout', 'workoutsensors', 'finishworkout', 'sportlog', 'racesync')
                or (self.page == 'home' and 'workout' in (self.opts['upper'], self.opts['lower']))):
            clock = int(now)
        elif self.page == 'fmprogress' and self.fm_task and not self.dimmed:
            clock = (int(now), self.fm_task.count)
        elif self.page == 'fm' and self.radio.last_rds is not None and not self.dimmed:
            clock = int(now)
        elif self.page == 'stop' and self.started is not None and not self.dimmed:
            clock = int(now * 10)
        elif not self.dimmed and self.visible_page in ('level', 'magcal', 'compass', 'motion', 'steps', 'optics', 'facestatus'):
            clock = int(now)
        elif not self.dimmed and self.mini_timer_visible():
            row = self.mini_timer(self.visible_page)
            if row and row['due'] is not None:
                clock = math.ceil(self.time_left(row,now))
        elif not self.dimmed and self.visible_page in (
                'timer', 'timers', 'tasks', 'home', 'facepreview', 'glanceorder', 'schedule', 'schedulelist'):
            if self.active_timers():
                clock = tuple(math.ceil(self.time_left(row,now)) for row in self.active_timers())
        if self.dimmed and self.page == 'home' and not self.opts['ambient'] and not self.concealed:
            clock = (clock,tuple(math.ceil(self.time_left(t,now)/60) for t in self.active_timers()))
        signature = (clock, now < self.inbox.banner_until, self.dimmed)
        changed = self.dirty or self.signature != signature
        self.signature = signature
        self.dirty = False
        return changed

    def gesture(self, x, y, end_x, end_y, held=0):
        generation, self.face_generation = self.face_generation, None
        timers, self.timer_pressed = self.timer_pressed, None
        mode, self.mode_contact = self.mode_contact, None
        link, self.link_contact = self.link_contact, None
        press = self.face_press
        self.face_press = None
        touching, self.find_touch = self.find_touch, False
        blocked, self.lock_contact = self.lock_contact, False
        alerts, self.alert_contact = self.alert_contact, None
        if blocked or self.workout_locked:
            return
        if self.link.find.ringing:
            self.link.find.dismiss()
            return
        if touching or (alerts is not None and alerts[0] != self.alert_targets()):
            return
        # Stop or Cancel can become Retry without a page change.
        if link is not None and link != self.link_targets():
            return
        # A mode boundary can replace Edit with Exit or change a confirmation.
        if mode is not None and mode != self.mode_revision:
            return
        # A countdown can finish between touch-down and release, replacing
        # Pause with Start or moving another live task under the finger.
        if timers is not None and timers != self.timer_targets():
            return
        # A hold can open the editor before release. Never tap through into it.
        if generation is not None and generation != self.page_generation:
            return
        previous = self.focus
        self.focus = -1
        self.last = time.monotonic()
        self.dirty = True
        if self.dimmed:
            if not self.opts['wake'] or self.mode_dim:
                return
            self.screen_wakes['Touch'] += 1
            self.resume_display(True)
            return
        dx, dy = end_x - x, end_y - y
        if self.speech.curtain:
            if self.speech.available(self, self.last):
                self.speech.off(self)
                return
            if held >= HOLD_HINT or max(abs(dx), abs(dy)) >= 42:
                return
        if self.concealed:
            if max(abs(dx), abs(dy)) < 40:
                for (left, top, right, bottom), action in reversed(self.buttons):
                    if left <= x <= right and top <= y <= bottom:
                        action(x, y)
                        break
            return
        if self.page == 'home' and held >= HOLD_HINT and max(abs(dx), abs(dy)) < 42:
            if ((generation is None or press is not None) and held >= HOLD_SECONDS and max(abs(dx), abs(dy)) < 26
                    and self.last >= self.inbox.banner_until):
                self.open_face_editor(press[2] if press else self.live_target(x, y))
            return
        if self.page == 'torch':
            self.go('quick')
            return
        left, top, right, bottom = self.panel.banner
        if (self.page not in ('shotreview', 'night', 'nightcharge') and self.last < self.inbox.banner_until and self.inbox.items
                and left <= x <= right and top <= y <= bottom):
            self.open_banner(self.inbox.items[0])
            return
        if self.page == 'quick' and abs(dy) < 40 and self.slide_control(x, y, end_x):
            return
        if self.page == 'worldcompare' and 262 <= y <= 305 and abs(dy) < 42:
            self.shift_world(end_x)
            return
        if self.page == 'photocrop' and max(abs(dx), abs(dy)) >= 8:
            self.move_crop(dx, dy)
            return
        if self.page == 'region' and self.region_touch(x,y,dx,dy):
            return
        if self.page == 'tripview' and self.sheet_gesture(x, y, dx, dy):
            return
        if self.page == 'routemap' and self.show_map and self.map_view:
            left, top, right, bottom = self.panel.map_rect
            if left <= x < right and top <= y < bottom:
                if max(abs(dx), abs(dy)) >= 12:
                    self.map_view.pan(dx, dy)
                else:
                    self.map_view.select_nearest(x-left, y-top)
                return
        if max(abs(dx), abs(dy)) < 42:
            if self.page == 'modes' and held >= 0.55:
                for name, (left, top, right, bottom) in self.mode_boxes.items():
                    if left <= x <= right and top <= y <= bottom:
                        self.choose_mode(name, settings=True)
                        return
            for index in reversed(range(len(self.buttons))):
                (left, top, right, bottom), action = self.buttons[index]
                if left <= x <= right and top <= y <= bottom:
                    if self.exploring():
                        stamp = self.target_stamp(index)
                        if stamp is None:
                            return
                        if (previous == index and stamp == self.focus_stamp and self.speech.curtain
                                and self.speech.spoken != stamp and self.last < self.focus_until):
                            self.focus = previous
                            return
                        if previous != index or stamp != self.focus_stamp or self.last >= self.focus_until:
                            self.mark_action(index)
                            if self.registry.supports('motor'):
                                self.buzz('tap')
                            return
                    if self.speech.route:
                        self.speech.cancel()
                    action(x, y)
                    if self.opts['taps'] and self.page not in ('haptics', 'patterns', 'buzzpreview', 'touchclock',
                                                                'beat', 'beatoptions', 'ring', 'ringlist'):
                        self.buzz('tap')
                    return
            # Tapping the background still exits Nightstand. Keep the focusable
            # clock target separate from the alarm and charging buttons.
            if self.page == 'night':
                self.back()
            return
        vertical = abs(dy) > abs(dx)
        step = 1 if (dy if vertical else dx) < 0 else -1
        if self.page == 'home':
            if vertical:
                self.push('inbox' if dy < 0 else 'quick')
            else:
                self.widget = 0 if dx < 0 else len(self.widgets) - 1
                self.push('widgets')
        elif self.page == 'app' and self.native.wide and 76 <= y < 324 and not self.native.keyboard:
            if self.native.zoomed:
                self.native.viewport(dx, dy)
            else:
                self.native.key(('Down' if dy < 0 else 'Up') if vertical else
                                ('Right' if dx < 0 else 'Left'))
        elif self.page == 'app' and self.native.app.icon == 'pdf' and 76 <= y < 324:
            self.native.pan(x - self.native.left, y - 76, dx, dy)
        elif self.page == 'app' and vertical and 76 <= y < 324 and not self.native.keyboard:
            self.native.pointer(x - self.native.left, y - 76, 5 if dy < 0 else 4)
        elif self.page in ('launcher', 'tools'):
            self.next_apps(step)
        elif self.visible_page == 'today' and vertical and self.max_scroll:
            self.scroll = max(0, min(self.max_scroll, self.scroll + step))
        elif self.page in MENUS | SCROLLABLE and vertical:
            self.scroll = max(0, min(self.max_scroll, self.scroll + step * (2 if abs(dy) > 150 else 1)))
        elif self.page == 'gallery' and not vertical:
            self.move_image(step)
        elif self.page == 'guide' and not vertical:
            self.turn_guide(step)
        elif self.page == 'browser':
            if vertical:
                self.browser.scroll(step)
            elif dx > 0 and self.browser.index < 0 and not self.browser.error:
                self.back()
            else:
                self.browser.move(self, step)
        elif self.page == 'editor':
            if not vertical:
                self.keys.commit(self.emit, self.editor)
                self.emit('Right' if dx > 0 else 'Left', False)
        elif (
            self.page
            in ('history', 'bookmarks', 'webqueue', 'webitem', 'contacts', 'notes', 'notelist', 'recorder', 'output',
                'messages', 'sms', 'confirm', 'contactnumbers', 'contactoptions', 'contactfiles', 'contactphotos',
                'contactimport', 'contactpreview', 'voicesource')
            and vertical
        ):
            self.scroll = max(0, min(self.max_scroll, self.scroll + step * (3 if abs(dy) > 170 else 1)))
        elif self.visible_page == 'today' and not vertical and (self.page != 'widgets' or 60 <= x <= 340):
            self.toggle_today()
        elif self.page == 'glanceorder' and not vertical:
            self.turn_preview(step)
        elif self.page == 'widgets' and not vertical:
            self.advance_widget(step)
        elif self.page == 'month' and not vertical:
            self.month = max(-120, min(120, self.month + step))
        elif self.page in ('inbox', 'detail') and vertical:
            if self.scroll == 0 and step < 0 and self.page == 'inbox':
                self.go('home')
            else:
                self.scroll = max(0, min(self.max_scroll, self.scroll + step))
        elif self.page in ('inbox', 'detail') and dx < 0:
            if self.opts['swipe_dismiss']:
                if self.page == 'detail':
                    self.dismiss()
                else:
                    for (left, top, right, bottom), note in self.alert_rows:
                        if left <= x <= right and top <= y <= bottom:
                            self.hide_alert(note)
                            break
        else:
            self.back()

    def indicators(self, passive=False):
        if self.recording and (passive or self.page != 'recorder' or self.dimmed):
            if self.memo_paused:
                for x in (192, 203):
                    self.d.rectangle((x, 12, x+5, 28), GOLD)
            else:
                self.d.ellipse((192, 12, 208, 28), PINK)
            if not passive:
                self.button((169, 11, 231, 36), lambda: self.open_entry('recorder'), 'Recorder')
        if self.gps_enabled and (passive or self.page != 'gps' or self.dimmed):
            # Separate location from the central recording indicator.
            self.d.polygon([(243, 25), (262, 18), (256, 37), (252, 29)], BLUE)
            # X11 controls can extend into the status area. Never intercept them.
            if not passive and all(top >= 42 or right <= 233 or left >= 266 for (left, top, right, _), _ in self.buttons):
                self.button((233, 20, 266, 42), lambda: self.push('gps'), 'GPS')

    def draw(self, now, sharing=False):
        if sharing and (self.page not in PUBLIC or self.dimmed or self.concealed or not self.link.shot.available):
            raise ValueError('Private screen')
        self.im = Image.new('RGB', (400, 400), INK)
        self.fixed_keys = None
        self.d = ImageDraw.Draw(self.im)
        self.buttons = []
        self.face_targets = []
        if self.link.find.ringing:
            self.draw_finding(now)
            return self.im
        if self.concealed and not self.dimmed:
            if self.page == 'ring':
                self.draw_ring(now)
            else:
                self.paint_cover()
            self.indicators(passive=True)
            if 0 <= self.focus < len(self.buttons):
                self.d.rounded_rectangle(self.buttons[self.focus][0], 14, outline=GOLD, width=4)
            return self.im
        if self.dimmed and (self.opts['ambient'] or self.cover_on_dim() or self.concealed
                            or self.opts['cover_after'] >= 0 and self.private_wake()):
            if self.template and self.opts['ambient'] and not self.concealed and not self.cover_due():
                try:
                    self.paint_studio(self.template, now, ambient=True)
                except Exception:
                    self.native_face()
                    self.im.paste(INK, (0, 0, 400, 400))
            if not self.template or not self.opts['ambient'] or self.concealed or self.cover_due():
                self.text(200, 200 + int(time.time() // 60) % 9, time.strftime('%H:%M'), 58, SOFT)
            self.indicators(passive=self.concealed or self.cover_due())
            return self.im
        self.max_scroll = 0
        self.scroll_arc = None
        page = self.visible_page
        if page == 'torch':
            self.d.rectangle((0, 0, 399, 399), fill=self.torch_color)
            self.indicators()
            return self.im
        if sharing and page == 'home':
            self.draw_home(now, masked=True)
            return self.im
        if page in self.registry.minis:
            self.paint_mini(page, now)
        elif page.startswith('wallet') and self.wallet_cover:
            self.wallet_hidden()
        elif self.page == 'widgets':
            self.draw_glance(now)
        else:
            getattr(self, 'draw_' + page)(now)
        if self.workout_locked:
            self.indicators(passive=True)
            return self.im
        if self.page == 'home' and self.face_press is not None:
            self.paint_hold_hint(now)
        if self.scroll_arc:
            self.draw_scroll_arc(*self.scroll_arc)
        if sharing or (self.page == 'shotreview' and self.link.shot.zoom):
            return self.im
        if self.link.shot.live and self.page in PUBLIC and not self.dimmed:
            self.chip(200, 38, 112, 'Stop live', self.link.shot.clear, RED, INK, 42, 16)
        elif self.link.shot.phase == PICK and self.page in PUBLIC and not self.dimmed:
            self.chip(200, 34, 78, 'Snap', self.link.shot.capture, MINT, INK, 42, 16)
        self.indicators()
        if self.page == 'widgets':
            dots(self.d, self.widget, len(self.widgets), 359)
            self.button((124, 339, 276, 375), self.advance_widget)
        if self.page not in ('shotreview', 'night', 'nightcharge') and now < self.inbox.banner_until and self.inbox.items:
            n = self.inbox.items[0]
            box = self.panel.banner
            left, top, right, bottom = box
            y = (top + bottom) // 2
            self.d.rounded_rectangle(box, 23, CARD, MINT, 2)
            glyph(self.im, left + 29, y, 'bell', MINT, 26)
            count = self.count_banner(n)
            title = self.alert_count() if count else 'New notification' if self.hidden_titles else n.title
            self.text(left + 51, y - 16, 'Inbox' if count else n.app, 15, MINT, width=right-left-75, anchor='lm')
            self.text(left + 51, y + 12, title, 19, width=right-left-73, anchor='lm')
            self.button(box, lambda: self.open_banner(n), 'Notification')
        if self.focus >= 0 or now < self.inbox.banner_until or self.speech.curtain:
            self.fixed_keys = None
        self.paint_focus()
        if self.speech.curtain:
            self.im.paste('black', (0, 0, 400, 400))
        return self.im

    def text(self, x, y, text, size=18, color=TEXT, bold=True, width=None, anchor='mm'):
        if self.opts['contrast'] and color in (SOFT, TEXT):
            color = '#ffffff'
            bold = True
        label(self.d, x, y, text, size, color, bold, width, anchor)

    def button(self, rect, fn, name='', value='', *, role='button', spec=None):
        self.buttons.append((rect, self.action_target(fn, name, value, role, spec)))

    def pill(self, x, y, width, title, fn, color=CARD, fg=TEXT):
        rect = (x - width // 2, y - 26, x + width // 2, y + 26)
        self.d.rounded_rectangle(rect, 26, color)
        self.text(x, y, title, 18, fg, width=width - 10)
        self.button(rect, fn, title)

    def icon(self, x, y, name, accent, fn=None, radius=29, *, spec=None, title=''):
        self.d.ellipse((x - radius, y - radius, x + radius, y + radius), CARD)
        glyph(self.im, x, y, name, accent, radius)
        if fn:
            pad = radius if radius == 20 else radius + 3
            self.button((x - pad, y - pad, x + pad, y + pad), fn, title or name.title(), spec=spec)

    def header(self, title, *, action=False):
        if self.panel.square:
            self.icon(self.panel.back_x, 75, 'back', MINT, self.back, 23)
            size = 24 if self.opts['large'] else 22
            while size > 17 and face(size).getlength(title) > 236:
                size -= 1
            self.text(200, 75, title, size, width=236)
            return
        width = 122 if action else 166
        self.icon(self.panel.back_x, 75, 'back', MINT, self.back, 23)
        size = 22
        while size > 17 and face(size).getlength(title) > width:
            size -= 1
        # Center short titles on the dial. Keep longer ones clear of Back.
        center = max(200, 139 + min(width, round(face(size).getlength(title))) // 2)
        self.text(center, 75, title, size, width=width)

    def draw_home(self, now, masked=False):
        if self.template and not masked:
            try:
                self.paint_studio(self.template, now)
                return
            except Exception:
                # Keep the clock and built-in controls reachable if painting fails.
                self.native_face()
                self.buttons.clear()
                self.face_targets.clear()
                self.im.paste(INK, (0, 0, 400, 400))
                self.inbox.post('Faces', 'Using built-in face')
        tm = time.localtime()
        tasks = [] if masked else self.face_tasks()
        for i in range(0 if self.opts['ticks'] == 'Off' else 60):
            if self.opts['ticks'] == 'Hours' and i % 5:
                continue
            length = 13 if i % 5 == 0 else 5
            col = self.face_color if i <= tm.tm_min else SLATE
            self.d.line(self.panel.tick(i, length), col, 4 if length > 5 else 2)
        if self.analog:
            self.hands(tm)
            if masked:
                return
            if self.link.shot.phase != PICK and not self.link.shot.live:
                self.paint_field('upper', 56, now)
            self.paint_field('lower', 346, now)
            self.button((93, 93, 307, 274 if tasks else 307), lambda: self.go('launcher'), 'Apps')
            self.task_shortcut(now, tasks)
            return
        self.d.line((188, 47, 200, 53, 212, 47), SOFT, 3)
        if not masked:
            if self.link.shot.phase != PICK and not self.link.shot.live:
                self.button((125, 43 if self.recording or self.gps_enabled else 24, 275, 70), lambda: self.push('quick'), 'Controls')
            self.paint_field('upper', 92, now)
        hour = time.strftime('%I' if self.twelve else '%H', tm)
        self.text(119, 174, hour, 94)
        self.text(282, 174, time.strftime('%M', tm), 94)
        for y in (158, 188):
            self.d.ellipse((194, y - 6, 206, y + 6), self.face_color)
        if masked:
            self.text(200, 246, time.strftime('%p' if self.twelve else '%a', tm), 20, SOFT)
            return
        self.button((41, 120, 359, 226), lambda: self.go('launcher'), 'Apps')
        if self.opts['lower'] == 'power':
            capacity = self.charge_label()
            status = self.active_mode or (time.strftime('%p', tm) if self.twelve else self.power[1])
            status_width = min(112, face(15, self.opts['contrast']).getlength(status))
            start = round(200 - (32 + face(17).getlength(capacity) + 12 + status_width) / 2)
            glyph(self.im, start + 12, 245, 'power', PINK if self.low else self.face_color, 23)
            self.text(start + 32, 245, capacity, 17, anchor='lm')
            self.text(400 - start, 245, status, 15, SOFT, False, width=112, anchor='rm')
            self.button((95, 229, 312, 265), lambda: self.go('power'), 'Battery', capacity)
        else:
            self.paint_field('lower', 246, now)
        if self.inbox.is_quiet:
            glyph(self.im, 349 if self.panel.square else 308, 92, 'moon', LILAC, 21)
        if not self.opts['face_buttons']:
            self.task_shortcut(now, tasks)
            return
        compact = bool(tasks)
        commands = [('bell', 'Inbox', open_app('inbox', 'Inbox'), lambda: self.push('inbox')),
                    ('grid', 'Apps', open_app('launcher', 'Apps'), lambda: self.push('launcher'))]
        commands.append(self.favorite_target())
        for i, (icon, title, spec, action) in enumerate(commands):
            accent = (LILAC, MINT, ORANGE)[i]
            if self.panel.square:
                x = 86 + 114*i
                bottom = 325 if compact else 357
                box = (x-53, 269, x+53, bottom)
                self.d.rounded_rectangle(box, 20, CARD)
                glyph(self.im, x, 285 if compact else 298, icon, accent, 24 if compact else 32)
                self.text(x, bottom-16 if compact else 333, title, 15 if compact else 17, width=99)
                self.button(box, action, spec=spec)
            else:
                self.icon(119 + i*81, 296 if compact else 302, icon, accent, action, 25 if compact else 31,
                          spec=spec)
        unread = sum(n.unread for n in self.inbox.items)
        if unread:
            x, y = (120, 284) if self.panel.square else (139, 279)
            self.d.ellipse((x-12, y-12, x+12, y+12), PINK)
            self.text(x, y, str(unread), 14, INK)
        self.task_shortcut(now, tasks)

    def open_entry(self, entry):
        if isinstance(entry, str):
            if entry == 'calendar':
                self.month = 0
            self.parents.pop(entry, None)
            if self.page in ('launcher', 'allapps', 'pack') or entry == 'settings':
                self.push(entry)
            else:
                self.go(entry)
        else:
            self.open_client(entry)

    def draw_launcher(self, now):
        tools = self.page == 'tools'
        self.header('Tools' if tools else 'Apps', action=tools)
        if not tools:
            self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('directory'), 23, title='Directory')
        index = self.tool_page if tools else self.launch_page
        items = self.tools[index*6:index*6+6] if tools else self.registry.entries(index)
        for i, (name, icon, target) in enumerate(items):
            x, y, box = self.panel.app_cell(i, len(items))
            view = {'Sensors': 'motion', 'GPSD': 'gps', 'Storage': 'disk',
                    'Calcurse': 'calendar'}.get(name) if tools and icon != 'grid' else None
            action = (lambda p=view: self.push(p)) if view else (lambda item=target: self.open_entry(item))
            if view == 'disk':
                action = self.open_disk
            if self.panel.square:
                self.d.rounded_rectangle(box, 22, CARD)
                glyph(self.im, x, y-2, icon, ACCENTS[i], 40)
                width, baseline = 110, y + 38
            else:
                self.icon(x, y, icon, ACCENTS[i], radius=36)
                width, baseline = 100, y + 50
            size = 20 if self.opts['large'] else 18
            while size > 15 and face(size).getlength(name) > width - 4:
                size -= 1
            self.text(x, baseline, name, size, width=width)
            app = None if tools else self.registry.index[target]
            self.button(box, action, name, spec=open_app(target, name, app.requires) if app else None)
        count = math.ceil(len(self.tools) / 6) if tools else len(self.registry.groups)
        if self.panel.square and not tools:
            self.text(26, 355, self.registry.groups[index].name, 18, SOFT, anchor='lm')
            self.text(374, 355, f'{index + 1} / {count}', 16, SOFT, anchor='rm')
            self.button((16, 331, 384, 382), self.next_apps, 'Next apps')
        else:
            self.button((130, 331, 270, 378), self.next_apps, 'Next apps')
        dots(self.d, index, count)

    def draw_directory(self, now):
        self.header('App pages', action=True)
        self.icon(self.panel.action_x, 75, 'plus', MINT, lambda: self.push('minis'), 22, title='Mini apps')

        def choose(index):
            self.launch_page = index
            self.back()

        for i, group in enumerate(self.registry.groups):
            name, icon = group.name, group.icon
            half = 90 if self.panel.square else 65
            x, y = 200 + (half+4) * (2*(i % 2)-1), 140 + 72 * (i // 2)
            box = (x - half, y - 32, x + half, y + 32)
            self.d.rounded_rectangle(box, 22, CARD, MINT if i == self.launch_page else None, 2)
            glyph(self.im, x, y - 12, icon, ACCENTS[i], 24)
            self.text(x, y + 13, name, 16)
            self.button(box, lambda index=i: choose(index))
        width, y, height = (180, 352, 54) if self.panel.square else (100, 340, 42)
        self.chip(196-width//2, y, width, 'All apps', lambda: self.push('allapps'), CARD, BLUE, height, 16)
        self.chip(204+width//2, y, width, 'Packs', lambda: self.push('packs'), CARD, MINT, height, 16)

    def next_apps(self, step=1):
        if self.page == 'tools':
            self.tool_page = (self.tool_page + step) % math.ceil(len(self.tools) / 6)
        else:
            self.launch_page = (self.launch_page + step) % len(self.registry.groups)



    def delay(self):
        self.timeout = {45: 90, 90: 15, 15: 45}[self.timeout]

    def shortcut(self):
        if self.opts['shortcut'] == 'Cover':
            self.hide_content()
        elif self.opts['shortcut'] == 'Tally':
            self.quick_count()
        elif self.opts['shortcut'] == 'Torch':
            self.push('torchoptions')
        else:
            self.push(self.opts['shortcut'].lower())

    def clock_mode(self):
        self.twelve = not self.twelve

    def quiet(self):
        if self.inbox.mode_quiet:
            self.choose_mode(self.active_mode, settings=True)
            return
        if self.inbox.focus_quiet:
            self.focus_error = ''
            self.push('focustoday')
            return
        if self.inbox.rule_quiet:
            self.end_plan_quiet()
            self.inbox.quiet = False
            return
        self.inbox.quiet = not self.inbox.quiet
        self.inbox.banner_until = 0

    def draw_torchoptions(self, now):
        self.header('Torch')
        self.text(200, 135, 'Backlight unavailable' if self.light_error else 'Tap the light to exit', 18, SOFT)
        self.chip(200, 195, 246, 'White light', self.torch, height=54)
        self.chip(200, 263, 246, 'Red light', lambda: self.torch('#ff1800'), height=54)

    def torch(self, color='white'):
        self.torch_color = color
        if self.brightness(100) is not False:
            self.go('torch')

    def matching_alerts(self):
        term = self.search_term.casefold()
        return [n for n in self.inbox.items
                if (not self.inbox_filter or n.group_key == self.inbox_filter)
                and (not term or term in ' '.join((n.app, n.title, n.body)).casefold())]

    def find_alerts(self, term):
        self.search_term = term.strip()
        self.scroll = 0

    def draw_inbox(self, now):
        if self.count_inbox:
            self.draw_alert_count()
            return
        grouped = self.opts['grouped']
        selected = next((n for n in self.inbox.items if n.group_key == self.inbox_filter), None)
        if selected is None:
            self.inbox_filter = None
        items = self.matching_alerts()
        title = self.inbox.group_label(selected) if self.inbox_filter else 'Results' if self.search_term else 'Inbox'
        self.header(title, action=True)
        if self.inbox.pending:
            self.chip(self.panel.action_x, 75, 58, 'Undo', self.inbox.undo, CARD, MINT, 44, 15)
        else:
            self.chip(self.panel.action_x, 75, 58, 'Find', lambda: self.edit('Find', self.search_term, 48, self.find_alerts),
                      CARD, MINT, 44, 16)
        self.alert_rows = []
        single = len(items) == 1
        groups = {}
        if grouped and not self.inbox_filter and not single:
            for n in items:
                groups.setdefault(n.group_key, []).append(n)
            items = [group[0] for group in groups.values()]

        def choose(note):
            if note.group_key in groups:
                self.inbox_filter = note.group_key
                self.scroll = 0
            elif any(n is note for n in self.inbox.items):
                self.open_note(note)
        self.scroll_window(len(items), 4)
        if not items:
            glyph(self.im, 200, 166, 'bell', LILAC, 54)
            if self.search_term:
                self.text(200, 227, 'No results', 24)
                self.chip(200, 284, 196, 'Reset search', lambda: self.find_alerts(''), height=50)
                return
            self.text(200, 227, 'All caught up', 24)
            self.text(
                200, 264, 'Quiet mode on' if self.inbox.is_quiet else 'No notifications', 18, SOFT, False
            )
            return
        if single:
            n = items[0]
            x = self.panel.row_inset(54)
            box = (x, 106, 400-x, 200)
            self.d.rounded_rectangle(box, 22, CARD)
            self.text(x+24, 128, self.inbox.group_label(n), 16, LILAC, anchor='lm', width=278-2*x)
            self.text(375-x, 128, 'Offline' if n.offline else n.stamp, 15, SOFT, anchor='rm')
            self.text(200, 156, 'New notification' if self.hidden_titles else n.title, 20, width=370-2*x)
            self.text(200, 182, 'Open details' if self.hidden_titles or not n.body else n.body, 16, SOFT, width=361-2*x)
            self.button(box, lambda: choose(n), self.inbox.group_label(n), 'Open details')
            self.alert_rows.append((box, n))
            if not self.hidden_titles:
                self.alert_actions(n)
            self.chip(200, 332, 164, 'Dismiss', lambda: self.hide_alert(n), CARD, PINK, 48)
            return

        for i, note in enumerate(items[self.scroll:self.scroll+4]):
            x, y = self.panel.row_inset((61, 42, 46, 70)[i]), 130 + 53*i
            rect = (x, y-24, 400-x, y+24)
            self.d.rounded_rectangle(rect, 21, CARD)
            group = groups.get(note.group_key, [note])
            label = self.inbox.group_label(note) if self.hidden_titles or groups else note.title or note.app
            stamp = str(len(group)) + ' alerts' if len(group) > 1 else 'Offline' if note.offline else note.stamp
            self.text(x+18, y, label, 19, LILAC if any(n.unread for n in group) else TEXT,
                      anchor='lm', width=400-2*x-106)
            self.text(382-x, y, stamp, 15, SOFT, anchor='rm', width=66)
            self.button(rect, lambda n=note: choose(n), label, stamp)
            if len(group) == 1:
                self.alert_rows.append((rect, note))
        caption = 'Clear results' if self.search_term else 'Clear app' if self.inbox_filter else 'Clear all'
        self.alert_footer(caption, self.clear)

    def hide_alert(self, note):
        if any(n is note for n in self.inbox.items):
            self.inbox.hide([note], time.monotonic())

    def alert_actions(self, note):
        if note.action_lost:
            self.text(200, 254, 'Action unavailable', 18, SOFT)
            return

        def invoke(key):
            if self.inbox.invoke(note, key) and self.page == 'detail':
                self.go('inbox')

        for i, (key, name) in enumerate(note.actions):
            x = 200 if len(note.actions) == 1 else 129 + (i % 2) * 142
            y = 228 + 50*(i//2) if len(note.actions) > 2 else 254
            width = 134
            if self.panel.square:
                x, width = self.panel.columns(i%2, min(2, len(note.actions)))
            self.chip(x, y, width, name, lambda k=key: invoke(k), CARD, MINT, 44, 16)

    def clear(self):
        self.inbox.hide(self.matching_alerts(), time.monotonic())
        self.inbox_filter = None
        self.search_term = ''
        self.scroll = 0

    def open_note(self, note):
        if not any(n is note for n in self.inbox.items):
            return
        self.note = note
        note.unread = False
        if self.page == 'inbox':
            self.push('detail')
        else:
            self.go('detail')

    def dismiss(self):
        self.hide_alert(self.note)
        self.go('inbox')

    def draw_detail(self, now):
        n = self.note
        sender = self.inbox.group_label(n)
        # Keep both header actions and let a long sender scroll with the alert.
        inline = face(17).getlength(sender) > (236 if self.panel.square else 122)
        self.header('Alert' if inline else sender, action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('alertoptions'), 22,
                  title='App alerts')
        width = 352 if self.panel.square else 274
        lines = self.wrapped(n.title, width=width) + self.wrapped(n.body, width=width)
        if inline:
            lines[:0] = self.wrapped(sender, width=width)
        if n.offline:
            lines.insert(0, 'Offline copy')
        visible = 3 if len(n.actions) > 2 else 4 if n.actions or n.action_lost else 6
        self.scroll_window(len(lines), visible)
        for i, row in enumerate(lines[self.scroll : self.scroll + visible]):
            self.text(
                200, 126 + 28 * i, row, 23 if self.opts['large'] else 19, TEXT if i + self.scroll == 0 else SOFT, False, width=width+4
            )
        self.alert_actions(n)
        self.alert_footer('Dismiss', self.dismiss, detail=True)

    def draw_calendar(self, now):
        if self.page == 'calendar':
            self.day_dial()
            return
        tm = time.localtime()
        year, m = divmod(tm.tm_year * 12 + tm.tm_mon - 1 + self.month, 12)
        self.header(f'{calendar.month_abbr[m + 1]} {year}')
        for col, day in enumerate('MTWTFSS'):
            self.text(200 + (52 if self.panel.square else 40) * (col-3), 109, day, 16, MINT)
        first = self.month_base()
        occupied = self.occupied_days(first)
        for row, week in enumerate(calendar.monthcalendar(year, m + 1)):
            for col, day in enumerate(week):
                if day:
                    x, y = 200 + (52 if self.panel.square else 40) * (col-3), 137 + 28 * row if self.page == 'widgets' else 145 + 32 * row
                    today = not self.month and day == tm.tm_mday
                    if today:
                        self.d.ellipse((x - 16, y - 16, x + 16, y + 16), MINT)
                    self.text(x, y, day, 17, INK if today else TEXT)
                    if day in occupied:
                        self.d.ellipse((x-3, y+9, x+3, y+14), INK if today else BLUE)
                    if self.page == 'month':
                        half = 24 if self.panel.square else 18
                        self.button((x-half, y-15, x+half, y+15),
                                    lambda n=day: self.pick_day(first.replace(day=n)))
        if self.page == 'widgets':
            self.button((61, 103, 339, 290), lambda: self.push('calendar'))
            self.chip(200, 315, 152, 'Agenda', lambda: self.push('agenda'), CARD, MINT, 44, 17)
        else:
            if self.month_events is None:
                self.text(200, 39, 'Loading…' if 'month' in self.jobs else 'No data', 14, SOFT)
            self.pill(200, 349, 118, 'Today', self.today)

    def today(self):
        self.month = 0

    def draw_stop(self, now):
        self.header('Stopwatch', action=True)
        self.icon(self.panel.action_x, 75, 'graph', self.action_accent, lambda: self.push('workout'), 22)
        running = self.started is not None
        elapsed = self.elapsed + (max(0, now-self.started) if running else 0)
        dial(self.d, elapsed % 60 / 60, self.action_accent if running else GOLD, square=self.panel.square)
        self.text(200, 150, self.lap_time(elapsed), 54, width=330)
        current = elapsed - (self.laps[-1] if self.laps else 0)
        caption = ('Paused at last save' if self.stop_interrupted else '40 laps recorded' if len(self.laps) == 40
                   else f'Lap {len(self.laps)+1}   ·   {self.lap_time(current)}')
        self.text(200, 205, caption, 19, SOFT)
        self.pair_chip(134, 261, 122, 'Pause' if running else 'Resume' if elapsed else 'Start',
                  self.toggle_stop, GOLD if running else self.action_accent, INK)
        if running:
            self.pair_chip(266, 261, 122, 'Lap' if len(self.laps) < 40 else '40 laps',
                      self.lap if len(self.laps) < 40 else None, self.action_accent, INK)
        else:
            self.pair_chip(266, 261, 122, 'Reset', (lambda: self.push('stopreset')) if elapsed or self.stop_interrupted else None, RED, INK)
        self.pair_chip(140, 324, 92, 'Key on' if self.lap_key else 'Lap key',
                       lambda: self.push('lapkey'), CARD, BLUE, 46, 16)
        self.pair_chip(248, 324, 112, f'Splits · {len(self.laps)}',
                       (lambda: self.push('laplist')) if self.laps else None, CARD, self.action_accent, 46, 16)

    def draw_stopreset(self, now):
        self.header('Reset?')
        self.text(200, 143, self.lap_time(self.elapsed), 44)
        self.text(200, 203, f'Clear time and {len(self.laps)} laps?', 19, SOFT)
        def clear():
            self.reset_stop()
            self.back()
        self.pair_chip(134, 277, 122, 'Keep', self.back, CARD, self.action_accent)
        self.pair_chip(266, 277, 122, 'Reset', clear, RED, INK)

    def exit_app(self):
        self.native.close()
        self.go(self.return_to)

    @property
    def ctrl(self):
        return self.keys.ctrl

    def keyboard(self):
        if self.native.keyboard:
            self.keys.commit(self.emit)
        self.native.keyboard = not self.native.keyboard
        self.keys.reset()

    def press(self, key):
        if key == 'Layout' and self.page == 'editor' and self.editor.title == 'Wi-Fi key':
            return
        self.keys.press(key, self.emit, self.editor if self.page == 'editor' else None)

    def draw_app(self, now):
        native = self.native
        left = 42 if self.panel.square else 129
        if native.document and native.reader_position:
            self.document_toolbar(left)
        else:
            if native.wide:
                self.icon(left, 52, 'keyboard', BLUE, self.keyboard, 20)
            else:
                self.icon(left, 52, 'grid', MINT, lambda: self.go('home'), 20, title='Hide tool')
            self.text(200, 51, native.app.name, 17, width=246 if self.panel.square else 96)
        self.icon(400-left, 52, 'close', PINK, self.exit_app, 20, title='Close tool')
        if native.frame is None:
            self.text(200, 195, 'Opening…', 22, SOFT)
            return
        self.im.paste(native.frame, (native.left, 76))
        if native.keyboard:
            self.keys.draw(self)
        else:
            self.buttons.append(
                ((native.left, 76, native.left+native.width-1, 75+native.height), lambda x, y: native.pointer(x - self.native.left, y - 76))
            )
            if native.wide and native.app.name == 'GPSD':
                self.chip(200, 346, 154, 'Fit screen' if native.zoomed else 'Zoom in',
                          native.toggle_zoom, CARD, MINT, 40, 17)
            elif native.wide:
                calendar = native.app.name == 'Calcurse'
                controls = [('−' if native.zoomed else '+', None), ('↑', 'Up'), ('↓', 'Down'),
                            ('Tab', 'Tab') if calendar else ('←', 'Left'), ('↵', 'Return')]
                for i, (title, key) in enumerate(controls):
                    x, width = self.panel.columns(i, 5) if self.panel.square else (120+40*i, 38)
                    action = (lambda k=key: native.key(k)) if key else native.toggle_zoom
                    self.chip(x, 344, width, title, action, CARD, BLUE if key else MINT, 38,
                              14 if title == 'Tab' else 20)
            elif native.app.icon == 'pdf':
                for x, title, key in (
                    (125, '‹', 'Prior'),
                    (175, '−', '-'),
                    (225, '+', '+'),
                    (275, '›', 'Next'),
                ):
                    width = 46
                    if self.panel.square:
                        x, width = self.panel.columns((x-125)//50, 4)
                    self.chip(x, 346, width, title, lambda k=key: self.reader_key(k), CARD, BLUE, 38, 24)
            else:
                self.icon(200, 353, 'keyboard', BLUE, self.keyboard, 24)
