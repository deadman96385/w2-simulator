"""Watch-sized companion diagnostics. Opening a status page grants no access."""
import re

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT, face
from w2_text import shorten
from w2_link_activity import FEATURES, age
from w2_notifications import KINDS, MODES

COLORS = {'Check': GOLD, 'Stale': GOLD, 'Offline': GOLD, 'No data': SOFT,
          'Seen': MINT, 'Subscribed': MINT, 'Waiting': SOFT, 'Off': SOFT}


def peer_label(link, private):
    if not link.allowed:
        return 'No approved phone'
    # Do not show the D-Bus path, full address, pairing code or an untrusted alias.
    match = re.search(r'/dev_(?:[0-9A-Fa-f]{2}_){4}([0-9A-Fa-f]{2})_([0-9A-Fa-f]{2})$', link.allowed)
    if private or not match:
        return 'Approved phone'
    return 'Phone ending ' + ''.join(match.groups()).upper()


def hint(link, key):
    activity = link.activity
    if not link.enabled(key):
        return 'Sharing disabled'
    if not link.active:
        return 'Start BLE in Companion'
    if not link.allowed:
        return 'Confirm the phone first'
    if key in activity.issues:
        return activity.issues[key]
    if link.connected is False:
        return 'Reconnect the phone'
    if key in activity.stale:
        return 'From a previous connection'
    if key == 'charge' and key in activity.last and activity.last[key][1] == 'Emitted':
        return 'Phone receipt unknown'
    if key == 'time' and link.preview.until is not None:
        return 'Preview ready' if link.preview.sample else 'Waiting for time'
    if key == 'weather' and link.weather_offer.until is not None:
        return 'Forecast ready' if link.weather_offer.sample else 'Waiting for forecast'
    if key == 'turns' and link.turns.enabled:
        return 'Turns enabled'
    if key == 'files' and link.files.state != '-':
        return 'Check Receive'
    return FEATURES[key].tip


