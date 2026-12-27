"""Per-feature phone activity. Retain only bounded status codes and boot times."""
from dataclasses import dataclass
from functools import wraps
import time

from dbus_next import DBusError
from w2_transport import Lifetime

IN, OUT, BOTH = 'Phone to watch', 'Watch to phone', 'Both directions'


@dataclass(frozen=True)
class Feature:
    name: str
    icon: str
    direction: str
    page: str
    action: str
    tip: str
    lifetime: Lifetime


FEATURES = {
    'messages': Feature('Messages', 'message', IN, 'linkstatus', 'Sharing', 'Send a test message', Lifetime.ALERT),
    'charge': Feature('Battery', 'power', OUT, 'linkstatus', 'Sharing', 'Read from the phone', Lifetime.STREAM),
    'time': Feature('Time', 'clock', IN, 'phonetime', 'Phone time', 'Allow one preview', Lifetime.OFFER),
    'weather': Feature('Weather', 'sun', IN, 'phoneweather', 'Weather', 'Allow one forecast', Lifetime.OFFER),
    'turns': Feature('Turns', 'gps', IN, 'phoneturn', 'Phone turns', 'Enable phone turns', Lifetime.STREAM),
    'files': Feature('Files', 'download', IN, 'phonefile', 'Receive', 'Allow one file', Lifetime.FILE),
    'find': Feature('Find', 'bell', BOTH, 'finddevices', 'Find devices', 'Allow a single alert', Lifetime.LIVE),
    'smart': Feature('Smart home', 'lamp', BOTH, 'smart', 'Smart home', 'Allow favorites once', Lifetime.LIVE),
    'remote': Feature('Remotes', 'phone', BOTH, 'remotes', 'Remotes', 'Open Camera or Slides', Lifetime.LIVE),
    'screenshot': Feature('Screen', 'photo', OUT, 'screenshot', 'Screenshot', 'Review before sending', Lifetime.EXPORT),
    'design': Feature('Editor', 'sliders', BOTH, 'phonedesign', 'Editor', 'Allow one draft', Lifetime.OFFER),
    'apps': Feature('Apps', 'grid', IN, 'phoneapps', 'App access', 'Choose allowed apps', Lifetime.LIVE),
    'backup': Feature('Backup', 'notes', OUT, 'backup', 'Backup', 'Review before sending', Lifetime.EXPORT),
}
STANDARD = ('messages', 'charge', 'time')
W2 = STANDARD + ('turns', 'files', 'find', 'remote', 'screenshot', 'design', 'apps', 'backup', 'smart')
ASTEROID = STANDARD + ('weather',)

# Never display arbitrary error text, payloads or device paths.
ERRORS = {
    'One message per write': 'Split write blocked',
    'Send 1–256 bytes once per second': 'Max 256 bytes per second',
    'No battery sample': 'No battery sample',
    'Invalid phone time': 'Invalid phone time',
    'Allow one clock preview': 'Preview closed',
    'Allow one weather update': 'Forecast closed',
    'Send one complete forecast': 'Invalid forecast',
    'Enable Phone turns on the watch': 'Turns disabled',
    'One update per second': 'Too many updates',
    'Open Receive on watch': 'Receiver closed',
    'Check file and progress': 'Check file progress',
    'Refresh Find status': 'Refresh Find status',
    'No matching screenshot': 'No matching image',
    'No matching backup': 'No matching backup',
    'Refresh watch editor': 'Draft unavailable',
    'Check the watch': 'App unavailable',
    'Invalid turn': 'Invalid turn',
    'Too many messages': 'Too many messages',
    'Over 512 bytes': 'Over 512 bytes',
    'Unreadable alert': 'Unreadable alert',
}


def elapsed():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def age(stamp):
    seconds = max(0, int(elapsed() - stamp))
    for divisor, unit in ((86400, 'd'), (3600, 'h'), (60, 'm')):
        if seconds >= divisor:
            return f'{seconds//divisor}{unit} ago'
    return f'{seconds}s ago'


def track_errors(key):
    """Keep a failed GATT request local to its approved peer and feature."""
    def decorate(method):
        @wraps(method)
        def run(self, *args, **kwargs):
            try:
                return method(self, *args, **kwargs)
            except DBusError as exc:
                link = self.link
                options = kwargs.get('options', args[-1] if args else {})
                device = options.get('device')
                if (link.active and link.allowed and link.connected is not False
                        and device and device.value == link.allowed
                        and exc.type != 'org.bluez.Error.NotAuthorized'
                        and key in link.activity.keys and link.enabled(key)):
                    if link.activity.issues.get(key) != 'Result unknown':
                        link.activity.issues[key] = ERRORS.get(exc.text, 'Request rejected')
                    link.watch.dirty = True
                raise
        return run
    return decorate


class Activity:
    def __init__(self, link):
        self.link = link
        self.reset()

    def reset(self, reason=''):
        self.last = {}
        self.issues = {}
        self.stale = set()
        self.reason = reason

    @property
    def keys(self):
        return ASTEROID if self.link.gadgetbridge else W2

    def forget(self, key):
        self.last.pop(key, None)
        self.issues.pop(key, None)
        self.stale.discard(key)

    def disconnect(self):
        self.stale.update(self.last)
        # A claimed live command may already have reached the phone.
        self.issues = {key: value for key, value in self.issues.items()
                       if key in ('remote', 'smart') and value == 'Result unknown'}

    def record(self, key, kind):
        if key in self.keys:
            self.last[key] = (elapsed(), kind)
            self.stale.discard(key)
            self.issues.pop(key, None)

    def status(self, key):
        c = self.link
        if not c.enabled(key):
            return 'Off'
        if not c.active or not c.allowed:
            return 'Waiting'
        if c.connected is False:
            return 'Offline'
        if key in self.issues:
            return 'Check'
        if key in self.stale:
            return 'Stale'
        if key == 'charge' and c.gadgetbridge and c.battery and c.battery.enabled:
            return 'Subscribed'
        if key in self.last:
            return 'Seen'
        return 'No data'
