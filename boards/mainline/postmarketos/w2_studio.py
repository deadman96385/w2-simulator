"""Local, reviewed swaps. The foreground never owns a hardware resource or a callback."""
from pathlib import Path
import time

from w2_art import BLUE, MINT, INK, SOFT, CARD, GOLD, face
from w2_records import read_bytes, documents
from w2_services import save
from w2_preferences import stage_preferences
from w2_templates import LIMIT, NAMES, compile_face, encode, paint, parse, preset


def shelf():
    return Path.home()/'.w2-dials.json'


def load_shelf():
    item = parse_shelf(read_bytes(shelf(), 2*LIMIT+128))
    if type(item) is not dict or set(item) != {'current', 'previous'}:
        raise ValueError('Check saved faces')
    return item


def parse_shelf(raw):
    from w2_templates import unique
    import json
    return json.loads(raw.decode('utf8'), object_pairs_hook=unique)


def files():
    directory = documents()/'Faces'
    if directory.is_symlink():
        raise ValueError('Check Faces folder')
    if not directory.exists():
        return []
    found = []
    for path in directory.iterdir():
        if path.suffix == '.w2face' and not path.is_symlink() and path.is_file():
            found.append(path)
            if len(found) == 32:
                break
    return sorted(found)


def read_candidate(source, panel):
    try:
        if isinstance(source, Path):
            if source.parent != documents()/'Faces' or source.parent.is_symlink():
                raise ValueError('Check Faces folder')
            if source.stat().st_size > LIMIT:
                raise ValueError('File over 256 KiB')
            data = parse(read_bytes(source, LIMIT))
        elif source in NAMES:
            data = preset(source)
        else:
            data = load_shelf()[source]
            if data is None:
                raise ValueError('No previous template')
        dial = compile_face(data, panel)
        return dial, ''
    except ValueError as error:
        return None, str(error)
    except (OSError, RecursionError, TypeError, KeyError):
        return None, 'Check face file'


def store(dial, previous):
    path = shelf()
    text = encode(dict(current=dial.data, previous=previous.data if previous else None))
    try:
        save(path, text)
    except OSError:
        # A directory sync failure may follow a successful atomic rename.
        if read_bytes(path, 2*LIMIT+128) != text.encode():
            raise
        return False
    return True


def export_face(dial):
    directory = documents()/'Faces'
    if directory.is_symlink():
        raise ValueError('Check Faces folder')
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(1, 33):
        dest = directory/f'Face-{i:02}.w2face'
        try:
            save(dest, encode(dial.data), replace=False)
            return dest.name
        except FileExistsError:
            continue
    raise ValueError('Export folder full')


