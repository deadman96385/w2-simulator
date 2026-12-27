"""Local settings search, live differences and category reset with explicit review."""
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from w2_art import BLUE, CARD, GOLD, INK, MINT, SOFT
from w2_preferences import stage_preferences
from w2_wake import RETURN


@dataclass(frozen=True)
class Setting:
    name: str
    page: str
    key: str = ''
    row: int = 0
    aliases: str = ''


# Only named scalar preferences participate in reset. Saved items, permissions,
# sender identities, hardware commands and active tasks are never reset here.
SECTIONS = {
    'Display': ('sun', (
        Setting('Brightness', 'light', 'level', aliases='light backlight brighten darker'),
        Setting('Dim after', 'display', 'timeout', 1, 'timeout display sleep screen off'),
        Setting('Nightstand', 'display', 'night', 2, 'dock bedside'),
        Setting('Dim clock', 'display', 'ambient', 3, 'always on ambient'),
        Setting('Tap wake', 'display', 'wake', 4, 'touch screen'),
        Setting('Wrist', 'display', 'reverse', 5, 'right left flip reverse orientation rotate'),
    )),
    'Access': ('hand', (
        Setting('Large text', 'access', 'large', 0, 'font size bigger accessibility'),
        Setting('High contrast', 'access', 'contrast', 1, 'readable accessibility'),
        Setting('Key focus', 'access', 'focus_keys', 2, 'buttons physical navigation accessibility'),
        Setting('Explore', 'explorekeys', 'explore_keys', aliases='spoken speech reader accessibility'),
        Setting('Haptic time', 'touchclock', aliases='feel digit clock'),
        Setting('Phone apps', 'phoneapps', aliases='remote access'),
    )),
    'Wake': ('clock', (
        Setting('Briefing', 'briefsettings', 'briefing_hour', aliases='morning summary first'),
        Setting('On wake', 'wakerules', 'return_clock', aliases='resume clock return after dim'),
        Setting('Per app', 'wakeapps', aliases='return delay'),
        Setting('Live tasks', 'wakelive', aliases='resume activity'),
        Setting('Privacy', 'wakeprivacy', aliases='cover hide'),
    )),
    'Alerts': ('bell', (
        Setting('Quiet', 'alerts', 'quiet', 1, 'sound silence mute notifications'),
        Setting('Alert tone', 'alerts', 'chime', 3, 'sound chime'),
        Setting('Group by app', 'alerts', 'grouped', 4, 'inbox notifications'),
        Setting('Swipe dismiss', 'alerts', 'swipe_dismiss', 5, 'notification remove'),
        Setting('Previews', 'previews', aliases='privacy notifications hide content count'),
        Setting('Phone alerts', 'phonealerts', aliases='mirrors forwarding dismiss reminders'),
        Setting('App alerts', 'senders', aliases='sender mute notifications'),
        Setting('Speaker', 'sound', aliases='sound volume audio'),
    )),
    'Haptics': ('hand', (
        Setting('Engine', 'haptics', 'engine', 0, 'feedback motor visual vibrate'),
        Setting('Strength', 'haptics', 'haptic', 1, 'vibration motor'),
        Setting('Tap feedback', 'haptics', 'taps', 2, 'buzz'),
        Setting('Patterns', 'patterns', aliases='preview test buzz vibration'),
    )),
    'Connections': ('web', (
        Setting('Wi-Fi', 'wifi', aliases='wifi network wireless internet'),
        Setting('Bluetooth', 'bluetooth', aliases='bt pair devices'),
        Setting('Companion', 'companion', aliases='phone link sharing'),
        Setting('GPS', 'gps', aliases='location position'),
        Setting('USB', 'usb', aliases='network serial cable ecm rndis'),
        Setting('Airplane', 'airplane', aliases='flight radio offline'),
    )),
    'Power': ('power', (
        Setting('Low battery', 'lowbattery', 'low_threshold', aliases='warning charge'),
        Setting('Charge alert', 'nightcharge', 'charge_notice', aliases='notify 80%'),
        Setting('Battery', 'battery', aliases='current level history'),
        Setting('Performance', 'performance', aliases='cpu speed boost'),
        Setting('Profiles', 'profiles', aliases='saver fast'),
        Setting('Idle counters', 'idle', aliases='sleep'),
        Setting('Updates', 'updates', aliases='software rollback'),
    )),
    'Personalize': ('sliders', (
        Setting('Accent', 'personal', 'accent', 1, 'color colour'),
        Setting('Keyboard', 'personal', 't9', 2, 't9 qwerty typing input'),
        Setting('Quick tile', 'personal', 'shortcut', 3, 'shortcut'),
        Setting('T9 words', 'wordlists', 't9_language', aliases='language dictionary'),
        Setting('Watch face', 'faces', aliases='layout style analog digital customize'),
        Setting('Glances', 'glanceorder', aliases='widget order'),
        Setting('Controls', 'quickedit', aliases='tiles sliders quick'),
        Setting('Mini apps', 'minis', aliases='optional tea rounds'),
    )),
    'Gestures': ('hand', (
        Setting('Raise to wake', 'gestures', aliases='tilt motion'),
        Setting('Double tap', 'gestures', aliases='wake touch'),
    )),
    'Date & time': ('clock', (
        Setting('Time format', 'datetime', 'twelve', 0, '12 24 hour'),
        Setting('Time zone', 'zones', 'zone', aliases='city travel timezone'),
        Setting('Set time', 'datetime', row=2, aliases='manual clock local'),
        Setting('Sync time', 'datetime', row=3, aliases='ntp clock internet'),
        Setting('World clock', 'world', aliases='cities compare'),
        Setting('Alarm', 'alarm', aliases='snooze schedule'),
        Setting('Schedule', 'schedule', aliases='reminders'),
        Setting('Modes', 'modes', aliases='theater sleep focus'),
        Setting('Mode plans', 'modeplans', aliases='automatic schedule time window'),
    )),
    'System': ('info', (
        Setting('About W2', 'system', aliases='version board diagnostics'),
        Setting('Firmware', 'firmware', aliases='drivers files'),
        Setting('Toolwatch', 'sensors', aliases='sensor status'),
        Setting('Tools', 'labs', aliases='hardware'),
        Setting('Storage', 'storage', aliases='free space disk'),
        Setting('Backup', 'backup', aliases='restore export'),
        Setting('Power options', 'systemaction', aliases='restart reboot shut down'),
    )),
    'Automations': ('grid', (
        Setting('Charger rule', 'automations', 'Charger_enabled', aliases='dock automatic'),
        Setting('Charger time', 'automations', 'Charger_window', aliases='window schedule'),
        Setting('Charger task', 'automations', 'Charger_action', aliases='action'),
        Setting('Workout rule', 'automations', 'Workout_enabled', aliases='save exercise'),
        Setting('Workout time', 'automations', 'Workout_window', aliases='window schedule'),
        Setting('Workout task', 'automations', 'Workout_action', aliases='action'),
        Setting('Pause rules', 'automations', 'auto_paused', aliases='disable all'),
    )),
}

