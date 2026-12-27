"""User-selected, versioned transfers. Each restore replaces exactly one file."""
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
import datetime as dt
import re
import json
from pathlib import Path
import tempfile

from w2_backup_pages import BackupPages, KINDS
from w2_calendar import calendar_path, snapshot as appointments_snapshot
from w2_contacts import validate_book, unique_keys, snapshot as contacts_snapshot
from w2_device import command
from w2_services import save, file_stamp
from w2_backup_link import LIMIT

# Positive list so new options never silently become exportable.
FIELDS = ('analog', 'upper', 'lower', 'accent', 'face_zone', 'glances', 'twelve',
          'timeout', 't9', 'level', 'haptic', 'taps', 'ambient', 'night', 'wake')



def read_small(path):
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError('Check backup file')
    with path.open('rb') as stream:
        raw = stream.read(LIMIT+1)
    if len(raw) > LIMIT:
        raise ValueError('Backup too large')
    return raw.decode('utf8')


def count(kind, data):
    return len(data.splitlines()) if kind == 'Calendar' else len(data)


def difference(kind, before, after):
    """Multisets preserve duplicate appointments. Pair edits at the same civil start."""
    if kind == 'Calendar':
        def starts(lines):
            result = Counter()
            for line, n in lines.items():
                start = re.match(r'\d{2}/\d{2}/\d{4}(?: @ \d{2}:\d{2})?', line)
                if start:
                    result[start[0]] += n
            return result
        a, b = Counter(before.splitlines()), Counter(after.splitlines())
        added, removed = b-a, a-b
        changed = sum((starts(added) & starts(removed)).values())
        return sum(added.values())-changed, changed, sum(removed.values())-changed
    changed = sum(before[k] != after[k] for k in before.keys() & after.keys())
    return len(after.keys()-before.keys()), changed, len(before.keys()-after.keys())


@dataclass(frozen=True)
class Review:
    kind: str
    path: Path
    stamp: object
    text: str
    created: dt.date
    current: object
    data: object
    target: Path
    target_stamp: object
    restore: bool

    @cached_property
    def totals(self):
        return difference(self.kind, self.current, self.data)

    @cached_property
    def entries(self):
        return count(self.kind, self.data)

    @cached_property
    def size(self):
        return len(self.text.encode())

    def check_file(self):
        if self.path.parent.is_symlink() or self.path.is_symlink() or file_stamp(self.path) != self.stamp:
            raise ValueError('File changed')
        if self.restore and read_small(self.path) != self.text:
            raise ValueError('File changed')


def validate(kind, data, watch):
    if kind == 'Preferences':
        if not watch.compatible or not isinstance(data, dict) or set(data) != set(FIELDS):
            raise ValueError('Unknown preferences')
        if any(type(data[k]) is not type(watch.opts[k]) for k in FIELDS):
            raise ValueError('Invalid preferences')
        if (any(data[key] not in allowed for key, allowed in watch.preference_choices().items() if key in FIELDS)
                or list(watch.registry.order(data['glances'])) != data['glances']):
            raise ValueError('Unsupported layout')
    elif kind == 'Contacts':
        validate_book(data)
    elif kind == 'Calendar':
        if not isinstance(data, str) or '\x00' in data:
            raise ValueError('Invalid appointments')
        # Ask calcurse to parse appointments on a throwaway data directory.
        # No imported hooks, settings or arbitrary file names are accepted.
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'apts').write_text(data, encoding='utf8')
            ok, _ = command('calcurse', '-D', tmp, '-Q', '--days', '1', stdin='')
            if not ok:
                raise ValueError('Invalid calendar')
    else:
        raise ValueError('Unknown section')


def envelope(text):
    info = json.loads(text, object_pairs_hook=unique_keys)
    if (not isinstance(info, dict) or set(info) != {'version', 'section', 'created', 'data'}
            or type(info['version']) is not int or info['version'] != 1 or info['section'] not in KINDS
            or not isinstance(info['created'], str)):
        raise ValueError('Wrong backup version')
    date = dt.date.fromisoformat(info['created'])
    if date.isoformat() != info['created']:
        raise ValueError('Invalid date')
    return info['section'], date, info['data']


