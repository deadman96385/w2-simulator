"""A local-clock sky and a once-per-day, opt-in wake briefing."""
import datetime as dt
from functools import lru_cache
import math
import time

from w2_design import duration as plan_seconds, valid_plan
from w2_maintenance import age_label, REFRESH
from w2_timed_fields import pinned_services
from w2_timers import duration
from w2_trip import next_service
from w2_text import shorten

from PIL import Image, ImageDraw

from w2_art import BLUE, CARD, INK, MINT, SOFT, face


@lru_cache(maxsize=1)
def briefing_sky(minute):
    # A clock illustration. Never assume that the saved weather city is the wearer's location.
    hour = minute / 60
    if 5 <= hour < 8:
        top, horizon = '#514685', '#ffae77'
    elif 8 <= hour < 17:
        top, horizon = '#123c76', '#5cbbda'
    elif 17 <= hour < 20:
        top, horizon = '#553e80', '#ff865c'
    else:
        top, horizon = '#080f22', '#263669'
    sky = Image.new('RGB', (400, 400), INK)
    pen = ImageDraw.Draw(sky)
    a, b = (bytes.fromhex(c[1:]) for c in (top, horizon))
    for y in range(240):
        pen.line((0, y, 399, y), tuple(round(i+(j-i)*y/240) for i, j in zip(a, b)))
    if 5 <= hour < 20:
        phase = (hour-5)/15
        x, y = round(316-232*phase), round(174-19*math.sin(phase*math.pi))
        pen.ellipse((x-24, y-24, x+24, y+24), '#ffda92')
    else:
        for i in range(42):
            x, y = i*73 % 384, i*113 % 181
            pen.ellipse((x, y, x+2, y+2), '#c8d3ed')
        pen.ellipse((283, 62, 324, 103), '#deeaff')
        pen.ellipse((275, 57, 316, 98), '#172750')
    for offset, color in ((0, '#303960'), (28, '#17273d'), (58, INK)):
        line = [(x, 166+offset+round(15*math.sin((x+offset*4)/62))) for x in range(0, 401, 4)]
        pen.polygon(line+[(400, 400), (0, 400)], color)
    return sky


