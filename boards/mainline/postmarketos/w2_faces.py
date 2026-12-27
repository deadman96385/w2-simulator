"""Watch face fields, glance ordering and task switcher for built-in apps."""

import datetime as dt
import math
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from w2_timers import duration, field_duration
from w2_actions import COMMANDS
from w2_art import ACCENTS, CARD, INK, SOFT, TEXT, PINK, BLUE, MINT, dots, face, glyph
from w2_registry import GLANCES
from w2_settings import CITIES, city, flag
from w2_packs import COLORS
from w2_studio import Studio
from w2_face_options import FaceOptions
from w2_timed_fields import Timeline, pinned_timeline


HOLD_SECONDS = 5.0
HOLD_HINT = 0.55
LIVE_TYPES = (
    ('recorder', 'mic', 'Recorder'), ('stop', 'stop', 'Stopwatch'),
    ('beat', 'music', 'Beat'), ('podcasts', 'music', 'Podcasts'),
    ('workout', 'graph', 'Workout'), ('gps', 'gps', 'GPS'), ('music', 'music', 'Music'),
    ('fm', 'radio', 'FM radio'), ('mpd', 'music', 'MPD'), ('app', 'grid', 'Desktop apps'),
    ('focustimer', 'timer', 'Focus timer'),
)


def live_defaults():
    return dict(enabled=True, limit=0, icons=False, paused=True, hidden=[], order=[])


