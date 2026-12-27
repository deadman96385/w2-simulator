"""Read only public NetworkManager fields. Profile changes go through w2-control."""
from dataclasses import dataclass
from pathlib import Path
import re

from w2_device import command, read

UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
BSSID = r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}'
SERVICES = {'portal': 'Sign-in needed', 'limited': 'Limited', 'full': 'NM reports full',
            'none': 'No connection', 'unknown': 'Not checked'}
METER = {'unknown': 'Auto', 'yes': 'Yes', 'no': 'No'}


def clean(text):
    return ''.join(c if c.isprintable() else '�' for c in text)[:96]


def scan_rows(output):
    rows = []
    for line in output.splitlines():
        m = re.fullmatch(r'('+BSSID+r'):(\d{1,3}):([^:]*):(.+)', line)
        if m and int(m[2]) <= 100:
            rows.append((m[1], m[2], clean(m[3]), clean(m[4])))
    return rows


def security_mode(value):
    if value.strip('- ') == '':
        return 'Open'
    if set(value.split()) <= {'WPA1', 'WPA2', 'WPA3', 'WPA'}:
        return 'Personal'
    return 'Unsupported'


def nm(*args):
    return command('nmcli', '--colors', 'no', *args, timeout=7, limit=65536)


@dataclass(frozen=True)
class Link:
    radio: str = 'Reading…'
    state: str = 'Unknown'
    active: str = ''
    dns: bool = False
    service: str = 'Not checked'

    @property
    def summary(self):
        return self.state if self.radio == 'On' else self.radio


def link():
    if not Path('/sys/class/net/wlan0').exists():
        return Link('No wlan0')
    # A face field or glance must never activate NetworkManager.
    if not Path('/run/openrc/started/networkmanager').exists():
        return Link('Stopped')
    ok, power = nm('-g', 'WIFI', 'radio')
    if not ok or power not in ('enabled', 'disabled'):
        return Link('Unavailable')
    if power == 'disabled':
        return Link('Off', 'Offline')
    ok, info = nm('-t', '-e', 'no', '-f', 'GENERAL.STATE,GENERAL.CON-UUID,IP4.DNS,IP6.DNS',
                  'device', 'show', 'wlan0')
    if not ok:
        return Link('On')
    fields = dict(line.split(':', 1) for line in info.splitlines() if ':' in line)
    state = fields.get('GENERAL.STATE', '').split(' ')[0]
    if state == '100':
        uuid = fields.get('GENERAL.CON-UUID', '')
        dns = any(v for k, v in fields.items() if k.startswith(('IP4.DNS', 'IP6.DNS')))
        ok, result = nm('-g', 'CONNECTIVITY', 'general')
        service = SERVICES.get(result, 'Not checked') if ok else 'Not checked'
        return Link('On', 'Connected', uuid if UUID.fullmatch(uuid) else '', dns, service)
    if read('/sys/class/net/wlan0/carrier') == '1':
        return Link('On', 'Link only')
    return Link('On', {'10': 'Unmanaged', '20': 'Not ready', '30': 'Offline',
                       '110': 'Leaving', '120': 'Failed'}.get(state, 'Joining' if state else 'Unknown'))


def wifi_info():
    return link().summary


def known():
    ok, output = nm('-t', '-e', 'no', '-f', 'UUID,TYPE,DEVICE,NAME', 'connection', 'show')
    if not ok:
        return None
    rows = []
    for line in output.splitlines():
        fields = line.split(':', 3)
        if len(fields) != 4:
            continue
        uuid, kind, device, name = fields
        if UUID.fullmatch(uuid) and kind in ('802-11-wireless', 'wifi'):
            rows.append((uuid, clean(name), device == 'wlan0'))
    return rows


def preferences(uuid):
    if not UUID.fullmatch(uuid):
        return None
    ok, output = nm('-g', 'connection.type,connection.autoconnect,connection.metered',
                    'connection', 'show', 'uuid', uuid)
    fields = output.splitlines()
    if (ok and len(fields) == 3 and fields[0] == '802-11-wireless' and fields[1] in ('yes', 'no')
            and fields[2] in METER):
        return tuple(fields[1:])


def diagnostics():
    """User-initiated DNS query and local clock state, separately from link status."""
    current = link()
    dns = 'Not connected'
    if current.state == 'Connected':
        dns = 'No DNS server'
        if current.dns:
            ok, _ = command('python3', '-I', '-c', 'import socket; socket.getaddrinfo("example.org", 443)', timeout=6)
            dns = 'Resolved' if ok else 'Unresolved'
    return current, dns, clock_status()


def clock_status():
    """Read the local daemon. Do not start it or trigger a network request."""
    ok, output = command('chronyc', '-n', 'tracking', timeout=4)
    clock = 'Unavailable'
    if ok:
        clock = 'Synced' if re.search(r'^Leap status\s*:\s*Normal\s*$', output, re.M) else 'Not synced'
    return clock
