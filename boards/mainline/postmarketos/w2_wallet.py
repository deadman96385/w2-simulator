"""Private offline Wallet over local Ticket cards and reviewed image imports."""
from datetime import datetime, timedelta
from pathlib import Path
import time

from PIL import Image

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT, glyph
from w2_preferences import stage_preferences
from w2_services import durable_home
from w2_wallet_files import import_pass, open_ticket, pass_index, pictures, preview


class WalletPages:
    def init_wallet(self):
        self.wallet_rows = []
        self.wallet_card = self.wallet_image = None
        self.wallet_loading = self.wallet_cover = self.wallet_bright = False
        self.wallet_status = self.wallet_error = ''
        self.wallet_invalid = 0
        self.wallet_check = 0
        self.wallet_revision = 0
        self.wallet_drop_draft()
        hidden = self.opts['wallet_hidden']
        self.opts['wallet_hidden'] = list(dict.fromkeys(name for name in hidden
            if isinstance(name, str) and len(name) <= 220 and name.endswith('.card.json')))

    def wallet_drop_draft(self):
        self.wallet_sources = []
        self.wallet_source = self.wallet_preview = None
        self.wallet_title = ''
        self.wallet_until = None

    def wallet_enter(self, old, new):
        editing = new == 'editor' and old.startswith('wallet')
        returning = old == 'editor' and self.parents.get('editor', '').startswith('wallet')
        if old.startswith('wallet') or returning:
            self.wallet_normal()
            self.wallet_error = ''
            if new != 'walletpass':
                self.wallet_status = ''
            if not new.startswith('wallet') and not editing:
                self.wallet_revision += 1
                self.wallet_rows = []
                self.wallet_loading = False
            if new in ('wallet', 'walletmanage') or (not new.startswith('wallet') and not editing):
                self.wallet_card = self.wallet_image = None
                self.wallet_drop_draft()
            if new == 'walletpictures':
                self.wallet_preview = self.wallet_source = None
        if new in ('wallet', 'walletmanage') and not old.startswith('wallet') and not self.wallet_cover:
            self.wallet_reload()

    def wallet_reload(self, notice=''):
        self.wallet_revision += 1
        revision = self.wallet_revision
        self.wallet_loading = True
        self.wallet_status = 'Loading…'
        self.wallet_invalid = 0
        self.wallet_rows = []
        def loaded(result):
            if revision != self.wallet_revision:
                if self.wallet_loading:
                    self.wallet_reload()
                return
            self.wallet_loading = False
            if result is None:
                self.wallet_status = 'Check Documents'
                return
            self.wallet_rows, self.wallet_invalid = result
            self.wallet_status = notice
        self.submit('wallet-index', pass_index, (), loaded)

    def wallet_normal(self):
        if self.wallet_bright:
            self.wallet_bright = False
            self.brightness(3 if self.dimmed else self.level)

    def wallet_hide(self):
        self.wallet_normal()
        self.wallet_cover = True
        self.wallet_image = self.wallet_card = None
        self.wallet_status = self.wallet_error = ''
        self.wallet_drop_draft()

    def wallet_tick(self):
        if self.dimmed:
            self.wallet_hide()
            return
        row = self.wallet_card
        if row and self.wallet_image:
            changed = False
            if time.monotonic() >= self.wallet_check:
                self.wallet_check = time.monotonic()+1
                changed = not row.unchanged()
            if changed or row.expires <= time.time():
                self.wallet_normal()
                self.wallet_image = self.wallet_card = None
                self.wallet_status = 'Pass changed' if changed else 'Pass expired'
                self.dirty = True

    def wallet_open(self, row):
        if 'wallet-open' in self.jobs or self.wallet_cover or self.dimmed or self.page != 'wallet':
            return
        self.wallet_status = 'Opening…'
        generation = self.page_generation
        revision = self.wallet_revision
        def opened(result):
            if (generation != self.page_generation or self.wallet_cover or self.dimmed
                    or revision != self.wallet_revision):
                return
            image, problem = result or (None, 'Cannot read image')
            self.wallet_status = ''
            if not row.unchanged():
                self.wallet_reload('Updated · select again')
                return
            if row.state():
                image, problem = None, row.state()
            self.wallet_image = image
            self.wallet_card = row
            self.wallet_error = ''
            self.wallet_check = 0
            self.push('walletpass' if image else 'walletproblem')
            self.wallet_error = problem
        self.submit('wallet-open', open_ticket, (row,), opened)

    def wallet_reveal(self):
        self.wallet_cover = False
        self.wallet_card = self.wallet_image = None
        self.go('wallet')
        if not self.wallet_rows and not self.wallet_loading:
            self.wallet_reload()

    def wallet_hidden(self):
        self.header('Wallet')
        self.text(200, 170, 'Passes hidden' if self.wallet_cover else self.wallet_status or 'Pass unavailable',
                  21, width=276)
        self.chip(200, 242, 194, 'Show passes', self.wallet_reveal, self.action_accent, INK)

    def wallet_commit(self, **updates):
        if self.wallet_cover or self.dimmed:
            return False
        row = self.wallet_card
        if row and not row.unchanged():
            self.wallet_normal()
            self.go('wallet')
            self.wallet_reload('Updated · select again')
            return False
        self.capture_settings()
        try:
            stage_preferences(self, {**self.opts, **updates})
        except (OSError, ValueError):
            self.wallet_error = 'Check storage' if self.compatible else 'Newer settings format'
            return False
        self.opts.update(updates)
        self.wallet_error = ''
        self.resume_at['wallet'] = 0
        return True

    def draw_wallet(self, now):
        if self.wallet_cover:
            self.wallet_hidden()
            return
        self.header('Wallet', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('walletmanage'), 22,
                  title='Manage passes')
        hidden = self.opts['wallet_hidden']
        pin = self.opts['wallet_pin']
        rows = sorted((row for row in self.wallet_rows if row.name not in hidden),
                      key=lambda row: (bool(row.state()), row.name != pin))
        self.scroll_window(len(rows), 3)
        if self.wallet_loading:
            self.text(200, 192, 'Loading passes…', 21)
            return
        if not rows:
            self.text(200, 166, 'No saved passes', 22)
            self.row_chip(233, 208, 'Add picture', self.wallet_pick, MINT, INK, 49)
            self.chip(200, 291, 206, 'Manage passes', lambda: self.push('walletmanage'), height=46, size=17)
        for i, row in enumerate(rows[self.scroll:self.scroll+3]):
            y = 136+i*72
            issue = row.state()
            color = SOFT if issue else (BLUE, '#ffbc91', MINT)[self.wallet_rows.index(row)%3]
            x = self.panel.row_inset(73)
            box = (x, y-31, 400-x, y+31)
            self.d.rounded_rectangle(box, 19, color)
            for size in (27, 18):
                self.d.arc((400-x-size, y-size, 400-x+size, y+size), 105, 255, '#ffffff', 2)
            glyph(self.im, x+27, y, 'notes', INK, 25)
            width = 313-2*x
            self.text(x+48, y-10, row.title, 20 if self.opts['large'] else 18, INK, width=width, anchor='lm')
            note = issue or time.strftime('Until %d %b · %H:%M', time.localtime(row.expires))
            self.text(x+48, y+12, note, 15, INK, width=width, anchor='lm')
            self.text(367-x, y, '★' if not issue and row.name == pin else '›', 21, INK)
            self.button(box, lambda r=row: self.wallet_open(r), row.title, note)
        if self.max_scroll:
            self.chip(200, 341, 190, self.wallet_status or ('More' if self.scroll < self.max_scroll else 'Top'),
                      self.more_rows, height=44, size=16)
        else:
            count = '1 pass' if len(rows) == 1 else f'{len(rows)} passes'
            notice = f'{self.wallet_invalid} unreadable' if self.wallet_invalid else count if rows else 'Local tickets'
            self.text(200, 340, self.wallet_status or notice, 16, SOFT, width=207)

    def wallet_available(self):
        row = self.wallet_card
        if self.wallet_cover or not row or not self.wallet_image or row.state():
            self.wallet_hidden()
            return False
        return True

    def draw_walletpass(self, now):
        if not self.wallet_available():
            return
        row = self.wallet_card
        self.header(row.title)
        def brighten():
            if self.wallet_bright:
                self.wallet_normal()
            elif (self.page == 'walletpass' and self.wallet_card is row and not self.dimmed
                  and not row.state() and row.unchanged()):
                self.wallet_bright = self.brightness(100) is not False
                self.wallet_error = '' if self.wallet_bright else 'Light unavailable'
        x = 16 if self.panel.square else 69
        box = (x, 105, 400-x, 293)
        self.d.rounded_rectangle(box, 17, '#ffffff')
        image = self.wallet_image
        factor = min((380-2*x)/image.width, 172/image.height)
        if factor > 1:
            factor = max(1, int(factor))
        size = tuple(max(1, round(side*factor)) for side in image.size)
        if image.size != size:
            image = image.resize(size, Image.Resampling.NEAREST if factor > 1 else Image.Resampling.LANCZOS)
        self.im.paste(image, (200-image.width//2, 199-image.height//2))
        self.button(box, brighten, 'Restore brightness' if self.wallet_bright else 'Brighten pass')
        if self.wallet_error:
            self.text(200, 308, self.wallet_error, 15, GOLD)
        if self.wallet_bright:
            self.chip(200, 330, 150, 'Done', self.wallet_normal, self.action_accent, INK, 44)
        else:
            self.chip(200, 342 if self.wallet_error else 330, 150, 'Details',
                      lambda: self.push('walletdetails'), height=44)

    def draw_walletdetails(self, now):
        if not self.wallet_available():
            return
        row = self.wallet_card
        self.header('Pass details')
        self.text(200, 134, row.title, 22, BLUE, width=273)
        self.text(200, 169, time.strftime('Until %d %b %Y · %H:%M', time.localtime(row.expires)), 17, SOFT)
        self.text(200, 194, self.wallet_error, 15, GOLD)
        pinned = self.opts['wallet_pin'] == row.name
        def pin():
            if self.page == 'walletdetails' and self.wallet_card is row and not row.state():
                if self.wallet_commit(wallet_pin='' if pinned else row.name):
                    self.back()
        self.row_chip(233, 202, 'Unpin' if pinned else 'Pin pass', pin, CARD, self.action_accent, 50)
        self.row_chip(299, 196, 'Remove…', lambda: self.push('walletremove'), CARD, RED, 49)

    def draw_walletproblem(self, now):
        row = self.wallet_card
        if self.wallet_cover or not row:
            self.wallet_hidden()
            return
        self.header('Code hidden')
        self.text(200, 135, row.title, 21, width=272)
        self.text(200, 179, row.state() or self.wallet_error or 'Cannot read image', 19, GOLD)
        def refresh():
            self.go('wallet')
            self.wallet_reload()
        self.row_chip(237, 192, 'Refresh', refresh, height=49)
        self.row_chip(300, 192, 'Remove…', lambda: self.push('walletremove'), CARD, RED, 49)

    def draw_walletremove(self, now):
        row = self.wallet_card
        if self.wallet_cover or not row:
            self.wallet_hidden()
            return
        self.header('Remove?')
        self.text(200, 139, row.title, 21, width=268)
        self.text(200, 179, 'Hide in Wallet only.', 18)
        self.text(200, 205, 'Files stay in Documents.', 17, SOFT)
        self.text(200, 235, self.wallet_error, 15, GOLD)
        def remove():
            if self.page != 'walletremove' or self.wallet_card is not row:
                return
            pin = self.opts['wallet_pin']
            hidden = list(dict.fromkeys([*self.opts['wallet_hidden'], row.name]))
            if self.wallet_commit(wallet_hidden=hidden, wallet_pin='' if pin == row.name else pin):
                self.go('wallet')
        self.pair_chip(137, 282, 116, 'Keep', self.back, height=50)
        self.pair_chip(264, 282, 116, 'Remove', remove, RED, INK, 50)

    def draw_walletmanage(self, now):
        if self.wallet_cover:
            self.wallet_hidden()
            return
        hidden = self.opts['wallet_hidden']
        def refresh():
            self.go('wallet')
            self.wallet_reload()
        def restore():
            if self.wallet_commit(wallet_hidden=[]):
                self.go('wallet')
                self.wallet_reload('Restored')
        self.dial_menu('Passes', [
            ('photo', 'Add picture', '›', self.wallet_pick),
            ('download', 'Refresh', '›', refresh),
            ('notes', 'Restore hidden', str(len(hidden)), restore if hidden else None),
            ('grid', 'Open Trips', '›', self.open_trip),
        ])
        message = f'{self.wallet_invalid} unreadable' if self.wallet_invalid else 'Local tickets'
        self.text(200, 350, self.wallet_error or message, 15, GOLD if self.wallet_error else SOFT, width=192)


    def wallet_pick(self):
        self.wallet_drop_draft()
        self.push('walletpictures')
        self.wallet_list()

    def wallet_list(self):
        generation = self.page_generation
        self.wallet_error = ''
        def loaded(rows):
            if self.page == 'walletpictures' and not self.wallet_cover and not self.dimmed:
                if generation != self.page_generation:
                    self.wallet_list()
                    return
                self.wallet_sources = rows or []
                if rows is None:
                    self.wallet_error = 'Check Pictures'
        self.submit('wallet-pictures', pictures, (), loaded)

    def wallet_select(self, source):
        if 'wallet-preview' in self.jobs:
            return
        generation = self.page_generation
        def loaded(image):
            if generation != self.page_generation or self.wallet_cover or self.dimmed:
                return
            if image is None:
                self.wallet_list()
                self.wallet_error = 'Check image'
                return
            self.wallet_source = source
            self.wallet_preview = image
            self.wallet_title = Path(source[0]).stem[:48].strip()
            self.wallet_until = None
            self.push('walletimport')
        self.submit('wallet-preview', preview, source, loaded)

    def draw_walletpictures(self, now):
        if not self.wallet_sources:
            self.header('Pictures')
            self.text(200, 151, 'Loading…' if 'wallet-pictures' in self.jobs else
                      self.wallet_error or 'No pictures', 21)
            self.text(200, 191, 'PNG or JPEG · up to 4 MiB', 17, SOFT)
            self.text(200, 218, 'Up to 4 megapixels', 16, SOFT)
            self.chip(200, 278, 180, 'Refresh', self.wallet_list)
            return
        rows = [('photo', (Path(source[0]).stem, f' · {i}'), '›', lambda s=source: self.wallet_select(s))
                for i, source in enumerate(self.wallet_sources, 1)]
        self.dial_menu(self.wallet_error or 'Pictures', rows, action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE, self.wallet_list, 22, title='Refresh')
        if not self.max_scroll:
            self.text(200, 351, 'Checking…' if 'wallet-preview' in self.jobs else
                      self.wallet_error or 'Select a pass', 15, SOFT, width=180)

    def wallet_label(self):
        return (time.strftime('%d %b %Y · %H:%M', time.localtime(self.wallet_until))
                if self.wallet_until else 'Set end time')

    def draw_walletimport(self, now):
        self.header('New pass')
        def rename(value):
            if value.strip() and value.isprintable():
                self.wallet_title = value.strip()
            else:
                self.wallet_error = 'Check title'
        def review():
            if not self.wallet_until or self.wallet_until <= time.time():
                self.push('walletdate')
                return
            self.push('walletreview')
        self.text(200, 119, 'Pass title', 16, SOFT)
        self.row_chip(160, 264, self.wallet_title, lambda: self.edit('Pass title', self.wallet_title, 48, rename),
                      CARD, TEXT, 50, size=18)
        self.text(200, 205, 'Hide after · local time', 16, SOFT)
        self.row_chip(245, 264, self.wallet_label(), lambda: self.push('walletdate'), CARD, BLUE, 50, size=18)
        self.text(200, 287, self.wallet_error, 15, GOLD)
        self.chip(200, 328, 166, 'Review', review, self.action_accent, INK, 46)

    def draw_walletdate(self, now):
        self.header('Hide after')
        def apply(end):
            until = end.timestamp()
            if until <= time.time() or datetime.fromtimestamp(until) != end:
                self.wallet_error = 'Use a future time'
                return
            self.wallet_until = until
            self.back()
        def custom(value):
            try:
                if len(value) != 8 or not value.isascii() or not value.isdigit():
                    raise ValueError
                date = datetime.strptime(value, '%Y%m%d')
                if not 1970 <= date.year <= 2099:
                    raise ValueError
            except ValueError:
                self.wallet_error = 'Check date'
                return
            def clock(hhmm):
                try:
                    if len(hhmm) != 4 or not hhmm.isascii() or not hhmm.isdigit():
                        raise ValueError
                    apply(date.replace(hour=int(hhmm[:2]), minute=int(hhmm[2:])))
                except (ValueError, OverflowError, OSError):
                    self.wallet_error = 'Check time'
            self.edit('Time · HHMM', '', 4, clock, numeric=True)
        end = datetime.now().replace(hour=23, minute=59, second=59, microsecond=0)
        self.text(200, 132, 'Local display limit', 18, SOFT)
        self.row_chip(180, 256, 'Today · 23:59', lambda: apply(end), height=49)
        self.row_chip(239, 256, 'Tomorrow · 23:59', lambda: apply(end+timedelta(days=1)), height=49)
        self.row_chip(298, 222, 'Date and time…',
                      lambda: self.edit('Date · YYYYMMDD', '', 8, custom, numeric=True), height=49)
        self.text(200, 348, self.wallet_error, 16, GOLD, width=190)

    def wallet_save(self):
        if self.page != 'walletreview' or self.wallet_cover or self.dimmed or 'wallet-import' in self.jobs:
            return
        if self.wallet_error == 'Select image again':
            self.wallet_pick()
            return
        generation = self.page_generation
        def saved(result):
            name, problem = result or (None, 'Check storage')
            if generation != self.page_generation or self.wallet_cover or self.dimmed:
                if self.page == 'wallet' and name:
                    self.wallet_reload()
                return
            if name:
                self.go('wallet')
                self.wallet_reload('Pass added')
            else:
                self.wallet_error = problem
        self.wallet_error = ''
        self.submit('wallet-import', import_pass,
                    (*self.wallet_source, self.wallet_title, self.wallet_until), saved)

    def draw_walletreview(self, now):
        self.header('Copy pass?')
        if self.wallet_preview is None:
            self.text(200, 184, 'Select an image first', 20, SOFT)
            return
        image = self.wallet_preview.copy()
        image.thumbnail((220, 101))
        self.im.paste(image, (200-image.width//2, 155-image.height//2))
        self.text(200, 223, self.wallet_title, 19, width=280)
        self.text(200, 247, self.wallet_label(), 16, BLUE)
        self.text(200, 270, 'Copy to Documents · keep original', 15, SOFT, width=318)
        note = 'On this watch' if durable_home() else 'This session only'
        self.text(200, 291, self.wallet_error or note, 15, GOLD if self.wallet_error else SOFT)
        label = 'Choose again' if self.wallet_error == 'Select image again' else 'Save pass'
        self.chip(200, 333, 176, 'Saving…' if 'wallet-import' in self.jobs else label,
                  self.wallet_save, self.action_accent, INK, 46, size=18)