class LinkPages:
    def draw_linkinfo(self, now):
        link = self.link
        setup = link.active and not link.allowed
        self.header('Phone link', action=True)
        if not setup:
            self.icon(self.panel.action_x, 75, 'grid', BLUE, self.open_collections, 22, title='Collections')
        if setup:
            self.icon(self.panel.action_x, 75, 'phone', BLUE, link.switch.open, 22, title='Set up phone')
        approved = link.active and link.allowed
        profile = 'Gadgetbridge' if link.gadgetbridge else 'W2 Link'
        self.text(200, 112 if approved else 128, profile, 16 if approved else 19, BLUE)
        state = link.activity.reason or link.state
        self.text(200, 141 if approved else 175, state, 21 if approved else 25,
                  MINT if link.connected else TEXT, width=323)
        private = self.alerts_private or self.dimmed or self.charging
        unavailable = link.status == 'BLE unavailable'
        detail = link.failure if unavailable and link.failure else peer_label(link, private)
        self.text(200, 167 if approved else 215, detail, 16 if approved else 18,
                  GOLD if unavailable else SOFT, width=310)
        if approved:
            self.row_chip(204, 226, 'Change phone', link.switch.open, CARD, BLUE, 43, 17)
        if link.active:
            self.row_chip(252, 226, 'Revoke access' if link.allowed else 'Saved devices',
                          link.consent.manage, CARD, RED if link.allowed else MINT, 43, 17)
        elif unavailable:
            self.row_chip(252, 226, 'Check Bluetooth', lambda: self.push('bluetooth'),
                          CARD, GOLD, 43, 17)
        elif not link.gadgetbridge and not link.attempt and link.status == 'Off':
            self.row_chip(252, 226, 'Page turner  ›', lambda: self.push('pager'), CARD, MINT, 43, 17)
        else:
            prompt = 'Retry in Companion' if link.status == 'Ready to retry' else 'Start BLE in Companion'
            self.text(200, 249, prompt, 16, SOFT)
        self.row_chip(309, 210, 'Features  ›', lambda: self.push('linkfeatures'), CARD, BLUE, 50, 18)

    def draw_linkfeatures(self, now):
        activity = self.link.activity

        def choose(key):
            self.link_key = key
            self.push('linkfeature')

        self.dial_menu('Features', [
            (FEATURES[k].icon, FEATURES[k].name, activity.status(k), lambda key=k: choose(key))
            for k in activity.keys], value_colors=COLORS)

    def draw_linkfeature(self, now):
        link = self.link
        activity = link.activity
        key = self.link_key
        if key not in activity.keys:
            self.header('Features')
            self.text(200, 200, 'Profile changed', 21, SOFT)
            return
        feature = FEATURES[key]
        self.header(feature.name, action=True)
        self.icon(self.panel.action_x, 75, 'info', BLUE, lambda: self.push('linkoffline'), 22, title='On disconnect')
        self.text(200, 125, feature.direction, 18, SOFT)
        state = activity.status(key)
        self.text(200, 170, state, 25, COLORS[state])
        event = activity.last.get(key)
        line = event[1] + ' · ' + age(event[0]) if event else 'No exchange yet'
        self.text(200, 212, line, 18, TEXT, width=310)
        self.text(200, 251, hint(link, key), 17, GOLD if key in activity.issues else SOFT, width=308)
        if link.active or key in ('messages', 'charge'):
            self.row_chip(309, 210, feature.action + '  ›', lambda: self.push(feature.page), CARD, BLUE, 50, 18)
        else:
            self.row_chip(309, 210, 'Back', self.back, CARD, BLUE, 50, 18)


    def draw_linkoffline(self, now):
        self.header('Disconnect')
        if self.link_key not in self.link.activity.keys:
            self.text(200, 194, 'Profile changed', 20, SOFT)
            return
        feature = FEATURES[self.link_key]
        kind, *lines = feature.lifetime.value
        self.text(200, 126, feature.name, 20, BLUE, width=248)
        self.text(200, 163, kind, 18, MINT)
        for i, line in enumerate(lines):
            self.text(200, 206+i*36, line, 17, SOFT, width=286)

        if self.link_key == 'messages':
            self.row_chip(327, 200, 'Phone alerts', lambda: self.push('phonealerts'), CARD, BLUE, 46, 17)

    def draw_phonealerts(self, now):
        items = [(icon, name, self.opts['forward_' + key], lambda k=key: self.cycle('forward_' + k, MODES))
                 for (key, name), icon in zip(KINDS.items(), ('message', 'calendar', 'bell'))]
        items.append(('back', 'Dismissals', '›', lambda: self.push('phoneclears')))
        self.dial_menu('Phone alerts', items)

    def draw_phoneclears(self, now):
        link = self.link
        port = link.mirror_channel
        allowed = (port and link.active and link.allowed and link.connected is True
                   and link.enabled('messages') and not link.switch.busy)
        stamp = link.control_stamp
        sharing = bool(allowed and port.grant)

        def change():
            if (self.page == 'phoneclears' and allowed and link.control_stamp == stamp
                    and port is link.mirror_channel and link.enabled('messages')):
                if sharing:
                    port.reset()
                else:
                    port.grant = object()

        self.header('Dismissals')
        state = 'On' if self.opts['phone_clears'] else 'Off'
        self.row_chip(137, 266, 'Phone → watch  ·  ' + state, lambda: self.cycle('phone_clears'),
                      CARD, BLUE, 49, 17)
        self.text(200, 184, 'Phone clears its own copies', 16, SOFT, width=300)
        self.row_chip(237, 276, 'Watch → phone  ·  ' + ('On' if sharing else 'Off'),
                      change if allowed else None, CARD, MINT if allowed else SOFT, 49, 17)
        hint = 'New mirrors until disconnect' if allowed else 'Connect W2 Link to share'
        self.text(200, 282, hint, 16, SOFT, width=270)
        self.text(200, 324, 'Alarms stay local', 17, MINT, width=224)

    def draw_linkswitch(self, now):
        link = self.link
        setup = link.switch
        phase = setup.phase
        private = self.alerts_private or self.charging or self.dimmed
        stamp = link.control_stamp

        def current(action):
            def run():
                if self.page == 'linkswitch' and stamp == link.control_stamp:
                    action()
            return run

        def cancel():
            self.back()

        def choices(label, fn):
            self.pair_chip(133, 304, 124, 'Cancel', current(cancel), CARD, SOFT, 49, 17)
            self.pair_chip(267, 304, 124, label, current(fn), MINT, INK, 49, 17)

        if phase == 'intro':
            self.header('Change phone' if link.allowed else 'Set up phone')
            self.text(200, 130, peer_label(link, private), 19, BLUE)
            self.text(200, 170, 'Setup pauses sharing', 18, TEXT)
            self.text(200, 198, 'and ends transfers.', 17, TEXT)
            self.text(200, 237, 'Switch clears phone alerts.', 17, SOFT)
            choices('Start', setup.begin)
        elif phase == 'waiting':
            self.header('New phone')
            self.text(200, 131, 'Sharing paused', 21, GOLD)
            self.text(200, 257, f'{setup.seconds}s left', 15, SOFT)
            self.text(200, 166, 'On the new phone, open', 18)
            self.text(200, 195, 'W2 Switch', 24, BLUE)
            self.text(200, 229, 'Choose W2 · Keep watch awake', 16, SOFT)
            self.row_chip(305, 184, 'Cancel', current(cancel), height=48)
        elif phase in ('pair', 'compare', 'matched'):
            pairing = phase == 'pair'
            self.header('Pair phone?' if pairing else 'Check code')
            self.text(200, 144, setup.packet[-6:].decode('ascii'), 40, BLUE)
            self.text(200, 195, 'Compare with the new phone.', 17)
            hint = {'pair': 'Bluetooth pairing only', 'compare': 'Confirm on the phone first',
                    'matched': 'Phone confirmed · Match?'}[phase]
            self.text(200, 231, hint, 17, GOLD if phase != 'matched' else MINT)
            if pairing:
                choices('Pair', lambda: setup.answer(True))
            elif phase == 'matched':
                choices('Match', setup.check)
            else:
                self.row_chip(305, 184, 'Cancel', current(cancel), height=48)
        elif phase == 'permissions':
            self.header('New access' if link.gadgetbridge else 'Trust phone?')
            name = 'New phone' if private else shorten(setup.peer.name, 264, face(18).getlength)
            self.text(200, 120, name, 18, BLUE, width=264)
            self.text(200, 147, ('This session only' if link.gadgetbridge else 'W2 controls') if private else setup.peer.address, 16, SOFT)
            for key, label, y in (('messages', 'Messages in', 191), ('charge', 'Battery out', 244)):
                on = setup.draft[key]
                self.row_chip(y, 266, label + (' · On' if on else ' · Off'),
                              current(lambda k=key: setup.change(k)), CARD, MINT if on else SOFT, 46, 17)
            choices('Switch' if link.allowed else 'Allow', setup.confirm)
        elif phase in ('checking', 'finish', 'activating'):
            self.header('New phone')
            self.text(200, 151, 'Checking phone…', 23, BLUE)
            self.text(200, 203, 'Keep W2 Switch open.', 18)
            self.text(200, 239, 'Sharing paused', 17, GOLD)
            self.row_chip(305, 184, 'Cancel', current(cancel), height=48)
        else:
            success = phase in ('done', 'complete') and link.allowed
            self.header('Phone link')
            self.text(200, 150, 'Phone changed' if success else setup.error or 'Setup ended',
                      22, MINT if success else GOLD, width=318)
            self.text(200, 197, peer_label(link, private), 18, BLUE)
            detail = 'Check Sharing for access' if success else (
                'Previous access kept' if link.allowed else 'No access granted')
            self.text(200, 235, detail, 17, SOFT)
            self.row_chip(305, 184, 'Done' if success else 'Back', current(cancel), height=48)
