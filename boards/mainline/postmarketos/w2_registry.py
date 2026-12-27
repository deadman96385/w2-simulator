"""Trusted built-in applications. Only board-supported entries reach the shell."""

from dataclasses import dataclass

from w2_minis import BUNDLED, validate_catalog


@dataclass(frozen=True)
class Feature:
    page: str
    title: str
    icon: str
    requires: str = ''
    glance: str = ''
    field: str = ''
    settings: str = ''
    version: int = 1


@dataclass(frozen=True)
class Group:
    name: str
    icon: str
    apps: tuple


GROUPS = (
    Group('Essentials', 'timer', (
        Feature('timer', 'Timer', 'timer', glance='timer', field='Countdown'),
        Feature('calendar', 'Calendar', 'calendar', glance='calendar', field='Date'),
        Feature('stop', 'Stopwatch', 'stop'),
        Feature('power', 'Power', 'power', glance='power', field='Battery', settings='energy'),
        Feature('system', 'System', 'info', glance='system', settings='device'),
        Feature('settings', 'Settings', 'gear'),
    )),
    Group('Utilities', 'term', (
        Feature('calc', 'Calc', 'calc'),
        Feature('terminal', 'Terminal', 'term'),
        Feature('notes', 'Notes', 'notes'),
        Feature('monitor', 'Monitor', 'graph'),
        Feature('browser', 'Browser', 'web'),
        Feature('faces', 'Faces', 'clock', settings='personal'),
    )),
    Group('Daily', 'message', (
        Feature('weather', 'Weather', 'sun', field='Weather'),
        Feature('music', 'Music', 'music', glance='audio', field='Music'),
        Feature('contacts', 'Contacts', 'person'),
        Feature('calls', 'Calls', 'phone'),
        Feature('messages', 'Messages', 'message'),
        Feature('tools', 'Tools', 'grid', 'x11'),
    )),
    Group('Device', 'sliders', (
        Feature('quick', 'Controls', 'sliders'),
        Feature('recorder', 'Recorder', 'mic', 'microphone'),
        Feature('haptics', 'Haptics', 'hand', 'motor'),
        Feature('battery', 'Battery', 'power'),
        Feature('performance', 'Speed', 'graph'),
        Feature('night', 'Nightstand', 'moon'),
    )),
    Group('Explore', 'gps', (
        Feature('world', 'World', 'web', field='World time'),
        Feature('alarm', 'Alarm', 'bell', field='Next alarm', settings='datetime'),
        Feature('gallery', 'Gallery', 'photo'),
        Feature('fm', 'FM Radio', 'radio', 'fm'),
        Feature('sensors', 'Toolwatch', 'graph', 'iio', 'activity', 'Steps'),
        Feature('gps', 'GPS', 'gps', 'gnss'),
    )),
    Group('Connect', 'wifi', (
        Feature('wifi', 'Wi-Fi', 'wifi', 'wifi', 'links', settings='connections'),
        Feature('bluetooth', 'Bluetooth', 'bt', 'bluetooth'),
        Feature('companion', 'Companion', 'phone', 'bluetooth'),
        Feature('reader', 'Reader', 'notes'),
        Feature('beat', 'Beat', 'music', 'motor'),
        Feature('usb', 'USB', 'grid', 'usb'),
    )),
)
EVERYDAY = (Feature('goalrings', 'Daily activity', 'graph'),
            Feature('focustimer', 'Focus timer', 'timer'),
            Feature('daylight', 'Daylight', 'sun'),
            Feature('wallet', 'Wallet', 'notes'))
POCKET = (Feature('tallies', 'Counters', 'graph'),
          Feature('pocketlists', 'Quick lists', 'notes'),
          Feature('dice', 'Dice', 'grid'),
          Feature('daymath', 'Date math', 'calendar'),
          Feature('units', 'Convert', 'calc'),
          Feature('splitbill', 'Split bill', 'calc'))
INTERNAL = EVERYDAY + POCKET + (Feature('workout', 'Workout', 'graph', field='Workout'),
            Feature('inbox', 'Notifications', 'bell', field='Unread'),
            Feature('today', 'Today', 'calendar', glance='today', field='Today'),
            Feature('schedule', 'Schedule', 'clock', field='Next due'))
