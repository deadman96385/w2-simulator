"""USB gadget readback, explicit mode changes and a cable-only link check."""
from dataclasses import dataclass
from pathlib import Path
import re

from w2_art import BLUE, GOLD, INK, MINT, SOFT, TEXT
from w2_device import command, control, read

MODES = ('ecm', 'rndis', 'serial')
NAMES = {'ecm': 'ECM', 'rndis': 'RNDIS', 'serial': 'Serial only'}


@dataclass(frozen=True)
class USB:
    mode: str = ''
    serial: bool = False
    state: str = ''
    online: str = ''
    iface: str = ''
    address: bool = False
    carrier: str = ''
    controller: bool = False

    @property
    def host(self):
        # Some MUSB kernels retain "configured" while VBUS is absent.
        if self.online == '0' or self.state == 'not attached':
            return 'No USB host'
        if self.state == 'configured':
            return 'Host connected'
        if self.state == 'suspended':
            return 'Host suspended'
        if self.state in ('attached', 'powered', 'default', 'addressed'):
            return 'Connecting…'
        return 'Host unknown'

    @property
    def network(self):
        return self.mode in MODES[:2]

    @property
    def detail(self):
        if not self.serial:
            return 'Check serial recovery'
        if not self.mode:
            return 'Check USB mode'
        if not self.network:
            return 'Ethernet off'
        if not self.iface:
            return 'Interface missing'
        if not self.address:
            return 'Check watch IP'
        if self.host != 'Host connected':
            return 'Connect a data cable'
        if self.carrier != '1':
            return 'Waiting for Ethernet'
        return 'Ethernet ready'


def snapshot(root=Path('/')):
    g = root/'sys/kernel/config/usb_gadget/w2'
    cfg = g/'configs/c.1'
    udc = root/'sys/class/udc'
    supply = root/'sys/class/power_supply'
    controller = read(g/'UDC')
    online = read(supply/'mt6350-usb/online') or read(supply/'usb/online')
    if not controller or not (udc/controller).is_dir():
        return USB(online=online, controller=any(udc.glob('*')))
    state = read(udc/controller/'state')
    serial = (cfg/'acm.0').is_symlink() and (root/'dev/ttyGS0').is_char_device()
    mode = read(root/'run/w2-usb-mode')
    linked = [m for m in MODES[:2] if (cfg/f'{m}.usb0').is_symlink()]
    if mode not in MODES or linked != ([] if mode == 'serial' else [mode]):
        mode = ''
    iface, carrier, address = '', '', False
    if linked and mode:
        name = read(g/f'functions/{mode}.usb0/ifname')
        if re.fullmatch(r'usb[0-9]+', name) and (root/'sys/class/net'/name).is_dir():
            iface = name
            carrier = read(root/'sys/class/net'/iface/'carrier')
            ok, data = command('ip', '-4', 'addr', 'show', 'dev', iface, timeout=2)
            address = ok and '172.16.42.1/30' in data.split()
    return USB(mode, serial, state, online, iface, address, carrier, True)


def change(mode):
    if mode not in MODES:
        raise ValueError('Unknown USB mode')
    ok, _ = control(mode)
    current = snapshot()
    if ok and current.mode == mode and current.serial and (not current.network or current.address):
        return current, 'Mode applied'
    if current.mode == 'serial' and current.serial and mode != 'serial':
        return current, 'Serial fallback'
    return current, 'Change failed'


def test_link():
    before = snapshot()
    if before.detail != 'Ethernet ready':
        return before, before.detail
    ok, status = control('usb-test')
    after = snapshot()
    if before != after:
        return after, 'Link changed'
    if ok and status == 'reply':
        return after, 'Host replied'
    if ok and status == 'no-reply':
        return after, 'No echo reply'
    return after, 'Test unavailable'


