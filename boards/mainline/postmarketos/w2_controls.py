"""Adaptive rows for the pull-down Controls page."""
from w2_art import BLUE, CARD, MINT, SOFT, TEXT, face, glyph
from w2_layout import Panel

DEFAULTS = dict(light='Slider', volume='Slider', quiet='Medium', shortcut='Medium', modes='Medium')
SIZES = ('Big', 'Medium', 'Small', 'Hidden')
LEVELS = ('light', 'volume')
SHORTCUTS = {'Torch': 'lamp', 'Settings': 'gear', 'Alarm': 'bell', 'Music': 'music',
             'Timer': 'timer', 'Battery': 'power', 'Tally': 'graph', 'Cover': 'moon'}


def sanitize(values):
    return {key: values.get(key) if values.get(key) in (('Slider',) + SIZES if key in LEVELS else SIZES)
            else default for key, default in DEFAULTS.items()}


def clean_order(saved):
    return list(dict.fromkeys([k for k in saved if isinstance(k, str) and k in DEFAULTS] + list(DEFAULTS)))


def arrangement(layout, panel=Panel.CIRCLE, order=None):
    """Return visible rows. An oversized favorite gets its own row when space permits."""
    keys = order or DEFAULTS
    rows = [[key] for key in keys if layout[key] == 'Slider']
    tiles = [key for key in keys if layout[key] in SIZES[:3]]
    # Keep the selected study's band sizes even when a level tile moves
    # into a shortcut slot. Slider rows always precede the tiles.
    split = sum(k in LEVELS for k in tiles)
    for group in (tiles[:split], tiles[split:]):
        if not group:
            continue
        big = [k for k in group if layout[k] == 'Big']
        if len(group) == 3 and len(big) == 1:
            rows.extend([big, [k for k in group if k not in big]])
        else:
            rows.append(group)
    heights = {1: 92, 2: 78, 3: 50, 4: 40}
    h = heights.get(len(rows), 0)
    start = 104 if len(rows) == 3 else 190 - (len(rows)*(h+6)-6)//2
    if panel.square:
        h = {1: 104, 2: 92, 3: 64, 4: 46}.get(len(rows), 0)
        start = 211 - (len(rows)*(h+6)-6)//2
    for i, group in enumerate(rows):
        y = start + h//2 + i*(h+6)
        span = 368 if panel.square else (288 if y < 150 else 304)
        if len(group) > 1 and all(layout[k] == 'Small' for k in group):
            span = min(span, len(group)*88)
        if len(group) == 1 and layout[group[0]] in SIZES:
            span = {'Big': 368 if panel.square else 276, 'Medium': 188, 'Small': 112}[layout[group[0]]]
        weights = [{'Big': 1.65, 'Medium': 1.22, 'Small': 1, 'Slider': 1}[layout[k]] for k in group]
        x = 200-span//2
        for key, weight in zip(group, weights):
            width = round((span-6*(len(group)-1))*weight/sum(weights))
            yield key, (x, y-h//2, x+width, y+h//2)
            x += width+6


class Controls:
    def quick_items(self):
        shortcut = self.opts['shortcut']
        return {
            'light': ('sun', 'Brightness', lambda: self.push('light')),
            'volume': ('sound', 'Volume', lambda: self.push('sound')),
            'quiet': ('moon', 'Quiet', self.quiet),
            'shortcut': (SHORTCUTS[shortcut], shortcut, self.shortcut),
            'modes': ('grid', self.active_mode or 'Modes', lambda: self.push('modes')),
        }

    def change_level(self, key, x, start=103, end=326):
        percent = max(0, min(100, round(100*(x-start)/(end-start))))
        if key == 'light':
            self.set_level(max(5, percent))
        elif self.volume:
            self.adjust_sound(absolute=round(percent*self.volume[1]/100))
        else:
            self.push('sound')

    def slide_control(self, x, y, end_x):
        layout = self.opts['controls']
        for key, (left, top, right, bottom) in arrangement(layout, self.panel, self.opts['control_order']):
            if layout[key] == 'Slider' and left <= x <= right and top <= y <= bottom:
                start, end = (left+48, right-16) if self.panel.square else (103, 326)
                if x < start-3 and abs(end_x-x) < 10:
                    self.quick_items()[key][2]()
                else:
                    self.change_level(key, end_x, start, end)
                return True
        return False

    def draw_quick(self, now):
        self.header('Controls', action=True)
        self.icon(self.panel.action_x, 75, 'gear', BLUE, lambda: self.push('settings'), 22, title='Settings')
        self.paint_controls(self.opts['controls'], self.opts['control_order'])
        y, height = (350, 52) if self.panel.square else (318, 44)
        if self.active_mode:
            self.pair_chip(165, y, 182, self.mode_exit_text(), self.exit_mode, CARD, MINT, height, 15)
            self.pair_chip(292, y, 60, 'Edit', lambda: self.push('quickedit'), CARD, self.action_accent, height, 17)
        else:
            self.chip(200, y, 164, 'Edit', lambda: self.push('quickedit'), CARD, self.action_accent, height, 17)

    def paint_controls(self, layout, order, arranging=False):
        items = self.quick_items()
        levels = {'light': None if self.light_error else self.effective_light(self.level),
                  'volume': round(self.volume[0]*100/self.volume[1]) if self.volume else None}
        if all(size == 'Hidden' for size in layout.values()):
            self.text(200, 184, 'All controls hidden', 21)
            self.text(200, 219, 'Back to Edit' if arranging else 'Use Edit to restore', 17, SOFT)
        for key, box in arrangement(layout, self.panel, order):
            left, top, right, bottom = box
            x, y = (left+right)//2, (top+bottom)//2
            size = layout[key]
            icon, label, tap = items[key]
            name = label
            value = ''
            if key in LEVELS:
                value = 'Unavailable' if levels[key] is None else f'{levels[key]}%'
            on = (key == 'quiet' and self.inbox.is_quiet) or (key == 'modes' and self.active_mode)
            self.d.rounded_rectangle(box, min(20, (bottom-top)//2), '#20483a' if on else CARD)
            if size == 'Slider':
                level = levels[key]
                if level:
                    self.d.rounded_rectangle((left, top, left+max(8, round((right-left)*level/100)), bottom),
                                             min(18, max(4, level)), '#266450' if key == 'light' else '#234b76')
                glyph(self.im, left+26, y, icon, MINT if key == 'light' else BLUE, 24)
                self.text(left+48, y, label, 17, anchor='lm')
                self.text(right-18, y, '—' if level is None else str(level)+'%', 17, anchor='rm')
            else:
                if key in LEVELS:
                    label = ('Light' if key == 'light' else 'Vol') + (' —' if levels[key] is None else ' '+str(levels[key])+'%')
                if key == 'quiet' and on:
                    label = 'Quiet on'
                font = {'Big': 21, 'Medium': 17, 'Small': 15}[size]
                while font > 12 and face(font).getlength(label) > right-left-6:
                    font -= 1
                if bottom-top >= 50:
                    glyph(self.im, x, y-11, icon, self.action_accent, min(29, bottom-top-27))
                    y += 11
                self.text(x, y, label, font, self.action_accent if on else TEXT, width=right-left-6)
            if arranging:
                selected = self.swap_key == key
                if selected:
                    self.d.rounded_rectangle(box, min(20, (bottom-top)//2), outline=MINT, width=3)
                self.button(box, lambda k=key: self.swap_control(k), name, 'Selected' if selected else size)
            else:
                if key == 'quiet':
                    value = 'On' if on else 'Off'
                self.button(box, tap, name, value, role='switch' if key == 'quiet' else 'button')

    def begin_reorder(self):
        self.swap_layout = self.opts['controls'].copy()
        self.swap_order = self.opts['control_order'].copy()
        self.swap_key = None
        self.push('quickorder')

    def swap_control(self, key):
        layout = self.swap_layout
        first = self.swap_key
        self.dirty = True
        if first is None or (layout[first] == 'Slider') != (layout[key] == 'Slider'):
            self.swap_key = key
            return
        self.swap_key = None
        if first == key:
            return
        # Swap the content of two slots, leaving their sizes in place.
        i, j = self.swap_order.index(first), self.swap_order.index(key)
        self.swap_order[i], self.swap_order[j] = key, first
        layout[first], layout[key] = layout[key], layout[first]

    def draw_quickorder(self, now):
        def save():
            self.opts.update(controls=self.swap_layout.copy(), control_order=self.swap_order.copy())
            self.persist()
            self.back()

        key = self.swap_key
        title = 'Swap two'
        if key:
            slider = self.swap_layout[key] == 'Slider'
            choices = [k for k, size in self.swap_layout.items() if size != 'Hidden' and (size == 'Slider') == slider]
            title = ('Pick slider' if slider else 'Pick tile') if len(choices) > 1 else 'Only one'
        self.header(title)
        self.paint_controls(self.swap_layout, self.swap_order, True)
        y = 350 if self.panel.square else 318
        self.pair_chip(137, y, 116, 'Cancel', self.back, CARD, SOFT, 46, 17)
        self.pair_chip(263, y, 116, 'Save', save, CARD, MINT, 46, 17)

    def draw_quickedit(self, now):
        def select(key):
            self.quick_selection = key
            self.push('quicksize')
        def reset():
            self.opts['controls'] = DEFAULTS.copy()
            self.opts['control_order'] = list(DEFAULTS)
            self.opts['shortcut'] = 'Torch'
            self.back()
        rows = [(icon, name, self.opts['controls'][key], lambda k=key: select(k))
                for key, (icon, name, _) in self.quick_items().items()]
        rows += [('grid', 'Pinned tool', self.opts['shortcut'], lambda: self.push('quickpin')),
                 ('clock', 'Dim after', str(self.timeout)+'s', self.delay),
                 ('sliders', 'Reset layout', '', reset)]
        self.dial_menu('Edit', rows, action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, self.begin_reorder, 22, title='Reorder controls')

    def draw_quicksize(self, now):
        key = self.quick_selection
        icon, label, _ = self.quick_items()[key]
        def choose(size):
            self.opts['controls'][key] = size
            self.back()
        choices = ('Slider',) + SIZES if key in LEVELS else SIZES
        self.dial_menu(label, [(icon, size, '✓' if self.opts['controls'][key] == size else '',
                                lambda v=size: choose(v)) for size in choices])

    def draw_quickpin(self, now):
        def choose(name):
            self.opts['shortcut'] = name
            self.back()
        self.dial_menu('Pinned tool', [(icon, name, '✓' if name == self.opts['shortcut'] else '',
                                       lambda n=name: choose(n)) for name, icon in SHORTCUTS.items()])

