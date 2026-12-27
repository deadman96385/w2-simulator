"""Local sun-path estimates for saved cities. No GPS subscription."""
import calendar
import datetime as dt
import math
import time
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from PIL import Image, ImageDraw

from w2_art import BLUE, CARD, GOLD, INK, MINT, SOFT, TEXT
from w2_actions import Action
from w2_preferences import stage_preferences

# City centers, east positive. Use the named zone separately for each event.
PLACES = {
    'London': ('Europe/London', 51.51, -.13),
    'New York': ('America/New_York', 40.71, -74.01),
    'Chicago': ('America/Chicago', 41.88, -87.63),
    'Denver': ('America/Denver', 39.74, -104.99),
    'Los Angeles': ('America/Los_Angeles', 34.05, -118.24),
    'São Paulo': ('America/Sao_Paulo', -23.55, -46.63),
    'Paris': ('Europe/Paris', 48.86, 2.35),
    'Cairo': ('Africa/Cairo', 30.04, 31.24),
    'Delhi': ('Asia/Kolkata', 28.61, 77.21),
    'Shanghai': ('Asia/Shanghai', 31.23, 121.47),
    'Tokyo': ('Asia/Tokyo', 35.68, 139.69),
    'Sydney': ('Australia/Sydney', -33.87, 151.21),
    'Auckland': ('Pacific/Auckland', -36.85, 174.76),
    'Tromsø': ('Europe/Oslo', 69.65, 18.96),
}


@lru_cache(maxsize=32)
def solar_cycle(name, day, zenith=90.833):
    # NOAA fractional-year approximation, evaluated at noon.
    # https://gml.noaa.gov/grad/solcalc/solareqns.PDF
    zone, latitude, longitude = PLACES[name]
    lat = math.radians(latitude)
    a = math.tau*(day.timetuple().tm_yday-1)/(366 if calendar.isleap(day.year) else 365)
    c, s = math.cos, math.sin
    equation = 229.18*(.000075+.001868*c(a)-.032077*s(a)-.014615*c(2*a)-.040849*s(2*a))
    decl = (.006918-.399912*c(a)+.070257*s(a)-.006758*c(2*a)+.000907*s(2*a)
            -.002697*c(3*a)+.00148*s(3*a))
    cosine = (c(math.radians(zenith))-s(lat)*s(decl))/(c(lat)*c(decl))
    if abs(cosine) > 1:
        return 'Polar day' if cosine < 0 else 'Polar night'
    half = 4*math.degrees(math.acos(cosine))
    noon = 720-4*longitude-equation
    start = dt.datetime.combine(day, dt.time(), dt.timezone.utc)
    def local(minutes):
        return (start+dt.timedelta(minutes=round(minutes))).astimezone(ZoneInfo(zone))
    return local(noon-half), local(noon+half)


def minute_of_day(event):
    return event.hour*60+event.minute


def sunlight(name, day, zenith=90.833):
    """Rise and set for one solar cycle, in local clock minutes."""
    cycle = solar_cycle(name, day, zenith)
    return cycle if isinstance(cycle, str) else tuple(map(minute_of_day, cycle))


@lru_cache(maxsize=24)
def solar_events(city, day, zenith=90.833):
    # At high latitudes an evening crossing can belong to the next civil day.
    found = []
    for delta in (-1, 0, 1):
        cycle = solar_cycle(city, day+dt.timedelta(days=delta), zenith)
        if isinstance(cycle, tuple):
            found.extend((event, index == 0) for index, event in enumerate(cycle) if event.date() == day)
    return tuple(sorted(found, key=lambda item: item[0].timestamp()))


def sun_state(city, local):
    """Find the next crossing in elapsed time, including a zone change overnight."""
    day = local.date()
    now = local.replace(second=0, microsecond=0).timestamp()
    today = solar_events(city, day)
    cycle = solar_cycle(city, day)
    if not today and isinstance(cycle, str):
        return path_state(minute_of_day(local), cycle)
    events = (solar_events(city, day-dt.timedelta(days=1)) + today
              + solar_events(city, day+dt.timedelta(days=1)))
    before = next(((e.timestamp(), rise) for e, rise in reversed(events) if e.timestamp() <= now), None)
    after = next(((e.timestamp(), rise) for e, rise in events if e.timestamp() > now), None)
    if before is not None:
        light = before[1]
    elif after is not None:
        light = not after[1]
    else:
        light = True  # A set after midnight and no new crossing on this date.
    fraction = minute_of_day(local)/1440
    if before and after:
        fraction = (now-before[0])/(after[0]-before[0])
    if not after:
        return fraction, light, 'No sunset today' if light else 'No sunrise today'
    left = round((after[0]-now)/60)
    label = f'{left//60}h {left%60:02}m'
    return fraction, light, label+' of light left' if light else 'Sunrise in '+label


def date_shift(day, unit, amount):
    if unit == 'Day':
        result = day+dt.timedelta(days=amount)
    else:
        months = day.year*12+day.month-1+amount*(12 if unit == 'Year' else 1)
        year, month = divmod(months, 12)
        result = dt.date(year, month+1, min(day.day, calendar.monthrange(year, month+1)[1]))
    return result if 1970 <= result.year <= 2099 else day


