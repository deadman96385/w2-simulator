"""Connected devices use the current W2 Link grant and real receiver state."""
from math import ceil

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT, glyph
from w2_find import elapsed
from w2_find_pages import target
from w2_home_link import (ARMED, OFF, READY, QUEUED, ON, RUN, REFRESH, UNAVAILABLE,
                          SWITCH_OFF, SWITCH_ON, NO_LEVEL, describe)


class ConnectedPages:
    def draw_devices(self, now):
        link = self.link
        self.dial_menu('Devices', [
            ('lamp', 'Smart home', '›', lambda: self.push('smart')),
            ('photo', 'Camera', '›', lambda: self.push('phonecamera')),
            ('download', 'Transfers', '›', lambda: self.push('phonefile')),
            ('phone', 'Find devices', '›', lambda: self.push('finddevices')),
        ])
        self.text(200, 349, target(link), 15, SOFT, width=184)

    def home_setup(self):
        home = self.link.home
        if home.phase not in (OFF, ARMED):
            return False
        self.header('Smart home')
        if home.phase == ARMED:
            self.text(200, 141, 'Waiting for phone', 22, MINT)
            self.text(200, 185, 'W2 Link → Smart home', 18)
            self.text(200, 222, 'Share favorites', 18, BLUE)
            self.text(200, 252, f'{max(0, ceil(home.until-elapsed()))}s left', 16, SOFT)
            self.row_chip(307, 183, 'Cancel', home.end, CARD, RED, 48)
            return True
        self.text(200, 134, target(self.link), 18, BLUE, width=248)
        self.text(200, 177, home.notice or 'Home Assistant', 22, GOLD if home.notice else MINT)
        self.text(200, 216, 'Lights and scenes · 5 min', 18)
        self.text(200, 247, 'Ends on exit or screen dim', 16, SOFT)
        if self.page != 'smart':
            self.row_chip(305, 186, 'Return', self.back, height=49)
        elif home.eligible():
            self.row_chip(305, 186, 'Allow once', home.arm, MINT, INK, 49)
        else:
            hint = 'Use W2 Link' if self.link.gadgetbridge else 'Connect phone first'
            self.text(200, 303, hint, 18, GOLD)
        return True

    def draw_smart(self, now):
        if self.home_setup():
            return
        home = self.link.home
        self.header('Favorites', action=True)
        revision = home.revision
        enabled = home.phase == READY
        self.icon(self.panel.action_x, 75, 'download', BLUE if enabled else SOFT,
                  (lambda: home.request(0, REFRESH, revision)) if enabled else None, 22, title='Refresh')
        for i, (label, scene) in enumerate(home.names):
            y = 136 + 69*i
            x = self.panel.row_inset((69, 45, 68)[i])
            level = home.states[i]
            offline = level == UNAVAILABLE
            color = SOFT if offline else BLUE if scene else GOLD if level not in (0, SWITCH_OFF) else TEXT
            box = (x, y-30, 332-x, y+30)
            self.d.rounded_rectangle(box, 19, CARD)
            glyph(self.im, x+24, y, 'moon' if scene else 'lamp', color, 22)
            self.text(x+44, y-10, label, 19, TEXT, anchor='lm', width=280-2*x)
            note = 'Scene' if scene and not offline else describe(level)
            self.text(x+44, y+12, note, 15, color, anchor='lm', width=280-2*x)
            def select(index=i, is_scene=scene):
                if home.revision == revision and home.phase == READY:
                    self.home_slot = index
                    self.push('smartscene' if is_scene else 'smartlight')
            if enabled and not offline:
                self.button(box, select, label, note)
            op = ON if level in (0, SWITCH_OFF) else 0
            button = '›' if scene else 'On' if op else 'Off'
            action = select if scene else lambda j=i, cmd=op: home.request(j, cmd, revision)
            self.chip(370-x, y, 60, '—' if offline else button, action if enabled and not offline else None,
                      CARD, MINT, 58, 17)
        if home.phase == QUEUED:
            self.chip(200, 335, 175, 'Cancel', home.end, CARD, RED, 46)
        else:
            age = max(0, int(elapsed()-home.last))
            note = f'Updated {age}s ago' if home.notice == 'Updated' else home.notice
            self.text(200, 326, note, 17, MINT if home.notice == 'Updated' else GOLD, width=228)
            self.text(200, 350, 'Back ends access', 15, SOFT, width=175)

    def home_detail(self, scene):
        if self.home_setup():
            return
        home = self.link.home
        if self.home_slot >= len(home.names) or home.names[self.home_slot][1] != scene:
            self.header('Favorites')
            return
        label = home.names[self.home_slot][0]
        self.header('Scene' if scene else 'Light')
        self.text(200, 123, label, 21, BLUE, width=254)
        return home

    def draw_smartscene(self, now):
        home = self.home_detail(True)
        if not home:
            return
        revision, index = home.revision, self.home_slot
        def run():
            if self.page == 'smartscene' and home.phase == READY and home.revision == revision:
                home.request(index, RUN, revision)
                self.back()
        self.icon(200, 183, 'moon', GOLD, radius=30)
        self.text(200, 243, 'Activate this scene?', 20)
        self.pair_chip(134, 301, 116, 'Cancel', self.back, height=48, size=17)
        self.pair_chip(266, 301, 116, 'Run', run, MINT, INK, 48, 18)

    def draw_smartlight(self, now):
        home = self.home_detail(False)
        if not home:
            return
        revision, index = home.revision, self.home_slot
        state = home.states[index]
        enabled = home.phase == READY and state != UNAVAILABLE
        dimmer = state not in (SWITCH_OFF, SWITCH_ON, NO_LEVEL, UNAVAILABLE)
        self.d.arc((111, 144, 289, 322), 155, 385, CARD, 10)
        if dimmer and state:
            self.d.arc((111, 144, 289, 322), 155, 155+2.3*state, GOLD, 10)
        def send(value):
            return (lambda: home.request(index, value, revision)) if enabled else None
        toggle = ON if state in (SWITCH_OFF, 0) else 0
        label = f'{state}%' if dimmer and state else describe(state)
        self.chip(200, 213, 145, label, send(toggle), CARD, self.action_accent, 75,
                  29 if dimmer else 17)
        if dimmer:
            self.pair_chip(146, 286, 92, '−', send(max(0, state-10)) if state else None, height=48, size=25)
            self.pair_chip(254, 286, 92, '+', send(min(100, state+10)) if state < 100 else None, height=48, size=25)
        self.text(200, 336, home.notice, 16, GOLD if home.notice != 'Updated' else SOFT, width=211)
