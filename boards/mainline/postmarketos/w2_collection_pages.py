"""Local, explicit desktop sync. All disk work stays off the touch loop."""
from w2_art import BLUE, GOLD, INK, MINT, CARD, RED, SOFT, face
import w2_collections as sync
from w2_text import measured_lines

ICONS = {'calendar': 'calendar', 'contacts': 'phone', 'tasks': 'notes'}


def run_sync(fn, args):
    try:
        return fn(*args), ''
    except (ValueError, OSError, OverflowError) as exc:
        return None, str(exc) if type(exc) is ValueError and len(str(exc)) <= 22 else 'Check file or storage'


def inspect_snapshot(path):
    preview = sync.review(path)
    return preview, list(sync.changes(*preview)), sync.receipt(preview[1])['sha256'][:10]


def library():
    return sync.active(), sync.pending()


class CollectionPages:
    def collection_job(self, fn, args, callback):
        if 'collection' in self.jobs:
            return
        origin = self.page
        self.collection_notice = 'Checking…'

        def finish(result):
            value, problem = result or (None, 'Check storage')
            if not problem and fn in (sync.apply, sync.forget):
                self.collection_today = []
                self.today_refresh = 0
                self.today_generation += 1
            if self.page != origin or self.dimmed or self.concealed:
                self.collection_notice = 'Open again'
                if fn in (sync.apply, sync.forget, sync.export_ack):
                    self.inbox.post('Collections', 'Check storage' if problem else 'Saved')
                return
            self.collection_notice = problem
            if not problem:
                callback(value)

        self.submit('collection', run_sync, (fn, args), finish)

    def open_collections(self):
        if 'collection' in self.jobs:
            return
        self.push('collections')
        self.collection_data = None

        def loaded(value):
            self.collection_data = value

        self.collection_job(library, (), loaded)

    def collection_wait(self, title):
        if self.collection_notice:
            self.header(title)
            self.text(200, 177, self.collection_notice, 20, MINT if self.collection_notice == 'Receipt saved' else GOLD, width=292)
            if 'collection' not in self.jobs:
                self.row_chip(270, 212, 'Collections', self.open_collections)
            return True
        return False

    def draw_collections(self, now):
        if not self.collection_notice and self.collection_data is None:
            self.collection_notice = 'Open again'
        if self.collection_wait('Collections'):
            return
        peers, files = self.collection_data

        def open_peer(doc):
            self.collection_doc = doc
            self.push('collectionowner')

        rows = [('download', 'Review files', str(len(files)), lambda: self.push('collectionfiles'))]
        rows.extend(('grid', key, 'r'+str(doc['revision']), lambda d=doc: open_peer(d))
                    for key, doc in sorted(peers.items()))
        if self.registry.supports('bluetooth'):
            rows.append(('phone', 'Receive file', '›', lambda: self.push('phonefile')))
        rows.append(('info', 'How to sync', '›', lambda: self.push('collectionhelp')))
        self.dial_menu('Collections', rows)

    def draw_collectionhelp(self, now):
        self.header(sync.LIFETIME.value[0])
        for y, text in enumerate(('Publish a .w2sync file.', 'Use W2 Link or copy to', 'Documents/Collections',
                                  'Review and apply here.', 'Export a receipt from', 'the saved source.')):
            self.text(200, 126+y*36, text, 17, BLUE if y == 2 else SOFT, width=274)

    def draw_collectionfiles(self, now):
        if self.collection_wait('Review files'):
            return
        files = self.collection_data[1]
        if files:
            self.dial_menu('Review files', [('download', p.stem, '›', lambda f=p: self.review_collection(f))
                                            for p in files])
        else:
            self.header('Review files')
            self.text(200, 169, 'No .w2sync files', 20)
            self.row_chip(230, 206, 'Refresh', self.open_collections)
            self.row_chip(295, 206, 'How to sync', lambda: self.push('collectionhelp'))

    def review_collection(self, path):
        self.push('collectionreview')
        self.collection_preview = None

        def ready(result):
            self.collection_preview, self.collection_changes, self.collection_id = result
            self.collection_file = path
            self.collection_step = 0
        self.collection_job(inspect_snapshot, (path,), ready)

    def draw_collectionreview(self, now):
        if not self.collection_notice and not self.collection_preview:
            self.collection_notice = 'Open again'
        if self.collection_wait('Review'):
            return
        old, doc = self.collection_preview
        changes = self.collection_changes
        step = self.collection_step

        def move(delta):
            self.collection_step = step+delta
            self.page_generation += 1
            self.dirty = True

        self.header('Review sync')
        self.text(200, 124, doc['owner']+' · r'+str(doc['revision']), 18, BLUE, width=272)
        final = step > len(changes)
        if step == 0:
            self.text(200, 171, 'Already applied' if doc == old else 'Update source' if old else 'New source', 22)
            self.text(200, 212, f"{len(doc['lists'])} lists · {sum(len(x) for x in doc['lists'].values())} records", 17)
            self.text(200, 248, 'Check ID  '+self.collection_id, 16, GOLD)
        elif not final:
            key, added, gone, edited = changes[step-1]
            drop = key not in doc['lists']
            self.text(200, 166, key, 18, RED if drop else MINT, width=312)
            self.text(200, 209, 'Remove list' if drop else f'{added} new · {edited} changed', 18)
            self.text(200, 245, f'{gone} removed', 17, GOLD if gone else SOFT)
        else:
            removed = sum(x[2] for x in changes)
            self.text(200, 170, 'Apply offline copy?', 21)
            self.text(200, 209, '1 record removed' if removed == 1 else f'{removed} records removed', 18, GOLD if removed else SOFT)
            self.text(200, 244, 'Local edits stay separate', 16, SOFT)
        self.pair_chip(133, 305, 122, 'Previous' if step else 'Cancel',
                       (lambda: move(-1)) if step else self.back, CARD, SOFT, 49, 17)
        if final or doc == old:
            def commit():
                if self.page == 'collectionreview' and self.collection_step == step:
                    self.collection_job(sync.apply, (self.collection_file, (old, doc)), self.collection_applied)
            self.pair_chip(267, 305, 122, 'Receipt' if old == doc else 'Apply', commit, MINT, INK, 49, 17)
        else:
            self.pair_chip(267, 305, 122, 'Next', lambda: move(1), MINT, INK, 49, 17)

    def collection_applied(self, ack):
        self.collection_doc = self.collection_preview[1]
        self.collection_ack = ack
        # Unwind review before returning to a library that may already be an
        # ancestor of Receive. Let push() reuse that ancestor without a cycle.
        self.go(self.parents.get('collectionreview', 'phonefile'))
        self.push('collections')
        self.push('collectionreceipt')

    def draw_collectionreceipt(self, now):
        if self.collection_wait('Receipt'):
            return
        ack = self.collection_ack
        self.header('Receipt')
        self.text(200, 133, 'Applied · r'+str(ack['revision']), 22, MINT)
        self.text(200, 178, ack['owner'], 19, width=290)
        self.text(200, 215, ack['sha256'][:10], 18, BLUE)
        self.text(200, 249, 'Export to Collections', 16, SOFT)
        self.pair_chip(133, 304, 122, 'Done', self.open_collections, CARD, SOFT, 49, 17)
        self.pair_chip(267, 304, 122, 'Export', self.collection_export, MINT, INK, 49, 17)

    def collection_export(self):
        def exported(path):
            self.collection_notice = 'Receipt saved'
        self.collection_job(sync.export_ack, (self.collection_doc,), exported)

    def draw_collectionowner(self, now):
        if self.collection_wait('Source'):
            return
        doc = self.collection_doc

        def open_list(key):
            self.collection_key = key
            self.push('collectionlist')

        rows = [(ICONS[sync.kind(key)], key.split('/')[1], str(len(entries)),
                 lambda k=key: open_list(k)) for key, entries in sorted(doc['lists'].items())]
        rows += [('download', 'Export receipt', '›', self.collection_export),
                 ('back', 'Forget source', '›', lambda: self.push('collectionforget'))]
        self.dial_menu(doc['owner'], rows)

    def draw_collectionforget(self, now):
        if self.collection_wait('Forget'):
            return
        doc = self.collection_doc
        self.header('Forget source')
        self.text(200, 132, doc['owner'], 20, BLUE, width=275)
        self.text(200, 174, 'Remove offline data', 19)
        self.text(200, 207, 'and revision history?', 19)
        self.text(200, 249, 'Keeps files and receipts', 16, SOFT)
        self.pair_chip(133, 305, 122, 'Cancel', self.back, CARD, SOFT, 49, 17)
        self.pair_chip(267, 305, 122, 'Forget', lambda: self.collection_job(
            sync.forget, (doc,), lambda _: self.open_collections()), RED, INK, 49, 17)

    def collection_show(self, key, row):
        self.collection_record = key, row
        self.push('collectionrecord')

    def draw_collectionlist(self, now):
        key = self.collection_key
        group = sync.kind(key)
        entries = self.collection_doc['lists'][key]
        if not entries:
            self.header(group.title())
            self.text(200, 185, 'Empty list', 20, SOFT)
            return

        def item(row):
            label = row.get('name') or row['title']
            value = '›'
            if group == 'calendar':
                value = sync.calendar_time(row['start']).astimezone().strftime('%d %b')
            elif group == 'tasks':
                value = 'Done' if row['done'] == 'yes' else 'Open'
            return ICONS[group], label, value, lambda: self.collection_show(key, row)
        self.dial_menu(key.split('/')[1], [item(r) for r in entries])

    def draw_collectionrecord(self, now):
        key, row = self.collection_record
        group = sync.kind(key)
        self.header(group.title())
        title = row.get('name') or row['title']
        lines = [s for _, s in measured_lines(title, 258, face(19).getlength)]
        self.scroll_window(len(lines), 2)
        for i, line in enumerate(lines[self.scroll:self.scroll+2]):
            self.text(200, 127+32*i, line, 19, width=270)
        if group == 'calendar':
            info = [sync.calendar_time(row[k]).astimezone().strftime('%d %b %Y · %H:%M') for k in ('start','end')]
        elif group == 'tasks':
            info = ['Done' if row['done'] == 'yes' else 'Open task', row['due'] or 'No due date']
        else:
            info = [row['number'], 'Read only']
        for i, line in enumerate(info):
            self.text(200, 201+34*i, line, 18, MINT if not i else SOFT, width=305)
        self.text(200, 277, key.split('/')[1], 16, BLUE, width=260)
        if self.max_scroll:
            self.chip(200, 330, 124, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, CARD, BLUE, 43, 17)
