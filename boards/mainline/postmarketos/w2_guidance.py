"""Foreground trail guidance for a loaded route. No background receiver or file writes."""
from PIL import Image, ImageDraw

from w2_activity import MAX_POINTS, distance
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT
from w2_routes import length
from w2_trail import Trail


class Guidance:
    def open_trail_guide(self):
        if self.map_view and self.registry.supports('gnss'):
            self.trail = Trail(self.map_view)
            self.trail_map = False
            self.push('trailguide')

    def trail_tick(self, now):
        if self.page != 'trailguide' or not self.trail:
            return
        t = self.trail
        if self.dimmed or 'route' not in self.gps_owners or not self.gps_enabled:
            t.lost('Waiting for GPS')
            return
        event = t.observe(self.providers.read('gps', now), now)
        if event:
            self.buzz('turn')
            self.dirty = True

    def toggle_trail_map(self):
        self.trail_map = not self.trail_map

    def guide_power(self):
        live = 'route' in self.gps_owners
        self.trail.lost('Waiting for GPS')
        self.location('route', not live)

    def draw_trailguide(self, now):
        t = self.trail
        if not t:
            self.header('Trail')
            return
        live = 'route' in self.gps_owners
        self.header('Sim trail' if self.simulated_gps else 'Trail', action=True)
        if live:
            self.chip(self.panel.action_x, 75, 58, 'Cue' if self.trail_map else 'Map',
                      self.toggle_trail_map, CARD, BLUE, 42, 16)
        if not live:
            self.text(200, 124, 'Trail guide', 23, MINT)
            if t.start:
                self.text(200, 166, f'{t.size} fixes · Gaps {t.gaps}', 19)
                self.text(200, 204, 'Start kept until you leave', 17, SOFT)
            else:
                self.text(200, 166, 'Mark a start to record', 19)
                self.text(200, 204, 'Track clears when you leave', 17, SOFT)
            self.text(200, 244, 'GPS pauses on dim', 17, SOFT)
            self.text(200, 285, 'Return · Retrace' if t.start else 'Mark to retrace', 17, GOLD)
        else:
            self.draw_guidance(t, now)
            if t.reverse:
                self.pair_chip(130, 289, 132, 'Direct', lambda: t.select(True), CARD, GOLD, 44, 17)
            elif t.returning:
                self.pair_chip(130, 289, 132, 'Retrace', t.retrace if t.point else None, CARD, BLUE, 44, 17)
            else:
                self.pair_chip(130, 289, 132, 'Next cue', t.select, CARD, BLUE, 44, 17)
            if not t.start:
                self.pair_chip(270, 289, 132, 'Mark start', t.mark if t.point else None,
                               CARD, MINT if t.point else SOFT, 44, 17)
            else:
                self.pair_chip(270, 289, 132, 'To route' if t.returning else 'Return',
                               lambda: t.select(not t.returning), MINT, INK, 44, 17)
        if live and t.reverse:
            self.chip(200, 346, 174, 'End retrace', self.back, RED, INK, 44, 17)
        else:
            self.chip(200, 346, 174, 'Pause GPS' if live else 'Use GPS',
                      self.guide_power, RED if live else self.action_accent, INK, 44, 17)

    def draw_guidance(self, t, now):
        if not t.point:
            self.text(200, 136, t.status, 23, GOLD)
            self.text(200, 179, 'Direct bearing unavailable', 17, SOFT)
            self.text(200, 219, 'Gaps · '+str(t.gaps), 18)
            return
        off = t.off and not t.returning
        if t.reverse:
            status = ('Left · '+length(t.reverse.remaining) if t.reverse.remaining else
                      'Guidance stopped' if t.reverse.remaining == 0 else
                      'Waiting for second fix' if t.reverse.near == 1 else 'Check the map')
        elif t.returning:
            status = t.reverse_error or 'Direct to start'
        elif off and t.inside:
            status = 'Checking route'
        elif off:
            status = 'Off course · '+length(t.away)
        else:
            status = 'From route · '+length(t.away)
        if self.trail_map:
            self.paint_breadcrumbs(t)
            self.text(200, 218, status, 17, GOLD if off else BLUE)
        else:
            self.text(200, 121, t.goal[0], 19, BLUE, width=276)
            self.text(200, 158, t.direct(), 30, MINT, width=338)
            subtitle = 'Next recorded point' if t.reverse and t.reverse.remaining else (
                'Retrace' if t.reverse else 'Direct bearing')
            self.text(200, 188, subtitle, 15, SOFT)
            self.text(200, 216, status, 19, GOLD if off else TEXT, width=312)
        detail = 'Track full' if t.size >= MAX_POINTS else f'Gaps {t.gaps}'
        self.text(200, 245, f'±{t.error:.0f} m · {int(now-t.taken)}s old · {detail}', 16, SOFT)

    def paint_breadcrumbs(self, t):
        # North-up local view, zooming out to retain the start when nearby. No line to a direct target.
        route = t.view.route
        width = 368 if self.panel.square else 272
        canvas = Image.new('RGB', (width, 96), CARD)
        pen = ImageDraw.Draw(canvas)
        cx, cy = width//2, 48
        x0, y0 = route.project(t.point)
        span = (distance(t.goal[1], t.point) if t.reverse else
                max(t.away, distance(t.start, t.point) if t.start else 0))
        metres = next((m for m in (1, 2, 4) if span <= m*40), 8)

        def pixel(point):
            x, y = route.project(point)
            return cx+round((x-x0)/metres), cy-round((y-y0)/metres)

        def dot(point, r, color):
            x, y = pixel(point)
            pen.ellipse((x-r, y-r, x+r, y+r), color, INK)

        for lines, color in ((route.segments, BLUE), (t.lines, MINT)):
            for line in lines:
                if len(line) > 1:
                    pen.line([pixel(p) for p in line], color, 3)
                elif line:
                    dot(line[0], 2, color)
        if t.reverse and t.reverse.index:
            pen.line([pixel(p) for p in t.reverse.points[:t.reverse.index+1]], GOLD, 3)
        if t.start:
            dot(t.start, 5, GOLD)
        dot(t.goal[1], 4, GOLD)
        r = max(1, round(t.error/metres))
        pen.ellipse((cx-r, cy-r, cx+r, cy+r), outline=TEXT)
        dot(t.point, 3, MINT)
        pen.line((10, 88, 60, 88), TEXT, 2)
        self.im.paste(canvas, (200-cx, 104))
        self.text(235-cx, 176, f'{50*metres} m', 14, TEXT)
        self.text(177+cx, 119, 'N ↑', 14, TEXT)

