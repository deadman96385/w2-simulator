"""Weather sources, place shortcuts and a review step for one phone outlook."""
from dataclasses import replace
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, face
from w2_maintenance import age_label, REFRESH
from w2_outlook import CONDITIONS, MAX_PLACES, load_book
from w2_services import durable_home
from w2_text import measured_lines


class WeatherPages:
    def init_weather_book(self):
        self.weather_book, self.book_error = load_book()
        self.weather_place = ''
        self.city_line = 0
        self.outlook_day = 0

    def save_weather(self, done=None, **changes):
        if 'weatherbook' in self.jobs:
            return
        try:
            updated = replace(self.weather_book, **changes)
        except (ValueError, TypeError):
            self.inbox.post('Weather', 'Check place name')
            return
        generation = self.page_generation

        def saved(book):
            if not book:
                self.book_error = 'Could not save'
                self.inbox.post('Weather', self.book_error)
                return
            self.book_error = ''
            self.weather_book = book
            self.city_line = self.outlook_day = 0
            if done:
                done(self.page_generation == generation)
        self.submit('weatherbook', updated.write, (), saved)

    def weather_field(self, compact=False):
        b = self.weather_book
        fallback = 'Weather' if compact else 'Weather —'
        if b.use_phone:
            p = b.phone
            i = p.today()
            if not (0 <= time.time()-p.received < REFRESH and 0 <= i < len(p.codes)):
                return fallback
            _, high = p.temperatures(i)
            return 'High '+b.degrees(high) if compact else b.range_text(p, i)
        if not self.fresh_forecast():
            return fallback
        temp = b.degrees(self.forecast.temp, not compact)
        return temp if compact else temp+'  '+self.forecast.sky

    def weather_source_chip(self):
        b = self.weather_book
        stamp = b.phone.received if b.use_phone else self.forecast_when
        status = self.book_error
        if not b.use_phone:
            status = status or ('Updating…' if 'weather' in self.jobs else self.weather_error)
        if not status:
            source = 'Phone' if b.use_phone else 'Open-Meteo'
            age = age_label(stamp, time.time()) if stamp else ''
            status = source+' · '+age if age else 'Sources & units'
        stale = stamp and not 0 <= time.time()-stamp < REFRESH
        self.row_chip(288, 266, status+'  ›', lambda: self.push('weathersource'),
                      CARD, GOLD if stale else BLUE, 40, 15)

    def weather_name(self, city, y):
        lines = [s for _, s in measured_lines(city, 238, face(19).getlength)] or ['—']
        line = self.city_line % len(lines)
        self.text(200, y, lines[line]+(' ›' if len(lines) > 1 else ''), 19, BLUE, width=282)
        if len(lines) > 1:
            self.button((66, y-21, 334, y+21), lambda: setattr(self, 'city_line', (line+1) % len(lines)))

    def prefer_weather(self, use_phone, **updates):
        def show(current):
            if current:
                self.push('weather')
        self.save_weather(show, use_phone=use_phone, **updates)

    def draw_weathersource(self, now):
        b = self.weather_book
        def local():
            if b.use_phone:
                self.prefer_weather(False)
            elif self.forecast:
                self.push('weatherlocal')
            else:
                self.push('weather')
        self.dial_menu('Sources', [
            ('sun', 'Open-Meteo', 'Active' if not b.use_phone else 'Use', local),
            ('phone', 'Phone forecast', 'Active' if b.use_phone else '›', lambda: self.push('weatherphone')),
            ('web', 'Saved places', str(len(b.places)), lambda: self.push('weatherplaces')),
            ('sliders', 'Temperature', b.unit, lambda: self.save_weather(fahrenheit=not b.fahrenheit)),
        ])
        if self.book_error or 'weatherbook' in self.jobs:
            self.text(200, 345, self.book_error or 'Saving…', 16, GOLD)

    def draw_weatherlocal(self, now):
        self.header('Conditions')
        f = self.forecast
        if not f:
            self.text(200, 191, 'Choose a city first', 20)
            return
        self.weather_name(f.city, 130)
        age = age_label(self.forecast_when, time.time()) or f.stamp
        received = time.strftime('%d %b %H:%M', time.localtime(self.forecast_when)) if self.forecast_when else ''
        self.text(200, 168, ' · '.join(filter(None, (received, age))), 15,
                  SOFT if self.fresh_forecast() else GOLD, width=308)
        wind = '—' if f.wind is None else f'{f.wind} km/h'
        uv = '—' if f.uv is None else str(f.uv)
        self.text(200, 209, 'Wind '+wind+'    UV max '+uv, 18)
        self.text(200, 246, 'Rise '+(f.sunrise or '—')+'    Set '+(f.sunset or '—'), 17, BLUE)
        self.text(200, 274, 'City time', 15, SOFT)
        self.chip(200, 325, 196, 'Saved places', lambda: self.push('weatherplaces'),
                  CARD, self.action_accent, 46, 17)

    def draw_weatherplaces(self, now):
        b = self.weather_book
        places = b.places
        def select(name):
            self.weather_place = name
            self.city_line = 0
            self.push('weatherplace')
        def pin():
            if self.city and len(places) < MAX_PLACES:
                self.save_weather(places=(self.city,)+places)
        busy = 'weatherbook' in self.jobs
        existing = self.city.casefold() in {p.casefold() for p in places}
        hint = 'Saved' if existing else 'Full' if len(places) >= MAX_PLACES else '+' if self.city else 'No city'
        rows = [('heart', 'Save local city', hint, pin if hint == '+' and not busy else None)]
        rows.extend(('web', (name, ''), '›', lambda value=name: select(value)) for name in places)
        self.dial_menu('Places', rows)
        if not places:
            self.text(200, 210, 'Open-Meteo shortcuts', 19, SOFT)
            self.text(200, 248, 'Choose a city in Weather', 17)

    def draw_weatherplace(self, now):
        self.header('Saved place')
        name = self.weather_place
        if name not in self.weather_book.places:
            self.text(200, 197, 'No saved place', 20)
            return
        self.weather_name(name, 137)
        self.text(200, 181, 'Refresh from Open-Meteo', 17, SOFT)
        def choose():
            self.push('weather')
            self.update_weather(name, switch=True)
        def forget():
            places = tuple(p for p in self.weather_book.places if p != name)
            self.save_weather(lambda current: self.back() if current else None, places=places)
        self.row_chip(238, 238, 'Use this city', choose if not {'weather', 'weatherbook'} & self.jobs.keys()
                      else None, MINT, INK, 50)
        self.row_chip(305, 208, 'Remove shortcut', forget, CARD, RED, 48, 17)

    def draw_weatherfetch(self, now):
        self.header('Update')
        request = self.weather_request
        if not request:
            self.text(200, 200, 'No request', 21, SOFT)
            return
        self.weather_name(request.city, 127)
        busy = 'weather' in self.jobs
        self.text(200, 172, 'Open-Meteo', 18, SOFT)
        self.text(200, 210, request.state+'…' if busy else 'Check city or connection', 20,
                  MINT if busy else GOLD, width=323)
        if busy:
            if request.state == 'Fetching':
                self.row_chip(293, 185, 'Cancel', self.back, height=50)
            return
        retained = self.weather_book.phone if self.weather_book.use_phone else self.forecast
        if retained:
            self.text(200, 251, 'Kept '+retained.city, 17, SOFT, width=286)
        self.pair_chip(135, 308, 126, 'Back', self.back, height=48)
        self.pair_chip(265, 308, 126, 'Retry', lambda: self.update_weather(request.city, request.switch),
                       MINT, INK, 48)

    def draw_weatherphone(self, now):
        self.header('Phone')
        b = self.weather_book
        p = b.phone
        if p:
            self.weather_name(p.city, 130)
            self.text(200, 167, 'Received · '+age_label(p.received, time.time()), 16, SOFT)
            self.row_chip(217, 246, 'View forecast' if b.use_phone else 'Use forecast',
                          lambda: self.prefer_weather(True), self.action_accent, INK, 48)
            self.pair_chip(133, 282, 128, 'Update', lambda: self.push('phoneweather'), CARD, BLUE, 48, 17)
            self.pair_chip(267, 282, 128, 'Remove', lambda: self.push('weatherforget'), CARD, RED, 48, 17)
            self.text(200, 335, 'Saved on watch' if durable_home() else 'Until reboot', 15, SOFT)
        else:
            self.text(200, 149, 'No phone forecast', 21)
            self.text(200, 202, 'Five daily ranges', 18, SOFT)
            self.row_chip(277, 222, 'Receive', lambda: self.push('phoneweather'), CARD, BLUE)

    def draw_weatherforget(self, now):
        self.header('Remove?')
        self.text(200, 144, 'Clear phone forecast?', 20)
        self.text(200, 191, 'Keep Open-Meteo data', 17, SOFT)
        self.row_chip(250, 208, 'Remove', lambda: self.prefer_weather(False, phone=None), RED, INK, 50)
        self.row_chip(312, 152, 'Cancel', self.back, CARD, BLUE, 46)

    def draw_phoneweather(self, now):
        self.header('Receive')
        link = self.link
        offer = link.weather_offer
        offer.expire()
        p = offer.sample
        if p:
            self.weather_name(p.city, 129)
            self.text(200, 166, 'Phone · '+age_label(p.received, time.time()), 16, SOFT)
            self.text(200, 204, self.weather_book.range_text(p, 0), 26)
            self.text(200, 239, p.span+' · '+('Keep on watch' if durable_home() else 'Until reboot'), 16, GOLD)
            def accept():
                if offer is not link.weather_offer or offer.expire() or p is not offer.sample:
                    return
                def applied(current):
                    if offer.sample is p:
                        offer.clear()
                    if current:
                        self.push('weather')
                self.save_weather(applied, phone=p, use_phone=True)
            if 'weatherbook' in self.jobs:
                self.text(200, 297, 'Saving…', 18, SOFT)
            else:
                self.pair_chip(135, 298, 118, 'Decline', offer.clear, CARD, RED, 50, 17)
                self.pair_chip(265, 298, 118, 'Use', accept, MINT, INK, 50, 17)
        elif offer.until:
            self.text(200, 144, 'Receiving' if offer.fields else 'Waiting for phone', 22, MINT)
            self.text(200, 193, f'{len(offer.fields)} of 4 parts', 19)
            self.text(200, 234, 'Send a weather update', 17, SOFT)
            self.chip(200, 305, 154, 'Cancel', offer.clear, CARD, RED, 50)
        else:
            self.text(200, 137, offer.error or 'Phone forecast', 21, GOLD if offer.error else MINT)
            self.text(200, 185, 'Gadgetbridge', 19)
            self.text(200, 222, 'Review before saving', 17, SOFT)
            if link.active and link.gadgetbridge:
                self.text(200, 252, 'Closes after 2 minutes', 16, SOFT)
                self.chip(200, 309, 176, 'Allow once', offer.allow, MINT, INK, 50)
            else:
                self.text(200, 263, 'Start Gadgetbridge mode', 16, GOLD)
                if self.registry.available('companion'):
                    self.chip(200, 319, 174, 'Companion', lambda: self.push('companion'), CARD, BLUE, 48, 17)

    def phone_overview(self):
        b = self.weather_book
        p = b.phone
        self.header('Weather', action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE, lambda: self.push('updates'), 22)
        self.weather_name(p.city, 126)
        i = p.today()
        if 0 <= i < len(p.codes) and time.time() >= p.received:
            self.text(200, 166, p.day(i).strftime('%a %d')+' · '+CONDITIONS[p.codes[i]], 17, SOFT)
            self.text(200, 204, b.range_text(p, i), 27)
        else:
            self.text(200, 184, 'Check forecast dates', 19, GOLD)
        self.text(200, 243, 'Daily low / high', 16, SOFT)
        self.weather_source_chip()
        self.row_chip(337, 186, p.span, lambda: self.push('weatherweek'), CARD, MINT, 46, 17)

    def draw_weatherweek(self, now):
        b = self.weather_book
        p = b.phone
        self.header(p.span if p else 'Forecast')
        if not p:
            self.text(200, 190, 'No phone forecast', 21)
            return
        count = len(p.codes)
        self.scroll_window(count, 5)
        for row in range(min(5,count)):
            i = self.scroll + row
            y = 125 + 44*row + 22*max(0,5-count)
            x = self.panel.row_inset((71, 47, 36, 52, 79)[row] if count >= 5 else 67)
            box = (x, y-20, 400-x, y+20)
            self.d.rounded_rectangle(box, 18, CARD)
            self.text(x+15, y, p.day(i).strftime('%a %d'), 16, MINT if i == p.today() else SOFT, anchor='lm')
            self.text(385-x, y, b.range_text(p, i), 16, BLUE, anchor='rm')
            def open_day(day=i):
                self.outlook_day = day
                self.push('weatherday')
            self.button(box, open_day)
        self.text(200, 348, 'Tap a day', 15, SOFT)

    def draw_weatherday(self, now):
        self.header('Daily range')
        b = self.weather_book
        p = b.phone
        if not p:
            self.text(200, 190, 'No phone forecast', 21)
            return
        i = min(self.outlook_day, len(p.codes)-1)
        self.text(200, 128, p.day(i).strftime('%a %d %b %Y'), 18, SOFT)
        self.text(200, 169, CONDITIONS[p.codes[i]], 22, BLUE)
        self.text(200, 214, b.range_text(p, i), 28)
        self.text(200, 255, 'Received · '+age_label(p.received, time.time()), 16, SOFT)
        for step, label in ((-1, 'Earlier'), (1, 'Later')):
            day = i+step
            self.pair_chip(200+step*62, 314, 114, label, (lambda n=day: setattr(self, 'outlook_day', n))
                           if 0 <= day < len(p.codes) else None, CARD, MINT, 48, 16)
