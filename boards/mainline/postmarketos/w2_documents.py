"""Page navigation for local MuPDF documents, shared by both panel shapes."""
from hashlib import blake2s

from w2_apps import App
from w2_art import BLUE, CARD, GOLD, SOFT


def document_key(path):
    # Don't put a second filename history in settings. A replacement at the
    # same path should not inherit an older document's pages.
    info = path.stat()
    version = f'{path.name}\0{info.st_size}\0{info.st_mtime_ns}'
    return blake2s(version.encode('utf-8', 'surrogateescape'), digest_size=16).hexdigest()


def read_pages(record, total=9999999):
    if not isinstance(record, dict):
        return 1, [], False
    page = record.get('page')
    if type(page) is not int or not 1 <= page <= total:
        page = 1
    marks = record.get('marks')
    if not isinstance(marks, list):
        marks = []
    marked = sorted({n for n in marks if type(n) is int and 1 <= n <= total})
    return page, marked, record.get('width') is True


class DocumentPages:
    def open_mupdf(self, path):
        try:
            key = document_key(path)
        except OSError:
            self.refresh_documents()
            self.inbox.post('Reader', 'File unavailable')
            return
        page, _, width = read_pages(self.opts['document_pages'].get(key))
        app = App('Reader', 'pdf', ['mupdf-x11', '-r', '44', str(path), str(page)])
        if self.native.app and self.native.document == (path, key):
            self.go('app')
            return
        self.open_entry(app)
        if self.native.app == app:
            self.native.document = (path, key)
            self.native.reader_width = width

    def document_marks(self):
        if not self.native.document or not self.native.reader_position:
            return []
        key = self.native.document[1]
        return read_pages(self.opts['document_pages'].get(key), self.native.reader_position[1])[1]

    def record_page(self, marks=None):
        n = self.native
        if not n.document or not n.reader_position:
            return
        key = n.document[1]
        books = self.opts['document_pages']
        if marks is None:
            marks = self.document_marks()
        books.pop(key, None)
        books[key] = dict(page=n.reader_position[0], marks=marks, width=n.reader_width)
        # Retain bookmarks even when many other files have been viewed.
        unmarked = [k for k, v in books.items() if not isinstance(v, dict) or not v.get('marks')]
        for old in unmarked[:-32]:
            del books[old]

    def document_changed(self, previous):
        n = self.native
        if not n.document or not n.reader_position:
            return
        if previous is None:
            self.remember_document(n.document[0])
        if n.reader_width:
            n.fit_reader()
        self.record_page()

    def toggle_document_mark(self):
        page = self.native.reader_position[0]
        marks = self.document_marks()
        if page in marks:
            marks.remove(page)
        else:
            marks.append(page)
        self.record_page(sorted(marks))

    def reader_key(self, key):
        if key in ('-', '+') and self.native.reader_width:
            self.native.reader_width = False
            self.record_page()
        self.native.key(key)

    def jump_document(self, value):
        n = self.native
        if not n.reader_position:
            return
        if not (value.isascii() and value.isdecimal() and 1 <= len(value) <= 7
                and 1 <= int(value) <= n.reader_position[1]):
            self.inbox.post('Reader', f'Enter 1 to {n.reader_position[1]}')
            return
        self.go('app')
        for key in str(int(value)) + 'g':
            n.key(key)
        # The next window title acknowledges the jump. Never save a requested
        # page before the actual reader has reached it.

    def document_toolbar(self, left):
        page, total = self.native.reader_position
        star = '★' if page in self.document_marks() else '☆'
        self.chip(left, 52, 40, star, self.toggle_document_mark, CARD, GOLD, 40, 22)
        width = 218 if self.panel.square else 94
        label = f'{page}/{total} ▾'
        if not self.panel.square and len(label) > 10:
            label = f'{page} ▾'
        self.chip(200, 52, width, label, lambda: self.push('docpages'), CARD, BLUE, 40, 15)

    def draw_docpages(self, now):
        n = self.native
        if not n.reader_position:
            self.header('Pages')
            self.text(200, 195, 'No open document', 19, SOFT)
            return
        page, total = n.reader_position
        def fit():
            self.go('app')
            n.reader_width = True
            n.fit_reader()
            self.record_page()
        self.dial_menu('Pages', [
            ('grid', 'Fit width', 'On' if n.reader_width else '›', fit),
            ('notes', 'Bookmarks', str(len(self.document_marks())), lambda: self.push('docmarks')),
            ('keyboard', 'Go to page', str(page), lambda: self.edit('Page', '', 7, self.jump_document, numeric=True)),
            ('back', 'First page', '1', lambda: self.jump_document('1')),
        ])
        self.text(200, 347, f'{page} of {total}', 15, SOFT)

    def draw_docmarks(self, now):
        marks = self.document_marks()
        self.dial_menu('Bookmarks', [('notes', f'Page {page}', '›', lambda p=page: self.jump_document(str(p)))
                                     for page in marks])
        if not marks:
            self.text(200, 177, 'No bookmarks', 21)
            self.text(200, 222, 'Tap ☆ on a page to save it', 17, SOFT)
