"""Per-style shortcut placement and freshness of the two active face fields."""
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, SOFT
from w2_preferences import stage_preferences


def age(seconds):
    if seconds < 0:
        return 'Check clock'
    if seconds < 60:
        return f'{int(seconds)}s ago'
    if seconds < 3600:
        return f'{int(seconds//60)}m ago'
    if seconds < 86400:
        return f'{int(seconds//3600)}h ago'
    return f'{int(seconds//86400)}d ago'


class FaceOptions:
    @property
    def live_style(self):
        if self.template:
            return self.template.data['foreground']['style']
        return 'Analog' if self.analog else 'Digital'

    @property
    def live(self):
        return self.opts[self.live_style.lower() + '_live']

    def order_shortcuts(self):
        # Freeze positions even when a running activity finishes in the picker.
        options = self.live_options()
        active = [self.live_key(route) for _, _, route in self.ongoing()]
        keys = dict.fromkeys([*self.live['order'], *active, *options])
        self.shortcut_list = tuple(k for k in keys if k in options)
        self.push('liveorder')

    def draw_liveorder(self, now):
        options = self.live_options()
        rows = [('back', 'Automatic', '›' if self.live['order'] else 'On',
                 (lambda: self.move_shortcut(None)) if self.live['order'] else None)]
        for i, key in enumerate(self.shortcut_list):
            icon, title = options.get(key, ('grid', 'Removed'))
            rows.append((icon, title, str(i+1), (lambda k=key: self.move_shortcut(k)) if key in options else None))
        self.dial_menu(self.live_style + ' order', rows)

    def move_shortcut(self, key):
        if self.page != 'liveorder' or (key is not None and key not in self.shortcut_list):
            return
        self.move_key = key
        self.move_index = self.shortcut_list.index(key) if key else 0
        self.move_original = self.live_style, tuple(self.live['order'])
        self.move_error = ''
        self.push('liveplace')

    def save_position(self):
        if self.page != 'liveplace' or self.dimmed or not self.move_original:
            return
        order = list(self.shortcut_list)
        if (set(order) != set(self.live_options()) or
                self.move_original != (self.live_style, tuple(self.live['order']))):
            self.move_error = 'Tasks changed · reopen'
            return
        if self.move_key:
            order.remove(self.move_key)
            order.insert(self.move_index, self.move_key)
        else:
            order = []
        self.capture_settings()
        key = self.live_style.lower() + '_live'
        try:
            stage_preferences(self, {**self.opts, key: dict(self.live, order=order)})
        except (OSError, ValueError):
            self.move_error = 'Check storage · retry' if self.compatible else 'Newer settings format'
            return
        self.live['order'] = order
        self.back()
        if order:
            self.shortcut_list = tuple(order)
            self.scroll = max(0, self.move_index-1)
        else:
            self.back()

    def draw_liveplace(self, now):
        self.header('Move task' if self.move_key else 'Automatic?')
        if self.move_key:
            name = self.live_options().get(self.move_key, ('', 'Removed'))[1]
            self.text(200, 124, name, 21, width=250)
            count = len(self.shortcut_list)
            def step(delta):
                self.move_index = max(0, min(count-1, self.move_index+delta))
            self.text(200, 160, f'{self.live_style}  ·  {self.move_index+1} of {count}', 17, BLUE)
            self.pair_chip(128, 205, 132, 'Earlier', lambda: step(-1), CARD, BLUE, 46, 17)
            self.pair_chip(272, 205, 132, 'Later', lambda: step(1), CARD, BLUE, 46, 17)
            self.pair_chip(128, 259, 132, 'First', lambda: step(-count), CARD, BLUE, 46, 17)
            self.pair_chip(272, 259, 132, 'Last', lambda: step(count), CARD, BLUE, 46, 17)
        else:
            self.text(200, 146, self.live_style + ' shortcuts', 21)
            self.text(200, 187, 'Use the default task order?', 17, SOFT)
            self.text(200, 228, 'Hidden tasks stay hidden', 17, SOFT)
        if self.move_error:
            self.text(200, 298, self.move_error, 15, GOLD, width=250)
        self.pair_chip(152, 338, 92, 'Cancel', self.back, CARD, SOFT, 44, 16)
        self.pair_chip(248, 338, 92, 'Save', self.save_position, MINT, INK, 44, 16)

    def field_status(self, key, now):
        if key not in self.registry.fields:
            return 'Unavailable · fallback'
        if key == 'sensors':
            sample = self.providers.read('steps', now)
            if sample.quality == 'simulated':
                return 'Simulated'
            if sample.usable and sample.value not in (None, ''):
                return 'Sensor · ' + age(now-sample.taken)
            return {'loading': 'Reading…', 'stale': 'Expired'}.get(sample.quality, 'No reading')
        if key == 'power':
            if not self.good_charge or self.charge_label() == '—':
                return 'No reading'
            return 'Battery · ' + age(time.clock_gettime(time.CLOCK_BOOTTIME)-self.good_charge[0])
        if key == 'weather':
            book = self.weather_book
            stamp = book.phone.received if book.use_phone else self.forecast_when
            if not stamp:
                return 'Age unknown' if self.weather_field() != 'Weather —' else 'No forecast'
            source = 'Phone' if book.use_phone else 'Open-Meteo'
            if self.weather_field() == 'Weather —':
                source = 'Unavailable'
            return source + ' · ' + age(time.time()-stamp)
        return 'Watch clock' if key in ('calendar', 'world', 'today') else 'Local app'

    def draw_facestatus(self, now):
        self.header('Field status')
        for y, label, key in zip((148, 262), ('Top', 'Bottom'), self.face_keys):
            title = self.registry.fields.get(key)
            action = (lambda k=key: self.push(k)) if title else None
            self.row_chip(y, 262, label + ' · ' + (title or 'Missing'), action, CARD, BLUE, 50, 18)
            self.text(200, y+48, self.field_status(key, now), 17, SOFT, width=260)