def local_preview(day, at, zone):
    # Select the first occurrence of a repeated time. The timestamp round trip
    # moves a time in a spring gap forward by the size of that gap.
    wall = dt.datetime.combine(day, dt.time(at.hour, at.minute), zone)
    return dt.datetime.fromtimestamp(wall.timestamp(), zone)


def hm(value):
    return f'{value//60:02}:{value%60:02}'


def path_state(minutes, times):
    if isinstance(times, str):
        return minutes/1440, times == 'Polar day', times
    rise, setting = times
    span = (setting-rise) % 1440
    distance = (minutes-rise) % 1440
    day = distance < span
    left = ((setting if day else rise)-minutes) % 1440
    label = f'{left//60}h {left%60:02}m'
    return (distance/span if day else (distance-span)/(1440-span), day,
            label+' of light left' if day else 'Sunrise in '+label)


@lru_cache(maxsize=1)
def sky(fraction, day):
    twilight = day and (fraction < .09 or fraction > .91)
    top, base = (('#3a335c', '#ffbc76') if twilight else ('#133d69', '#a5e2dd') if day
                 else ('#090e26', '#605892'))
    im = Image.new('RGB', (400, 400), '#0c1829')
    d = ImageDraw.Draw(im)
    a, b = [bytes.fromhex(c[1:]) for c in (top, base)]
    for y in range(240):
        d.line((0, y, 399, y), tuple(round(i+(j-i)*y/240) for i, j in zip(a, b)))
    for x in range(68, 333, 9):
        u = (x-68)/264
        y = 208-round(351*u*(1-u))
        d.ellipse((x-1, y-1, x+1, y+1), TEXT)
    x, y = 68+round(264*fraction), 208-round(351*fraction*(1-fraction))
    d.ellipse((x-17, y-17, x+17, y+17), '#fff0ae' if day else '#dfdeff')
    d.polygon([(0, 156), (81, 202), (120, 180), (166, 219), (238, 201), (264, 175),
               (293, 196), (347, 165), (400, 152), (400, 236), (0, 236)],
              '#79465e' if twilight else '#437990' if day else '#313460')
    d.polygon([(0, 180), (156, 225), (227, 218), (400, 179), (400, 239), (0, 239)], '#142942')
    d.polygon([(0, 196), (120, 227), (200, 232), (296, 221), (400, 193),
               (400, 242), (0, 242)], '#0c1829')
    return im


