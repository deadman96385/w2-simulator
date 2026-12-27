"""Watch-sized application pages sharing the shell's drawing and event loop."""

from concurrent.futures import ThreadPoolExecutor
import math
import time
import traceback
from w2_contact_pages import ContactPages

from w2_art import INK, CARD, TEXT, SOFT, MINT, BLUE, ORANGE, LILAC, PINK, RED, GOLD, ACCENTS, dial, glyph, face
from w2_keyboard import Keyboard, Editor
from w2_browser import Browser, BrowserPages
from w2_diagnostics import DiagnosticPages
from w2_calculator import CalculatorPages
from w2_notes import NoteLibrary
from w2_modem import CallTarget, modem
from w2_contacts import phone_number, recipient_ok
from w2_messages import MessagePages
from w2_text import measured_lines, shorten
from w2_services import durable_home, Calc, Player, monitor, speaker, weather


from w2_updates import Updates, ManualWeather
from w2_weather_pages import WeatherPages


class Pages(ContactPages, BrowserPages, DiagnosticPages, MessagePages, CalculatorPages, NoteLibrary, Updates, WeatherPages):
    @property
    def action_accent(self):
        # Preserve yellow for temporary interruptions and red for ending an activity.
        return MINT if self.face_color in (GOLD, PINK, ORANGE) else self.face_color

    def init_pages(self):
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.jobs = {}
        self.keys = Keyboard()
        self.editor = None
        self.analog = False
        self.calc = Calc()
        self.init_diagnostics()
        self.next_volume = self.next_phone = 0
        self.volume = None
        self.pending_gain = None
        self.gain_steps = []
        self.previous_gain = 1
        self.sound_error = False
        self.browser = Browser()
        self.player = Player()
        self.init_updates()
        self.init_weather_book()
        self.weather_hour = 0
        self.weather_request = None
        self.weather_error = ''
        self.tool_page = 0
        self.return_to = 'launcher'
        self.parents = {}
        self.init_notes()
        self.init_contacts()
        self.person = self.number = self.message = ''
        self.init_messages()
        self.phone = (False, False, [], [])
        self.phone_status = ''
        self.phone_action = ''
        self.voice_selection = self.voice_request = self.dial_source = None
        self.voice_notice = self.dial_person = self.dial_number = ''

    def submit(self, key, fn, args, callback):
        if key not in self.jobs:
            self.jobs[key] = (self.pool.submit(fn, *args), callback)
            self.dirty = True

    def pages_tick(self, now):
        self.dirty |= self.providers.sync(self.subscriptions(), now, self.submit, self.jobs, self.read_sensor)
        for key, (future, callback) in list(self.jobs.items()):
            if future.done():
                del self.jobs[key]
                try:
                    value = future.result()
                except Exception:
                    value = None
                try:
                    callback(value)
                except Exception:
                    traceback.print_exc()
                    self.inbox.post('Apps', 'Update failed', key)
                self.dirty = True
        self.updates_tick(now)
        if self.dimmed and 'web' in self.jobs:
            self.browser.cancel(self)
        self.dirty |= self.poll_music(now)
        self.glance_tick(now)
        if (self.page == 'monitor' or (self.page == 'widgets' and self.visible_page == 'system')) and not self.dimmed:
            if now >= self.next_cpu:
                if self.next_cpu and now - self.next_cpu > 2:
                    self.reset_cpu()
                self.previous_cpu = self.cpu[0]
                try:
                    self.cpu = monitor(self.cpu[0])
                except (OSError, IndexError, ValueError):
                    self.cpu = (None, None, None, None)
                self.dirty = True
                if self.page == 'monitor':
                    self.load_history = (self.load_history + [self.cpu[1]])[-30:]
                self.next_cpu = now + 1
        elif self.next_cpu:
            self.reset_cpu()
        if self.dimmed:
            if self.check_cancel:
                self.cancel_check()
                self.output = ['Check cancelled']
            return
        if (self.page in ('sound', 'fm', 'audiocenter') or
                (self.page == 'quick' and self.opts['controls']['volume'] != 'Hidden')) and now >= self.next_volume and 'sound' not in self.jobs:
            self.adjust_sound()
        if (
            self.page in ('calls', 'messages', 'contact', 'confirm', 'sms', 'reply', 'smsoptions', 'smssource', 'voicesource')
            and now >= self.next_phone
        ):
            self.refresh_phone()

    def push(self, page):
        if page == self.page:
            return
        # Monitor and Performance link to each other. Reuse the existing
        # ancestor so Back always leads out of the pair.
        origin = self.page
        while origin in self.parents:
            origin = self.parents[origin]
            if origin == page:
                self.go(page)
                return
        self.parents[page] = self.page
        self.go(page)

    def row_chip(self, y, width, *args, **kwargs):
        """A standalone action shares the square list margins."""
        self.chip(200, y, 368 if self.panel.square else width, *args, **kwargs)

    def pair_chip(self, x, y, width, *args, **kwargs):
        """Paired actions keep the specified dial chord or use equal square columns."""
        if self.panel.square:
            x, width = self.panel.columns(int(x > 200), 2)
        self.chip(x, y, width, *args, **kwargs)

    def chip(self, x, y, width, label, fn, color=CARD, fg=TEXT, height=56, size=19, *, spec=None):
        half = height // 2
        span = self.panel.half_span(y - half, y + half)
        radius = min(width // 2, span - abs(x - 200))
        if radius <= 0:
            raise ValueError('button outside panel')
        rect = (x - radius, y - half, x + radius, y + half)
        self.d.rounded_rectangle(rect, min(half, 20), color if fn else CARD)
        self.text(x, y, label, size, fg if fn else SOFT, width=2 * radius - 8)
        if fn:
            self.button(rect, fn, label, spec=spec)

    def scroll_window(self, total, visible):
        self.max_scroll = max(0, total - visible)
        self.scroll = min(self.scroll, self.max_scroll)
        if self.max_scroll:
            self.scroll_arc = total, visible

    def draw_scroll_arc(self, total, visible):
        # Keep even a very long list's thumb visible and within the rail.
        if self.panel.square:
            height = max(16, round(220 * visible / total))
            start = 104 + round((220 - height) * self.scroll / self.max_scroll)
            self.d.rounded_rectangle((389, 104, 393, 324), 2, CARD)
            self.d.rounded_rectangle((389, start, 393, start + height), 2, ACCENTS[self.opts['accent']])
            return
        span = max(6, 72 * visible / total)
        start = -36 + (72 - span) * self.scroll / self.max_scroll
        ring = (12, 12, 387, 387)
        self.d.arc(ring, -36, 36, CARD, 5)
        self.d.arc(ring, start, start + span, ACCENTS[self.opts['accent']], 5)

    def more_rows(self):
        count = self.scroll_arc[1]
        self.scroll = min(self.max_scroll, self.scroll + count) if self.scroll < self.max_scroll else 0

    def rows(self, items, empty='No entries'):
        standalone = self.page in ('reader', 'recordings', 'bookmarks', 'history', 'webqueue')
        count = 4 if standalone else 3
        self.scroll_window(len(items), count)
        if not items:
            self.text(200, 188 if standalone else 184, empty, 20, SOFT, width=304)
        for i, (title, fn) in enumerate(items[self.scroll : self.scroll + count]):
            if standalone:
                y = 131 + 56 * i
                width = 368 if self.panel.square else (280, 314, 304, 252)[i]
                self.chip(200, y, width, title, fn, height=50, size=18)
            else:
                width = 368 if self.panel.square else (286, 309, 286)[i]
                height = 48 if self.page in ('contacts', 'contactphotos') and self.max_scroll else 56
                self.chip(200, 136 + 62 * i, width, title, fn, height=height)
        if standalone and self.max_scroll:
            end = self.scroll + count
            arrow = '↓' if self.scroll < self.max_scroll else '↑'
            self.chip(200, 355, 164, f'{self.scroll + 1}–{end} of {len(items)}  {arrow}',
                      self.more_rows, CARD, MINT, 40, 15)

    def tool(self, icon, arg=''):
        app = next(a for a in self.apps if a.icon == icon)
        if arg:
            app = app._replace(argv=app.argv + [arg])
        self.open_entry(app)

    def edit(self, title, value, limit, done, multiline=False, numeric=False):
        self.editor = Editor(title, value, limit, done, multiline)
        if self.editor.secret:
            self.pre_wifi_t9 = self.keys.t9
            self.keys.t9 = False
        self.keys.reset()
        self.keys.language = 'en' if self.editor.exact or numeric else self.opts['t9_language']
        self.keys.symbols = int(numeric)
        self.push('editor')

    def emit(self, value, ctrl):
        if self.page == 'editor':
            if value == 'Return':
                if not self.editor.multiline:
                    self.finish_edit()
                    return
                value = '\n'
            if value == 'Escape':
                self.back()
            else:
                self.editor.insert(value, ctrl)
        else:
            self.native.key(value, ctrl)

    def finish_edit(self):
        self.keys.commit(self.emit, self.editor)
        editor = self.editor
        if not editor.can_finish():
            return
        value = editor.value
        self.go(self.parents['editor'])
        self.editor = None
        editor.done(value)

    def draw_editor(self, now):
        self.editor.draw(self)

    def adjust_sound(self, step=None, *, absolute=None):
        # A tap can land during a periodic read or a previous write. Apply
        # relative taps to the returned mixer level, never a stale display.
        value = absolute
        if step == 0 and self.volume:
            current, limit = self.volume
            if current:
                self.previous_gain = current
            value = 0 if current else min(limit, self.previous_gain)
        if 'sound' in self.jobs:
            if value is not None:
                self.pending_gain = value
                self.gain_steps.clear()
            elif step and len(self.gain_steps) < 32:
                self.gain_steps.append(step)
            return
        if step and self.volume:
            current, limit = self.volume
            value = max(0, min(limit, current + step))

        def apply(result):
            self.sound_error = result is None
            self.volume = result
            if result and result[0]:
                self.previous_gain = result[0]
            self.next_volume = time.monotonic() + 2
            pending, self.pending_gain = self.pending_gain, None
            steps, self.gain_steps = self.gain_steps, []
            if result and (pending is not None or steps):
                current, limit = result
                target = current if pending is None else max(0, min(limit, pending))
                for change in steps:
                    target = max(0, min(limit, target + change))
                if target != current:
                    self.adjust_sound(absolute=target)

        self.submit('sound', speaker, (value,), apply)

    def draw_sound(self, now):
        self.header('Speaker', action=True)
        self.icon(self.panel.action_x, 75, 'music', MINT, lambda: self.push('audiocenter'), 22)
        if not self.volume:
            self.text(200, 195, 'Speaker unavailable' if self.sound_error else 'Reading…', 21, SOFT)
            return
        val, limit = self.volume
        dial(self.d, val / limit, BLUE, square=self.panel.square)
        self.text(200, 164, val, 78)
        self.text(200, 224, 'of ' + str(limit), 22, SOFT)
        for x, key, step in ((86, '−', -1), (314, '+', 1)):
            self.chip(x, 181, 68, key, lambda s=step: self.adjust_sound(s), CARD, BLUE, 64, 35)
        self.chip(200, 300, 162, 'Mute' if val else 'Unmute', lambda: self.adjust_sound(0), BLUE, INK)

    def choose_face(self, n):
        from w2_preferences import stage_preferences
        self.capture_settings()
        try:
            stage_preferences(self, dict(self.opts, use_dial=False, analog=bool(n)))
        except (OSError, ValueError):
            self.inbox.post('Faces', 'Cannot save face', 'Check storage or settings format')
            return
        self.native_face()
        self.analog = bool(n)
        self.go('home')

    def hands(self, tm):
        for angle, length, stroke, color in (
            (tm.tm_hour / 12 + tm.tm_min / 720, 77, 12, TEXT),
            (tm.tm_min / 60, 104, 6, self.face_color),
        ):
            a = angle * math.tau
            self.d.line(
                (200, 200, 200 + math.sin(a) * length, 200 - math.cos(a) * length), color, stroke
            )
        self.d.ellipse((191, 191, 209, 209), self.face_color)
        self.d.ellipse((197, 197, 203, 203), INK)

    def wrapped(self, text, *, size=None, width=None):
        # Measure actual glyph advances, including long paths without spaces.
        # Text in a scrollable reader must never lose characters to ellipses.
        font = face(size or (23 if self.opts['large'] else 20), bool(size) or self.opts['contrast'])
        limit = width or (352 if self.panel.square else 274)
        lines = []
        for paragraph in text.splitlines():
            if not paragraph:
                lines.append('')
            lines.extend(line for _, line in measured_lines(paragraph, limit, font.getlength))
        return lines

    def lines(self, lines, n=5, y=123):
        self.scroll_window(len(lines), n)
        for i, line in enumerate(lines[self.scroll : self.scroll + n]):
            self.text(200, y + i * 30, line, 23 if self.opts['large'] else 20, TEXT, False, width=356 if self.panel.square else 294)

    def note_items(self):
        items = []
        for line, raw in enumerate((self.notes or '').splitlines()):
            text = raw.strip()
            if text:
                checked = text.lower().startswith('[x] ')
                items.append((line, text[4:] if checked or text.startswith('[ ] ') else text, checked))
        return items

    def advance_note(self, items):
        for offset in range(1, len(items)+1):
            i = (self.note_index + offset) % len(items)
            if not items[i][2]:
                self.note_index = i
                break
        self.scroll = 0

    def check_note(self, index):
        line, _, done = self.note_items()[index]
        lines = self.notes.splitlines(keepends=True)
        raw = lines[line]
        offset = len(raw) - len(raw.lstrip())
        body = raw[offset:]
        if done:
            body = body[4:]
        else:
            body = '[x] ' + (body[4:] if body.startswith('[ ] ') else body)
        lines[line] = raw[:offset] + body
        value = ''.join(lines)
        if len(value) > 8192:
            self.note_status = 'Note too long'
            return
        self.note_undo = self.notes, self.note_index
        self.notes = value
        self.note_status = 'Unsaved' if value != self.original else ''
        if index == self.note_index and not done:
            offset = self.scroll
            self.advance_note(self.note_items())
            if self.page == 'notelist':
                self.scroll = offset

    def undo_note(self):
        self.notes, self.note_index = self.note_undo
        self.note_undo = None
        self.note_status = 'Unsaved' if self.notes != self.original else ''
        self.scroll = 0

    def open_note_list(self):
        self.push('notelist')
        self.scroll = max(0, self.note_index-1)

    def focus_note(self, index):
        self.note_index = index
        self.back()
        self.scroll = 0

    def draw_notelist(self, now):
        self.header('Checklist')
        items = self.note_items()
        self.scroll_window(len(items), 3)
        for j, (_, title, done) in enumerate(items[self.scroll:self.scroll+3]):
            i, y = self.scroll+j, 137+j*63
            self.chip(40 if self.panel.square else 84, y, 48, '✓' if done else '○', lambda n=i: self.check_note(n),
                      self.action_accent if done else CARD, INK if done else SOFT, 48)
            width = 312 if self.panel.square else 220
            self.chip(228 if self.panel.square else 224, y, width, shorten(title, width-15, face(17).getlength),
                      lambda n=i: self.focus_note(n), CARD, SOFT if done else self.action_accent, 51, 17)
        self.chip(200, 323, 164, 'One item', self.back, CARD, self.action_accent, 48)

    def draw_notes(self, now):
        title = 'Notes' if self.notes_file == self.main_note else self.notes_file.stem
        self.header(shorten(title, 226 if self.panel.square else 120, face(17).getlength), action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('noteoptions'), 22)
        self.text(200, 111, self.note_status or ('Persistent home' if durable_home() else 'Until reboot'), 16, ORANGE)
        if self.notes is None:
            self.text(200, 178, 'Use UTF-8 up to 8192 characters', 16, SOFT)
            self.row_chip(249, 194, 'Retry', self.load_notes)
            return
        items = self.note_items()
        if items:
            self.note_index = min(self.note_index, len(items)-1)
            _, title, done = items[self.note_index]
            checked = sum(item[2] for item in items)
            if face(30).getlength(title) <= (350 if self.panel.square else 276):
                self.text(200, 163, title, 30)
            else:
                self.lines(self.wrapped(title), 2, 150)
            self.text(200, 207, f'{checked}/{len(items)} done   ·   Show list', 15, self.action_accent)
            x = self.panel.row_inset(52)
            self.button((x, 129, 400-x, 218), self.open_note_list)
            self.pair_chip(139, 246, 116, 'Skip', (lambda: self.advance_note(items))
                      if len(items)-checked > int(not done) else None, GOLD, INK, 44, 17)
            self.pair_chip(261, 246, 116, 'Reopen' if done else 'Done',
                      lambda: self.check_note(self.note_index), self.action_accent, INK, 44, 17)
        else:
            self.text(200, 180, 'No notes yet', 22)
            self.text(200, 221, 'One item per line', 17, SOFT)
        self.pair_chip(131, 297, 124, 'Edit', self.edit_note,
                  CARD, self.action_accent, 46)
        self.pair_chip(269, 297, 124, 'Save', self.save_notes, self.action_accent, INK, 46)
        if self.recovery.exists() and self.notes_file.exists() and self.notes == self.original:
            self.chip(200, 346, 156, 'Append recovery', self.recover, CARD, SOFT, 42, 15)
        elif self.note_undo:
            self.chip(200, 346, 140, 'Undo', self.undo_note, CARD, self.action_accent, 42, 16)

    def update_weather(self, city, switch=False):
        city = city.strip()
        if not city or 'weather' in self.jobs:
            return
        self.weather_error = ''
        request = self.weather_request = ManualWeather(city, switch)
        if self.page == 'weather':
            self.push('weatherfetch')

        def show(result):
            if request is not self.weather_request or request.state == 'Cancelled':
                return
            if result:
                self.forecast, self.forecast_when, saved = result
                if self.city != city:
                    self.update_commands.append(('city', city))
                self.city = city
                self.weather_error = '' if saved else 'Cache unavailable'
                self.weather_hour = 0
                self.weather_request = None
                if self.page == 'weatherfetch':
                    self.back()
                    if switch and self.weather_book.use_phone:
                        self.save_weather(use_phone=False)
            else:
                self.weather_error = 'Check city or connection'

        self.submit('weather', request.run, (weather,), show)

    def leave_forecast_request(self):
        request = self.weather_request
        if request and request.cancel():
            self.weather_request = None
            self.weather_error = ''
            job = self.jobs.pop('weather', None)
            if job:
                job[0].cancel()

    def weather_summary(self, sample, y):
        degrees = self.weather_book.degrees
        if sample.sky in ('Clear', 'Mostly clear'):
            glyph(self.im, 133, y, 'sun', GOLD, 48)
        elif sample.sky == 'Partly cloudy':
            glyph(self.im, 150, y-10, 'sun', GOLD, 44)
        if sample.sky not in ('Clear', 'Mostly clear'):
            for x, dy, radius in ((114, 3, 12), (131, -4, 19), (149, 2, 13)):
                cy = y + dy + (6 if sample.sky == 'Partly cloudy' else 0)
                self.d.ellipse((x-radius, cy-radius, x+radius, cy+radius), BLUE)
            if sample.sky in ('Rain', 'Thunderstorms', 'Snow'):
                for x in (118, 132, 146):
                    self.d.line((x, y+18, x-3, y+24), BLUE, 3)
        value = degrees(sample.temp, True)
        size = 39
        while size > 23 and face(size).getlength(value) > 132:
            size -= 1
        self.text(242, y, value, size, width=132)
        self.text(200, y+39, sample.sky, 19, self.action_accent, width=280)
        self.text(200, y+65, f'High {degrees(sample.high)}    Low {degrees(sample.low)}', 17)

    def select_hour(self, index, page):
        self.weather_hour = index
        self.push(page)

    def draw_weather(self, now):
        if self.weather_book.use_phone:
            self.phone_overview()
            return
        forecast = self.forecast
        city = forecast.city if forecast else 'Weather'
        self.header(city if face(17).getlength(city) <= 122 else 'Weather', action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE, lambda: self.push('updates'), 22)
        if forecast:
            self.weather_summary(forecast, 126)
            self.button((66, 101, 334, 201), lambda: self.push('weatherlocal'))
            for i, hour in enumerate(forecast.hours[1:4], 1):
                x, width = self.panel.columns(i-1, 3) if self.panel.square else (200+(i-2)*94, 88)
                rect = (x-width//2, 205, x+width//2, 263)
                self.d.rounded_rectangle(rect, 18, CARD)
                self.text(x, 222, hour.time, 16, self.action_accent)
                self.text(x, 247, self.weather_book.degrees(hour.temp), 19)
                self.button(rect, lambda n=i: self.select_hour(n, 'weatherchart'))
        else:
            glyph(self.im, 200, 159, 'sun', GOLD, 68)
            self.text(200, 220, 'Choose a city', 24)
        self.weather_source_chip()
        self.pair_chip(148, 336, 98, 'City', lambda: self.edit('City', self.city, 80, self.update_weather),
                  CARD, self.action_accent, 46, 17)
        self.pair_chip(252, 336, 98, 'Refresh', (lambda: self.update_weather(self.city)) if self.city else None,
                  CARD, self.action_accent, 46, 16)

    def draw_weatherchart(self, now):
        self.header('Precipitation')
        if not self.forecast or not self.forecast.hours:
            return
        hours = self.forecast.hours
        self.weather_hour = min(self.weather_hour, len(hours)-1)
        selected = hours[self.weather_hour]
        self.text(200, 118, f'{selected.time}   {selected.sky}', 19, width=286)
        for i, hour in enumerate(hours):
            x, width = self.panel.columns(i, len(hours)) if self.panel.square else (200 + (2*i-len(hours)+1)*30, 54)
            rect = (x-width//2, 144, x+width//2, 277)
            accent = self.action_accent if self.weather_hour == i else BLUE
            self.d.rounded_rectangle(rect, 15, CARD, accent if self.weather_hour == i else CARD, 2)
            self.text(x, 166, '—' if hour.rain is None else f'{hour.rain}%', 15)
            if hour.rain is not None:
                self.d.rounded_rectangle((x-12, 242-round(hour.rain*.56), x+12, 245), 5, accent)
            self.text(x, 259, hour.time[:2], 16, accent)
            self.button(rect, lambda n=i: self.select_hour(n, 'weatherdetail'))
        self.text(200, 313, 'Tap an hour', 17, SOFT)

    def draw_weatherdetail(self, now):
        if not self.forecast or not self.forecast.hours:
            self.header('Weather')
            return
        hours = self.forecast.hours
        self.weather_hour = min(self.weather_hour, len(hours)-1)
        hour = hours[self.weather_hour]
        self.header(hour.time)
        self.weather_summary(hour, 149)
        chance = 'No precipitation data' if hour.rain is None else f'{hour.rain}% precipitation'
        self.text(200, 252, chance, 18, BLUE)
        for step, title in ((-1, 'Earlier'), (1, 'Later')):
            i = self.weather_hour + step
            self.chip(200 + step*59, 310, 110, title,
                      (lambda n=i: setattr(self, 'weather_hour', n)) if 0 <= i < len(hours) else None,
                      CARD, self.action_accent, 48, 16)

    def refresh_music(self):
        self.cover_track = self.cover = None
        self.player.refresh(self.opts['music_queue'], self.opts['music_last'])

    def draw_music(self, now):
        p = self.player

        self.header('Music', action=True)
        self.chip(200, 353, 140, 'Podcasts', lambda: self.push('podcasts'), CARD, BLUE, 38, 16)
        self.chip(350 if self.panel.square else 286, 74, 62, 'MPD', lambda: self.push('mpd'), CARD, BLUE, 46, 15)
        if p.tracks:
            star = '★ ' if p.current in self.opts['music_stars'] else ''
            self.draw_track(p.tracks[p.index], p.error or f'{star}Queue  {p.index+1}/{len(p.tracks)}  ›')
            edge = self.panel.row_inset(74)
            self.button((edge, 105, 400-edge, 184), lambda: self.push('musicqueue'))
            offset, width = (136, 96) if self.panel.square else (114, 66)
            self.chip(200-offset, 227, width, '|‹', lambda: self.music_control(-1), GOLD, INK, size=25)
            self.chip(
                200, 227, 160 if self.panel.square else 136, 'Pause' if p.job and not p.paused else 'Play', self.music_control,
                GOLD if p.job and not p.paused else self.action_accent, INK, 68, 23
            )
            self.chip(200+offset, 227, width, '›|', lambda: self.music_control(1), GOLD, INK, size=25)
        else:
            glyph(self.im, 200, 144, 'music', LILAC, 50)
            self.text(200, 203, 'Queue unavailable' if self.opts['music_queue'] else 'Add MP3 or WAV to ~/Music', 18)
            self.chip(200, 248, 178, 'Library', lambda: self.push('musiclibrary'), CARD, BLUE, 42, 17)
        self.pair_chip(135, 299, 116, 'Stop' if p.job else 'Rescan',
                  p.stop if p.job else self.refresh_music, RED if p.job else self.action_accent, INK)
        self.pair_chip(265, 299, 116, 'Audio', lambda: self.push('audiocenter'), CARD, BLUE)

    def refresh_phone(self):
        if 'phone' in self.jobs:
            return

        selected, voice = self.sms_selection, self.voice_selection

        def updated(result):
            if self.sms_selection != selected or self.voice_selection != voice:
                self.next_phone = 0
                return
            self.phone = result or (False, False, [], [])
            if self.page == 'confirm' and self.phone_action == 'dial' and self.dial_source is None:
                self.dial_source = self.voice_current
            self.voice_result(self.phone[2])
            self.next_phone = time.monotonic() + (2 if result else 10)

        args = ('status', '', '', selected or '', voice) if voice else ('status', '', '', selected) if selected else ('status',)
        self.submit('phone', modem, args, updated)

    def start_number(self, value, page):
        value = phone_number(value)
        if not value:
            self.inbox.post('Phone', 'Check the number')
            return
        self.number = value
        draft = self.sms_drafts.get(value) if page == 'reply' else None
        if page == 'reply':
            self.sms_person = draft.person if draft else self.person if self.page == 'contact' else ''
        if draft:
            self.sms_source = draft.source
        elif self.page != 'sms':
            self.sms_source = self.sms_current
        self.message = draft.text if draft else ''
        self.phone_status = ''
        self.push(page)

    def confirm(self, action):
        if action == 'dial':
            self.dial_number = self.number
            self.dial_person = self.person if self.page == 'contact' else ''
            self.dial_source = self.voice_current
            self.voice_notice = ''
        self.phone_action = action
        self.phone_status = ''
        self.push('confirm')

    def send_review(self, review):
        self.submit_sms(review, modem)

    @property
    def voice_current(self):
        return getattr(self.phone[2], 'selected', None)

    def draw_voicesource(self, now):
        def choose(source):
            if source not in getattr(self.phone[2], 'sources', ()):
                self.voice_notice = 'Modem changed'
                return
            self.voice_selection = source
            if self.parents.get('voicesource') == 'confirm':
                self.dial_source = source
            self.voice_notice = ''
            self.next_phone = 0
            self.back()

        rows = [('phone', source.label, '✓' if source == self.voice_current else '›',
                 lambda s=source: choose(s)) for source in getattr(self.phone[2], 'sources', ())]
        self.dial_menu('Watch voice', rows)
        if not rows:
            self.text(200, 173, 'No voice modem', 20, SOFT)
            self.row_chip(239, 184, 'Retry', self.refresh_phone if 'phone' not in self.jobs else None, CARD, BLUE)

    def voice_result(self, calls):
        request = self.voice_request
        if not request:
            return
        action, source, path, deadline = request
        if getattr(calls, 'selected', None) != source:
            self.voice_notice = 'Check modem'
        else:
            state = next((state for key, _, state in calls if key == path), None)
            if action == 'Hangup' and state is None:
                self.voice_notice = 'Call ended'
            elif (action == 'dial' and state in (1, 2, 4)) or (action in ('Accept', 'Swap') and state == 4):
                self.voice_notice = ''
            elif time.monotonic() < deadline:
                return
            else:
                self.voice_notice = 'Check call state'
        self.voice_request = None

    def act(self, action, path=''):
        if 'action' in self.jobs or self.voice_request:
            return
        source = self.voice_current
        if not source:
            return
        calls = tuple(sorted(self.phone[2]))
        if action == 'dial':
            if (self.page != 'confirm' or self.phone_action != action or self.dial_source != source
                    or self.number != self.dial_number or calls or self.phone[2].emergency):
                return
        elif self.page != 'calls' or not any(key == path for key, _, _ in calls):
            return
        target = CallTarget(source, path, calls)
        number, person = (self.dial_number, self.dial_person) if action == 'dial' else ('', '')
        generation = self.page_generation
        self.voice_notice = 'Working…'

        def run():
            if not recipient_ok(self.contacts_file, person, number):
                return False, 'Contact changed'
            created = modem(action, number, '', target)
            return True, created if action == 'dial' else path

        def result(reply):
            self.next_phone = 0
            if not reply or not reply[0]:
                self.voice_notice = reply[1] if reply else 'Check call state'
                self.inbox.post('Phone', self.voice_notice)
                return
            self.voice_notice = 'Checking…'
            self.voice_request = (action, source, reply[1], time.monotonic()+8)
            if generation == self.page_generation and action == 'dial' and self.page == 'confirm':
                self.go('calls')

        self.submit('action', run, (), result)

    def draw_confirm(self, now):
        if self.phone_action == 'send':
            self.draw_sms_review()
            return
        self.header('Place call?')
        number = self.dial_number or self.number
        self.text(200, 125, shorten(self.dial_person or 'Watch voice', 261, face(18).getlength), 18, BLUE, width=261)
        if self.dial_person:
            self.button((71, 102, 329, 147), lambda: self.read_item(self.dial_person), 'Full name')
        self.text(200, 167, number, 19, width=335)
        source = self.dial_source
        same = source and source == self.voice_current
        busy = 'action' in self.jobs or self.voice_request
        self.row_chip(218, 300, source.label if source else 'Choose modem',
                      None if busy else lambda: self.push('voicesource'), CARD, BLUE, 46, 17)
        reason = ('Check source' if source and not same else 'Voice unavailable' if not same else
                  'Emergency only' if self.phone[2].emergency else 'Call in progress' if self.phone[2] else '')
        self.text(200, 265, self.voice_notice or reason or 'Ready', 17, GOLD if reason or self.voice_notice else SOFT, width=267)
        self.pair_chip(140, 317, 110, 'Cancel', None if busy else self.back, height=46, size=17)
        self.pair_chip(260, 317, 110, 'Call', (lambda: self.act('dial')) if not reason and not busy else None,
                       MINT, INK, 46, 17)

    def draw_calls(self, now):
        voice, _, calls, _ = self.phone
        source = self.voice_current
        pending = 'action' in self.jobs or self.voice_request
        if not calls:
            self.call_photo = self.call_photo_key = None
            self.header('Calls')
            label = source.label if source else 'Choose modem' if getattr(calls, 'sources', ()) else 'Watch voice'
            self.row_chip(135, 276, label, None if pending else lambda: self.push('voicesource'), CARD, BLUE, 48, 17)
            self.row_chip(201, 242, 'Dial number', None if pending else lambda: self.edit('Dial', '', 21, self.dial, numeric=True),
                          MINT, INK, 50)
            self.row_chip(263, 242, 'Contacts', lambda: self.push('contacts'), height=49)
            status = 'Emergency only' if getattr(calls, 'emergency', False) else 'Ready' if voice else 'Voice unavailable'
            self.text(200, 322, self.voice_notice or status, 16, SOFT, width=230)
            return

        # Keep callbacks bound to the exact set of calls that the user saw.
        path, number, state = min(calls, key=lambda call: (call[2] not in (3, 6), call[2] == 5))
        name = self.sms_name(number) if number else 'Private'
        held = [(p, n) for p, n, s in calls if s == 5]
        original = tuple(sorted(calls))

        def bind(action, key):
            def apply():
                if original != tuple(sorted(self.phone[2])) or source != self.voice_current:
                    self.voice_notice = 'Call changed'
                    self.next_phone = 0
                    return
                self.act(action, key)
            return None if pending else apply

        self.icon(self.panel.back_x, 75, 'back', self.action_accent, self.back, 23)
        self.caller_portrait(name, number)
        self.text(200, 139, name, 25, width=286)
        status = ('', 'Dialing', 'Ringing', 'Incoming', 'Active', 'Held', 'Waiting')[state]
        line = self.voice_notice or status + (' · '+source.label if source else '')
        self.text(200, 174, line, 16, GOLD if self.voice_notice or state in (3, 6) else BLUE, width=309)
        if state in (3, 6):
            active = next((n for _, n, s in calls if s == 4), None)
            if active is not None:
                self.text(200, 204, 'Active · '+self.sms_name(active), 16, SOFT, width=294)
            answer = 'Hold & answer' if state == 6 and active is not None else 'Answer'
            valid = state == 3 or sum(s == 6 for _, _, s in calls) == 1
            self.row_chip(249, 220, answer if valid else 'Several waiting', bind('Accept', path) if valid else None,
                          self.action_accent, INK, 50, 18)
        elif len(held) == 1 and state in (4, 5):
            if state == 4:
                self.text(200, 203, 'Held · '+self.sms_name(held[0][1]), 17, SOFT, width=301)
            self.row_chip(249, 210, 'Swap' if state == 4 else 'Resume', bind('Swap', held[0][0]), MINT, INK, 50)
        else:
            # Neither a mic switch nor a route provider is exposed by this voice service.
            self.pair_chip(130, 223, 126, 'Mute', None, height=52)
            self.pair_chip(270, 223, 126, 'Audio', None, height=52)
            self.text(200, 271, 'Controls unavailable', 15, SOFT, width=260)
        self.row_chip(323, 160, 'Decline' if state in (3, 6) else 'End', bind('Hangup', path), RED, INK, 48)

    def dial(self, s):
        value = phone_number(s)
        if not value:
            self.inbox.post('Phone', 'Check the number')
            return
        self.number = value
        self.confirm('dial')