# Include differences in sensitive or structured settings without disclosing
# their contents. Changes to these use their own editors and review flows.
LINKED = {
    'wakeapps': ('return_apps',), 'wakelive': ('return_live',), 'wakeprivacy': ('cover_after',),
    'phonealerts': ('forward_M', 'forward_C', 'forward_R', 'phone_clears'),
    'previews': ('private', 'count_only'), 'senders': ('muted',),
    'companion': ('gadgetbridge', 'share_messages', 'share_charge'),
    'modeplans': ('mode_plans',), 'modes': ('mode_alarms', 'mode_quiet'),
    'glanceorder': ('glances',), 'quickedit': ('controls', 'control_order'),
    'faces': ('analog', 'upper', 'lower', 'face_zone', 'date_travel', 'favorite', 'favorite_action',
              'ticks', 'face_buttons', 'use_dial', 'analog_live', 'digital_live'),
}


def value_text(key, value):
    if key == 'reverse':
        return 'Right' if value else 'Left'
    if key == 'twelve':
        return '12 h' if value else '24 h'
    if key == 't9':
        return 'T9' if value else 'QWERTY'
    if key == 'briefing_hour':
        return 'Off' if value == -1 else f'{value:02d}:00'
    if key == 'zone':
        return value.split('/')[-1].replace('_', ' ')
    if key == 'accent':
        return str(value + 1)
    if key == 'return_clock':
        return RETURN[value]
    if key in ('level', 'low_threshold'):
        return f'{value}%' if value else 'Off'
    if key == 'timeout':
        return f'{value}s'
    if isinstance(value, bool):
        return 'On' if value else 'Off'
    return str(value)


