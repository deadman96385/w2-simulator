"""Private W2 Link receive page. Only the wearer can authorize a file."""
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, face
from w2_delivery import TYPES, size_label
from w2_maintenance import OWNER
from w2_text import measured_lines
from w2_transfer import REASONS, FINISHED, verified_file, saved_files, inspect_saved


class TransferPages:
    def open_received(self, spec, path):
        if spec.kind == 'Sync':
            self.review_collection(path)
        elif spec.kind == 'Backup':
            self.review_incoming(path)
        elif spec.kind == 'Face':
            self.review_face(path)
        elif spec.kind == 'Map':
            self.open_region(path.name)
        elif spec.kind == 'Route':
            self.open_routes()
            self.choose_route(path)
        elif spec.kind == 'Guide':
            self.open_document(path)
        elif spec.kind == 'Departure':
            self.show_trip_item(path.name, direct=True)
        elif spec.kind in ('Photo', 'Picture'):
            self.opts['last_photo'] = path.name
            self.push('gallery')
        elif spec.kind == 'Audio':
            self.refresh_music()
            self.collection = 'all'
            self.visit_song(path.name)

    def browse_received(self):
        if 'saved-files' in self.jobs:
            return
        self.saved_items = None
        self.push('savedfiles')
        generation = self.page_generation

        def loaded(result):
            if generation == self.page_generation:
                self.saved_items = result
        self.submit('saved-files', saved_files, (), loaded)

    def draw_savedfiles(self, now):
        free, items = self.saved_items or (None, [])
        generation = self.page_generation

        def inspect(row):
            if 'inspect-file' in self.jobs:
                return

            def ready(spec):
                if self.page_generation != generation or self.dimmed or self.concealed:
                    return
                if spec:
                    try:
                        path = verified_file(spec)
                    except (OSError, ValueError):
                        pass
                    else:
                        self.open_received(spec, path)
                        return
                self.inbox.post('Transfers', 'Unavailable or changed')
            self.submit('inspect-file', inspect_saved, (row,), ready)

        self.dial_menu('Saved files', [
            ('download', row[1][6:], size_label(row[3]), lambda r=row: inspect(r))
            for row in items])
        if not items:
            self.text(200, 205, 'Reading…' if 'saved-files' in self.jobs else
                      'Check storage' if free is None else 'No phone files', 20, SOFT)
        if free is not None:
            note = 'Checking…' if 'inspect-file' in self.jobs else size_label(free)+' free'
            self.text(200, 347, note, 16, BLUE, width=196)

    def draw_phonefile(self, now):
        self.header('Receive', action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, self.open_collections, 22, title='Collections')
        link = self.link
        r = link.files
        state, spec = r.state, r.spec
        ready = link.active and not link.gadgetbridge

        def close():
            if r is link.files:
                link.close_files()

        def cancel():
            if r is link.files and r.state not in FINISHED:
                r.finish('X', 10)

        if state in ('-', 'R', 'H'):
            waiting = state != '-'
            self.text(200, 136, 'Waiting for file' if waiting else 'W2 Link', 23, MINT)
            self.text(200, 182, 'Choose a file on phone' if waiting else 'Up to 512 KiB per file', 19)
            self.text(200, 219, 'Review before saving', 17, SOFT)
            if waiting:
                self.text(200, 252, 'Closes after 2 minutes', 16, SOFT)
            else:
                self.chip(200, 261, 188, 'Saved files', self.browse_received, CARD, BLUE, 42, 17)
            if waiting:
                self.chip(200, 310, 168, 'Stop', close, CARD, RED)
            elif ready:
                self.chip(200, 310, 168, 'Receive', r.open, MINT, INK)
            else:
                self.text(200, 310, 'Start W2 Link first', 18, GOLD)
            return
        name = spec.source if spec else 'W2 Link'
        lines = [s for _, s in measured_lines(name, 245, face(19).getlength)]

        def show_name(y):
            def advance():
                r.line = (r.line+1) % len(lines)
            self.text(200, y, lines[r.line]+(' ›' if len(lines) > 1 else ''), 19, BLUE, width=312)
            if len(lines) > 1:
                self.button((52, y-22, 348, y+22), advance)

        if state in FINISHED:
            success = state == 'C'
            self.text(200, 142, 'Saved' if success else REASONS[r.reason], 24, MINT if success else GOLD)
            show_name(191)
            review = success and spec.kind in ('Face', 'Backup', 'Sync')
            def inspect_file():
                if r is not link.files or r.state != 'C':
                    return
                try:
                    path = verified_file(spec)
                except (ValueError, OSError):
                    self.inbox.post('File', 'File missing or changed')
                    return
                close()
                self.open_received(spec, path)
            if review:
                self.text(200, 237, 'Open '+OWNER[spec.kind], 18, BLUE)
                self.pair_chip(132, 299, 116, 'Done', close, CARD, BLUE, 48, 17)
                self.pair_chip(268, 299, 116, 'Review', inspect_file, MINT, INK, 48, 17)
            else:
                if success:
                    app = 'Reader' if spec.kind == 'Guide' else OWNER[spec.kind]
                    self.chip(200, 241, 210, 'Open '+app, inspect_file, CARD, BLUE, 48, 17)
                else:
                    hint = 'Try another name' if r.reason == 4 else 'Receive again to retry'
                    self.text(200, 237, hint, 18, BLUE)
                self.chip(200, 308, 158, 'Done', close, CARD, MINT)
            return

        if state == 'A':
            peer = r.peer.replace('_', '')[-4:].upper()
            self.text(200, 121, 'Phone · '+peer+'   /   '+spec.kind, 16, SOFT, width=270)
        else:
            self.text(200, 121, 'Checking file' if state == 'V' else
                      'Discard transfer?' if r.confirming else REASONS[r.reason] or 'Receiving',
                      19, GOLD if r.reason else MINT)
        show_name(161)
        if state == 'A':
            self.text(200, 201, f'{spec.estimated:,} B · {spec.sha256[:8]}', 17)
            self.text(200, 236, TYPES[spec.kind][2]+' · '+size_label(r.free)+' free', 16, SOFT, width=290)
            self.pair_chip(135, 297, 118, 'Decline', cancel, CARD, RED, 52, 17)
            self.pair_chip(265, 297, 118, 'Accept', lambda: r.accept(link), MINT, INK, 52, 17)
        else:
            fraction = r.offset/spec.estimated
            ring = (165, 184, 235, 254)
            self.d.ellipse(ring, outline=CARD, width=6)
            if fraction:
                self.d.arc(ring, -90, -90+360*fraction, MINT, 6)
            self.text(200, 219, f'{int(100*fraction)}%', 16)
            for x, label, count in ((109, 'Received', r.offset), (291, 'Total', spec.estimated)):
                self.text(x, 208, label, 15, SOFT)
                self.text(x, 231, f'{count:,} B', 15, BLUE, width=109)
            def control(paused, confirming):
                if r is link.files and r.state in ('S', 'P'):
                    r.paused, r.confirming = paused, confirming
                    r.refresh(link, True)
                    self.dirty = True

            if state == 'V':
                self.text(200, 305, 'Verifying contents…', 17, SOFT)
            elif r.confirming:
                self.pair_chip(136, 301, 116, 'Keep', lambda: control(r.paused, False), CARD, BLUE, 48, 17)
                self.pair_chip(264, 301, 116, 'Discard', cancel, CARD, RED, 48, 17)
            else:
                self.pair_chip(136, 301, 116, 'Resume' if r.paused else 'Pause',
                               lambda: control(not r.paused, False), CARD, MINT, 48, 17)
                self.pair_chip(264, 301, 116, 'Cancel', lambda: control(r.paused, True), CARD, RED, 48, 17)