class SunPages:
    def init_sun(self):
        if self.opts['sun_city'] not in PLACES:
            zone = self.opts['world_pin'] or self.opts['zone']
            self.opts['sun_city'] = next((k for k, v in PLACES.items() if v[0] == zone), 'London')
        self.sun_preview = None
        self.sun_date = dt.date.today()
        self.sun_pending = self.opts['sun_city']
        self.sun_error = ''
        self.sun_event = None

    def sun_today(self):
        try:
            return dt.datetime.fromtimestamp(time.time(), ZoneInfo(PLACES[self.opts['sun_city']][0]))
        except (ZoneInfoNotFoundError, ValueError, OSError, OverflowError):
            return None

    def draw_daylight(self, now):
        name = self.opts['sun_city']
        current = self.sun_today()
        if not current:
            self.header('Daylight')
            self.text(200, 165, 'Zone unavailable', 21)
            self.row_chip(246, 190, 'Choose city', lambda: self.push('suncities'))
            return
        local = self.sun_preview or current
        day = local.date()
        minute = minute_of_day(local)
        u, light, note = sun_state(name, local)
        self.im.paste(sky(u, light))
        self.icon(self.panel.back_x, 75, 'back', MINT, self.back, 23)
        self.chip(200 if self.panel.square else 218, 74, 164, name+'  ▾', lambda: self.push('suncities'),
                  INK, TEXT, 45, 17, spec=Action('sun.city', 'Choose city', 'daylight', value=name))
        def pick():
            self.sun_date = day
            self.push('sundate')
        label = day.strftime('%d %b %Y')+' · '+local.tzname()
        self.chip(200, 196, 206, label, pick, INK, BLUE if self.sun_preview else SOFT, 42, 15,
                  spec=Action('sun.date', 'Choose date', 'daylight', value=label))
        for step, arrow, action in ((-30, '‹', '30 minutes earlier'), (30, '›', '30 minutes later')):
            offset = 145 if self.panel.square else 107
            x = 200-offset if step < 0 else 200+offset
            target = dt.datetime.fromtimestamp(local.timestamp()+step*60, local.tzinfo)
            def move(at=target):
                self.sun_preview = at
            self.chip(x, 254, 72 if self.panel.square else 54, arrow,
                      move if 1970 <= target.year <= 2099 else None, CARD, TEXT, 46, 32,
                      spec=Action(f'sun.shift.{step}', action, 'daylight'))
        self.text(200, 254, hm(minute), 36, TEXT if self.sun_preview is None else BLUE)
        def reset():
            self.sun_preview = None
        self.button((130, 231, 270, 277), reset, 'Return to now', hm(minute))
        self.text(200, 298, note, 23, GOLD, width=294)
        events = solar_events(name, day)
        if not events:
            self.text(200, 338, 'Sun times', 21, MINT)
        else:
            for rising, x, icon in ((True, 146, '↑'), (False, 254, '↓')):
                matches = [event for event, up in events if up == rising]
                at = next((event for event in matches if event >= local), matches[-1] if matches else None)
                self.text(x, 335, icon+(hm(minute_of_day(at)) if at else '—'), 22, MINT)
        self.button((96, 314, 304, 357), lambda: self.push('suntimes'), 'Sun times', note)

    def draw_sundate(self, now):
        self.header('Preview date')
        selected = self.sun_date
        for i, (unit, value) in enumerate((('Day', selected.strftime('%a %d')),
                                          ('Month', selected.strftime('%B')), ('Year', str(selected.year)))):
            y = 131+56*i
            for delta, name, arrow in ((-1, 'Previous ', '‹'), (1, 'Next ', '›')):
                x = 58 if self.panel.square else 86
                target = date_shift(selected, unit, delta)
                def change(day=target):
                    self.sun_date = day
                self.chip(x if delta < 0 else 400-x, y, 72 if self.panel.square else 52, arrow,
                          change if target != selected else None, height=48, size=28,
                          spec=Action(f'sun.{unit}.{delta}', name+unit.lower(), 'sundate', value=value))
            self.text(200, y, value, 20, width=166)
        def view():
            local = self.sun_preview or self.sun_today()
            if local:
                self.sun_preview = local_preview(selected, local, local.tzinfo)
            self.back()
        def reset():
            self.sun_preview = None
            self.back()
        self.pair_chip(139, 311, 112, 'Today', reset, height=50, size=17)
        self.pair_chip(261, 311, 112, 'Preview', view, MINT, INK, 50, 17)

    def select_sun_city(self, name):
        self.sun_pending = name
        self.sun_error = ''
        try:
            zone = ZoneInfo(PLACES[name][0])
            old = self.sun_preview
            preview = local_preview(old.date(), old, zone) if old else None
            self.capture_settings()
            stage_preferences(self, {**self.opts, 'sun_city': name})
        except ZoneInfoNotFoundError:
            self.sun_error = 'Zone unavailable'
        except (ValueError, OSError, OverflowError):
            self.sun_error = 'Check storage' if self.compatible else 'Newer settings format'
        if self.sun_error:
            if self.page != 'suncityerror':
                self.push('suncityerror')
            return
        self.opts['sun_city'] = name
        self.sun_preview = preview
        self.go('daylight')

    def draw_suncityerror(self, now):
        self.header('City not saved')
        self.text(200, 142, self.sun_pending, 24, width=289)
        self.text(200, 191, self.sun_error, 18, GOLD)
        self.row_chip(256, 184, 'Retry', lambda: self.select_sun_city(self.sun_pending), MINT, INK, 50)
        self.chip(200, 318, 174, 'Choose city', self.back, height=48, size=17)

    def draw_suncities(self, now):
        self.dial_menu('Daylight city', [
            ('sun', name, '✓' if self.opts['sun_city'] == name else '', lambda n=name: self.select_sun_city(n))
            for name in PLACES])

    def draw_suntimes(self, now):
        city = self.opts['sun_city']
        local = self.sun_preview or self.sun_today()
        if not local:
            self.header('No zone')
            return
        def detail(name, event):
            self.sun_event = name, event
            self.push('sunevent')
        rows = []
        for angle, rising, name in ((96, True, 'Dawn'), (90.833, True, 'Sunrise'),
                                    (90.833, False, 'Sunset'), (96, False, 'Dusk')):
            events = solar_events(city, local.date(), angle)
            matches = [at for at, up in events if up == rising]
            for index, event in enumerate(matches or [None]):
                title = name if len(matches) <= 1 else f'{name} {index+1}'
                rows.append(('sun' if rising else 'moon', title, hm(minute_of_day(event)) if event else '—',
                             (lambda n=title, at=event: detail(n, at)) if event else None))
        self.dial_menu(city, rows)
        if not self.max_scroll:
            self.text(200, 349, local.strftime('%d %b')+' · Local estimates', 15, SOFT, width=206)

    def draw_sunevent(self, now):
        if self.sun_event is None:
            self.header('Sun times')
            self.text(200, 180, 'No event selected', 19, SOFT)
            self.row_chip(258, 216, 'Choose time', lambda: self.go('suntimes'), MINT, INK, 48, 18)
            return
        name, event = self.sun_event
        self.header(name)
        self.text(200, 122, self.opts['sun_city'], 19, SOFT, width=259)
        self.text(200, 171, hm(minute_of_day(event)), 46, MINT)
        self.text(200, 221, event.strftime('%d %b %Y · %Z'), 18, width=289)
        self.text(200, 253, 'City center estimate', 16, SOFT)
        def preview():
            self.sun_preview = event
            self.go('daylight')
        self.row_chip(312, 194, 'Preview time', preview, MINT, INK, 50, 18)