class PreferencePages:
    def init_finder(self, defaults):
        from w2_controls import sanitize, clean_order
        from w2_faces import live_defaults
        self.pref_defaults = dict(defaults, controls=sanitize({}), control_order=clean_order([]),
                                  digital_live=live_defaults(), analog_live=live_defaults())
        self.pref_query = ''
        self.pref_plan = ()
        self.pref_error = ''
        self.pref_index = 0
        self.pref_group = ''

    def pref_value(self, key):
        if key in ('twelve', 'level', 'timeout', 'analog'):
            return getattr(self, key)
        if key == 'quiet':
            return self.inbox.quiet
        if key == 't9':
            return self.keys.t9
        return self.opts[key]

    def pref_differs(self, key):
        default = list(self.registry.order([])) if key == 'glances' else self.pref_defaults[key]
        return self.pref_value(key) != default

    def pref_items(self, query='', *, changed=False, group=''):
        words = query.casefold().split()
        rows = []
        for section, (icon, items) in SECTIONS.items():
            if group and group != section:
                continue
            for item in items:
                if not self.registry.available(item.page):
                    continue
                if changed:
                    if item.key:
                        if self.pref_value(item.key) == self.pref_defaults[item.key]:
                            continue
                    elif group or not any(self.pref_differs(k) for k in LINKED.get(item.page, ())):
                        continue
                label = item.name.casefold()
                terms = ' '.join((label, section, item.key, item.aliases)).casefold()
                if all(word in terms for word in words):
                    rows.append((icon, item))
        if words:
            rows.sort(key=lambda row: (not row[1].name.casefold().startswith(query.casefold()),
                                       row[1].name.casefold()))
        return rows

    def pref_open(self, item):
        if not self.registry.available(item.page):
            return
        if item.page == 'lowbattery':
            self.edit_warning()
        elif item.key.startswith(('Charger_', 'Workout_')) and not item.key.endswith('_enabled'):
            self.edit_automation(int(item.key.startswith('Workout_')))
        else:
            self.push(item.page)
            self.scroll = item.row

    def pref_search(self):
        def find(text):
            self.pref_query = ' '.join(text.split())
            if self.page != 'prefresults':
                self.push('prefresults')
            self.focus = -1
            self.scroll = 0
        self.edit('Find setting', self.pref_query, 32, find)

    def draw_prefhub(self, now):
        changed = self.pref_items(changed=True)
        def browse():
            self.pref_query = ''
            self.push('prefresults')
        items = [
            ('keyboard', 'Search', '›', self.pref_search),
            ('sliders', 'Changed', str(len(changed)), lambda: self.push('prefchanged')),
            ('back', 'Reset category', '›', lambda: self.push('prefgroups')),
            ('grid', 'All settings', '›', browse),
        ]
        if self.prefs_error:
            def retry():
                self.retry_save = 0
                self.persist()
            items[-1] = ('download', 'Retry save', 'Unsaved', retry)
        self.dial_menu('Find settings', items)

    def pref_rows(self, changed):
        query = '' if changed else self.pref_query
        rows = []
        for icon, item in self.pref_items(query, changed=changed):
            value = '›'
            if item.key:
                text = value_text(item.key, self.pref_value(item.key))
                if len(text) <= 8 and len(item.name) <= 11:
                    value = text
            rows.append((icon, item.name, value, lambda entry=item: self.pref_open(entry)))
        title = 'Changed' if changed else 'Results' if query else 'All settings'
        self.dial_menu(title, rows, action=not changed)
        if not changed:
            self.icon(self.panel.action_x, 75, 'keyboard', BLUE, self.pref_search, 22, title='Edit search')
        if not rows:
            self.text(200, 166, 'No changes' if changed else 'No matches', 22)
            self.text(200, 208, 'Local preferences' if changed else 'Try a task or setting', 17, SOFT)
            if not changed:
                self.row_chip(281, 228, 'Edit search', self.pref_search, MINT, INK, 52)

    def draw_prefchanged(self, now):
        self.pref_rows(True)

    def draw_prefresults(self, now):
        self.pref_rows(False)

    def pref_changes(self, group):
        return tuple((item, self.pref_value(item.key), self.pref_defaults[item.key])
                     for _, item in self.pref_items(changed=True, group=group))

    def pref_review(self, group):
        if group not in SECTIONS:
            return
        plan = self.pref_changes(group)
        if not plan:
            return
        self.pref_group, self.pref_plan, self.pref_index, self.pref_error = group, plan, 0, ''
        self.push('prefreview')

    def draw_prefgroups(self, now):
        rows = []
        for group, (icon, _) in SECTIONS.items():
            count = len(self.pref_changes(group))
            if count:
                rows.append((icon, group, str(count), lambda category=group: self.pref_review(category)))
        self.dial_menu('Reset category', rows)
        if not rows:
            self.text(200, 167, 'No changes', 22, MINT)
            self.text(200, 210, 'No categories to reset', 17, SOFT)
            self.text(200, 245, 'Use Changed for app settings', 16, SOFT)

    def draw_prefreview(self, now):
        self.header('Reset preview')
        if not self.pref_plan:
            self.text(200, 188, 'Review expired', 20, GOLD)
            return
        item, before, after = self.pref_plan[self.pref_index]
        self.text(200, 124, f'{self.pref_group}  ·  {self.pref_index+1}/{len(self.pref_plan)}', 17, BLUE)
        self.text(200, 163, item.name, 22)
        self.text(200, 201, 'Now   '+value_text(item.key, before), 18, SOFT, width=330)
        self.text(200, 235, 'Reset to   '+value_text(item.key, after), 19, MINT, width=324)
        if item.key == 'zone':
            self.text(200, 269, 'Local alarms follow this zone', 16, GOLD)
        def advance():
            if self.pref_index+1 == len(self.pref_plan):
                self.push('prefconfirm')
            else:
                self.pref_index += 1
        self.row_chip(320, 210, 'Review reset' if self.pref_index+1 == len(self.pref_plan) else 'Next change',
                      advance, CARD, BLUE, 50)

    def draw_prefconfirm(self, now):
        self.header('Confirm reset')
        size = len(self.pref_plan)
        self.text(200, 126, self.pref_group or 'Review expired', 22, BLUE)
        self.text(200, 162, f'{size} preference'+('s' if size != 1 else ''), 18)
        self.text(200, 199, self.pref_error or 'Files and permissions kept', 17,
                  GOLD if self.pref_error else SOFT, width=316)
        def cancel():
            self.parents['prefconfirm'] = 'prefgroups'
            self.back()
        if not size or not self.compatible:
            self.row_chip(276, 252, 'Return to list', cancel, height=50)
        else:
            self.row_chip(249, 282, 'Retry' if self.pref_error else 'Reset category',
                          self.pref_reset, GOLD, INK, 50)
            self.row_chip(310, 224, 'Cancel', cancel, height=50)

    def draw_prefdone(self, now):
        self.header('Settings')
        self.text(200, 155, self.pref_group, 23, BLUE)
        self.text(200, 202, 'Defaults restored', 21, MINT)
        self.row_chip(284, 244, 'Done', self.back, MINT, INK, 52)

    def pref_reset(self):
        group = self.pref_group
        if self.page != 'prefconfirm' or self.dimmed or not self.pref_plan or group not in SECTIONS:
            return
        if not self.compatible:
            self.pref_error = 'Newer settings format'
            return
        if self.pref_plan != self.pref_changes(group):
            self.pref_plan = ()
            self.pref_error = 'Changed · review again'
            return
        updates = {item.key: default for item, _, default in self.pref_plan}
        if 'zone' in updates:
            try:
                ZoneInfo(updates['zone'])
            except (ZoneInfoNotFoundError, ValueError):
                self.pref_error = 'Zone unavailable'
                return
        if 'level' in updates and not self.brightness(updates['level']):
            self.pref_error = 'Check backlight'
            return
        self.capture_settings()
        values = {**self.opts, **updates}
        try:
            stage_preferences(self, values)
        except (OSError, ValueError):
            if 'level' in updates:
                self.brightness(self.level)
            self.pref_error = 'Cannot save · check space'
            return
        self.opts.update(updates)
        for key in ('level', 'timeout', 'twelve'):
            if key in updates:
                setattr(self, key, updates[key])
        if 'zone' in updates:
            self.set_zone(updates['zone'])
            self.recheck_clock = True
            self.today_generation += 1
            self.today_refresh = 0
        if 'quiet' in updates:
            self.inbox.quiet = updates['quiet']
        if 't9' in updates:
            self.keys.t9 = updates['t9']
        if 'low_threshold' in updates:
            self.low = False
            self.last_power = 0
        self.pref_plan = ()
        self.parents['prefdone'] = 'prefgroups'
        self.go('prefdone')