class FaceEditor(FaceOptions, Studio):
    def init_face_editor(self):
        self.init_studio()
        self.field_revision = None
        self.field_timeline = Timeline()
        self.field_wall = 0
        self.field_boundary = math.inf
        self.field_loaded = False
        self.find_touch = False
        self.face_generation = None
        self.face_press = None
        self.face_targets = []
        self.live_order = []
        self.shortcut_list = ()
        self.move_original = self.move_key = None
        self.move_index = 0
        self.move_error = ''
        # Keep the two layouts independent, even when a linked pack changes the face.
        for key in ('analog_live', 'digital_live'):
            saved, clean = self.opts[key], live_defaults()
            for option, default in clean.items():
                if type(saved.get(option)) is type(default):
                    clean[option] = saved[option]
            if clean['limit'] not in range(4):
                clean['limit'] = 0
            allowed = {route for route, _, _ in LIVE_TYPES} | {'timer/' + t['id'] for t in self.timers}
            for option in ('hidden', 'order'):
                clean[option] = list(dict.fromkeys(k for k in clean[option] if isinstance(k, str) and k in allowed))
            self.opts[key] = clean

    def face_contact(self, point):
        # Called at contact start, on excessive movement and on dropped input.
        if self.face_press:
            self.dirty = True
        self.face_press = None
        if point:
            self.alert_contact = (self.alert_targets(),)
            self.lock_contact = self.workout_locked
            self.timer_pressed = self.timer_targets()
            self.link_contact = self.link_targets()
            self.mode_contact = self.mode_revision if self.page in (
                'quick','modes','modepreview','planoff','planreview') else None
            self.find_touch = self.link.find.ringing
            if self.find_touch:
                return
            self.face_generation = self.page_generation if self.page in ('home', 'workout', 'workoutlock') else None
        if not point or self.page != 'home' or self.dimmed or self.concealed or self.speech.curtain:
            return
        now = time.monotonic()
        if now < self.inbox.banner_until:
            return
        self.last = now
        x, y = point
        self.face_press = (now, self.page_generation, self.live_target(x, y))

    def live_target(self, x, y):
        return next((key for (left, top, right, bottom), key in self.face_targets
                     if left <= x <= right and top <= y <= bottom), None)

    def face_hold_tick(self, now):
        start, generation, target = self.face_press
        if (self.page != 'home' or self.page_generation != generation or self.dimmed
                or now < self.inbox.banner_until):
            self.face_press = None
            self.dirty = True
        elif now-start >= HOLD_SECONDS:
            self.open_face_editor(target)
        elif now-start >= HOLD_HINT:
            self.dirty = True

    def open_face_editor(self, target):
        self.face_press = None
        self.push('faceconfig')
        if target:
            self.push('livesettings')
            if target != 'tasks':
                self.choose_live_items(target)
        if self.opts['taps']:
            self.buzz('tap')

    def paint_hold_hint(self, now):
        elapsed = now - self.face_press[0]
        if elapsed >= HOLD_HINT:
            self.d.arc((5, 5, 394, 394), -90, -90 + 360 * min(1, elapsed/HOLD_SECONDS), self.face_color, 5)
            self.d.rounded_rectangle((96, 226, 304, 266), 20, CARD)
            self.text(200, 246, f'Edit face · {math.ceil(HOLD_SECONDS-elapsed)}s', 18, self.face_color)
    def draw_faces(self, now):
        self.header('Watch face', action=True)
        self.icon(self.panel.action_x, 75, 'grid', MINT, lambda: self.push('studio'), 22, title='Face studio')
        for i, name in enumerate(('Digital', 'Analog')):
            y = 143 + i * 78
            selected = not self.template and self.analog == bool(i)
            self.row_chip(y, 250, name + ('   ✓' if selected else ''),
                      lambda n=i: self.choose_face(n), CARD, self.face_color if selected else TEXT, 68, 23)
        self.row_chip(305, 206, 'Face studio' if self.template else 'Customize',
                      lambda: self.push('studio' if self.template else 'faceconfig'), self.face_color, INK)

    @property
    def face_color(self):
        return ACCENTS[self.opts['accent']]

    def draw_faceconfig(self, now):
        live = self.live
        status = 'Off' if not live['enabled'] else str(live['limit'] or 'Auto')
        self.dial_menu('Edit face', [
            ('grid', 'Live shortcuts', status, lambda: self.push('livesettings')),
            ('clock', 'Face studio', '›', lambda: self.push('studio')) if self.template else
            ('clock', 'Style', 'Analog' if self.analog else 'Digital', lambda: self.push('facestyle')),
            ('moon', 'Dim preview', '›', lambda: self.push('ambientpreview')) if self.template else
            ('sliders', 'Fields', '›', lambda: self.push('facefields')),
            ('gear', 'More', '›', lambda: self.push('facemore')),
        ])
        self.icon(self.panel.action_x, 75, 'photo', self.face_color, lambda: self.push('facepreview'), 22)
        self.chip(200, 355, 138, 'Done', lambda: self.go('home'), self.face_color, INK, 42, 17)

    def draw_facestyle(self, now):
        def switch():
            self.analog = not self.analog
            self.opts['analog'] = self.analog

        self.dial_menu('Style', [
            ('clock', 'Face', 'Analog' if self.analog else 'Digital', switch),
            ('sun', 'Accent', COLORS[self.opts['accent']], lambda: self.push('facecolors')),
            ('timer', 'Ticks', self.opts['ticks'], lambda: self.cycle('ticks', ('All', 'Hours', 'Off'))),
            ('clock', 'Time format', '12 h' if self.twelve else '24 h', self.clock_mode),
            ('photo', 'Preview', '›', lambda: self.push('facepreview')),
            ('moon', 'Dim preview', '›', lambda: self.push('ambientpreview')),
        ])

    def draw_facecolors(self, now):
        self.header('Accent')

        def choose(index):
            self.opts['accent'] = index
            self.back()

        for i, color in enumerate(ACCENTS):
            x, y = 113 + 87*(i%3), 150 + 88*(i//3)
            self.d.ellipse((x-33, y-33, x+33, y+33), color)
            if self.opts['accent'] == i:
                self.text(x, y, '✓', 27, INK)
            self.button((x-37, y-37, x+37, y+37), lambda n=i: choose(n))
        self.text(200, 316, COLORS[self.opts['accent']], 20, self.face_color)

    def draw_facefields(self, now):
        def edit(slot):
            self.field_slot = slot
            self.push('fields')

        upper, lower = (self.registry.fields[self.opts[key]] for key in ('upper', 'lower'))
        self.dial_menu('Fields', [
            ('sun', 'Top', upper, lambda: edit('upper')),
            ('power', 'Bottom', lower, lambda: edit('lower')),
            ('web', 'World zone', city(self.opts['face_zone']), lambda: self.push('facezones')),
            ('clock', 'Departures', flag(self.opts['date_travel']), lambda: self.push('datefield')),
        ], action=True)
        self.icon(self.panel.action_x, 75, 'photo', self.face_color, lambda: self.push('facepreview'), 22)
        self.row_chip(353, 154, 'Field status', lambda: self.push('facestatus'), CARD, BLUE, 40, 16)

    def draw_datefield(self, now):
        self.header('Departures', action=True)
        self.icon(self.panel.action_x, 75, 'calendar', MINT, self.open_plans, 22, title='My plans')
        self.text(200, 133, 'Pinned trips on the clock', 18, self.face_color)
        self.text(200, 173, 'Replaces the top Date field', 17, width=322)
        self.text(200, 201, 'for the last 30 minutes.', 17)
        self.text(200, 239, 'Platform if fresh · last 5 min', 16, SOFT, width=324)
        enabled = self.opts['date_travel']

        def change():
            self.opts['date_travel'] = not enabled
            self.back()

        self.row_chip(301, 210, 'Turn off' if enabled else 'Allow on face', change,
                      CARD if enabled else self.face_color, TEXT if enabled else INK, 50, 18)

    def draw_facemore(self, now):
        items = [
            ('grid', 'Glances', '›', lambda: self.push('glanceorder')),
            ('grid', 'All tasks', str(len(self.ongoing())), lambda: self.push('tasks')),
            ('back', 'Reset layout', '›', lambda: self.push('facereset')),
            ('phone', 'Phone editor', '›', lambda: self.push('phonedesign')),
            ('clock', 'Face studio', '›', lambda: self.push('studio')),
        ]
        if not self.analog:
            items[:0] = [
                ('grid', 'App buttons', flag(self.opts['face_buttons']), lambda: self.cycle('face_buttons')),
                ('clock', 'Favorite', self.favorite_target()[1], lambda: self.push('favorites')),
            ]
        self.dial_menu('More', items)

    def draw_facereset(self, now):
        def reset():
            self.reset_face()
            self.back()

        self.header('Reset layout?')
        self.text(200, 139, 'Restore both faces,', 19)
        self.text(200, 167, 'shortcuts and glances?', 19)
        self.text(200, 202, 'Tasks keep running.', 16, SOFT)
        self.row_chip(256, 202, 'Reset', reset, PINK, INK, 50)
        self.chip(200, 317, 176, 'Cancel', self.back, height=48)

    def draw_livesettings(self, now):
        live = self.live
        self.dial_menu('Live shortcuts', [
            ('grid', 'Show on face', flag(live['enabled']), lambda: live.update(enabled=not live['enabled'])),
            ('sliders', 'Choose tasks', '›', self.choose_live_items),
            ('gear', 'Layout', '›', lambda: self.push('liveoptions')),
            ('clock', 'All tasks', str(len(self.ongoing())), lambda: self.push('tasks')),
        ])
        self.row_chip(353, 154, 'Task order', self.order_shortcuts, CARD, BLUE, 40, 16)

    def draw_liveoptions(self, now):
        live = self.live
        self.dial_menu('Layout', [
            ('grid', 'Maximum', str(live['limit'] or 'Auto'), lambda: live.update(limit=(live['limit']+1)%4)),
            ('clock', 'Icons only', flag(live['icons']), lambda: live.update(icons=not live['icons'])),
            ('timer', 'Paused timers', flag(live['paused']), lambda: live.update(paused=not live['paused'])),
            ('photo', 'Preview', '›', lambda: self.push('facepreview')),
        ])

    def live_key(self, route):
        return 'timer/' + self.timers[0]['id'] if route == 'timer' else route

    def choose_live_items(self, first=None):
        # Keep the list stationary when a timer expires while the picker is open.
        self.live_order = [first] + [self.live_key(route) for _, _, route in self.ongoing()]
        self.push('liveitems')

    def live_options(self):
        options = {k: (icon, title) for k, icon, title in LIVE_TYPES
                   if self.registry.available(k) and (k != 'app' or self.registry.supports('x11'))}
        names = [t['name'] for t in self.timers]
        for i, row in enumerate(self.timers):
            name = row['name']
            if names.count(name) > 1:
                name = f'{i+1} · {name}'
            options['timer/'+row['id']] = ('timer', name)
        return options

    def draw_liveitems(self, now):
        options = self.live_options()
        hidden = self.live['hidden']

        def toggle(key):
            if key in hidden:
                hidden.remove(key)
            else:
                hidden.append(key)

        rows = []
        for key in dict.fromkeys([*self.live_order, *options]):
            if key in options:
                icon, title = options[key]
                rows.append((icon, title, flag(key not in hidden), lambda k=key: toggle(k)))
        self.dial_menu('Choose tasks', rows)

    def face_tasks(self):
        if not self.live['enabled']:
            return []
        hidden = set(self.live['hidden'])
        if not self.live['paused']:
            if self.routine.paused is not None:
                hidden.add('focustimer')
            hidden.update('timer/'+t['id'] for t in self.timers if t['due'] is None)
        tasks = [(icon, title, self.live_key(route)) for icon, title, route in self.ongoing()
                 if self.live_key(route) not in hidden]
        if self.live['order']:
            ranks = {key: i for i, key in enumerate(self.live['order'])}
            tasks.sort(key=lambda task: ranks.get(task[2], len(ranks)))
        return tasks

    def draw_favorites(self, now):
        def choose(page):
            self.opts.update(favorite=page, favorite_action='')
            self.back()

        def setup(key):
            self.action_choice = key
            self.push('actionsetup')

        selected = self.opts['favorite_action'] or self.opts['favorite']
        commands = [(icon, name, '✓' if key == selected else '›', lambda k=key: setup(k))
                    for key, (icon, name) in COMMANDS.items()]
        self.dial_menu('Favorite', commands+[
            (app.icon, app.title, '✓' if selected == app.page else '', lambda p=app.page: choose(p))
            for app in self.registry.index.values()])

    def draw_ambientpreview(self, now):
        if self.template:
            self.paint_studio(self.template, now, ambient=True)
            self.button((65, 65, 335, 335), self.back, 'Back')
            return
        self.text(200, 200 + int(time.time() // 60) % 9, time.strftime('%H:%M'), 58, SOFT)
        self.button((65, 65, 335, 335), self.back)

    def reset_face(self):
        self.native_face()
        self.opts.update(favorite='timer', favorite_action='', upper='calendar', lower='power', face_zone='UTC', accent=0, date_travel=False,
                         digital_live=live_defaults(), analog_live=live_defaults(), ticks='All', face_buttons=True)
        self.set_glances([])
        self.scroll = 0

    def draw_fields(self, now):
        def choose(key):
            self.opts[self.field_slot] = key
            self.back()

        self.dial_menu('Top field' if self.field_slot == 'upper' else 'Bottom field', [
            (self.registry.index[key].icon, name, '✓' if key == self.opts[self.field_slot] else '',
             lambda k=key: choose(k)) for key, name in self.registry.fields.items()
        ])

    def draw_facezones(self, now):
        def choose(zone):
            self.opts['face_zone'] = zone
            self.back()
        self.dial_menu('World zone', [
            ('web', city(z), '✓' if self.opts['face_zone'] == z else '', lambda zone=z: choose(zone))
            for z in CITIES
        ])

    def set_glances(self, pages):
        self.widgets = self.registry.order(pages)
        self.opts['glances'] = list(self.widgets)
        self.widget = 0

    def turn_preview(self, step):
        self.glance_position = (self.glance_position + step) % len(self.widgets)

    def preview_value(self, key, now):
        if key == 'activity':
            return self.face_value('sensors', now)
        if key == 'system':
            busy = self.cpu[1]
            return f'{busy}% CPU' if busy is not None else 'System status'
        if key == 'links':
            return self.data.get('wifi') or 'Connections'
        if key == 'audio':
            if self.recording:
                return 'Recording'
            if self.radio.fd is not None:
                return f'{self.radio.station / 100:.2f} MHz'
            return self.face_value('music', now)
        if key == 'today':
            return self.face_value('schedule', now)
        return self.face_value(key, now)

    def draw_glanceorder(self, now):
        self.header('Glances')
        n = len(self.widgets)
        self.glance_position = getattr(self, 'glance_position', 0) % n
        key = self.widgets[self.glance_position]
        feature = self.registry.glances[key]
        box = (69, 110, 331, 238)
        self.d.rounded_rectangle(box, 27, CARD)
        self.d.arc((267, 65, 373, 171), 91, 181, BLUE, 5)
        glyph(self.im, 105, 143, feature.icon, BLUE, 25)
        self.text(127, 143, feature.title if key in self.registry.minis else key.title(), 20, BLUE, anchor='lm')
        self.text(200, 194, self.preview_value(key, now), 26, width=226)

        def preview():
            self.widget = self.glance_position
            self.push('widgets')

        self.button(box, preview)
        dots(self.d, self.glance_position, n, 269)
        for x, sign, step in ((95, '‹', -1), (305, '›', 1)):
            self.chip(x, 269, 50, sign, (lambda s=step: self.turn_preview(s)) if n > 1 else None,
                      CARD, MINT, 46, 27)
        self.pair_chip(144, 326, 104, 'Edit', lambda: self.push('glanceedit'), CARD, MINT, 48)
        self.pair_chip(256, 326, 104, 'Add' if n < len(self.registry.glances) else 'All shown',
                  (lambda: self.push('glanceadd')) if n < len(self.registry.glances) else None,
                  CARD, BLUE, 48, 16)

    def place_glance(self, key, position):
        pages = [g for g in self.widgets if g != key]
        if position is not None:
            pages.insert(position, key)
        if not pages:
            return
        self.set_glances(pages)
        self.glance_position = (self.widgets.index(key) if key in self.widgets else
                                min(self.glance_position, len(self.widgets)-1))
        self.back()

    def draw_glanceadd(self, now):
        self.dial_menu('Add glance', [
            (self.registry.glances[g].icon, self.registry.minis[g].title if g in self.registry.minis else g.title(), '+',
             lambda name=g: self.place_glance(name, len(self.widgets)))
            for g in (*GLANCES, *self.registry.minis) if g in self.registry.glances and g not in self.widgets
        ])

    def draw_glanceedit(self, now):
        i = getattr(self, 'glance_position', 0) % len(self.widgets)
        key = self.widgets[i]
        last = len(self.widgets) - 1
        self.header(key.title())
        for x, y, title, pos in ((132, 143, 'First', 0), (268, 143, 'Last', last),
                                 (132, 204, 'Earlier', i-1), (268, 204, 'Later', i+1)):
            self.chip(x, y, 128, title, (lambda p=pos: self.place_glance(key, p))
                      if 0 <= pos <= last and pos != i else None, CARD, MINT, 51, 18)
        self.row_chip(279, 219, 'Hide glance' if last else 'Keep one glance',
                  (lambda: self.place_glance(key, None)) if last else None, CARD, PINK, 52, 18)
        self.text(200, 331, f'{i+1} of {last+1}', 16, SOFT)

    def draw_facepreview(self, now):
        self.draw_home(now)
        self.buttons.clear()
        self.button((65, 65, 335, 335), self.back)

    def face_value(self, key, now):
        if key in self.registry.minis:
            return self.mini_field(key,now)
        if key == 'calendar':
            return time.strftime('%a %d' if self.analog and not self.template else '%a   %d %b').upper()
        if key == 'power':
            return self.charge_label()
        if key == 'world':
            zone = self.opts['face_zone']
            try:
                return city(zone) + '  ' + dt.datetime.now(ZoneInfo(zone)).strftime('%H:%M')
            except ZoneInfoNotFoundError:
                return 'Zone missing'
        if key == 'sensors':
            return (self.data.get('steps') or '—') + ' steps'
        if key == 'workout':
            run = self.training
            return (run.sport + '  ' + duration(int(run.seconds(now+self.slept)))) if run else 'Workout'
        if key == 'timer':
            if self.timer['uncertain']:
                return 'Check timer'
            seconds = self.time_left(self.timer, now)
            return field_duration(seconds, self.dimmed and self.timer['due'] is not None)
        if key == 'weather':
            return self.weather_field()
        if key == 'music':
            p = self.player
            return p.tracks[p.index].stem if p.job and p.tracks else 'Music'
        if key == 'schedule':
            jobs = self.next_jobs(now)
            return (jobs[0][3] + '  ' + jobs[0][4]) if jobs else 'Nothing due'
        if key == 'alarm':
            alarms = self.upcoming(dt.datetime.fromtimestamp(time.time()))
            return alarms[0].when.strftime('%a %H:%M') if alarms else 'Alarm off'
        if key == 'today':
            return time.strftime('Today  ·  %d %b')
        if key == 'inbox':
            return f'{sum(n.unread for n in self.inbox.items)} unread'
        return self.registry.index[key].title

    def travel_field_visible(self):
        return (self.opts['date_travel'] and self.face_keys[0] == 'calendar'
                and self.page in ('home', 'facepreview') and not self.dimmed and not self.concealed)

    def field_tick(self, wall):
        # Re-entering the clock after pinning, restore, a zone change or a
        # backwards clock correction must invalidate even a pending read.
        revision = (self.page_generation, self.clock_zone) if self.travel_field_visible() else None
        if revision != self.field_revision or (revision is not None and wall < self.field_wall):
            self.field_timeline = Timeline()
            self.field_boundary = math.inf
            self.field_revision = revision
            self.field_loaded = False
            self.dirty = True
        self.field_wall = wall
        if revision is None:
            return
        if not self.field_loaded and 'datefield' not in self.jobs:
            self.field_loaded = True
            owner = self.field_timeline

            def loaded(timeline):
                if (timeline is not None and self.field_timeline is owner and self.travel_field_visible()
                        and revision == (self.page_generation, self.clock_zone)):
                    self.field_timeline = timeline
                    self.field_boundary = timeline.boundary(self.field_wall)
                    self.dirty = True

            self.submit('datefield', pinned_timeline, (wall,), loaded)
        if wall >= self.field_boundary:
            self.field_boundary = self.field_timeline.boundary(wall)
            self.dirty = True

    def open_face_entry(self, entry):
        if entry.privacy == 'plan':
            self.open_plan_source(entry)
        else:
            self.open_departure(entry.action)

    def travel_window(self):
        if self.face_keys[0] == 'calendar' and self.page in ('home', 'facepreview'):
            plan = self.next_plan(time.time())
            if plan:
                return plan
        if self.travel_field_visible() and self.field_revision == (self.page_generation, self.clock_zone):
            return self.field_timeline.at(time.time(), ('travel',))

    def paint_field(self, slot, y, now):
        key = self.opts[slot]
        entry = self.travel_window() if slot == 'upper' else None
        value = entry.text if entry else self.face_value(key, now)
        big = slot == 'upper' and not self.analog
        width = 196 if big else 160 if self.analog else 222
        if self.panel.square:
            width = 260 if self.analog else 268
        if entry and entry.compact and face(15).getlength(value) > width:
            # Never show part of an identifier as though it were complete.
            value = entry.compact
        size = 21 if big else 18
        while size > 15 and face(size).getlength(value) > width:
            size -= 1
        self.text(200, y, value, size, self.face_color, width=width)
        half = width // 2
        radius = 21 if self.analog else 19

        def open_field():
            if entry is None:
                self.push(key)
            elif self.travel_window() == entry:
                self.open_face_entry(entry)
            else:
                self.dirty = True

        self.button((200-half, y-radius, 200+half, y+radius), open_field, entry.text if entry and entry.privacy == 'plan' else 'Departure' if entry else key.title())

    def ongoing(self):
        items = []
        if self.take:
            items.append(('mic', self.memo_title, 'recorder'))
        paused = [t for t in self.timers if self.timer_paused(t)]
        for t in self.active_timers() + paused:
            # Keep the default task route while guarding named instances by identity.
            dest = 'timer' if len(self.timers) == 1 else 'timer/' + t['id']
            items.append(('timer', t['name'], dest))
        if self.started is not None:
            items.append(('stop', 'Stopwatch', 'stop'))
        if self.routine.due is not None or self.routine.paused is not None:
            items.append(('timer', 'Focus paused' if self.routine.paused is not None else
                          'Focus break' if self.routine.index%2 else 'Focus timer', 'focustimer'))
        if self.beating:
            items.append(('music', f'Beat · {self.bpm}', 'beat'))
        if self.radio.fd is not None:
            items.append(('radio', 'FM radio', 'fm'))
        if self.training:
            items.append(('graph', self.training.sport, 'workout'))
        if self.gps_enabled and 'manual' in self.gps_owners:
            items.append(('gps', 'GPS', 'gps'))
        if self.player.job:
            items.append(('music', 'Music', 'music'))
        if self.pod_job:
            items.append(('music', 'Podcasts', 'podcasts'))
        if self.mpd_playing:
            items.append(('music', 'MPD', 'mpd'))
        if self.native.app:
            items.append(('grid', self.native.app.name, 'app'))
        return items

    def resume_task(self, page):
        if page.startswith('timer/'):
            if self.choose_timer(page.split('/')[1]):
                self.push('timer')
            return
        if page == 'app':
            self.go(page)
        else:
            self.push(page)

    def task_shortcut(self, now, tasks):
        if not tasks:
            return
        # Preserve the face controls and fields while fitting live shortcuts.
        compact = bool(self.template) or not self.analog and self.opts['face_buttons']
        y = 345 if compact else 298
        half = 19 if compact else 21
        if compact and self.panel.square:
            y, half = 353, 22
        radius = self.panel.half_span(y-half, y+half)
        width = min(340 if self.panel.square else 288, radius*2)
        minimum = 62 if self.live['icons'] else (110 if self.opts['large'] else 90)
        count = min(len(tasks), self.live['limit'] or 3, max(1, width // minimum))
        overflow = len(tasks) > count
        for i in range(count):
            left = 200 - width//2 + i*width//count + 2
            right = 200 - width//2 + (i+1)*width//count - 2
            if overflow and count == 2:
                # Keep a central tap inside the chooser as the second task becomes a stack.
                if i == 0:
                    right -= 8
                else:
                    left -= 8
            icon, title, page = tasks[i]
            if overflow and i == count-1:
                icon, title, page = 'grid', f'+{len(tasks)-i}', 'tasks'
            elif page.startswith('timer/'):
                row = next(t for t in self.timers if t['id'] == page[6:])
                title = 'Paused' if row['due'] is None else field_duration(self.time_left(row, now),self.dimmed)
                if count == 1 and row['name'] != 'Timer':
                    title = row['name'] + ' · ' + title
            elif page == 'recorder' and self.recording:
                title = 'Paused' if self.memo_paused else duration(int(self.memo_elapsed(now)))
            elif page == 'focustimer':
                if self.routine.due is not None:
                    seconds = math.ceil(self.routine.remaining(now+self.slept))
                    title = ('Break ' if self.routine.index%2 else 'Focus ') + field_duration(seconds, self.dimmed)
            elif page == 'stop' and self.started is not None:
                elapsed = int(self.elapsed + max(0, now-self.started))
                title = duration(elapsed) if elapsed < 6000 else f'{elapsed//3600}h{elapsed//60%60:02}'
            box = (left, y-half, right, y+half)
            self.d.rounded_rectangle(box, half, CARD)
            color = PINK if icon == 'mic' and self.recording else self.face_color
            if self.live['icons'] and page != 'tasks':
                glyph(self.im, (left+right)//2, y, icon, color, 24)
            elif page == 'tasks' and right-left < 78:
                self.text((left+right)//2, y, title, 16, color)
            else:
                room = right-left-35
                size = 16 if self.opts['large'] else 14
                start = left + max(4, (right-left-25-min(room, int(face(size).getlength(title))))//2)
                glyph(self.im, start+10, y, icon, color, 20)
                self.text(start+24, y, title, size, TEXT, width=room, anchor='lm')
            self.face_targets.append((box, page))
            # Elapsed labels change while a key is focused. Anchor the action
            # to the route and keep its spoken name independent of the clock.
            name = {'stop': 'Stopwatch', 'recorder': 'Recorder', 'timer': 'Timer',
                    'focustimer': 'Focus timer'}.get(page.split('/')[0], title)
            self.button(box, lambda p=page: self.resume_task(p), name)

    def draw_tasks(self, now):
        entries = self.ongoing()
        self.dial_menu('Now', [(icon, name, '›', lambda p=page: self.resume_task(p))
                               for icon, name, page in entries])
        if not entries:
            self.text(200, 195, 'Nothing running', 20, SOFT)
