"""NetworkManager watch controls. Scan and service probes require an explicit tap."""
import time
from pathlib import Path

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT
from w2_device import control
from w2_wifi import METER, Link, diagnostics, known, link, preferences, scan_rows, security_mode


class WifiPages:
    def init_wifi(self):
        self.wifi_link = Link()
        self.wifi_selected = None
        self.wifi_profile = None
        self.wifi_prefs = None
        self.wifi_saved = None
        self.wifi_checks = None
        self.wifi_note = ''
        self.wifi_job = ''
        self.wifi_cancelled = False
        self.networks = []
        self.wifi_scan_at = 0
        self.wifi_persistent = Path('/etc/w2-vm-home').is_file()
        self.device_storage = Path('/etc/w2-device-state').is_file()

    def wifi_readback(self, result):
        if self.wifi_link != result:
            self.wifi_checks = None
        self.wifi_link = result or Link('Unavailable')
        self.data['wifi'] = self.wifi_link.summary

    def wifi_refresh(self):
        self.page_request('wifi', link, (), self.wifi_readback)

    def wifi_enter(self, old, page):
        if not page.startswith('wifi'):
            if page != 'editor':
                self.networks = []
                self.wifi_saved = self.wifi_selected = self.wifi_profile = self.wifi_prefs = None
            return
        self.wifi_note = ''
        if page == 'wifisaved':
            self.wifi_saved = None
            self.load_networks()
        elif page == 'wifiprefs' and self.wifi_profile:
            self.wifi_prefs = None
            self.load_preferences()
        elif page == 'wifistatus':
            self.wifi_checks = None
            self.wifi_refresh()
        elif page == 'wifiscan' and (old == 'wifi' or time.monotonic()-self.wifi_scan_at > 60):
            self.scan_wifi()

    def wifi_busy(self):
        return bool(self.wifi_job or {'control', 'join', 'scan', 'wifi-stop'} & self.jobs.keys())

    def run_wifi(self, action, *args, key=None):
        if self.wifi_busy():
            return
        self.wifi_job = action
        self.wifi_cancelled = False
        self.wifi_note = ''
        joining = action in ('join', 'wifi-connect')
        if action in ('wifi-on', 'wifi-off', 'disconnect') or joining:
            self.push('wifiwork')
        generation = self.page_generation

        def done(result):
            self.wifi_job = ''
            self.next_stats = 0
            self.wifi_link = Link()
            self.data.pop('wifi', None)
            ok = result and result[0]
            if self.dimmed or generation != self.page_generation:
                return
            if action == 'wifi-set':
                self.wifi_note = 'Saved' if ok else 'Could not save'
                self.load_preferences()
            elif action == 'wifi-forget':
                if ok:
                    self.wifi_profile = self.wifi_prefs = None
                    self.go('wifisaved')
                else:
                    self.wifi_note = 'Check connection'
            else:
                if joining and self.wifi_cancelled:
                    if self.wifi_note != 'Disconnected':
                        self.wifi_note = 'Check status'
                elif ok:
                    self.wifi_note = {'wifi-on': 'Radio enabled', 'wifi-off': 'Radio off',
                                      'disconnect': 'Disconnected'}.get(action, 'Check status')
                else:
                    self.wifi_note = 'Join failed' if joining else 'Change failed'
                self.wifi_refresh()

        # Passphrase goes only to the subprocess pipe. The callback keeps no key.
        def run():
            return control(action, *args, stdin=key+'\n' if key is not None else None)
        self.submit('join' if joining else 'control', run, (), done)

    def stop_wifi_join(self):
        if self.wifi_job not in ('join', 'wifi-connect') or 'wifi-stop' in self.jobs:
            return
        self.wifi_cancelled = True
        generation = self.page_generation
        def done(result):
            if self.page_generation == generation and not self.dimmed:
                self.wifi_note = 'Disconnected' if result and result[0] else 'Check status'
                self.wifi_refresh()
        self.submit('wifi-stop', control, ('disconnect',), done)

    def scan_wifi(self):
        self.networks = []
        self.wifi_note = ''
        def done(result):
            if not result or not result[0]:
                self.wifi_note = 'Scan failed'
                return
            self.networks = scan_rows(result[1])
            self.wifi_scan_at = time.monotonic()
            if not self.networks:
                self.wifi_note = 'No networks'
            self.scroll = 0
        self.page_request('scan', control, ('scan',), done)

    def wifi_choose(self, row):
        self.wifi_selected = row
        self.push('wifidetail')

    def join(self, bssid, security):
        def connect(value):
            self.run_wifi('join', bssid, key=value)
        mode = security_mode(security)
        if mode == 'Personal':
            self.edit('Wi-Fi key', '', 63, connect)
        elif mode == 'Open':
            connect('')

    def load_networks(self):
        def done(rows):
            self.wifi_saved = rows
            self.wifi_note = 'Cannot load' if rows is None else '' if rows else 'No saved networks'
        self.page_request('wifi-list', known, (), done)

    def select_network(self, profile):
        self.wifi_profile = profile
        self.push('wifiprefs')

    def load_preferences(self):
        def done(result):
            self.wifi_prefs = result
            if not result:
                self.wifi_note = 'Profile unavailable'
        self.page_request('wifi-prefs', preferences, (self.wifi_profile[0],), done)

    def check_services(self):
        self.wifi_checks = None
        def done(result):
            if result:
                self.wifi_readback(result[0])
                self.wifi_checks = result[1:]
            else:
                self.wifi_checks = ('Unavailable', 'Unavailable')
        self.page_request('wifi-check', diagnostics, (), done)

    def wifi_list_state(self, title, job, retry):
        busy = job in self.jobs
        self.header(title)
        self.text(200, 161, 'Reading…' if busy else self.wifi_note or 'Refresh needed',
                  21, SOFT if busy else GOLD)
        self.text(200, 207, self.wifi_storage() if job == 'wifi-list' else 'Back to return', 16, SOFT)
        self.row_chip(287, 194, 'Refresh', None if busy else retry, height=50)

    def wifi_storage(self):
        if self.device_storage:
            return 'Saved on watch'
        return 'Private VM storage' if self.wifi_persistent else 'Until reboot'

    def draw_wifi(self, now):
        state = self.wifi_link
        on = state.radio == 'On'
        ready = state.radio in ('On', 'Off')
        busy = self.wifi_busy()
        def enable():
            self.run_wifi('wifi-on')
        def open_page(page):
            return lambda: self.push(page)
        items = [
            ('wifi', 'Turn off' if on else 'Turn on', 'Busy' if busy else state.radio,
             None if busy or state.radio in ('No wlan0', 'Reading…') else (lambda: self.run_wifi('wifi-off')) if on else enable),
            ('web', 'Scan nearby', '›' if on else 'Off', open_page('wifiscan') if on and not busy else None),
            ('grid', 'Saved networks', '›' if ready else 'Off', open_page('wifisaved') if ready and not busy else None),
            ('info', 'Status', 'Sign in' if state.service == 'Sign-in needed' else state.summary, open_page('wifistatus')),
        ]
        if self.registry.supports('x11'):
            items.append(('graph', 'Signal', '›', lambda: self.app_named('Signal')))
        self.dial_menu('Wi-Fi', items)
        if state.radio in ('Stopped', 'Off') and not self.max_scroll:
            self.text(200, 350, 'Enable to scan' if state.radio == 'Off' else 'Enable for saved lists', 15, SOFT)

    def draw_wifiscan(self, now):
        if not self.networks:
            self.wifi_list_state('Nearby', 'scan', self.scan_wifi)
            return
        age = int(max(0, now-self.wifi_scan_at))
        items = [('web', 'Scan again', f'{age}s', self.scan_wifi)]
        for row in self.networks:
            items.append(('wifi', row[3], row[1]+'%', lambda r=row: self.wifi_choose(r)))
        self.dial_menu('Nearby', items)

    def draw_wifidetail(self, now):
        self.header('Join Wi-Fi')
        if not self.wifi_selected:
            self.text(200, 187, 'Scan again', 19, GOLD)
            return
        bssid, sig, security, name = self.wifi_selected
        mode = security_mode(security)
        self.text(200, 127, name, 21, TEXT, width=297)
        self.text(200, 163, bssid, 17, SOFT)
        self.text(200, 198, (security or 'Open')+' · '+sig+'%', 17, BLUE, width=314)
        self.text(200, 231, self.wifi_storage(), 15, SOFT)
        note = {'Open': 'Open · no encryption', 'Personal': 'Key stays off screen',
                'Unsupported': 'Unsupported security'}[mode]
        self.text(200, 261, note, 16, SOFT if mode == 'Personal' else GOLD)
        action = None if self.wifi_busy() or mode == 'Unsupported' else lambda: self.join(bssid, security)
        self.row_chip(318, 194, 'Enter key' if mode == 'Personal' else 'Join', action, MINT, INK, 48, 18)

    def draw_wifisaved(self, now):
        if not self.wifi_saved:
            self.wifi_list_state('Saved', 'wifi-list', self.load_networks)
            return
        items = [('wifi', row[1], 'Active' if row[2] else '›', lambda r=row: self.select_network(r))
                 for row in self.wifi_saved]
        self.dial_menu('Saved', items)

    def draw_wifiprefs(self, now):
        if not self.wifi_prefs or not self.wifi_profile:
            self.wifi_list_state('Network', 'wifi-prefs', self.load_preferences if self.wifi_profile else self.back)
            return
        uuid, name, active = self.wifi_profile
        auto, meter = self.wifi_prefs
        busy = self.wifi_busy() or 'wifi-prefs' in self.jobs
        def change(field, value):
            return None if busy else lambda: self.run_wifi('wifi-set', uuid, field, value)
        meters = list(METER)
        target = meters[(meters.index(meter)+1) % len(meters)]
        items = [
            ('wifi', 'Disconnect' if active else 'Connect', '›',
             None if busy else (lambda: self.run_wifi('disconnect')) if active else
             (lambda: self.run_wifi('wifi-connect', uuid))),
            ('clock', 'Reconnect', 'On' if auto == 'yes' else 'Off', change('autoconnect', 'no' if auto == 'yes' else 'yes')),
            ('graph', 'Metered', METER[meter], change('metered', target)),
            ('close', 'Forget', '›', (lambda: self.push('wifiremove')) if not active and not busy else None),
        ]
        self.dial_menu(name, items)
        self.text(200, 350, 'Saving…' if busy else self.wifi_note or self.wifi_storage(), 15,
                  GOLD if self.wifi_note and self.wifi_note != 'Saved' else SOFT, width=199)

    def draw_wifiremove(self, now):
        self.header('Forget?')
        if not self.wifi_profile:
            return
        uuid, name, _ = self.wifi_profile
        self.text(200, 137, name, 22, TEXT, width=290)
        self.text(200, 183, 'Remove this profile', 18)
        self.text(200, 214, 'and its saved key?', 18)
        self.text(200, 252, self.wifi_note or uuid[-12:], 16, GOLD)
        busy = self.wifi_busy()
        self.pair_chip(134, 304, 122, 'Cancel', None if busy else self.back, height=48)
        self.pair_chip(266, 304, 122, 'Forget', None if busy else lambda: self.run_wifi('wifi-forget', uuid),
                       CARD, RED, 48, 18)

    def draw_wifiwork(self, now):
        self.header('Wi-Fi')
        busy = self.wifi_job or 'wifi-stop' in self.jobs
        title = {'join': 'Joining…', 'wifi-connect': 'Joining…', 'disconnect': 'Leaving…',
                 'wifi-on': 'Turning on…', 'wifi-off': 'Turning off…'}.get(self.wifi_job)
        if self.wifi_cancelled and busy:
            title = 'Stopping…'
        if not busy and self.wifi_note in ('Join failed', 'Disconnected'):
            if self.wifi_link.summary == 'Joining':
                title = 'Still joining'
            elif self.wifi_link.summary not in ('Offline', 'Failed', 'Off', 'Not ready'):
                title = 'Check status'
        self.text(200, 161, title or self.wifi_note or 'Check status', 23, GOLD if busy else TEXT)
        self.text(200, 207, 'Back keeps working' if busy else self.wifi_link.summary, 18, BLUE)
        if busy:
            if self.wifi_job in ('join', 'wifi-connect') and 'wifi-stop' not in self.jobs:
                self.row_chip(286, 196, 'Disconnect', self.stop_wifi_join, height=50)
        else:
            self.row_chip(286, 196, 'Wi-Fi status', lambda: self.push('wifistatus'), height=50)

    def draw_wifistatus(self, now):
        self.header('Status')
        state = self.wifi_link
        dns, clock = self.wifi_checks or ('Configured' if state.dns else 'Not checked', 'Not checked')
        for i, (name, value) in enumerate((('Link', state.summary), ('Network', state.service),
                                           ('DNS', dns), ('Clock', clock))):
            y = 123 + i*34
            x = 25 if self.panel.square else 65
            self.text(x, y, name, 16, SOFT, anchor='lm')
            self.text(400-x, y, value, 17, GOLD if value == 'Sign-in needed' else TEXT, anchor='rm')
        self.text(200, 263, 'DNS test · example.org', 15, SOFT)
        busy = self.wifi_busy() or 'wifi-check' in self.jobs
        linked = state.state in ('Connected', 'Link only', 'Joining')
        self.pair_chip(135, 311, 123, 'Checking…' if busy else 'Check', None if busy else self.check_services,
                       height=48, size=17)
        self.pair_chip(265, 311, 123, 'Disconnect', (lambda: self.run_wifi('disconnect')) if linked and not busy else None,
                       height=48, size=16)
