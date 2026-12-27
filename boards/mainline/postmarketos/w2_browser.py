"""Watch browser, local bookmarks, offline reading and an explicit optical handoff."""
from bisect import bisect_right
from dataclasses import dataclass
import json
from pathlib import Path
from threading import Event
import time
from urllib.parse import urlsplit

from w2_art import BLUE, CARD, INK, MINT, SOFT, TEXT, GOLD, RED, face
from w2_services import address, durable_home, save
from w2_text import shorten
from w2_web import Page, absolute, load


STORE_LIMIT = 2 * 1024 * 1024


@dataclass
class Visit:
    page: Page
    start: int = 0
    saved: int = 0

    def __getitem__(self, index):
        return (self.page.url, self.page.lines, self.start)[index]

    def reflow(self, style):
        if self.page.style != style:
            anchor = self.page.offsets[self.start]
            self.page.reflow(*style)
            self.start = min(max(0, len(self.page.lines)-4),
                             max(0, bisect_right(self.page.offsets, anchor)-1))


def phone_code(url, square):
    import qrcode
    code = qrcode.QRCode(border=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
    code.add_data(absolute(url).encode(), optimize=0)
    code.make(fit=True)
    side = code.modules_count + 8
    code.box_size = (248 if square else 224) // side
    if code.box_size < 3:
        raise ValueError('Too dense to scan')
    return code.make_image().get_image().convert('RGB')


class Browser:
    def __init__(self):
        self.history = []
        self.index = -1
        self.bookmarks = ['https://postmarketos.org/', 'https://en.wikipedia.org/', 'https://alpinelinux.org/']
        self.queue = []
        self.selection = ''
        self.source = ''
        self.action = 'History'
        self.scale = 'Auto'
        self.error = self.pending = self.status = ''
        self.cancelled = self.qr = None
        self.path = Path.home() / '.w2-browser.json'
        self.damaged = False
        try:
            if self.path.is_symlink() or self.path.stat().st_size > STORE_LIMIT:
                raise ValueError
            data = json.loads(self.path.read_text(encoding='utf8'))
            if data['version'] != 1 or data['scale'] not in ('Auto', 'Large', 'Normal'):
                raise ValueError
            bookmarks = [absolute(url) for url in data['bookmarks']]
            items = data['queue']
            if (not isinstance(items, list) or len(items) > 10 or len(bookmarks) > 20
                    or len(set(bookmarks)) != len(bookmarks)):
                raise ValueError
            seen = set()
            for item in items:
                page = Page.restore(item)
                if (not page.blocks or page.url in seen or type(item['stamp']) is not int
                        or not 0 < item['stamp'] < 253402300800):
                    raise ValueError
                seen.add(page.url)
            self.bookmarks, self.queue, self.scale = bookmarks, items, data['scale']
        except FileNotFoundError:
            pass
        except (OSError, TypeError, ValueError, KeyError, OverflowError, RecursionError):
            self.damaged = True
            self.status = 'Library unreadable'

    def store(self, *, bookmarks=None, queue=None, scale=None, reset=False):
        if self.damaged and not reset:
            self.status = 'Repair in Browser'
            return False
        items = self.queue if queue is None else queue
        urls = self.bookmarks if bookmarks is None else bookmarks
        size = scale or self.scale
        try:
            value = json.dumps(dict(version=1, bookmarks=urls, queue=items, scale=size),
                               ensure_ascii=False, separators=(',', ':'))
            if len(value.encode()) > STORE_LIMIT:
                self.status = 'Reading list full'
                return False
            if self.path.is_symlink():
                raise OSError
            save(self.path, value)
        except (OSError, ValueError):
            self.status = 'Could not save'
            return False
        self.bookmarks, self.queue, self.scale = urls, items, size
        self.damaged = False
        self.status = 'Saved' if durable_home() else 'Saved until reboot'
        return True

    @property
    def current(self):
        return self.history[self.index] if self.index >= 0 else None

    @property
    def url(self):
        return self.current.page.url if self.current else ''

    def style(self, w):
        return w.panel.square, w.opts['contrast'], self.scale == 'Large' or self.scale == 'Auto' and w.opts['large']

    def toggle(self):
        if self.url in self.bookmarks:
            if self.store(bookmarks=[url for url in self.bookmarks if url != self.url]):
                self.status = 'Bookmark removed'
        elif len(self.bookmarks) >= 20:
            self.status = 'Bookmarks full'
        elif self.url:
            self.store(bookmarks=[self.url, *self.bookmarks])

    def keep(self):
        if not self.current or self.current.saved or not self.current.page.blocks:
            return
        remaining = [item for item in self.queue if item['url'] != self.url]
        if len(remaining) >= 10:
            self.status = 'Reading list full'
            return
        item = dict(self.current.page.snapshot(), stamp=int(time.time()))
        self.store(queue=[item, *remaining])

    def resize(self, w):
        next_size = {'Auto': 'Large', 'Large': 'Normal', 'Normal': 'Auto'}[self.scale]
        if self.store(scale=next_size):
            self.status = ''
            w.go('browser')

    def show(self, entry, reload=False):
        self.pending = self.error = self.status = ''
        if reload and self.index >= 0:
            self.history[self.index] = entry
        else:
            self.history = self.history[:self.index+1][-11:] + [entry]
            self.index = len(self.history) - 1

    def visit(self, w, value, reload=False):
        if 'web' in w.jobs:
            return
        try:
            url = absolute(address(value))
        except ValueError:
            self.status = 'Check the address'
            self.error = 'Invalid address'
            self.pending = ''
            return
        w.go('browser')
        marker = self.cancelled = Event()
        self.pending = url
        self.error = self.status = ''

        def loaded(result):
            if marker.is_set() or self.cancelled is not marker:
                return
            self.cancelled = None
            if result is None:
                self.error = 'Could not load page'
            else:
                self.show(Visit(result), reload)

        w.submit('web', load, (url, *self.style(w), marker), loaded)

    def cancel(self, w):
        if self.cancelled:
            self.cancelled.set()
            self.cancelled = None
            job = w.jobs.pop('web', None)
            if job:
                job[0].cancel()
        self.pending = self.error = ''

    def move(self, w, step):
        if self.error and step < 0:
            self.error = self.pending = self.status = ''
            return
        if 'web' not in w.jobs and -1 <= self.index + step < len(self.history):
            self.index += step
            self.error = self.pending = self.status = ''
            w.go('browser')

    def scroll(self, step):
        if self.current and not self.pending and not self.error:
            item = self.current
            item.start = max(0, min(len(item.page.lines)-4, item.start + step*3))

    def edit(self, w):
        if 'web' not in w.jobs:
            w.edit('Search or URL', self.pending or self.url, 2048, lambda s: self.visit(w, s))

    def open_saved(self, w):
        if self.source == 'bookmarks':
            self.visit(w, self.selection)
            return
        item = next((data for data in self.queue if data['url'] == self.selection), None)
        if item:
            self.show(Visit(Page.restore(item, self.style(w)), saved=int(item['stamp'])))
            w.go('browser')

    def select(self, w, url):
        self.source = w.page
        self.selection = url
        self.status = ''
        w.push('webitem')

    def confirm(self, w, kind):
        self.status = ''
        self.action = kind
        w.push('webclear')

    def remove(self, w):
        if self.action == 'History':
            self.history.clear()
            self.index = -1
            self.cancel(w)
            self.selection = self.source = ''
            self.status = 'History cleared'
            w.go('browser')
            return
        if self.action == 'Library':
            if self.store(bookmarks=[], queue=[], scale='Auto', reset=True):
                self.status = 'Library reset'
                w.go('browser')
            return
        if self.source == 'bookmarks':
            ok = self.store(bookmarks=[url for url in self.bookmarks if url != self.selection])
        else:
            ok = self.store(queue=[data for data in self.queue if data['url'] != self.selection])
        if ok:
            self.status = 'Removed'
            self.selection = ''
            w.go(self.source)

    def handoff(self, w):
        self.status = ''
        try:
            self.qr = phone_code(self.selection, w.panel.square)
        except ImportError:
            self.status = 'QR unavailable'
        except (ValueError, OverflowError):
            self.status = 'Link too long for QR'
        else:
            w.push('webqr')

    def home(self, w):
        w.header('Browser')
        w.row_chip(143, 288, 'Search or enter URL', lambda: self.edit(w), MINT, INK, 61, 20)
        w.pair_chip(129, 215, 135, 'Bookmarks', lambda: w.push('bookmarks'), CARD, GOLD, 57, 17)
        w.pair_chip(271, 215, 135, 'History', lambda: w.push('history'), CARD, BLUE)
        if self.damaged:
            w.row_chip(282, 224, 'Reset library', lambda: self.confirm(w, 'Library'), CARD, GOLD)
        elif w.registry.supports('x11'):
            w.pair_chip(126, 282, 142, 'Read later', lambda: w.push('webqueue'), CARD, MINT, 54, 17)
            w.pair_chip(274, 282, 142, 'Open Dillo', lambda: w.tool('web'), height=54, size=17)
        else:
            w.row_chip(282, 235, 'Read later', lambda: w.push('webqueue'), CARD, MINT)
        w.text(200, 339, self.status or 'DuckDuckGo search', 16, SOFT, width=218)

    def draw(self, w):
        busy = 'web' in w.jobs
        url = self.pending or self.url
        if not self.current and not busy and not self.error:
            self.home(w)
            return
        name = urlsplit(url).netloc or 'Edit address'
        w.chip(200, 68, 368 if w.panel.square else 206, name, None if busy else lambda: self.edit(w), CARD, MINT, 49, 16)
        if busy or self.error:
            w.text(200, 161, 'Loading…' if busy else self.error, 24, width=324)
            w.text(200, 202, name, 18, SOFT, width=280)
            if busy:
                w.chip(200, 252, 134, 'Stop', lambda: self.cancel(w), RED, INK)
            elif self.pending:
                w.chip(200, 252, 134, 'Retry', lambda: self.visit(w, url))
            else:
                w.chip(200, 252, 134, 'Edit', lambda: self.edit(w))
        else:
            entry = self.current
            entry.reflow(self.style(w))
            page, start = entry.page, entry.start
            large = page.style[2]
            for i, (label, link) in enumerate(page.lines[start:start+4]):
                y = 117 + i * 44
                if link:
                    w.row_chip(y, 286, label, lambda u=link: self.visit(w, u), CARD, BLUE, 42, 21 if large else 18)
                else:
                    w.text(200, y, label, 23 if large else 19, TEXT, False, width=352 if w.panel.square else 303)
            flags = []
            if entry.saved:
                flags.append('Saved')
            if page.display_cut or page.cut:
                flags.append('Partial')
            if page.script:
                flags.append('No JS')
            count = f'{min(start+4, len(page.lines))}/{len(page.lines)}'
            w.text(200, 280, ' · '.join([*flags, count]), 14, GOLD if flags else SOFT, width=292)
        for x, label, action, enabled in (
            (99, '‹', lambda: self.move(w, -1) if self.index >= 0 or self.error else w.back(), True),
            (166, '›', lambda: self.move(w, 1), self.index + 1 < len(self.history)),
            (233, '↻', lambda: self.visit(w, url, True), bool(url) and not self.error),
            (300, '•••', lambda: w.push('webmenu'), not self.error),
        ):
            w.chip(200 + round((x - 200) * (1.4 if w.panel.square else .92)), 320,
                   84 if w.panel.square else 56, label, action if enabled and not busy else None, CARD, MINT, 48, 23)
        if self.current and not busy and not self.error and len(self.current.page.lines) > 4:
            w.chip(200, 369, 122, 'More' if self.current.start+4 < len(self.current.page.lines) else 'Top',
                   lambda: self.scroll(1 if self.current.start+4 < len(self.current.page.lines) else -800),
                   height=40, size=15)

    def menu(self, w):
        w.header('Browser')
        mark = self.url in self.bookmarks
        saved = any(data['url'] == self.url for data in self.queue)
        can_save = self.current and not self.current.saved and self.current.page.blocks
        w.pair_chip(124, 130, 144, 'Unbookmark' if mark else 'Bookmark', self.toggle if self.url else None,
                    CARD, GOLD, 50, 16)
        w.pair_chip(276, 130, 144, 'Update copy' if saved else 'Save offline', self.keep if can_save else None,
                    CARD, MINT, 50, 16)
        w.pair_chip(124, 187, 144, 'Text · ' + self.scale, lambda: self.resize(w), height=50, size=16)
        w.pair_chip(276, 187, 144, 'To phone', lambda: self.select(w, self.url), height=50, size=17)
        w.pair_chip(124, 244, 144, 'Read later', lambda: w.push('webqueue'), CARD, MINT, 50, 17)
        w.pair_chip(276, 244, 144, 'History', lambda: w.push('history'), CARD, BLUE, 50, 17)
        def home():
            self.index = -1
            self.status = ''
            w.go('browser')
        if w.registry.supports('x11'):
            w.pair_chip(135, 301, 124, 'Start page', home, height=48, size=16)
            w.pair_chip(265, 301, 124, 'Dillo', lambda: w.tool('web', self.url), height=48, size=16)
        else:
            w.row_chip(301, 198, 'Start page', home, height=48, size=17)
        detail = self.status
        if not detail and self.current:
            if self.current.saved:
                detail = time.strftime('Saved %d %b %H:%M', time.localtime(self.current.saved))
            elif self.current.page.script:
                detail = 'Scripts disabled'
        w.text(200, 350, detail, 15, SOFT, width=207)

    def listings(self, w, title, urls):
        history = w.page == 'history'
        w.header(title, action=history)
        if history and urls:
            w.icon(w.panel.action_x, 75, 'trash', RED, lambda: self.confirm(w, 'History'), 22)
        rows = []
        for i, url in enumerate(urls):
            value = url.split('://', 1)[1]
            label = shorten(value, 224 if not w.panel.square else 312, face(18).getlength)
            if history:
                rows.append((label, lambda j=i: self.move(w, len(self.history)-1-j-self.index)))
            else:
                rows.append((label, lambda u=url: self.select(w, u)))
        w.rows(rows, 'No pages yet')

    def item(self, w):
        phone = self.source == 'webmenu'
        w.header('To phone' if phone else 'Bookmark' if self.source == 'bookmarks' else 'Offline copy')
        w.lines(w.wrapped(self.selection or 'No selection'), 4)
        if w.max_scroll:
            w.row_chip(254, 166, 'More' if w.scroll < w.max_scroll else 'Top', w.more_rows, height=42, size=16)
        if phone:
            w.row_chip(306, 218, 'Show QR code', lambda: self.handoff(w), MINT, INK, 48, 17)
            w.text(200, 351, self.status or 'Scan with phone', 15, SOFT, width=205)
        else:
            w.pair_chip(135, 306, 124, 'Open', lambda: self.open_saved(w), MINT, INK, 48, 17)
            w.pair_chip(265, 306, 124, 'Remove', lambda: self.confirm(w, 'Item'), CARD, RED, 48, 17)
            if self.source == 'webqueue':
                item = next((d for d in self.queue if d['url'] == self.selection), None)
                if item:
                    w.text(200, 351, time.strftime('Saved %d %b %H:%M', time.localtime(item['stamp'])), 15, SOFT)

    def clear_page(self, w):
        kind = self.action
        w.header('Confirm')
        title, hint = {'History': ('Clear history?', 'Saved pages stay'),
                       'Item': ('Remove item?', 'History stays'),
                       'Library': ('Reset library?', 'Erases all saved pages')}[kind]
        w.text(200, 151, title, 25)
        w.text(200, 192, self.status or hint, 18, SOFT)
        w.pair_chip(126, 260, 140, 'Cancel', w.back)
        w.pair_chip(274, 260, 140, 'Remove', lambda: self.remove(w), RED, INK)


class BrowserPages:
    def draw_browser(self, now):
        self.browser.draw(self)

    def draw_webmenu(self, now):
        self.browser.menu(self)

    def draw_bookmarks(self, now):
        self.browser.listings(self, 'Bookmarks', self.browser.bookmarks)

    def draw_history(self, now):
        self.browser.listings(self, 'History', [entry.page.url for entry in reversed(self.browser.history)])

    def draw_webqueue(self, now):
        self.browser.listings(self, 'Read later', [item['url'] for item in self.browser.queue])

    def draw_webitem(self, now):
        self.browser.item(self)

    def draw_webclear(self, now):
        self.browser.clear_page(self)

    def draw_webqr(self, now):
        image = self.browser.qr
        self.text(200, 57, 'Scan with phone', 18, MINT)
        if image is not None:
            self.im.paste(image, (200-image.width//2, 206-image.height//2))
        else:
            self.text(200, 200, 'No code', 20, SOFT)
        self.row_chip(355, 137, 'Close', self.back, height=42, size=16)
