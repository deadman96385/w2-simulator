"""Trusted, data-only mini apps. No module names, file paths or commands in a manifest."""
from dataclasses import dataclass
import json
import re

API = 1
ICONS = ('graph', 'timer', 'heart', 'hand', 'sun', 'clock', 'grid')
SHAPES = ('circle', 'square')
LIMIT = 256


@dataclass(frozen=True)
class Mini:
    key: str
    title: str
    icon: str
    goals: tuple
    version: int = 2
    publisher: str = 'W2'
    minimum: int = API
    target: int = API
    panels: tuple = SHAPES
    minimum_size: int = 320
    optional: str = 'steps'
    required: str = ''
    actions: tuple = ('add', 'subtract', 'reset')

    def available(self, board, registry):
        return (board.diameter >= self.minimum_size and board.panel.value in self.panels and
                (not self.required or registry.supports(self.required)))

    def initial(self):
        return dict(version=self.version, enabled=True, count=0, goal=self.goals[0], access=False)

    def stage(self, previous):
        """Prepare a copy. Old data never grants a new permission."""
        if previous is None:
            return self.initial()
        if not isinstance(previous, dict) or type(previous.get('version')) is not int:
            raise ValueError('Invalid app data')
        data = previous.copy()
        if data['version'] == 1 and self.version == 2 and set(data) == {'version','enabled','count'}:
            data = {**self.initial(), 'count':data['count'], 'enabled':data['enabled']}
        if data['version'] != self.version:
            raise ValueError('Check version')
        if (set(data) != self.initial().keys() or type(data['count']) is not int or not 0 <= data['count'] <= 9999
                or type(data['goal']) is not int or data['goal'] not in self.goals
                or type(data['access']) is not bool or type(data['enabled']) is not bool
                or len(json.dumps(data)) > LIMIT):
            raise ValueError('Invalid app data')
        if not data['enabled'] or not self.optional:
            data['access'] = False
        return data

    def apply(self, state, action):
        if action not in self.actions or not state['enabled']:
            raise ValueError('Unsupported action')
        count = state['count']
        return {**state, 'count': {'add': min(9999, count+1), 'subtract': max(0, count-1), 'reset': 0}[action]}


    @property
    def sample(self):
        return f'{self.title}  2/{self.goals[0]}'


@dataclass(frozen=True)
class CountdownMini(Mini):
    """Durations in seconds. All scheduling and alert delivery belong to Timers."""
    optional: str = ''
    version: int = 1
    actions: tuple = ('toggle', 'extend', 'reset')

    def initial(self):
        return dict(version=self.version, enabled=True, seconds=self.goals[0], instance='', access=False)

    def stage(self, previous):
        if previous is None:
            return self.initial()
        if (not isinstance(previous,dict) or previous.keys() != self.initial().keys()
                or type(previous['version']) is not int or previous['version'] != self.version
                or type(previous['enabled']) is not bool or previous['access'] is not False
                or type(previous['seconds']) is not int or previous['seconds'] not in self.goals
                or not isinstance(previous['instance'],str)
                or not re.fullmatch(r'(?:[0-9a-f]{32})?', previous['instance'])
                or len(json.dumps(previous)) > LIMIT):
            raise ValueError('Check timer data')
        return previous.copy()

    def apply(self, state, action):
        raise ValueError('Use the timer service')

    @property
    def sample(self):
        minutes, seconds = divmod(self.goals[0],60)
        return f'{self.title}  {minutes:02}:{seconds:02}'


def validate_catalog(items, reserved=()):
    keys = set(reserved)
    result = {}
    for app in items:
        timed = type(app) is CountdownMini
        if (type(app) not in (Mini, CountdownMini) or not isinstance(app.key,str) or not re.fullmatch('[a-z]{3,12}',app.key)
                or app.key in keys or app.key.startswith('mini') or app.icon not in ICONS
                or not isinstance(app.title,str) or not 1 <= len(app.title) <= 10 or not app.title.isascii()
                or not app.title.isprintable() or app.title.strip() != app.title
                or app.publisher != 'W2' or type(app.version) is not int or app.version not in (1,2)
                or type(app.minimum) is not int or type(app.target) is not int or not 1 <= app.minimum <= app.target <= API
                or type(app.minimum_size) is not int or not 320 <= app.minimum_size <= 400
                or type(app.panels) is not tuple or not app.panels or any(p not in SHAPES for p in app.panels)
                or app.actions != (('toggle','extend','reset') if timed else ('add','subtract','reset'))
                or app.optional not in ('','steps') or (timed and (app.optional or app.version != 1))
                or app.required not in ('','iio') or type(app.goals) is not tuple or not 1 <= len(app.goals) <= 12
                or any(type(n) is not int or not ((10 <= n <= 5940) if timed else (1 <= n <= 999)) for n in app.goals)
                or len(set(app.goals)) != len(app.goals)):
            raise ValueError('Invalid mini app')
        keys.add(app.key)
        result[app.key] = app
    return result


# Append only. The first twelve Link field numbers already belong to the native faces.
BUNDLED = (Mini('rounds', 'Rounds', 'timer', (5, 10, 15, 20, 25, 50)),
           CountdownMini('tea', 'Tea', 'clock', (180, 240, 300, 10, 60, 120, 360, 420)))
CATALOG = validate_catalog(BUNDLED)
FIELD_IDS = tuple(CATALOG)
if len(FIELD_IDS) > 4:
    raise ValueError('Extend the Link field mask before adding more fields')