class USBPages:
    def init_usb(self):
        self.usb = None
        self.usb_target = self.usb_result = self.usb_check = ''

    def usb_enter(self, old, page):
        if page != 'usbconfirm':
            self.usb_target = ''
        if page != 'usbinfo':
            self.usb_check = ''
        if not old.startswith('usb') and page.startswith('usb'):
            self.usb = None
            self.usb_result = ''

    def usb_update(self, value):
        if self.usb != value:
            self.usb_check = ''
            if self.usb and value and self.usb.mode != value.mode:
                self.usb_result = ''
        self.usb = value or USB()
        self.data['usb'] = self.usb.mode or 'Unavailable'

    def usb_refresh(self):
        if self.registry.available('usb') and 'usb-work' not in self.jobs:
            self.page_request('usb', snapshot, (), self.usb_update)

    def usb_run(self, mode=''):
        if not self.registry.available('usb') or 'usb-work' in self.jobs:
            return
        if mode:
            if self.page != 'usbconfirm' or mode != self.usb_target or mode not in MODES:
                return
            self.go('usb')
        elif self.page != 'usbinfo':
            return
        self.usb_check = self.usb_result = ''
        generation = self.page_generation

        def done(result):
            current, message = result or (None, 'Check USB')
            self.usb_update(current)
            if mode:
                self.usb_result = message
            elif generation == self.page_generation and not self.dimmed:
                self.usb_check = message
            self.next_stats = 0

        self.submit('usb-work', change if mode else test_link, (mode,) if mode else (), done)

    def draw_usb(self, now):
        self.header('USB link')
        if not self.registry.available('usb'):
            self.text(200, 190, 'USB unavailable', 21, GOLD)
            return
        if 'usb-work' in self.jobs or self.usb is None:
            self.text(200, 185, 'Checking USB…' if self.usb is None else 'Updating USB…', 21, BLUE)
            return
        u = self.usb
        self.text(200, 126, NAMES.get(u.mode, 'Mode unknown'), 23, BLUE)
        self.text(200, 164, u.host, 21, MINT if u.host == 'Host connected' else TEXT)
        label = self.usb_result or ('Serial ready' if u.serial else 'Serial unavailable')
        self.text(200, 199, label, 17, SOFT if label in ('Serial ready', 'Mode applied') else GOLD, width=308)
        self.row_chip(249, 284, 'Link details', lambda: self.push('usbinfo'), fg=BLUE, height=50)
        if u.controller:
            self.row_chip(310, 224, 'Change mode', lambda: self.push('usbmodes'), MINT, INK, height=50)
        else:
            self.row_chip(310, 224, 'Check again', self.usb_refresh, height=50)

    def draw_usbmodes(self, now):
        self.header('USB mode')
        for y, mode in zip((137, 199, 261), MODES):
            def choose(value=mode):
                self.usb_target = value
                self.push('usbconfirm')
            active = self.usb and self.usb.mode == mode
            self.row_chip(y, 294, NAMES[mode]+('  ·  Current' if active else ''), choose,
                          fg=MINT if active else TEXT, height=52)
        self.text(200, 316, 'Serial in every mode', 16, SOFT, width=244)

    def draw_usbconfirm(self, now):
        self.header('Change USB')
        target = self.usb_target
        self.text(200, 126, NAMES.get(target, 'Unknown mode'), 22, BLUE)
        self.text(200, 165, 'USB sessions may close', 18, GOLD, width=324)
        self.text(200, 199, 'Restarts in ECM at boot', 17, SOFT, width=316)
        self.row_chip(249, 282, 'Apply mode', (lambda: self.usb_run(target)) if target in MODES else None,
                      MINT, INK, height=50)
        self.row_chip(310, 224, 'Cancel', self.back, height=50)

    def draw_usbinfo(self, now):
        self.header('Link details')
        u = self.usb or USB()
        busy = 'usb-work' in self.jobs
        self.text(200, 124, u.host, 20, BLUE)
        self.text(200, 159, 'Serial ready' if u.serial else 'Serial unavailable', 17, SOFT if u.serial else GOLD)
        if u.network:
            self.text(200, 194, 'Watch  172.16.42.1 / 30' if u.address else 'Watch IP unavailable', 18)
            self.text(200, 226, 'Set host to 172.16.42.2 / 30', 16, SOFT, width=336)
        elif u.mode == 'serial':
            self.text(200, 194, 'USB serial console', 18)
            self.text(200, 226, '115200 baud  ·  8N1', 16, SOFT)
        else:
            self.text(200, 194, 'Check the controller', 18)
        result = 'Checking…' if busy else self.usb_check or u.detail
        color = MINT if result in ('Host replied', 'Ethernet ready') else GOLD
        self.text(200, 262, result, 18, color, width=306)
        self.row_chip(317, 224, 'Test link' if u.network else 'Check again',
                      None if busy else self.usb_run, height=50)
