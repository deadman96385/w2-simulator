"""Storage categories, save status and explicit one-export cleanup on the watch."""
import time
import shutil
from pathlib import Path

from w2_art import INK, CARD, MINT, BLUE, GOLD, PINK, SOFT, face
from w2_services import durable_home
from w2_storage import inventory, remove_copy


def size_label(size):
    for unit in ('B', 'KiB', 'MiB', 'GiB'):
        if size < 1024 or unit == 'GiB':
            return f'{size:.0f} {unit}' if size >= 10 or unit == 'B' else f'{size:.1f} {unit}'
        size /= 1024


def stamp(seconds):
    try:
        return time.strftime('%Y-%m-%d  %H:%M',time.localtime(seconds))
    except (OSError, OverflowError, ValueError):
        return 'Date unavailable'


def free_label():
    try:
        return f'{shutil.disk_usage(Path.home()).free//1048576} MiB free'
    except OSError:
        return 'Space unknown'


def remove(entry):
    try:
        remove_copy(entry)
    except ValueError:
        return 'Copy changed'
    except OSError:
        return 'Check folder'
    return 'Copy deleted'


class SpacePages:
    def setup_space(self):
        self.space_report = self.space_choice = None
        self.space_group = self.space_result = ''
        self.space_large_first = False

    def space_enter(self, page):
        if not page.startswith('space'):
            self.setup_space()
        elif page == 'space' and self.space_report is None:
            self.scan_space()
        if page not in ('spaceitem', 'spacedelete'):
            self.space_choice = None

    def scan_space(self):
        if 'space-remove' in self.jobs or 'space-read' in self.jobs:
            return
        self.space_report = None
        self.scroll = 0
        def done(report):
            if self.page == 'space':
                self.space_report = report
        self.submit('space-read', inventory, (), done)

    def draw_storage(self, now):
        self.header('Storage', action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE, lambda: self.push('updates'), 22)
        self.text(200, 131, free_label(), 26, BLUE, width=294)
        self.text(200, 165, 'On device' if durable_home() else 'Until reboot', 17, SOFT)
        self.row_chip(215, 244, 'Space & saves', lambda: self.push('space'), CARD, MINT, 48)
        self.row_chip(274, 202, 'Browse ncdu', self.open_disk, height=48)
        self.chip(200, 332, 160, 'Backup', lambda: self.push('backup'), height=45, size=17)

    def draw_space(self, now):
        report = self.space_report
        if report is None:
            self.header('Space used')
            if 'space-remove' in self.jobs or 'space-read' in self.jobs:
                self.text(200, 175, 'Checking files…', 20, SOFT)
            else:
                self.text(200, 165, 'Scan unavailable', 19, GOLD)
                self.row_chip(227, 176, 'Retry', self.scan_space, CARD, BLUE, 48)
            self.row_chip(299, 210, 'Settings saves', lambda: self.push('spacesaves'), height=48, size=17)
            return
        items = [('clock', 'Exports', str(len(report.copies)), self.open_exports),
                 ('gear', 'Settings saves', self.save_state(), lambda: self.push('spacesaves')),
                 ('graph', 'File totals', 'Partial' if report.skipped or report.limited else
                  size_label(sum(size for _, size in report.totals.values())), lambda: self.push('spaceinfo'))]
        def select(kind):
            self.space_group = kind
            self.push('spacegroup')
        for kind, (_, size) in sorted(report.totals.items(), key=lambda row: (-row[1][1],row[0])):
            items.append(('notes', kind, size_label(size), lambda k=kind: select(k)))
        self.dial_menu('Space used', items, action=True, value_colors={'Partial': GOLD, 'Retry':PINK})
        self.icon(self.panel.action_x, 75, 'refresh', BLUE, self.scan_space, 22, title='Rescan')

    def draw_spaceinfo(self, now):
        self.header('File totals')
        report = self.space_report
        if not report:
            return
        files = sum(n for n, _ in report.totals.values())
        amount = sum(n for _, n in report.totals.values())
        self.text(200, 129, size_label(amount), 25, MINT)
        self.text(200, 169, f'{files:,} files  ·  {report.skipped:,} skipped', 18, SOFT, width=318)
        self.text(200, 210, 'Scan limit reached' if report.limited else 'Home files only', 18, GOLD)
        self.text(200, 242, 'File size before disk overhead', 16, SOFT, width=308)
        self.row_chip(301, 192, 'Back', self.back, height=48, size=17)

    def draw_spacegroup(self, now):
        self.header('Category')
        report = self.space_report
        name = self.space_group
        if not report or name not in report.totals:
            return
        n, amount = report.totals[name]
        self.text(200, 132, name, 22, MINT)
        self.text(200, 181, size_label(amount), 27)
        self.text(200, 222, '1 file' if n == 1 else f'{n:,} files', 18, SOFT)
        if any(entry.kind == name for entry in report.copies):
            self.row_chip(290, 228, 'See exports', lambda: self.open_exports(name), CARD, BLUE, 50)
        else:
            self.text(200, 281, 'Outside cleanup', 18, GOLD)
            self.text(200, 313, 'View only', 16, SOFT)

    def open_exports(self, kind=''):
        self.space_group = kind
        self.space_large_first = False
        self.push('spacecopies')

    def draw_spacecopies(self, now):
        report = self.space_report
        entries = [entry for entry in report.copies if not self.space_group or entry.kind == self.space_group] if report else []
        if not entries:
            self.header('Exports')
            self.text(200, 160, 'No copies found', 21, MINT)
            self.text(200, 204, 'Only known exports appear', 17, SOFT)
            if report and (report.limited or report.skipped):
                self.text(200, 240, 'Partial scan', 17, GOLD)
            self.row_chip(301, 172, 'Back', self.back, height=48)
            return
        if self.space_large_first:
            entries.sort(key=lambda e: -e.size)
        def sort():
            self.space_large_first = not self.space_large_first
            self.scroll = 0
        def select(entry):
            self.space_choice = entry
            self.push('spaceitem')
        self.header('Largest' if self.space_large_first else 'Oldest', action=True)
        self.icon(self.panel.action_x, 75, 'clock' if self.space_large_first else 'graph', BLUE, sort, 22,
                  title='Oldest first' if self.space_large_first else 'Largest first')
        self.scroll_window(len(entries),3)
        for i, entry in enumerate(entries[self.scroll:self.scroll+3]):
            left = self.panel.row_inset((59,40,59)[i])
            y = 140+69*i
            rect = (left, y-31, 400-left, y+31)
            self.d.rounded_rectangle(rect, 23, CARD)
            self.text(200,y-12,entry.kind,18, MINT if i%2==0 else BLUE)
            caption = stamp(entry.modified/1e9)[:10]+'  ·  '+size_label(entry.size)
            self.text(200,y+12,caption,15,SOFT,width=360-2*left)
            self.button(rect,lambda e=entry: select(e),entry.kind,caption)
        if self.max_scroll:
            self.chip(200,346,146,'More ↓' if self.scroll < self.max_scroll else 'Top ↑',
                      self.more_rows, CARD, BLUE, 42, 16)

    def draw_spaceitem(self, now):
        self.header('Export')
        entry = self.space_choice
        if entry is None:
            return
        self.text(200, 120, entry.kind, 20, MINT)
        self.text(200, 151, '/'.join(entry.parts[:-1]), 15, SOFT, width=302)
        name = entry.parts[-1]
        size = 19
        while size > 14 and face(size).getlength(name) > 321:
            size -= 1
        self.text(200, 183, name, size, width=334)
        self.text(200, 217, stamp(entry.modified/1e9), 17, SOFT)
        n = len(entry.files)
        self.text(200, 248, ('1 file' if n==1 else f'{n} files')+'  ·  '+size_label(entry.size), 17, BLUE)
        self.row_chip(307, 208, 'Delete copy…', lambda: self.push('spacedelete'), CARD, PINK, 50, 17)

    def draw_spacedelete(self, now):
        self.header('Delete copy?')
        entry = self.space_choice
        if not entry:
            return
        self.text(200, 125, entry.kind, 20, GOLD)
        labels = {'memo.wav':'Audio', 'memo.w2-memo.json':'Marks', 'summary.csv':'Summary',
                  'entry.json':'Entry', 'route.gpx':'GPS'}
        contents = ' · '.join(labels.get(f.name, 'Media') for f in entry.files) if len(entry.files)>1 else 'One file'
        self.text(200, 161, contents, 16, SOFT, width=330)
        self.text(200, 195, size_label(entry.allocated)+' on disk', 20)
        self.text(200, 230, 'Cannot undo', 18, PINK)
        if 'space-remove' in self.jobs:
            self.text(200, 293, 'Deleting…', 18, SOFT)
            return
        self.pair_chip(134, 293, 116, 'Cancel', self.back, height=50, size=17)
        self.pair_chip(266, 293, 116, 'Delete', lambda: self.delete_export(entry), PINK, INK, 50, 17)

    def delete_export(self, entry):
        if self.page != 'spacedelete' or entry is not self.space_choice or 'space-remove' in self.jobs:
            return
        self.space_result = ''
        def done(message):
            self.space_report = self.disk_node = None
            self.disk_stack = []
            if self.page == 'spacedelete' and self.space_choice is entry:
                self.space_result = message or 'Check folder'
                self.parents['spaceresult'] = 'space'
                self.go('spaceresult')
            else:
                self.inbox.post('Storage', message or 'Check folder')
                if self.page.startswith('space') and self.page != 'spacesaves':
                    self.go('space')
        self.submit('space-remove', remove, (entry,), done)

    def draw_spaceresult(self, now):
        self.header('Cleanup')
        ok = self.space_result == 'Copy deleted'
        self.text(200, 151, self.space_result or 'Check folder', 22, MINT if ok else GOLD)
        self.text(200, 198, free_label(), 19, SOFT)
        self.text(200, 231, 'Live data unchanged' if ok else 'Review the files again', 17)
        self.row_chip(296, 193, 'Rescan', self.back, CARD, BLUE, 50)

    def save_state(self):
        if not self.compatible:
            return 'Newer'
        if self.prefs_error or self.stored != self.opts:
            return 'Retry' if self.retry_save else 'Pending'
        return 'Saved' if self.prefs_written is not None else 'Idle'

    def draw_spacesaves(self, now):
        self.header('Settings saves')
        status = self.save_state()
        self.text(200, 127, {'Newer':'Newer version','Pending':'Save pending','Retry':'Save pending',
                             'Saved':'Up to date','Idle':'No changes'}[status], 21, GOLD if status in ('Retry','Newer') else MINT)
        self.text(200, 164, 'Last settings write', 17, SOFT)
        self.text(200, 196, stamp(self.prefs_written) if self.prefs_written is not None else 'No saved time', 18)
        if status == 'Newer':
            self.text(200, 248, 'File protected', 18, GOLD)
        elif status in ('Pending','Retry') and self.target:
            self.text(200, 239, self.prefs_error or 'Waiting to save', 17, GOLD)
            self.row_chip(298, 184, 'Retry now', self.retry_settings, MINT, INK, 50, 17)
        else:
            self.text(200, 238, 'On device' if durable_home() else 'Until reboot', 17, SOFT)
            self.row_chip(298, 176, 'Back', self.back, height=48, size=17)

    def retry_settings(self):
        if self.page == 'spacesaves' and self.target and self.compatible:
            self.retry_save = 0
            self.persist()
            self.dirty = True
