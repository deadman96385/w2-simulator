"""Swipeable watch-face pages. Only sample the visible page while awake."""

from w2_art import CARD, SLATE, MINT, BLUE, PINK, SOFT, LILAC, GOLD, glyph
from w2_device import attitude
from w2_everyday import local_day
import time


class Glances:
    @property
    def visible_page(self):
        return self.widgets[self.widget] if self.page == 'widgets' else self.page

    def advance_widget(self, step=1):
        index = self.widget + step
        if 0 <= index < len(self.widgets):
            self.widget = index
            self.scroll = 0
            self.page_generation += 1
            self.next_stats = 0
            self.today_generation += 1
            self.today_refresh = 0
        else:
            self.go('home')

    def glance_tick(self, now):
        if self.page != 'widgets' or self.dimmed or now < self.next_stats:
            return
        if self.visible_page == 'links':
            for key in ('wifi', 'bluetooth', 'usb'):
                if self.registry.available(key):
                    self.refresh_hardware(key)
            self.next_stats = now + 10

    def draw_glance(self, now):
        page = self.visible_page
        if page in ('calendar', 'power', 'timer', 'today'):
            getattr(self, 'draw_' + page)(now)
        else:
            getattr(self, 'glance_' + page)()

    def glance_row(self, y, icon, color, name, value, page):
        # The wide middle of the round display leaves room for status text.
        left = self.panel.row_inset(61 if y < 150 or y > 260 else 42)
        rect = (left, y - 25, 400 - left, y + 25)
        self.d.rounded_rectangle(rect, 24, CARD)
        glyph(self.im, left + 27, y, icon, color, 25)
        self.text(left + 49, y, name, 17, anchor='lm')
        self.text(381 - left, y, value, 16, color, anchor='rm', width=400 - 2 * left - 167)
        self.button(rect, self.show_axis if page == 'motion' else lambda: self.push(page))

    def glance_links(self):
        self.header('Connections')
        for i, (page, icon, color, name) in enumerate((
            ('wifi', 'wifi', BLUE, 'Wi-Fi'),
            ('bluetooth', 'bt', LILAC, 'Bluetooth'),
            ('gps', 'gps', MINT, 'GPS'),
            ('usb', 'grid', GOLD, 'USB'),
        )):
            if not self.registry.available(page):
                continue
            if page == 'gps':
                value = 'Running' if self.gps_enabled else 'Off'
            else:
                value = self.data.get(page, 'Reading…') or 'Unavailable'
                if page == 'usb' and value in ('ecm', 'rndis', 'serial'):
                    value = value.upper()
            self.glance_row(131 + i * 58, icon, color, name, value, page)

    def glance_activity(self):
        self.header('Activity', action=True)
        self.icon(self.panel.action_x, 75, 'stop', MINT, lambda: self.push('workout'), 22)
        count = self.data.get('steps')
        target, title = 'steps', 'DEVICE STEPS'
        if self.daily.tracking:
            day = self.daily.days.get(local_day(time.time()))
            count = str(day.steps) if day and day.steps is not None else ''
            target, title = 'daylog', 'TODAY · PARTIAL' if day and day.gap_count else 'TODAY'
        self.text(200, 128, title, 17, MINT)
        if count and str(count).isdigit():
            self.text(200, 181, f'{int(count):,}', 56 if len(str(count)) < 7 else 35, width=324)
        else:
            self.text(200, 181, 'No step data' if 'steps' in self.data else 'Reading…', 24, SOFT)
        self.button((63, 105, 337, 216), lambda: self.push(target))
        self.glance_row(247, 'hand', BLUE, 'Motion',
                        attitude(self.data['accel']) if self.data.get('accel') else 'No data', 'motion')
        self.chip(140, 306, 112, 'Goal rings', lambda: self.push('goalrings'), CARD, MINT, 48, 16)
        self.chip(260, 306, 116, 'Toolwatch', lambda: self.push('sensors'), CARD, MINT, 48, 16)

    def glance_audio(self):
        self.header('Audio', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', MINT, lambda: self.push('audiocenter'), 22)
        p = self.player
        if self.take:
            icon, title, page = 'mic', self.memo_title, 'recorder'
        elif self.radio.fd is not None:
            icon, title, page = 'radio', f'{self.radio.station / 100:.2f} MHz', 'fm'
        elif self.mpd_playing:
            icon, title, page = 'music', self.mpd_status.partition('\n')[0] or 'MPD', 'mpd'
        elif self.pod_job:
            icon, title, page = 'music', self.episode.path.stem, 'podcasts'
        elif p.job and p.tracks:
            icon, title, page = 'music', ('Paused · ' if p.paused else '') + p.tracks[p.index].stem, 'music'
        else:
            icon, title, page = 'sound', 'Speaker level', 'sound'
        box = (51, 111, 349, 184)
        self.d.rounded_rectangle(box, 28, CARD)
        glyph(self.im, 88, 148, icon, MINT, 34)
        self.text(118, 148, title, 20, MINT, anchor='lm', width=209)
        self.button(box, lambda: self.push(page))
        shortcuts = (
            (127, 226, 'Music', 'music', LILAC), (273, 226, 'FM radio', 'fm', BLUE),
            (136, 294, 'Record', 'recorder', PINK), (264, 294, 'MPD', 'mpd', GOLD),
        )
        for x, y, name, dest, color in shortcuts:
            if not self.registry.available(dest):
                continue
            row = [item for item in shortcuts if item[1] == y and self.registry.available(item[3])]
            if len(row) == 1:
                x = 200
            width = 242 if len(row) == 1 else 138 if y == 226 else 120
            self.chip(x, y, width, name, lambda p=dest: self.push(p), CARD, color, 58, 18)

    def glance_system(self):
        self.header('System')
        _, busy, avail, total = self.cpu
        used = 100 - round(100 * avail / total) if total and avail is not None else None
        for y, name, value, color, page in (
            (132, 'CPU busy', busy, MINT, 'monitor'),
            (205, 'RAM used', used, BLUE, 'system'),
        ):
            self.text(69, y, name, 20, anchor='lm')
            self.text(331, y, f'{value}%' if value is not None else '—', 21, color, anchor='rm')
            self.d.rounded_rectangle((68, y + 21, 332, y + 34), 6, SLATE)
            if value:
                self.d.rounded_rectangle((68, y + 21, 68 + round(2.64 * value), y + 34), 6, color)
            self.button((56, y - 23, 344, y + 43), lambda p=page: self.push(p))
        self.pair_chip(134, 295, 123, 'Storage', lambda: self.push('storage'), height=56, size=17)
        self.pair_chip(266, 295, 123, 'Speed', lambda: self.push('performance'), height=56, size=17)