class Briefing:
    def wake_briefing(self):
        hour = self.opts['briefing_hour']
        local = dt.datetime.now()
        if (hour < 0 or local.hour < hour or self.page != 'home' or self.active_mode
                or self.ringing or self.training or self.recording or self.alerts_private):
            return
        if self.opts['briefing_day'] < local.date().isoformat() and not self.concealed:
            # Count showing it, even if a ring or the power key interrupts the page.
            self.opts['briefing_day'] = local.date().isoformat()
            self.push('briefing')

    def draw_briefsettings(self, now):
        self.header('Briefing', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('briefoptions'), 22)
        hour = self.opts['briefing_hour']
        self.text(200, 133, 'Off' if hour < 0 else f'{hour:02d}:00', 32, MINT)
        self.text(200, 173, 'First wake after this time', 16, SOFT)
        def shift(step):
            self.opts['briefing_hour'] = 7 if hour < 0 else (hour+step) % 24
        for x, step in ((143, -1), (257, 1)):
            self.chip(x, 219, 101, f'{step:+} h', lambda n=step: shift(n), height=45)
        self.row_chip(275, 216, 'Enable at 07:00' if hour < 0 else 'Turn off',
                  lambda: self.opts.update(briefing_hour=7 if hour < 0 else -1),
                  CARD, self.action_accent, 45, 17)
        self.chip(200, 331, 148, 'Preview', lambda: self.push('briefing'), height=44, size=17)

    def draw_briefing(self, now):
        local = dt.datetime.now()
        self.im.paste(briefing_sky(local.hour*60+local.minute))
        self.text(200, 54, local.strftime('%a %d %b'), 19)
        clock = local.strftime('%I:%M %p').lstrip('0') if self.twelve else local.strftime('%H:%M')
        size = 45 if self.twelve else 64
        # Paint the shadow as decoration. The clock itself is a single accessible label.
        self.d.text((201, 112), clock, font=face(size), fill=INK, anchor='mm')
        self.text(200, 110, clock, size)
        temp = self.weather_field(compact=True)
        level = self.power[0]+'%' if self.power[0].isdigit() else 'Battery'
        self.pair_chip(131, 182, 127, temp, lambda: self.push('weather'), CARD, BLUE, 48)
        self.pair_chip(269, 182, 127, level, lambda: self.push('battery'), CARD, MINT, 48)
        self.text(200, 222, self.brief_weather_age(time.time()), 15, SOFT, width=310)
        upcoming = next((e for e in self.today_items or () if e.kind == 'event'
                         and e.when.date() == local.date() and (e.end or e.when) > local), None)
        caption = self.calendar_state or 'No more events'
        if upcoming and not self.alerts_private and not self.calendar_state:
            caption = upcoming.when.strftime('%H:%M')+' · '+upcoming.title
        if self.alerts_private:
            caption = 'Calendar'
        self.row_chip(263, 288, caption, lambda: self.push('today'), height=46, size=17)
        self.chip(135, 325, 94, 'Next', lambda: self.push('briefplan'), CARD, BLUE, 47, 17)
        self.chip(246, 325, 114, 'Done', self.back, self.action_accent, INK, 47)

    def brief_weather_age(self, wall):
        b = self.weather_book
        stamp = b.phone.received if b.use_phone else self.forecast_when
        if not stamp:
            return 'No cached weather'
        label = 'Weather' if 0 <= wall-stamp < REFRESH else 'Old weather'
        return label+' · '+age_label(stamp, wall)

    def edit_brief_note(self):
        def save_note(text):
            self.opts['briefing_note'] = ' '.join(text.split())[:80]
            self.brief_draft = None
        self.edit('Briefing note', self.opts['briefing_note'], 80, save_note)
        if self.brief_draft:
            self.editor = self.brief_draft

    def draw_briefnote(self, now):
        self.header('Personal note')
        note = self.opts['briefing_note'] or 'Add a note for your next briefing.'
        if self.alerts_private:
            note = 'Note hidden'
        lines = self.wrapped(note, size=17, width=258)
        self.scroll_window(len(lines), 6)
        for i, line in enumerate(lines[self.scroll:self.scroll+6]):
            self.text(200, 125+26*i, line, 17, width=270)
        if not self.alerts_private:
            self.row_chip(313, 172, 'Edit note', self.edit_brief_note, CARD, BLUE, 46, 17)

    def draw_briefoptions(self, now):
        self.header('My morning')
        self.text(200, 125, 'Local to this watch', 18, MINT)
        state = 'On' if self.opts['briefing_trips'] else 'Off'
        self.row_chip(174, 268, 'Pinned departures · '+state, lambda: self.cycle('briefing_trips'),
                      CARD, BLUE, 48, 17)
        self.row_chip(233, 236, 'Edit personal note', self.edit_brief_note, CARD, BLUE, 48, 17)
        self.text(200, 284, 'Up to 80 characters', 16, SOFT)
        self.text(200, 315, 'Shown on wake', 16, SOFT)

    def load_brief_services(self):
        self.brief_services = ()
        self.brief_status = ''
        if not self.opts['briefing_trips'] or self.alerts_private or self.concealed:
            return
        self.brief_status = 'Checking trips…'
        if 'brieftrips' in self.jobs:
            return
        generation = self.page_generation

        def loaded(result):
            if self.page != 'briefplan' or self.concealed or self.alerts_private or not self.opts['briefing_trips']:
                return
            if generation != self.page_generation:
                if not self.dimmed:
                    self.load_brief_services()
                return
            self.brief_services = result or ()
            self.brief_status = 'Check trip folder' if result is None else ''

        self.submit('brieftrips', lambda: tuple(pinned_services(time.time())), (), loaded)

    def brief_departure(self, wall):
        if self.alerts_private or self.concealed:
            return 'Trips hidden'
        if not self.opts['briefing_trips']:
            return 'Choose trip settings'
        service = next_service(self.brief_services, wall)
        if service:
            _, _, _, clock, state, day = service
            kind = 'Due' if state.startswith('Expected') else 'Sched'
            return f'{kind} {clock} · {day[:6]}'
        return self.brief_status or 'No upcoming trips'

    def draw_briefplan(self, now):
        self.header('My day', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('briefoptions'), 22)
        def trips():
            service = next_service(self.brief_services, time.time())
            if self.opts['briefing_trips'] and service:
                self.open_departure(service[1])
            elif self.opts['briefing_trips']:
                self.open_trip()
            else:
                self.push('briefoptions')

        def workout():
            if valid_plan(self.opts['custom_intervals']) and not self.training:
                self.plan = 'Custom'
                self.sport = 'Run'
            self.push('workout')

        def done():
            self.go(self.parents.get('briefing', 'home'))

        custom = self.opts['custom_intervals']
        caption = 'Workout'
        if valid_plan(custom) and not self.alerts_private and not self.training:
            caption = 'Run intervals · '+duration(plan_seconds(custom))
        note = self.opts['briefing_note'] or 'Add a personal note'
        entry = self.next_plan(time.time())
        self.row_chip(137, 265, entry.text if entry else self.brief_departure(time.time()),
                      (lambda: self.open_plan_source(entry)) if entry else None if self.alerts_private else trips,
                      CARD, BLUE, 49, 17)
        self.row_chip(196, 286, caption, workout, CARD, MINT, 49, 18)
        summary = shorten(note, 263, face(17).getlength)
        open_note = (lambda: self.push('briefnote')) if self.opts['briefing_note'] else self.edit_brief_note
        self.row_chip(255, 276, 'Note hidden' if self.alerts_private else summary,
                      None if self.alerts_private else open_note, CARD, SOFT, 49, 17)
        self.chip(200, 319, 156, 'Done', done, self.action_accent, INK, 46, 18)

