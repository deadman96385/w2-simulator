"""Foreground-only local route viewer, usable with no location provider."""
from PIL import Image, ImageDraw

from w2_activity import distance
from w2_guidance import Guidance
from w2_regions import Regions
from w2_render import project
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT
from w2_routes import Viewport, bearing, length, load_route, route_files


class Navigation(Guidance, Regions):
    def init_navigation(self):
        self.init_regions()
        self.trail = None
        self.route_list = []
        self.map_view = None
        self.show_map = False
        self.route_error = ''

    def open_routes(self):
        self.route_error = ''
        self.route_list = []
        self.push('routes')
        self.submit('route-files', route_files, (), lambda paths: setattr(self, 'route_list', paths or []))

    def choose_route(self, path):
        if 'route-open' in self.jobs:
            return
        generation = self.page_generation
        self.route_error = ''
        def loaded(route):
            if self.page_generation != generation or self.page != 'routes':
                return
            if route:
                self.map_view = Viewport(route)
                self.map_view.target = 1  # First saved cue, or End for a bare track.
                self.show_map = False
                self.push('routemap')
            else:
                self.route_error = 'Cannot read GPX · check file'
        self.submit('route-open', load_route, (path,), loaded)

    def draw_routes(self, now):
        self.header('Routes',action=True)
        self.icon(self.panel.action_x,75,'web',BLUE,self.browse_regions,22,title='Offline maps')
        busy = 'route-open' in self.jobs or 'route-files' in self.jobs
        self.rows([(path.stem, lambda p=path: self.choose_route(p)) for path in self.route_list],
                  'Reading…' if busy else 'Add GPX to Documents')
        if self.route_list and self.max_scroll:
            self.chip(200, 317, 197, 'Top ↑' if self.scroll == self.max_scroll else 'More ↓',
                      self.more_rows, height=43, size=16)
        if not self.route_list and not busy:
            self.row_chip(251, 202, 'Refresh', self.open_routes, CARD, BLUE, 48, 17)
        message = self.route_error or ('Reading…' if busy else 'Local GPX · 1 MiB max')
        self.text(200, 357 if self.max_scroll else 312, message, 15, GOLD if self.route_error else SOFT,
                  width=192 if self.max_scroll else 252)

    def route_fix(self, now):
        if 'route' in self.gps_owners and self.gps_enabled and not self.dimmed:
            sample = self.providers.read('gps', now)
            if sample.usable:
                return sample

    def fit_route(self, now):
        view = self.map_view
        sample = self.route_fix(now)
        if sample and distance(sample.value[:2], view.route.origin) < 300000:
            view.centre = view.route.project(sample.value[:2])
        else:
            view.centre = view.route.centre
            view.zoom = 0

    def draw_turn(self, view, fix, now):
        places = view.route.places
        name, point = places[view.target]
        def advance():
            view.target = (view.target + 1) % len(places)
            if view.zoom:
                view.centre = view.route.project(places[view.target][1])

        self.header('Simulated' if fix and self.simulated_gps else 'Saved cue' if fix else 'Preview', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('routeinfo'), 22)
        if fix:
            here = fix.value[:2]
            metres = distance(here, point)
            cue = name.casefold()
            if cue.startswith(('turn left', 'turn right')):
                sign = -1 if cue.startswith('turn left') else 1
                self.d.line([(200-22*sign, 162), (200-22*sign, 123), (200+25*sign, 123)], MINT, 8)
                self.d.line([(200+9*sign, 106), (200+26*sign, 123), (200+9*sign, 140)], MINT, 8)
            else:
                direct = f'{bearing(here, point):03d}°' if metres >= 5 else 'Near'
                self.text(200, 137, direct, 37, MINT)
            self.text(200, 192, length(metres), 35)
            self.text(200, 222, f'Direct · {int(now-fix.taken)}s old', 15, SOFT)
        else:
            self.text(200, 132, 'Route preview', 22, GOLD)
            self.text(200, 174, f'{view.target+1} / {len(places)}', 29)
            self.text(200, 211, 'Waiting for GPS' if 'route' in self.gps_owners else 'Saved waypoints', 16, SOFT)
        edge = self.panel.row_inset(60)
        self.text(200, 250, name, 21, BLUE, width=400-2*edge)
        self.button((edge, 231, 400-edge, 272), lambda: self.push('routepoints'))
        offset, width = (94, 180) if self.panel.square else (61, 114)
        self.chip(200-offset, 300, width, 'Map', lambda: setattr(self, 'show_map', True), self.action_accent, INK, 46)
        self.chip(200+offset, 300, width, 'Next ›', advance, CARD, self.action_accent, 46)

    def draw_routemap(self, now):
        view = self.map_view
        if not view:
            self.header('Routes')
            return
        route = view.route
        live = 'route' in self.gps_owners
        fix = self.route_fix(now)
        if not self.show_map:
            self.draw_turn(view, fix, now)
        else:
            y = 64 if self.panel.square else 75
            self.icon(self.panel.back_x, y, 'back', MINT, self.back, 23)
            square = self.panel.square
            self.chip(159 if square else 173, y, 105 if square else 70, '‹ Turn',
                      lambda: setattr(self, 'show_map', False), CARD, self.action_accent, 42, 16)
            self.chip(265 if square else 238, y, 92 if square else 54, 'Zoom' if view.pan_keys else 'Pan',
                      lambda: setattr(view, 'pan_keys', not view.pan_keys), CARD, BLUE, 42, 15 if square else 14)
            self.icon(self.panel.action_x, y, 'sliders', BLUE, lambda: self.push('routeinfo'), 22)
            self.draw_track_map(view, route, fix, live, now)
        y = 368 if self.panel.square else 351
        if self.registry.supports('gnss'):
            self.chip(200, y, 246 if self.panel.square else 171, 'Stop GPS' if live else 'Use GPS',
                      lambda: self.location('route', not live), RED if live else self.action_accent,
                      INK, 42, 16)
        else:
            self.text(200, y, 'Offline only', 16, SOFT)

    def draw_track_map(self, view, route, fix, live, now):
        left, top, right, bottom = self.panel.map_rect
        view.resize(right-left, bottom-top)
        canvas = Image.new('RGB', (view.width, view.height), CARD)
        pen = ImageDraw.Draw(canvas)
        view.angle = 0
        if fix:
            lat, lon, speed, course = fix.value
            if view.course_up and speed is not None and speed >= 1 and course is not None:
                view.angle = course
        for segment in route.segments:
            pixels = project(view, segment)
            if len(pixels) > 1:
                pen.line(pixels, BLUE, width=4)
            for x, y in (pixels[0], pixels[-1]):
                pen.ellipse((x-3, y-3, x+3, y+3), BLUE)
        name, point = route.places[view.target]
        for _, pos in route.places:
            x, y = view.pixel(pos)
            pen.ellipse((x-3, y-3, x+3, y+3), GOLD)
        x, y = view.pixel(point)
        pen.ellipse((x-8, y-8, x+8, y+8), GOLD, INK, 2)
        status = 'Route preview · ' + name
        if fix:
            here = lat, lon
            x, y = view.pixel(here)
            pen.ellipse((x-6, y-6, x+6, y+6), MINT, TEXT, 2)
            dist = distance(here, point)
            direct = f'{bearing(here, point):03d}°' if dist >= 5 else 'Near'
            prefix = 'Sim · ' if self.simulated_gps else ''
            status = f'{prefix}Direct {direct} · {length(dist)} · {int(now-fix.taken)}s'
            if not (0 <= x < view.width and 0 <= y < view.height):
                status = 'Off screen · ' + status
        elif live:
            status = 'Route preview · Waiting for GPS'
        self.im.paste(canvas, (left, top))
        self.d.rounded_rectangle((left+3, top+3, left+82, top+28), 10, INK)
        self.text(left+43, top+15, f'{round(view.angle)%360}° ↑' if view.angle else 'N ↑', 15, TEXT)
        self.text(200, bottom+15, status, 16, MINT if fix else SOFT, width=368 if self.panel.square else 322)
        dx, width, y = (132, 104, 319) if self.panel.square else (98, 62, 302)
        if view.pan_keys:
            # Match the translation of a drag by one third of the visible map.
            pitch = 94 if self.panel.square else 67
            for i, (arrow, east, north) in enumerate((('←', -1, 0), ('↑', 0, 1), ('↓', 0, -1), ('→', 1, 0))):
                x = 200 + round((i-1.5)*pitch)
                self.chip(x, y, pitch-8, arrow,
                          lambda e=east, n=north: view.pan(-e*view.width/3, n*view.height/3),
                          CARD, self.action_accent, 44, 22)
            return
        self.chip(200-dx, y, width, '−', lambda: view.magnify(-1), CARD, self.action_accent, 43, 24)
        self.chip(200, y, 121, 'Centre' if fix else 'Fit', lambda: self.fit_route(now), CARD, self.action_accent, 43, 17)
        self.chip(200+dx, y, width, '+', lambda: view.magnify(1), CARD, self.action_accent, 43, 24)

    def draw_routeinfo(self, now):
        view = self.map_view
        if not view:
            self.header('Route')
            return
        route = view.route
        def toggle():
            view.course_up = not view.course_up
        items = [
            ('gps', 'Waypoints', str(len(route.places)), lambda: self.push('routepoints')),
            ('sliders', 'Orientation', 'Course' if view.course_up else 'North', toggle),
            ('graph', 'Overview', length(route.metres), lambda: self.push('routedetail')),
            ('grid', 'Fit all', '', self.reset_map),
        ]
        if self.registry.supports('gnss'):
            items.insert(3, ('gps', 'Trail guide', '›', self.open_trail_guide))
        items.append(('web','Offline maps','GPX',lambda: self.browse_regions(route=route)))
        self.dial_menu('Route', items)

    def reset_map(self):
        self.map_view.centre = self.map_view.route.centre
        self.map_view.zoom = 0
        self.back()

    def draw_routedetail(self, now):
        self.header('Overview')
        if self.map_view:
            route = self.map_view.route
            for i, label in enumerate((route.title, length(route.metres),
                                       'Segments · ' + str(len(route.segments)),
                                       'Source · ' + (route.credit or 'Unknown'),
                                       'Gold target · green GPS', 'Blue track · gaps omitted')):
                self.text(200, 128+40*i, label, 18 if i < 2 else 16,
                          MINT if i < 2 else SOFT, width=250 if i == 5 else 304)

    def draw_routepoints(self, now):
        if not self.map_view:
            self.header('Waypoints')
            return
        view = self.map_view
        def select(i):
            view.target = i
            view.centre = view.route.project(view.route.places[i][1])
            self.push('routemap')
        self.dial_menu('Waypoints', [
            ('gps', name, str(i+1), lambda n=i: select(n)) for i, (name, _) in enumerate(view.route.places)
        ])