GLANCES = ('calendar', 'power', 'timer', 'activity', 'links', 'system', 'today', 'audio')
CAPABILITIES = frozenset(app.requires for g in GROUPS for app in g.apps if app.requires)


class Registry:
    def __init__(self, capabilities=CAPABILITIES, groups=GROUPS, *, variant='custom'):
        self.variant = variant
        self.capabilities = frozenset(capabilities)
        self.groups = []
        self.index = {}
        for group in groups:
            if not 1 <= len(group.apps) <= 6:
                raise ValueError('Expected 1 to 6 apps per launcher page')
            apps = tuple(a for a in group.apps if not a.requires or a.requires in self.capabilities)
            if apps:
                self.groups.append(Group(group.name, group.icon, apps))
        for app in (*self.launcher, *INTERNAL):
            if app.page in self.index or not app.page.isidentifier() or app.version != 1:
                raise ValueError(f'Invalid or duplicate app {app.page}')
            self.index[app.page] = app
        if not 1 <= len(self.groups) <= 6:
            raise ValueError('Page directory capacity exceeded')
        self.fields = {a.page: a.field for a in self.index.values() if a.field}
        self.glances = {a.glance: a for a in self.index.values() if a.glance}

        self.catalog = validate_catalog(BUNDLED, set(self.index) | set(GLANCES))
        self.minis = {}

    def activate(self, enabled):
        # Rebuild the optional surfaces together. Never change classic page indices.
        enabled = set(enabled)
        self.index = {k:v for k,v in self.index.items() if k not in self.minis}
        self.minis = {k:app for k,app in self.catalog.items() if k in enabled}
        for key, app in self.minis.items():
            self.index[key] = Feature(key, app.title, app.icon, app.required, key, app.title, 'miniconfig')
        self.fields = {a.page:a.field for a in self.index.values() if a.field}
        self.glances = {a.glance:a for a in self.index.values() if a.glance}

    @property
    def all_apps(self):
        return sorted((*self.launcher, *(self.index[k] for k in self.minis)), key=lambda a:a.title.casefold())

    @property
    def launcher(self):
        return tuple(a for group in self.groups for a in group.apps)

    def supports(self, capability):
        return capability in self.capabilities

    def available(self, page):
        if page.startswith('usb'):
            return self.supports('usb')
        if page.startswith(('bt', 'bike')) or page in (
                'phoneapps', 'pager', 'phonealerts', 'phoneclears', 'mirrorcode',
                'pairing', 'linkinfo', 'linkoffline', 'linkfeature', 'linkfeatures', 'linkstatus',
                'linkrevoke', 'linkbonds', 'linkreview', 'linkswitch'):
            return self.supports('bluetooth')
        if page.startswith('wifi'):
            return self.supports('wifi')
        if page in self.catalog:
            return page in self.minis
        if page == 'meter':
            return self.supports('microphone')
        if page == 'labs':
            return self.supports('x11')
        if page in ('motion', 'steps', 'gestures', 'optics', 'instruments', 'magcal', 'compass', 'level'):
            return self.supports('iio')
        if page in self.index:
            return True
        return all(a.page != page for group in GROUPS for a in group.apps)

    def entries(self, page=None):
        apps = self.launcher if page is None else self.groups[page].apps
        return [(a.title, a.icon, a.page) for a in apps]

    def order(self, saved):
        default = tuple(g for g in GLANCES if g in self.glances)
        valid = default + tuple(self.minis)
        if not isinstance(saved, list):
            return default
        return tuple(dict.fromkeys(g for g in saved if isinstance(g, str) and g in valid)) or default

    def validate(self, shell):
        for key in self.catalog:
            if hasattr(shell, 'draw_'+key) or hasattr(shell, 'glance_'+key):
                raise ValueError('Reserved mini app route')
        for app in self.index.values():
            for page in (app.page, app.settings):
                route = 'mini' if page in self.minis else page
                if route and not callable(getattr(shell, 'draw_' + route, None)):
                    raise ValueError(f'Missing page {page}')
            if app.glance and app.glance != app.page and not hasattr(shell, 'glance_' + app.glance):
                raise ValueError(f'Missing glance {app.glance}')
