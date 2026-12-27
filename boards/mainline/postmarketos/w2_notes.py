"""Titled local notes. Keep each unsaved editor and its original file separate."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import unicodedata

from w2_art import BLUE, CARD, GOLD, INK, RED, SOFT, face
from w2_services import durable_home, save
from w2_text import shorten

LIMIT = 8192


def read_note(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise OSError('Not a local note')
    if not path.exists():
        return None
    if not path.is_file():
        raise OSError('Not a file')
    with path.open(encoding='utf8', newline='') as f:
        text = f.read(LIMIT + 1)
    if len(text) > LIMIT:
        raise ValueError('Note too long')
    return text


def note_filename(title):
    title = unicodedata.normalize('NFC', title.strip())
    if (not 1 <= len(title) <= 36 or not title.isprintable() or title.startswith('.')
            or any(ch in title for ch in '/\\') or title.casefold() == 'notes'):
        raise ValueError('Choose another title')
    return title + '.txt'


def revision(text):
    return sha256(text.encode('utf8')).hexdigest() if text is not None else None


@dataclass
class Draft:
    text: str
    original: str
    existed: bool
    status: str
    index: int
    undo: object
    editor: object


class NoteLibrary:
    def init_notes(self):
        self.main_note = Path.home()/'notes.txt'
        self.note_dir = Path.home()/'Notes'
        self.notes_file = self.main_note
        self.recovery = self.notes_file.with_suffix('.txt.save')
        self.note_drafts = {}
        self.note_transfer = None
        self.note_received = {}
        self.note_editor = None
        self.notes = self.original = None
        self.note_existed = False
        self.note_status = ''
        self.note_index = 0
        self.note_undo = None

    @property
    def note_dirty(self):
        return self.notes is not None and (self.notes != self.original
                or (not self.note_existed and self.notes_file != self.main_note))

    def load_notes(self):
        if self.note_dirty:
            return
        try:
            source = read_note(self.notes_file)
            self.note_existed = source is not None
            self.original = source or ''
            if self.notes != self.original:
                self.note_index, self.note_undo, self.note_editor = 0, None, None
                self.note_status = ''
            self.notes = self.original
            if source is None and self.recovery.exists():
                self.notes = read_note(self.recovery) or ''
                self.note_status = 'Recovered draft'
        except (OSError, ValueError):
            self.notes = None
            self.note_status = 'Read failed'

    def edit_note(self):
        self.edit('Notes', self.notes, LIMIT, self.draft, True)
        if self.note_editor and self.note_editor.value == self.notes:
            self.editor.pos = self.note_editor.pos
            self.editor.history = self.note_editor.history.copy()

    def draft(self, value):
        if value != self.notes:
            self.note_index, self.note_undo = 0, None
        self.notes = value
        self.note_status = 'Unsaved' if self.note_dirty else ''
        self.scroll = 0

    def save_notes(self):
        if self.notes is None:
            return
        try:
            current = read_note(self.notes_file)
            if current != (self.original if self.note_existed else None):
                self.note_status = 'File changed externally'
                return
            if self.notes_file != self.main_note:
                self.note_dir.mkdir(mode=0o700, exist_ok=True)
            save(self.notes_file, self.notes, replace=self.note_existed)
            self.original = self.notes
            self.note_existed = True
            if revision(self.original) == self.note_received.pop(self.notes_file, None):
                self.opts['note_revisions'][self.notes_file.name] = revision(self.original)
            self.note_status = 'Saved' if durable_home() else 'Saved until reboot'
        except FileExistsError:
            self.note_status = 'File changed externally'
        except (OSError, ValueError):
            self.note_status = 'Save failed'

    def recover(self):
        try:
            value = self.notes + ('\n' if self.notes else '') + read_note(self.recovery)
            if len(value) > LIMIT:
                self.note_status = 'Note too long'
                return
            self.draft(value)
        except (OSError, ValueError, TypeError):
            self.note_status = 'Recovery failed'

    def note_paths(self):
        files = set(self.note_drafts)
        if not self.note_dir.is_symlink():
            files.update(p for p in self.note_dir.glob('*.txt') if not p.is_symlink() and p.is_file()
                         and not p.name.startswith('.') and p.stem.casefold() != 'notes' and p.name.isprintable())
        files.update((self.main_note, self.notes_file))
        return sorted(files, key=lambda p: (p.name not in self.opts['pinned_notes'],
                                           p != self.main_note, p.name.casefold()))

    def switch_note(self, path):
        if path != self.notes_file:
            if self.note_dirty:
                self.note_drafts[self.notes_file] = Draft(self.notes, self.original, self.note_existed,
                                                         self.note_status, self.note_index, self.note_undo,
                                                         self.note_editor)
            self.notes_file, self.recovery = path, path.with_suffix('.txt.save')
            self.notes = self.original = self.note_editor = self.note_undo = None
            self.note_existed = False
            self.note_status, self.note_index = '', 0
            draft = self.note_drafts.pop(path, None)
            if draft:
                self.notes, self.original, self.note_existed = draft.text, draft.original, draft.existed
                self.note_status, self.note_index = draft.status, draft.index
                self.note_undo, self.note_editor = draft.undo, draft.editor
        self.go('notes')

    def name_note(self, title, copy=False):
        try:
            path = self.note_dir/note_filename(title)
            if self.note_dir.is_symlink() or path.is_symlink() or path.exists() or path in self.note_paths():
                raise ValueError('Title unavailable')
            if copy:
                self.note_dir.mkdir(mode=0o700, exist_ok=True)
                save(path, self.notes, replace=False)
        except ValueError as exc:
            self.inbox.post('Notes', str(exc))
            return
        except OSError:
            self.inbox.post('Notes', 'Could not save copy')
            return
        self.switch_note(path)
        if not copy:
            self.note_status = 'Unsaved'
            self.edit_note()

    def draw_noteoptions(self, now):
        pinned = self.opts['pinned_notes']
        key = self.notes_file.name
        def pin():
            if key in pinned:
                pinned.remove(key)
            else:
                pinned.append(key)
        items = [
            ('notes', 'All notes', '›', lambda: self.push('notebooks')),
            ('keyboard', 'New note', '›', lambda: self.edit('Title', '', 36, self.name_note)),
        ]
        if self.notes is not None:
            items += [('notes', 'Pin note' if self.note_existed else 'Save to pin',
                       'On' if key in pinned else 'Off', pin if self.note_existed else None),
                      ('notes', 'Save copy', '›', lambda: self.edit('Copy title', '', 36,
                                                                   lambda t: self.name_note(t, True)))]
        if self.note_dirty:
            items.append(('back', 'Discard draft', '›', lambda: self.push('notediscard')))
        elif self.notes is not None and self.note_existed:
            items.append(('grid', 'Folder sync', '›', self.inspect_note_sync))
        self.dial_menu('Note options', items)

    def inspect_note_sync(self):
        if self.note_dirty or not self.note_existed or self.notes is None:
            return
        folder = Path.home()/'Sync'
        path = folder/self.notes_file.name
        try:
            if read_note(self.notes_file) != self.original:
                raise ValueError('Reopen note')
            incoming = read_note(path)
        except (OSError, ValueError):
            self.inbox.post('Notes', 'Check both files')
            return
        base = self.opts['note_revisions'].get(path.name)
        if incoming is None:
            mode = 'New file'
        elif incoming == self.original:
            mode = 'Up to date'
        elif base == revision(incoming):
            mode = 'Watch changed'
        elif base == revision(self.original):
            mode = 'Folder changed'
        else:
            mode = 'Different copies'
        self.note_transfer = path, incoming, mode
        self.push('notesync')

    def apply_note_sync(self):
        if not self.note_transfer:
            return
        path, incoming, mode = self.note_transfer
        if self.note_dirty or path.name != self.notes_file.name:
            return
        try:
            if read_note(self.notes_file) != self.original or read_note(path) != incoming:
                self.back()
                self.inbox.post('Notes', 'Files changed · review again')
                return
            if mode in ('New file', 'Watch changed'):
                path.parent.mkdir(mode=0o700, exist_ok=True)
                save(path, self.original, replace=incoming is not None)
            elif mode in ('Folder changed', 'Different copies'):
                # Never silently replace a watch file, including the first
                # time two devices have different versions of a named note.
                self.draft(incoming)
                self.note_received[self.notes_file] = revision(incoming)
                self.note_status = 'Review before saving'
                self.go('notes')
                return
        except (OSError, ValueError):
            self.inbox.post('Notes', 'Folder sync failed')
            return
        self.opts['note_revisions'][path.name] = revision(self.original)
        self.go('notes')
        self.note_status = 'Matches folder'

    def draw_notesync(self, now):
        self.header('Folder sync')
        if not self.note_transfer:
            self.text(200, 190, 'Select a saved note', 19, SOFT)
            return
        path, _, mode = self.note_transfer
        incoming = mode in ('Folder changed', 'Different copies')
        self.text(200, 130, mode, 21, GOLD)
        self.text(200, 173, '~/Sync/'+path.name, 17, width=300)
        self.text(200, 209, 'Watch file stays until Save' if incoming else 'This file only', 17, SOFT)
        self.text(200, 238, 'Local folder · no upload', 16, SOFT)
        title = 'Load draft' if incoming else 'Done' if mode == 'Up to date' else 'Write to folder'
        self.row_chip(297, 216, title, self.apply_note_sync, BLUE, INK, 50)

    def draw_notebooks(self, now):
        items = []
        for path in self.note_paths():
            dirty = self.note_dirty if path == self.notes_file else path in self.note_drafts
            label = 'Notes' if path == self.main_note else path.stem
            state = 'Draft' if dirty else 'Open' if path == self.notes_file else '›'
            if path.name in self.opts['pinned_notes']:
                label = '★ ' + label
            items.append(('notes', label, state, lambda p=path: self.switch_note(p)))
        self.dial_menu('All notes', items)

    def draw_notediscard(self, now):
        def discard():
            self.note_received.pop(self.notes_file, None)
            self.notes = self.note_editor = self.note_undo = None
            if not self.note_existed and self.notes_file != self.main_note:
                self.switch_note(self.main_note)
            else:
                self.go('notes')
        self.header('Discard?')
        self.text(200, 151, shorten(self.notes_file.stem, 267, face(21).getlength), 21, GOLD)
        self.text(200, 202, 'Lose unsaved changes?', 18, SOFT)
        self.pair_chip(131, 271, 124, 'Keep', self.back, CARD, BLUE)
        self.pair_chip(269, 271, 124, 'Discard', discard, RED, INK)
