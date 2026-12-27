"""Bluetooth device management for round and square panels."""
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, face
from w2_bluetooth import Bluetooth, PAGES
from w2_text import shorten


def yn(value):
    return 'Unknown' if value is None else 'Yes' if value else 'No'


class BluetoothPages:
    def init_bt(self):
        self.bt = Bluetooth(self)
        self.bt_request = ''

    def bt_enter(self, old, page):
        b = self.bt
        if old in PAGES and old != page:
            if b.action in ('Pair', 'Connect', 'Scan', 'Read'):
                b.cancel()
            b.message = b.retry = ''
        if page == 'btdevices' or (page not in PAGES and page != 'companion'):
            b.selection = None
        if page not in PAGES and page != 'companion':
            b.peers.clear()
        b.next_read = 0

    def draw_bluetooth(self, now):
        state = self.data.get('bluetooth') or 'Reading…'
        on = state == 'Powered'
        busy = 'control' in self.jobs or bool(self.bt.task)
        power = (lambda: self.push('btoff')) if on else lambda: self.action_job('bt-on')
        self.dial_menu('Bluetooth', [
            ('bt', 'Turn off' if on else 'Turn on', 'Busy' if busy else 'On' if on else state,
             None if busy or state == 'Reading…' else power),
            ('grid', 'Devices', '›' if on else 'Off',
             (lambda: self.push('btdevices')) if on and not busy else None),
            ('bt', 'Bike sensors', '›', lambda: self.push('bike')),
            ('phone', 'Companion', 'Active' if self.link.active else '›', lambda: self.push('companion')),
        ])

    def draw_btoff(self, now):
        self.header('Radio off?')
        self.text(200, 139, 'Disconnect all devices', 21)
        self.text(200, 176, 'and end phone sharing?', 20)
        self.text(200, 212, 'Saved bonds stay on the watch.', 16, SOFT)

        def disable():
            self.back()
            self.action_job('bt-off')

        self.row_chip(266, 228, 'Turn off', disable, RED, INK, 48)
        self.chip(200, 324, 166, 'Cancel', self.back, height=46)

    def bt_select(self, path):
        if path in self.bt.peers:
            self.bt.selection = path
            self.push('btdevice')

    def draw_btdevices(self, now):
        b = self.bt
        if b.action == 'Scan':
            self.header('Scanning')
            self.text(200, 155, 'Looking for devices…', 21)
            self.text(200, 205, 'Keep the accessory nearby', 17, SOFT)
            self.row_chip(288, 206, 'Cancel', b.cancel, height=50)
            return
        items = [('gps', 'Scan nearby', 'Retry' if b.retry else '›', lambda: b.start('Scan'))]
        for peer in b.peers.values():
            status = ('Blocked' if peer.blocked else 'Linked' if peer.connected else
                      'Bonded' if peer.bonded else 'Paired' if peer.paired else '›')
            phone = peer.role == 'Phone' or peer.path == self.link.allowed
            items.append(('phone' if phone else 'bt', (peer.name, ' · '+peer.address[-5:]),
                          status, lambda path=peer.path: self.bt_select(path)))
        self.dial_menu('Devices', items)
        if not b.peers:
            self.text(200, 211, b.message or ('Checking…' if b.task else 'No known devices'),
                      20, GOLD if b.retry else SOFT, width=316)
            self.text(200, 260, 'Scan to find nearby devices', 16, SOFT)
        elif b.message and len(items) < 4:
            self.text(200, 299, b.message, 16, GOLD if b.retry else SOFT, width=252)

    def bt_missing(self):
        self.header('Device')
        self.text(200, 155, self.bt.message or 'Device unavailable', 20, GOLD, width=300)
        self.text(200, 203, 'Check power and scan again.', 17, SOFT)
        self.row_chip(284, 202, 'Devices', lambda: self.go('btdevices'), height=50)

    def bt_identity(self, d, color):
        # Always retain the full address, even for very long or duplicate aliases.
        size = 23 if self.opts['large'] else 21
        while size > 16 and face(size).getlength(d.name) > 294:
            size -= 1
        self.text(200, 124, shorten(d.name, 294, face(size).getlength), size)
        self.text(200, 155, d.address, 16, color)

    def draw_btdevice(self, now):
        b = self.bt
        d = b.selected
        if not d:
            self.bt_missing()
            return
        approved = d.path == self.link.allowed
        self.header('Phone' if approved else d.role)
        self.bt_identity(d, SOFT)
        if b.action and b.action != 'Read':
            self.bt_progress()
            return
        self.text(200, 190, 'Connected' if d.connected else 'Disconnected',
                  22, MINT if d.connected else SOFT)
        self.text(200, 224, f'Paired {yn(d.paired)}  ·  Bonded {yn(d.bonded)}', 17, width=334)
        self.text(200, 254, 'Phone access  '+yn(approved)+'    ·    Trust  '+yn(d.trusted), 16, BLUE, width=314)
        block = b.protected(d)
        verb = 'Disconnect' if d.connected else 'Connect'
        reason = block or ('Blocked by system' if d.blocked and not d.connected else b.message)
        if reason:
            self.text(200, 284, reason, 16, GOLD, width=266)
        locked = block or (d.blocked and not d.connected)
        self.pair_chip(139, 328, 116, 'Retry' if b.retry == verb else verb,
                       None if locked else lambda: b.start(verb), CARD, SOFT if locked else MINT, 46, 16)
        self.pair_chip(261, 328, 116, 'Manage', None if block else lambda: self.push('btoptions'),
                       CARD, SOFT if block else BLUE, 46, 17)

    def bt_progress(self):
        b = self.bt
        if b.code is not None:
            prompt = ('Codes match?' if b.code else 'Allow pairing?') if b.pending else 'Enter on accessory'
            self.text(200, 201, prompt, 20)
            self.text(200, 249, b.code or 'No code', 32, GOLD)
            if b.pending:
                self.pair_chip(129, 310, 130, 'Decline', lambda: b.answer(False), CARD, RED, 48)
                self.pair_chip(271, 310, 130, 'Confirm', lambda: b.answer(True), MINT, INK, 48)
                return
        else:
            self.text(200, 211, b.action+'…', 22, BLUE)
        if b.action in ('Pair', 'Connect'):
            self.row_chip(306, 206, 'Cancel', b.cancel, height=50)

    def bt_begin(self, request):
        self.go('btdevice')
        self.bt.start(request)

    def bt_confirm(self, request):
        self.bt_request = request
        self.push('btconfirm')

    def draw_btoptions(self, now):
        d = self.bt.selected
        if not d:
            self.bt_missing()
            return
        approved = self.link.allowed == d.path
        self.dial_menu('Manage', [
            ('bt', 'Paired' if d.paired else 'Pair', 'Yes' if d.paired else '›',
             None if d.paired or d.blocked else lambda: self.bt_confirm('Pair')),
            ('sliders', 'Service trust', 'On' if d.trusted else 'Off' if d.paired else 'Pair first',
             (lambda: self.bt_confirm('Untrust' if d.trusted else 'Trust'))
             if d.trusted or (d.paired and not d.blocked) else None),
            ('phone', 'Phone access', 'Revoke' if approved else 'Companion',
             (lambda: self.bt_confirm('Revoke')) if approved else lambda: self.push('companion')),
            ('trash', 'Forget', '›', lambda: self.bt_confirm('Forget')),
        ])

    def draw_btconfirm(self, now):
        d = self.bt.selected
        if not d:
            self.bt_missing()
            return
        request = self.bt_request
        verb, line1, line2 = {
            'Pair': ('Pair', 'Phone access stays separate.',
                     'Saved on watch' if self.device_storage else
                     'Private VM storage' if self.wifi_persistent else 'Until reboot'),
            'Trust': ('Trust', 'Allow automatic service access?', 'Phone sharing stays separate.'),
            'Untrust': ('Untrust', 'End automatic service access?', 'Phone sharing stays separate.'),
            'Revoke': ('Revoke', 'End access to phone services?', 'The Bluetooth bond stays.'),
            'Forget': ('Forget', 'Remove device and any bond?',
                       'Phone access ends.' if self.link.allowed == d.path else
                       'Bike keeps its wheel size.' if d.role == 'Bike sensor' else 'Scan to find it again.'),
        }[request]
        self.header(verb+'?')
        self.bt_identity(d, BLUE)
        self.text(200, 194, line1, 18, width=338)
        self.text(200, 226, line2, 16, SOFT, width=330)
        self.row_chip(278, 216, verb, lambda: self.bt_begin(request),
                      MINT if request in ('Trust', 'Pair') else RED, INK, 48)
        self.chip(200, 333, 158, 'Cancel', self.back, height=44)