def unpack(text, kind, watch):
    section, date, data = envelope(text)
    if section != kind:
        raise ValueError('Wrong section')
    validate(kind, data, watch)
    return date, data


def check_incoming(text):
    from w2_board import configured, display_board
    from w2_settings import Settings, PREFS
    profile = Settings()
    profile.compatible, profile.opts = True, PREFS
    board = display_board()
    profile.registry = configured(board)
    # Receipt checks format and board compatibility. Restore still requires the
    # user to have enabled each referenced app in the actual watch registry.
    profile.registry.activate(k for k,app in profile.registry.catalog.items() if app.available(board,profile.registry))
    kind, date, data = envelope(text)
    validate(kind, data, profile)
    return kind


class Backup(BackupPages):
    def init_backup(self):
        self.section = KINDS[0]
        self.clear_backup()

    def backup_path(self, kind=None):
        return Path.home() / 'Documents' / ('w2-' + (kind or self.section).lower() + '.json')

    @staticmethod
    def appointments():
        return calendar_path()

    def backup_target(self, kind):
        if kind == 'Calendar':
            return self.appointments()
        return self.contacts_file if kind == 'Contacts' else self.prefs_file

    def backup_values(self, kind, target):
        if kind == 'Preferences':
            return {k: deepcopy(self.opts[k]) for k in FIELDS}
        if kind == 'Contacts':
            if self.book_error or contacts_snapshot(target) != self.book_snapshot:
                raise ValueError('Reload contacts')
            return deepcopy(self.contacts)
        return appointments_snapshot(target)

    def prepare_backup(self, kind, restore=False, incoming=None):
        if incoming:
            from w2_delivery import destination_folder
            if (not restore or incoming.parent != destination_folder('Backup')
                    or incoming.suffix != '.w2backup'):
                raise ValueError('Check file')
            path = incoming
        else:
            path = self.backup_path(kind)
        target = self.backup_target(kind)
        if (path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file())
                or target.is_symlink() or target.parent.is_symlink()):
            raise ValueError('Check folder')
        stamp, target_stamp = file_stamp(path), file_stamp(target)
        current = self.backup_values(kind, target)
        if restore:
            text = read_small(path)
            date, data = unpack(text, kind, self)
        else:
            validate(kind, current, self)
            data = current
            date = dt.date.today()
            text = json.dumps(dict(version=1, section=kind, created=date.isoformat(), data=data))
            if len(text.encode()) > LIMIT:
                raise ValueError('Backup too large')
        return Review(kind, path, stamp, text, date, current, data, target, target_stamp, restore)

    def apply_backup(self, review):
        if review is None or review.kind != self.section or self.backup_target(review.kind) != review.target:
            raise ValueError('Check section')
        if review.path != self.backup_path():
            from w2_delivery import destination_folder
            if not review.restore or review.path.parent != destination_folder('Backup'):
                raise ValueError('Check folder')
        review.check_file()
        path = review.target
        if (path.is_symlink() or path.parent.is_symlink() or file_stamp(path) != review.target_stamp
                or self.backup_values(review.kind, path) != review.current):
            raise ValueError('Data changed')
        if review.restore:
            if review.kind == 'Preferences':
                validate('Preferences', review.data, self)
            self.restore_data(review.data)
        else:
            review.path.parent.mkdir(mode=0o700, exist_ok=True)
            save(review.path, review.text, replace=review.stamp is not None)

    def export_data(self):
        self.apply_backup(self.prepare_backup(self.section))

    def read_backup(self):
        return unpack(read_small(self.backup_path()), self.section, self)

    def restore_data(self, data):
        if self.section == 'Preferences':
            if not self.compatible:
                raise ValueError('Incompatible settings')
            values = {**self.opts, **data, 'use_dial': False}
            save(self.prefs_file, json.dumps(values))
            self.stored = deepcopy(values)
            self.settings_saved()
            self.native_face()
            self.opts.update(data)
            self.set_glances(data['glances'])
            for key in ('analog', 'twelve', 'level', 'timeout'):
                setattr(self, key, data[key])
            self.keys.t9 = data['t9']
            self.brightness(self.level)
        elif self.section == 'Contacts':
            self.write_contacts(data, restore=True)
        else:
            path = self.appointments()
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError('Check calendar directory')
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            save(path, data)
            self.calendar_changed()