class Studio:
    def init_studio(self):
        self.template = self.face_candidate = None
        self.studio_status = ''
        self.face_files = []
        if self.opts['use_dial']:
            self.template, self.studio_status = read_candidate('current', self.panel)
            if not self.template:
                self.opts['use_dial'] = False

    @property
    def face_keys(self):
        if self.template:
            return tuple(self.template.data[key]['field'] for key in ('upper', 'lower'))
        return self.opts['upper'], self.opts['lower']

    def native_face(self):
        self.template = None
        self.opts['use_dial'] = False

    def browse_faces(self):
        self.studio_status = ''
        try:
            self.face_files = files()
        except (ValueError, OSError):
            self.face_files = []
            self.studio_status = 'Check Faces folder'
        self.push('studiofiles')

    def review_face(self, source):
        if 'face-file' in self.jobs:
            self.inbox.post('Faces', 'Finishing last read')
            return
        self.face_candidate = None
        self.studio_status = 'Reading face…'
        self.push('studioreview')
        revision = self.page_generation

        def ready(result):
            if self.page == 'studioreview' and revision == self.page_generation:
                self.face_candidate, self.studio_status = result or (None, 'Check face file')
        self.submit('face-file', read_candidate, (source, self.panel), ready)

    def use_face(self):
        if self.page != 'studioreview' or self.dimmed or not self.face_candidate or not self.compatible:
            return
        try:
            existing = self.template
            if existing is None and shelf().is_file():
                existing, _ = read_candidate('current', self.panel)
            if existing and existing.data == self.face_candidate.data:
                synced = True
            else:
                synced = store(self.face_candidate, existing)
            # A native face stays active until its saved choice can change.
            if not self.opts['use_dial']:
                self.capture_settings()
                stage_preferences(self, dict(self.opts, use_dial=True))
        except (OSError, ValueError):
            self.studio_status = 'Save failed · retry'
            self.dirty = True
            return
        self.template, self.face_candidate = self.face_candidate, None
        self.opts['use_dial'] = True
        self.go('home')
        if not synced:
            self.inbox.post('Faces', 'Check storage')

    def share_face(self):
        if self.template:
            try:
                self.studio_status = export_face(self.template)
            except (ValueError, OSError):
                self.studio_status = 'Export failed'
            self.push('studioexport')

    def draw_studioexport(self, now):
        self.header('Export')
        self.text(200, 154, self.studio_status, 22, MINT)
        self.text(200, 200, 'Documents / Faces', 18, SOFT)
        self.text(200, 233, 'Includes embedded art', 17, GOLD)
        self.row_chip(302, 176, 'Done', self.back, CARD, BLUE, 50)

    def draw_studio(self, now):
        rows = [('clock', name, 'Analog' if i == 0 else 'Digital',
                 lambda n=name: self.review_face(n)) for i, name in enumerate(NAMES)]
        rows.append(('notes', 'From file', '›', self.browse_faces))
        if self.template:
            rows.append(('back', 'Built-in face', '›', lambda: self.choose_face(self.analog)))
            rows.append(('grid', 'Previous', '›', lambda: self.review_face('previous')))
            rows.append(('photo', 'Export face', '›', self.share_face))
            rows.append(('info', 'Field status', '›', lambda: self.push('facestatus')))
            rows.append(('grid', 'Live shortcuts', '›', lambda: self.push('livesettings')))
        elif shelf().is_file():
            rows.append(('grid', 'Saved face', '›', lambda: self.review_face('current')))
        name = self.template.data['name'] if self.template else 'Face studio'
        self.dial_menu(name if face(18).getlength(name) <= 166 else 'Face studio', rows)

    def draw_studiofiles(self, now):
        if not self.face_files:
            self.header('Face files')
            self.text(200, 150, self.studio_status or 'No faces found', 20, GOLD)
            self.text(200, 195, 'Put .w2face files in', 18)
            self.text(200, 224, 'Documents / Faces', 18, MINT)
            self.row_chip(291, 170, 'Back', self.back, CARD, BLUE, 48)
            return
        self.dial_menu('Face files', [('photo', path.stem, '›', lambda p=path: self.review_face(p))
                                     for path in self.face_files])

    def draw_studioreview(self, now):
        self.header('Review face')
        dial = self.face_candidate
        if not dial:
            message = self.studio_status or 'Choose a face'
            size = 18 if face(18).getlength(message) <= 330 else 15
            self.text(200, 159, message, size, GOLD, width=330)
            self.text(200, 203, 'Current face unchanged', 17, SOFT)
            self.row_chip(272, 184, 'Back', self.back, CARD, BLUE, 48)
            return
        self.text(200, 124, dial.data['name'], 19, MINT, width=258)
        fields = [self.registry.fields.get(dial.data[k]['field'], 'Fallback') for k in ('upper', 'lower')]
        self.text(200, 155, ' · '.join(fields), 17, width=310)
        info = self.studio_status or f'Artwork · {(dial.decoded+1023)//1024} KiB'
        self.text(200, 184, info if self.compatible else 'Settings unavailable', 16, SOFT, width=308)
        self.pair_chip(129, 236, 132, 'Preview', lambda: self.push('studioview'), CARD, BLUE, 48, 17)
        self.pair_chip(271, 236, 132, 'Dim', lambda: self.push('studiodim'), CARD, BLUE, 48, 17)
        self.row_chip(306, 196, 'Use face', self.use_face if self.compatible else None, MINT, INK, 50)

    def draw_studioview(self, now):
        if self.face_candidate:
            try:
                self.paint_studio(self.face_candidate, now, preview=True, ambient=self.page == 'studiodim')
            except Exception:
                self.face_candidate = None
                self.studio_status = 'Preview failed'
        if not self.face_candidate:
            self.text(200, 190, 'Preview unavailable', 19, GOLD)
        self.button((65, 65, 335, 335), self.back, 'Back')

    draw_studiodim = draw_studioview

    def paint_studio(self, dial, now, *, preview=False, ambient=False):
        values = {}
        entry = None
        if not ambient:
            for key in ('upper', 'lower'):
                slot = dial.data[key]
                field = slot['field']
                if field not in self.registry.fields:
                    continue
                value = self.face_value(field, now)
                if (field == 'sensors' and self.data.get('steps') is None) or (field == 'power' and '—' in value):
                    value = None
                values[field] = value
            if not preview and dial.data['upper']['field'] == 'calendar':
                entry = self.travel_window()
        paint(self.im, dial, self.panel, time.localtime(), values, ambient=ambient,
              contrast=self.opts['contrast'], twelve=self.twelve, departure=entry)
        if preview or ambient:
            return
        self.button(dial.boxes['clock'], lambda: self.go('launcher'), 'Apps')
        for key in ('upper', 'lower'):
            field = dial.data[key]['field']
            if field not in self.registry.fields:
                continue
            if key == 'upper' and entry:
                def open_trip():
                    if self.travel_window() == entry:
                        self.open_face_entry(entry)
                self.button(dial.boxes[key], open_trip, entry.text if entry.privacy == 'plan' else 'Departure')
            else:
                self.button(dial.boxes[key], lambda f=field: self.push(f), self.registry.fields[field])
        self.task_shortcut(now, self.face_tasks())
