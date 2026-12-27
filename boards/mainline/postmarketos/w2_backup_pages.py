"""Watch-side review, restore and one-copy handoff. Never render contact or event contents."""
from w2_art import CARD, GOLD, MINT, INK, SOFT, BLUE, PINK
from w2_services import durable_home, file_stamp

KINDS = ('Preferences', 'Contacts', 'Calendar')
EXCLUDES = {'Preferences': 'Excludes alarms, media and bonds',
            'Contacts': 'Excludes photos and messages',
            'Calendar': 'Excludes tasks and note files'}
STEPS = ('restore', 'backupcheck', 'backupsaved', 'backupsend')


class BackupPages:
    def clear_backup(self):
        self.backup_review = self.backup_peer = self.backup_stamp = self.backup_source = None
        self.backup_error = ''
        self.backup_delete = False
        if not hasattr(self, 'backup_choices'):
            self.backup_choices = []

    def leave_backup(self, page):
        if self.page == 'backupsend' and page != self.page:
            self.link.backup_out.clear()
            self.backup_delete = False
            self.backup_peer = None
        if self.page in STEPS and page not in STEPS:
            self.clear_backup()

    def backup_ready(self):
        if self.section == 'Calendar' and (self.native.app or {'calendar', 'add_event'} & self.jobs.keys()):
            self.backup_error = 'Close calendar first'
            return False
        return True

    def review_incoming(self, path):
        from w2_backup import read_small, envelope
        from w2_delivery import destination_folder
        try:
            if path.parent != destination_folder('Backup') or path.suffix != '.w2backup':
                raise ValueError
            self.section = envelope(read_small(path))[0]
        except (OSError, ValueError, RecursionError):
            self.inbox.post('Backup', 'Check file')
            return
        self.backup_action('preview', path)

    def draw_backupfiles(self, now):
        rows = [('notes', path.stem.removeprefix('phone-'), '›', lambda p=path: self.review_incoming(p))
                for path in self.backup_choices]
        if rows:
            self.dial_menu('Received', rows)
        else:
            self.header('Received')
            self.text(200, 170, 'No backups here', 20)
            self.text(200, 211, 'Send a .w2backup file', 17, SOFT)
            self.text(200, 241, 'using W2 Link', 17, SOFT)

    def backup_files(self):
        from w2_delivery import destination_folder
        from itertools import islice
        try:
            paths = destination_folder('Backup').glob('*.w2backup')
            self.backup_choices = sorted(islice((p for p in paths if file_stamp(p)), 32))
        except (ValueError, OSError):
            self.inbox.post('Backup', 'Check Backups folder')
            return
        self.push('backupfiles')

    def backup_action(self, what, incoming=None):
        self.backup_error = ''
        if not self.backup_ready():
            self.dirty = True
            return
        try:
            if what in ('preview', 'export'):
                if 'backup-plan' in self.jobs:
                    self.backup_error = 'Finishing last review'
                    return
                self.clear_backup()
                self.backup_source = incoming
                restoring = what == 'preview'
                page = 'restore' if restoring else 'backupcheck'
                self.push(page)
                revision = self.page_generation

                def ready(plan):
                    if self.page == page and self.page_generation == revision:
                        self.backup_review = plan
                        if plan is None:
                            self.backup_error = 'Check file and section'
                if self.section == 'Calendar' or incoming:
                    self.submit('backup-plan', self.prepare_backup, (self.section, restoring, incoming), ready)
                else:
                    ready(self.prepare_backup(self.section, restoring))
                return
            review = self.backup_review
            if not review or what not in ('save', 'restore') or review.restore != (what == 'restore'):
                return
            self.apply_backup(review)
            if review.restore:
                self.back()
                self.inbox.post('Restored', self.section)
            else:
                self.backup_stamp = file_stamp(review.path)
                self.parents['backupsaved'] = 'backup'
                self.go('backupsaved')
        except OSError:
            self.backup_error = 'Check file and space'
            self.backup_review = None
        except (ValueError, RecursionError):
            self.backup_error = 'Review again' if self.backup_review else 'Check file and section'
            self.backup_review = None
        self.dirty = True

    def draw_backup(self, now):
        def cycle():
            self.section = KINDS[(KINDS.index(self.section)+1) % len(KINDS)]
            self.clear_backup()

        self.header('Backup', action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE, self.backup_files, 22, title='Received backups')
        self.row_chip(126, 230, self.section + '  ›', cycle, CARD, MINT, 48)
        self.text(200, 172, 'Documents/' + self.backup_path().name, 15, SOFT, width=325)
        self.row_chip(217, 242, 'Review export', lambda: self.backup_action('export'), height=50)
        self.row_chip(280, 242, 'Preview restore', lambda: self.backup_action('preview'), height=50)
        self.text(200, 331, self.backup_error or 'Plain text file', 16, GOLD, width=232)

    def backup_summary(self, restoring):
        review = self.backup_review
        if not review:
            self.text(200, 168, self.backup_error or 'Checking data…', 19, GOLD)
            if self.backup_error:
                self.row_chip(239, 188, 'Retry', lambda: self.backup_action('preview' if restoring else 'export', self.backup_source),
                              CARD, MINT, 50)
            return
        self.text(200, 120, review.kind, 21, MINT)
        self.text(200, 153, f'{review.created}  ·  {review.size:,} B', 17, SOFT, width=320)
        n = review.entries
        if restoring:
            added, changed, removed = review.totals
            self.text(200, 189, f'{added} new   ·   {changed} changed', 18, width=324)
            self.text(200, 222, f'{removed} removed   ·   {n} total', 18, GOLD, width=306)
            warning = 'Uses built-in face' if review.kind == 'Preferences' else 'Replace current data?'
            self.text(200, 250, warning, 16, SOFT)
            title, action = 'Restore', 'restore'
        else:
            self.text(200, 187, f'{n} entries  ·  Plain text', 18, GOLD)
            self.text(200, 216, EXCLUDES[review.kind], 16, SOFT, width=334)
            where = 'On device' if durable_home() else 'Until reboot'
            self.text(200, 248, 'Documents  ·  '+where, 17, width=309)
            title, action = ('Replace' if review.stamp else 'Export'), 'save'
        self.pair_chip(134, 298, 118, 'Cancel', self.back, height=48, size=17)
        self.pair_chip(266, 298, 118, title, lambda: self.backup_action(action), GOLD, INK, 48, 17)

    def draw_backupcheck(self, now):
        self.header('Export')
        self.backup_summary(False)

    def draw_restore(self, now):
        self.header('Received' if self.backup_source else 'Restore')
        self.backup_summary(True)

    def draw_backupsaved(self, now):
        self.header('Export saved')
        self.text(200, 132, self.section, 22, MINT)
        self.text(200, 172, self.backup_path().name, 17, width=318)
        self.text(200, 205, 'On device' if durable_home() else 'Until reboot', 17, SOFT)
        if self.link.backup_out.available:
            def review_phone():
                self.backup_peer = self.link.allowed
                self.link.backup_out.clear()
                self.push('backupsend')
            self.row_chip(255, 224, 'Send a copy', review_phone, CARD, BLUE, 48)
        else:
            self.text(200, 252, 'Connect W2 Link to send', 17, SOFT)
        self.row_chip(311, 174, 'Done', self.back, MINT, INK, 46, 17)

    def backup_copy(self, delete=False):
        from w2_backup import read_small
        out = self.link.backup_out
        review = self.backup_review
        try:
            if (not review or review.restore or self.page != 'backupsend' or not self.backup_stamp
                    or self.backup_stamp != file_stamp(review.path) or read_small(review.path) != review.text):
                raise ValueError
            if delete:
                if self.backup_delete and out.result == 'Phone confirmed':
                    review.path.unlink()
                    self.go('backup')
                    self.inbox.post('Backup', 'Export deleted')
            else:
                out.offer(self.backup_peer, review.text.encode())
        except (ValueError, OSError):
            out.clear('Check file or link')
        self.dirty = True

    def draw_backupsend(self, now):
        out = self.link.backup_out
        self.header('Send backup')
        peer = (self.backup_peer or '').replace('_', '')[-4:].upper()
        self.text(200, 129, self.section+'  ·  '+peer, 19, MINT, width=287)
        if out.result == 'Phone confirmed':
            self.text(200, 173, out.result, 19)
            if self.backup_delete:
                self.text(200, 211, 'Delete watch export?', 18, GOLD)
                self.text(200, 243, 'Live data stays', 16, SOFT)
                self.pair_chip(134, 298, 118, 'Keep', lambda: self.go('backup'), height=48, size=17)
                self.pair_chip(266, 298, 118, 'Delete', lambda: self.backup_copy(True), PINK, INK, 48, 17)
            else:
                self.row_chip(235, 234, 'Delete export…', lambda: setattr(self, 'backup_delete', True),
                              CARD, PINK, 50)
                self.row_chip(300, 210, 'Keep copy', lambda: self.go('backup'), MINT, INK, 50)
            return
        if out.state:
            title = {'offer': 'Tap Receive on phone', 'sending': f'Sending  ·  {out.progress}%',
                     'confirm': 'Confirm on phone'}[out.state]
            self.text(200, 184, title, 20)
            self.text(200, 227, 'Keep this page open', 17, SOFT)
            self.row_chip(295, 188, 'Cancel', self.back, CARD, PINK, 50)
        elif out.result or self.backup_peer != self.link.allowed or not out.available:
            self.text(200, 186, out.result or 'Check connection', 19, GOLD)
            self.text(200, 225, 'Watch copy kept', 17, SOFT)
            self.row_chip(295, 188, 'Back', self.back, height=50)
        else:
            self.text(200, 174, 'One plain text file', 20, GOLD)
            self.text(200, 213, 'Check the phone ID', 17)
            self.text(200, 244, 'Approval lasts 60 seconds', 16, SOFT)
            self.pair_chip(134, 298, 118, 'Cancel', self.back, height=48, size=17)
            self.pair_chip(266, 298, 118, 'Allow', self.backup_copy, MINT, INK, 48, 17)
