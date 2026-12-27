"""Launcher collections of trusted routes. Packs carry references and optional styling only."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile

from w2_art import ACCENTS, BLUE, CARD, INK, MINT, PINK, SOFT
from w2_backup import read_small
from w2_pocket import PocketTools
from w2_preferences import stage_preferences
from w2_minis import CATALOG
from w2_registry import EVERYDAY, GROUPS, POCKET


BUILTINS = (
    ('Everyday', 'sun', tuple(a.page for a in EVERYDAY)),
    ('Outdoors', 'gps', ('workout', 'gps', 'sensors', 'weather')),
    ('Training log', 'graph', ('workout', 'timer', 'stop', 'beat')),
    ('Focus', 'timer', ('focustimer', 'timer', 'alarm', 'notes', 'calendar')),
    ('Pocket tools', 'calc', tuple(a.page for a in POCKET) + ('calc', 'stop', 'notes')),
    ('Travel', 'web', ('world', 'weather', 'calendar', 'alarm')),
    ('Audio & voice', 'mic', ('music', 'recorder', 'fm', 'beat')),
    ('Developer kit', 'term', ('monitor', 'system', 'terminal', 'usb')),
)
# Only public pack entries may be shared. Private child screens are never import targets.
ROUTES = {a.page: a.title for group in GROUPS for a in group.apps} | {'workout': 'Workout'}
ROUTES.update({a.page: a.title for a in EVERYDAY + POCKET})
ROUTES.update({k:a.title for k,a in CATALOG.items()})
COLORS = ('Mint', 'Blue', 'Orange', 'Lilac', 'Pink', 'Gold')


def valid_pack(data):
    if not isinstance(data, dict) or set(data) != {'version', 'name', 'apps', 'style'}:
        return False
    name, apps, style = data['name'], data['apps'], data['style']
    return (type(data['version']) is int and data['version'] == 1
            and isinstance(name, str) and 0 < len(name) <= 16 and name.strip() == name and name.isprintable()
            and isinstance(apps, list) and 0 < len(apps) <= len(ROUTES)
            and all(isinstance(a, str) and a in ROUTES for a in apps) and len(set(apps)) == len(apps)
            and (style is None or (isinstance(style, dict) and set(style) == {'face', 'accent'}
                 and style['face'] in ('Digital', 'Analog') and type(style['accent']) is int
                 and 0 <= style['accent'] < len(ACCENTS))))


def style_title(style):
    return f"{style['face']} · {COLORS[style['accent']]}" if style else 'No link'


def pack_dir():
    folder = Path.home() / 'Documents' / 'Packs'
    if folder.parent.is_symlink() or folder.is_symlink():
        raise ValueError('Check pack folder')
    return folder


def export_pack(pack):
    if not valid_pack(pack):
        raise ValueError('Invalid pack')
    folder = pack_dir()
    folder.mkdir(parents=True, exist_ok=True)
    # Generate a fresh path locally. The user-supplied title is never a filename.
    with tempfile.NamedTemporaryFile(dir=folder, prefix='pack-', suffix='.w2pack',
                                     mode='w', encoding='utf8', delete=False) as out:
        json.dump(pack, out, ensure_ascii=False)
    return Path(out.name)


class LauncherPacks(PocketTools):
    def init_packs(self):
        self.init_pocket()
        self.opts['packs'] = [p for p in self.opts['packs'] if valid_pack(p)]
        self.app_list = self.registry.all_apps
        self.pack_index = None
        self.pack = dict(version=1, name=BUILTINS[0][0], apps=list(BUILTINS[0][2]), style=None)
        self.pack_draft = dict(version=1, name='', apps=[], style=None)
        self.pack_files = []

    def draw_allapps(self, now):
        self.dial_menu('All apps', [
            (a.icon, a.title, '›', lambda p=a.page: self.open_entry(p)) for a in self.app_list
        ], more=False)
        self.chip(self.panel.action_x, 75, 56, 'A–Z', lambda: self.push('appjump'), CARD, BLUE, 46, 15)

    def draw_appjump(self, now):
        self.header('Jump to')
        letters = {}
        for i, app in enumerate(self.app_list):
            letters.setdefault(app.title[0].upper(), i)
        keys = list(letters)
        count = min(6, len(keys))

        def jump(index):
            self.back()
            self.scroll = min(index, max(0, len(self.app_list) - 4))

        for i in range(count):
            group = keys[i * len(keys) // count:(i + 1) * len(keys) // count]
            title = group[0] if len(group) == 1 else group[0] + ' – ' + group[-1]
            self.chip(130 + 140 * (i % 2), 140 + 66 * (i // 2), 130, title,
                      lambda n=letters[group[0]]: jump(n), CARD, MINT)
        self.chip(200, 341, 144, 'All apps', self.back, CARD, BLUE, 46)

    def current_style(self):
        return dict(face='Analog' if self.analog else 'Digital', accent=self.opts['accent'])

    def draw_packs(self, now):
        def show(pack, index=None):
            self.pack, self.pack_index = pack, index
            self.push('pack')

        items = [('grid', 'Create pack', '+', self.new_pack)]
        current = self.current_style()
        personal = sorted(enumerate(self.opts['packs']), key=lambda pair: pair[1]['style'] != current)
        for i, pack in personal:
            status = 'Active' if pack['style'] == current else str(len(pack['apps']))
            items.append(('clock' if pack['style'] else 'grid', pack['name'], status,
                          lambda p=pack, n=i: show(p, n)))
        items.append(('notes', 'Import pack', '›', self.browse_pack_files))
        for name, icon, pages in BUILTINS:
            available = [p for p in pages if p in self.registry.index]
            if available:
                collection = dict(version=1, name=name, apps=available, style=None)
                items.append((icon, name, str(len(available)), lambda p=collection: show(p)))
        self.dial_menu('Packs', items)

    def draw_pack(self, now):
        items = []
        if self.pack['style']:
            items.append(('clock', style_title(self.pack['style']),
                          'Active' if self.current_style() == self.pack['style'] else 'Apply', self.apply_pack_style))
        for page in self.pack['apps']:
            app = self.registry.index.get(page)
            if app:
                items.append((app.icon, app.title, '›', lambda p=page: self.open_entry(p)))
            else:
                items.append(('grid', ROUTES[page], 'Unavailable', None))
        if self.pack_index is not None:
            items.extend([('sliders', 'Edit pack', '›', self.edit_pack),
                          ('notes', 'Share file', '›', self.share_pack),
                          ('back', 'Delete pack', '›', lambda: self.push('packdelete'))])
        self.dial_menu(self.pack['name'], items)

    def apply_pack_style(self):
        style = self.pack['style']
        self.native_face()
        self.analog = style['face'] == 'Analog'
        self.opts.update(analog=self.analog, accent=style['accent'])

    def new_pack(self):
        self.pack_index = None
        self.pack_draft = dict(version=1, name='', apps=[], style=None)
        self.push('packedit')

    def edit_pack(self):
        self.pack_draft = deepcopy(self.pack)
        self.push('packedit')

    def draw_packedit(self, now):
        draft = self.pack_draft

        def name():
            self.edit('Pack name', draft['name'], 16, lambda text: draft.update(name=text.strip()))

        def link():
            draft['style'] = None if draft['style'] else self.current_style()

        self.header('Edit pack' if self.pack_index is not None else 'Create pack')
        self.row_chip(133, 278, draft['name'] or 'Name pack', name, CARD, BLUE, 50)
        self.row_chip(193, 310, f"Choose apps  ·  {len(draft['apps'])}", lambda: self.push('packpick'), height=52)
        style = draft['style']
        self.row_chip(253, 290, '✓  ' + style_title(style) if style else 'Link current face + color',
                  link, CARD, ACCENTS[style['accent']] if style else BLUE, 52, 17)
        self.row_chip(322, 184, 'Save pack', self.save_pack if valid_pack(draft) else None, MINT, INK, 52)

    def draw_packpick(self, now):
        selected = self.pack_draft['apps']

        def toggle(page):
            if page in selected:
                selected.remove(page)
            else:
                selected.append(page)

        rows = []
        for page in sorted(ROUTES, key=ROUTES.get):
            app = self.registry.index.get(page)
            if app or page in selected:
                rows.append((app.icon if app else 'grid', ROUTES[page],
                             ('✓' if app else 'Missing') if page in selected else '+',
                             lambda p=page: toggle(p)))
        self.dial_menu('Choose apps', rows, more=False)
        self.chip(200, 355, 134, f'Done · {len(selected)}', self.back, CARD, MINT, 40, 16)

    def commit_packs(self, packs):
        self.capture_settings()
        try:
            stage_preferences(self, dict(self.opts, packs=packs))
        except (OSError, ValueError) as exc:
            self.inbox.post('Packs', 'Changes not saved',
                            'Check storage and retry' if isinstance(exc, OSError) else str(exc))
            return False
        self.opts['packs'] = packs
        return True

    def save_pack(self):
        draft = self.pack_draft
        if not valid_pack(draft):
            return
        packs = self.opts['packs']
        if (any(i != self.pack_index and p['name'].casefold() == draft['name'].casefold()
                for i, p in enumerate(packs)) or any(draft['name'].casefold() == n.casefold() for n, _, _ in BUILTINS)):
            self.inbox.post('Packs', 'Choose a different name')
            return
        saved = deepcopy(draft)
        updated = packs.copy()
        if self.pack_index is None:
            updated.insert(0, saved)
        elif self.pack_index < len(packs) and packs[self.pack_index] is self.pack:
            updated[self.pack_index] = saved
        else:
            self.inbox.post('Packs', 'Pack changed')
            return
        if self.commit_packs(updated):
            self.pack = saved
            self.back()
            if self.pack_index is None:
                self.scroll = 0

    def draw_packdelete(self, now):
        def remove():
            packs = self.opts['packs'].copy()
            if self.pack_index is None or self.pack_index >= len(packs) or packs[self.pack_index] is not self.pack:
                self.inbox.post('Packs', 'Pack changed')
                return
            del packs[self.pack_index]
            if not self.commit_packs(packs):
                return
            self.pack_index = None
            self.back()
            self.back()

        self.header('Delete pack?')
        self.text(200, 146, self.pack['name'], 21, width=264)
        self.text(200, 190, 'Apps and face stay.', 18, SOFT)
        self.row_chip(252, 216, 'Delete pack', remove, PINK, INK)
        self.row_chip(318, 184, 'Cancel', self.back, height=48)

    def share_pack(self):
        try:
            path = export_pack(self.pack)
            self.inbox.post('Packs', 'Saved to Documents/Packs', path.name)
        except (OSError, ValueError):
            self.inbox.post('Packs', 'Could not save file')

    def browse_pack_files(self):
        try:
            self.pack_files = sorted(path for path in pack_dir().glob('*.w2pack')
                                     if not path.is_symlink() and path.is_file())
        except (OSError, ValueError):
            self.pack_files = []
        self.push('packfiles')

    def draw_packfiles(self, now):
        if not self.pack_files:
            self.header('Import pack')
            self.text(200, 168, 'Place .w2pack files in', 18)
            self.text(200, 210, 'Documents/Packs', 20, BLUE)
            return
        self.dial_menu('Import pack', [('notes', path.stem, '›', lambda p=path: self.preview_pack(p))
                                       for path in self.pack_files])

    def preview_pack(self, path):
        try:
            if path.parent != pack_dir() or path.suffix != '.w2pack':
                raise ValueError
            data = json.loads(read_small(path))
            if not valid_pack(data):
                raise ValueError
        except (OSError, ValueError, RecursionError):
            self.inbox.post('Packs', 'Unsupported pack file')
            return
        self.back()
        self.pack_draft, self.pack_index = data, None
        self.push('packedit')
