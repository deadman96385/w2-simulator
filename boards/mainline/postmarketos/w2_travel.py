"""Round offline trip folder and phrasebook. No network or microphone requests."""
import time

from w2_art import CARD, SOFT, INK, BLUE, GOLD, MINT, RED, face
from w2_text import shorten
from w2_routes import Viewport
import w2_trip as trip


STATUS_COLORS = {'Ready': MINT, 'Cancelled': RED, 'Expired': RED, 'Missing': GOLD,
                 'Schedule': GOLD, 'Incomplete': GOLD, 'Unreadable': GOLD}


class Travel:
    def init_trip(self):
        self.trip_index = {'version': 1, 'pins': [], 'stars': []}
        self.trip_rows = []
        self.trip_library = False
        self.trip_selected = trip.DEFAULT
        self.trip_services = []
        self.trip_status = ''
        self.trip_card = None
        self.trip_flipped = False
        self.phrase_fields = {}

    def trip_task(self, fn, args, done):
        if 'trip' in self.jobs:
            return
        generation = self.page_generation
        self.trip_status = ''
        def finish(value):
            if self.page_generation != generation:
                return
            if value is None:
                self.trip_status = 'Check files or space'
                self.inbox.post('Travel', self.trip_status)
            else:
                done(value)
        self.submit('trip', fn, args, finish)

    def open_trip(self, library=False):
        self.trip_rows = []
        self.trip_library = library
        self.trip_services = []
        self.push('triplibrary' if library else 'trip')
        def ready(result):
            self.trip_index, self.trip_rows, self.trip_services = result
        self.trip_task(trip.inspect_trip, (library, True), ready)

    def draw_trip(self, now):
        service = trip.next_service(self.trip_services, time.time())
        if not service:
            self.draw_tripfolder(now)
            return
        _, name, title, clock, note, date = service
        self.icon(self.panel.back_x, 75, 'back', MINT, self.back, 23)
        self.text(200, 75, title, 16, width=130)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('tripmanage'), 22)
        self.text(200, 137, clock, 50, MINT)
        self.text(200, 184, note, 18, GOLD if note.startswith('Cancelled') else BLUE, width=316)
        self.text(200, 215, date, 16, SOFT)
        self.button((60, 104, 340, 228), lambda: self.show_trip_item(name, True))
        for x, kind in ((132, 'Ticket'), (268, 'Phrase')):
            files = [row[0] for row in self.trip_rows if row[2] == kind and row[-1]]
            fn = (lambda f=files[0]: self.show_trip_item(f, True)) if len(files) == 1 else (
                (lambda: self.push('triplist')) if files else None)
            self.chip(x, 264, 126, kind, fn, CARD, self.action_accent, 48, 18)
        self.row_chip(323, 186, 'Offline check', self.check_trip, CARD, self.action_accent, 45, 17)

    def check_trip(self):
        self.push('tripfolder')
        def ready(result):
            self.trip_index, self.trip_rows, self.trip_services = result
        self.trip_task(trip.inspect_trip, (False, True), ready)

    def draw_tripfolder(self, now):
        title = trip.active(self.trip_index) if self.trip_index.get('version') == 2 else 'Trip folder'
        self.header(shorten(title, 222 if self.panel.square else 121, face(17).getlength), action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('tripmanage'), 22)
        ready = sum(row[-1] for row in self.trip_rows)
        label = f'{ready} of {len(self.trip_rows)} ready'
        self.text(200, 132, 'Checking…' if 'trip' in self.jobs else self.trip_status or label,
                  23, MINT if ready == len(self.trip_rows) else GOLD, width=277)
        self.row_chip(189, 268, 'Pinned items', (lambda: self.push('triplist')) if self.trip_rows else None,
                  height=49)
        self.row_chip(247, 261, 'Browse files', lambda: self.open_trip(True), CARD, BLUE, 49)
        self.row_chip(309, 198, 'Check offline', self.open_trip, MINT, INK, 49, 18)

    def draw_tripmanage(self, now):
        self.header('Trip options')
        def new():
            self.phrase_fields = {}
            self.push('newphrase')
        self.row_chip(132, 243, 'Add phrase', new, MINT, INK, 49)
        self.text(200, 181, 'No translation service', 16, SOFT)
        self.row_chip(229, 238, 'Trip folders  ›', lambda: self.push('tripfolders'), CARD, BLUE, 49, 18)
        self.row_chip(290, 217, 'Clear pins', lambda: self.push('tripclear'), CARD, RED, 49)

    def trip_folder_change(self, action, value=None):
        selected = self.trip_selected
        index = self.trip_index
        if action in ('new', 'rename'):
            value = value.strip()
            if not value or not value.isprintable():
                self.inbox.post('Travel', 'Enter a name')
                return
            if any(n.casefold() == value.casefold() for n in trip.groups(index)
                   if action == 'new' or n != selected):
                self.inbox.post('Travel', 'Name already used')
                return

        def done(updated):
            self.field_revision = None
            self.trip_index = updated
            self.trip_selected = trip.active(updated)
            self.trip_card = None
            self.go('trip')
            self.open_trip()
        self.trip_task(trip.folder, (index, action, selected, value), done)

    def draw_tripfolders(self, now):
        choices = trip.groups(self.trip_index)

        def choose(name):
            self.trip_selected = name
            self.push('tripgroup')

        def new():
            self.edit('New trip', '', 22, lambda name: self.trip_folder_change('new', name))

        add = len(choices) < trip.FOLDERS
        rows = [('grid', (name, ''), 'Active' if name == trip.active(self.trip_index) else str(len(pins)),
                 lambda n=name: choose(n)) for name, pins in choices.items()]
        self.dial_menu('Trips', rows, action=add)
        if add:
            self.icon(self.panel.action_x, 75, 'plus', BLUE, new, 22, title='New trip')
        if len(rows) <= 2:
            self.text(200, 259, 'Use + to start a trip', 17, SOFT)
            self.text(200, 290, 'Favorites are shared', 16, SOFT)

    def trip_name(self, name, y):
        # Keep the complete selection visible before switching or deleting.
        if face(20).getlength(name) <= 250:
            self.text(200, y, name, 20, BLUE)
            return
        lines = self.wrapped(name, size=16, width=242)
        if len(lines) > 2:
            lines = [name[:11], name[11:]]
        for i, line in enumerate(lines):
            self.text(200, y-10+20*i, line, 16, BLUE, width=242)

    def draw_tripgroup(self, now):
        self.header('Trip details')
        name = self.trip_selected
        choices = trip.groups(self.trip_index)
        if name not in choices:
            self.text(200, 193, 'Check folders', 19, GOLD)
            return
        count = len(choices[name])
        self.trip_name(name, 122)
        self.text(200, 156, f'{count} of {trip.LIMIT} pins', 16, SOFT)
        label = 'Open trip' if name == trip.active(self.trip_index) else 'Use trip'
        self.row_chip(200, 248, label, lambda: self.trip_folder_change('use'), MINT, INK, 46, 18)
        self.row_chip(254, 234, 'Rename', lambda: self.edit('Trip name', name, 22,
                      lambda v: self.trip_folder_change('rename', v)), CARD, BLUE, 46, 17)
        if len(choices) > 1:
            self.row_chip(310, 191, 'Delete folder', lambda: self.push('tripdelete'), CARD, RED, 46, 17)
        else:
            self.text(200, 309, 'Keep one folder', 16, SOFT)

    def draw_tripdelete(self, now):
        self.header('Delete folder?')
        self.trip_name(self.trip_selected, 133)
        self.text(200, 187, 'Remove these pins only', 19)
        self.text(200, 224, 'Files and favorites stay', 16, SOFT)
        self.pair_chip(132, 289, 122, 'Keep', self.back, CARD, BLUE, 48, 17)
        self.pair_chip(268, 289, 122, 'Delete', lambda: self.trip_folder_change('delete'), RED, INK, 48, 17)

    def draw_tripclear(self, now):
        self.header('Clear pins?')
        self.text(200, 158, 'Remove all trip pins?', 22)
        self.text(200, 207, 'Files and favorites stay', 18, SOFT)
        self.pair_chip(131, 275, 123, 'Keep', self.back, height=50)
        self.pair_chip(269, 275, 123, 'Clear', lambda: self.trip_task(
            trip.change, (self.trip_index,), lambda _: self.open_trip()), RED, INK, 50)

    def draw_newphrase(self, now):
        fields = [('from', 'From', 22), ('to', 'To', 22), ('original', 'Original', 180),
                  ('translation', 'Translation', 180), ('pronunciation', 'Pronunciation', 180)]
        data = self.phrase_fields
        def edit(k, label, limit):
            self.edit(label, data.get(k, ''), limit, lambda v: data.update({k:v.strip()}))
        rows = [('notes', label, 'Set' if data.get(k) else 'Optional' if k == 'pronunciation' else 'Add',
                 lambda k=k, label=label, limit=limit: edit(k, label, limit)) for k, label, limit in fields]
        complete = all(data.get(k) for k, _, _ in fields[:4])
        def save_phrase():
            def saved(name):
                self.go('trip')
                self.open_trip(True)
            self.trip_task(trip.new_phrase, (dict(data),), saved)
        rows.append(('grid', 'Save', '›' if complete else 'Fill fields', save_phrase if complete else None))
        self.dial_menu('Add phrase', rows)

    def open_departure(self, name):
        def read():
            if name in trip.read_index()['pins']:
                return trip.load_item(name, departure_only=True)

        def ready(card):
            in_plan = (self.page == 'briefplan' and self.opts['briefing_trips']
                       and not self.alerts_private and not self.concealed and not self.dimmed)
            if card.service and (self.travel_field_visible() or in_plan):
                self.trip_card = card
                self.push('tripview')
            else:
                self.inbox.post('Travel', 'Check trip folder')
            self.field_revision = None

        self.trip_task(read, (), ready)

    def show_trip_item(self, name, direct=False):
        def ready(card):
            self.trip_card = card
            self.trip_flipped = False
            self.push('tripview' if direct and card.ready else 'tripitem')
        self.trip_task(trip.load_item, (name,), ready)

    def trip_items(self, library):
        if not self.trip_rows:
            self.header('Files' if library else 'Pinned')
            self.text(200, 179, 'Checking…' if 'trip' in self.jobs else self.trip_status or 'No files', 21)
            self.text(200, 220, 'Use Documents or add a phrase', 16, SOFT)
            return
        icons = {'Departure':'clock', 'Ticket':'photo', 'Route':'gps', 'Phrase':'message', 'Tides':'web', 'Map':'gps'}
        rows = []
        for name, label, kind, state, ready in self.trip_rows:
            if library:
                state = 'Pinned' if name in self.trip_index['pins'] else kind
            if name in self.trip_index['stars']:
                label = '★ '+label
            rows.append((icons.get(kind, 'notes'), label, state, lambda n=name: self.show_trip_item(n)))
        self.dial_menu('Files' if library else 'Pinned', rows, value_colors=STATUS_COLORS)

    def draw_triplist(self, now):
        self.trip_items(False)

    def draw_triplibrary(self, now):
        self.trip_items(True)

    def toggle_trip(self, key):
        def changed(updated):
            self.trip_index = updated
            if key == 'pins':
                self.invalidate_plans()
                self.field_revision = None
            if key == 'pins' and not self.trip_library:
                self.open_trip()
            else:
                self.back()
        self.trip_task(trip.change, (self.trip_index, self.trip_card.name, key), changed)

    def draw_tripitem(self, now):
        self.header('Item')
        card = self.trip_card
        if not card:
            return
        self.text(200, 125, card.title, 22, width=265)
        self.text(200, 167, card.kind+' · '+card.state, 17, STATUS_COLORS.get(card.state, GOLD), width=314)
        def view():
            def fresh(item):
                self.trip_card = item
                if not item.ready:
                    return
                if item.kind == 'Map' and item.content.bounds:
                    self.region_run = self.region_route = None
                    self.region_card = item
                    self.region_follow = self.region_pan = False
                    self.push('region')
                elif item.kind == 'Route':
                    self.map_view = Viewport(item.content)
                    self.map_view.target = 1
                    self.show_map = True
                    self.push('routemap')
                else:
                    self.push('tripview')
            self.trip_task(trip.load_item, (card.name,), fresh)
        self.row_chip(216, 250, 'Open' if card.ready else 'Retry', view, MINT, INK, 49)
        self.pair_chip(133, 277, 123, 'Unpin' if card.name in self.trip_index['pins'] else 'Pin',
                  lambda: self.toggle_trip('pins'), height=46, size=17)
        self.pair_chip(267, 277, 123, 'Unstar' if card.name in self.trip_index['stars'] else 'Favorite',
                  lambda: self.toggle_trip('stars'), height=46, size=17)
        if card.service and card.state != 'Cancelled' and card.name in self.trip_index['pins']:
            self.chip(200, 333, 155, 'Leave by', lambda: self.edit_context(card), CARD, BLUE, 41, 17)
        if card.kind == 'Phrase' and card.ready and card.name.startswith('phrase-'):
            self.chip(200, 333, 156, 'Delete phrase', lambda: self.push('phraseremove'), CARD, RED, 41, 16)

    def draw_phraseremove(self, now):
        self.header('Delete?')
        if self.trip_card and any(self.trip_card.name in pins
                                  for pins in self.trip_index.get('folders', {}).values()):
            self.text(200, 141, 'Used by another trip', 20, GOLD)
            self.text(200, 192, 'Unpin it there first', 18, SOFT)
            self.row_chip(269, 194, 'Back', self.back, height=49)
            return
        self.text(200, 149, 'Delete saved phrase?', 21)
        self.text(200, 191, 'This removes the file', 18, GOLD)
        def delete():
            def remove(card):
                trip.remove_phrase(card)
                return True
            self.trip_task(remove, (self.trip_card,), lambda _: self.open_trip())
        self.pair_chip(132, 265, 120, 'Keep', self.back, height=50)
        self.pair_chip(268, 265, 120, 'Delete', delete, RED, INK, 50)

    def draw_tripview(self, now):
        item = self.trip_card
        if not item or not item.ready:
            self.header('Travel')
            return
        wall = time.time()
        if item.kind == 'Departure':
            trip.refresh_departure(item, wall)
        body = item.content
        self.header(item.kind, action=item.kind == 'Map')
        if wall >= item.valid_until:
            self.text(200, 165, 'Check for changes', 20, GOLD)
            self.row_chip(243, 205, 'Back to item', self.back, CARD, BLUE, 50)
            return
        if item.kind == 'Map':
            self.icon(self.panel.action_x, 75, 'info', BLUE, lambda: self.push('tripmapinfo'), 22,
                      title='Map details')
            rect = self.sheet_rect()
            body.paint(self.im, rect)
            self.text(200, 277, f'{2**body.level}×  ·  Tap or drag', 16, SOFT)
            for x, step in ((117, -1), (283, 1)):
                label = '−' if step == -1 else '+'
                self.chip(x, 321, 62, label, lambda n=step: body.zoom(rect, n), CARD, BLUE, 46, 24)
            self.chip(200, 321, 89, 'Fit', body.fit, MINT, INK, 46, 17)
        elif item.kind == 'Ticket':
            self.im.paste(body, (200-body.width//2, 212-body.height//2))
            self.text(200, 341, 'Local image', 16, SOFT)
        elif item.kind == 'Phrase':
            forward = not self.trip_flipped
            language = body['to' if forward else 'from']
            words = body['translation' if forward else 'original']
            self.text(200, 117, language, 17, BLUE, width=268)
            lines = self.wrapped(words, size=29, width=284)
            if forward and body.get('pronunciation'):
                lines += self.wrapped('('+body['pronunciation']+')', size=29, width=284)
            self.scroll_window(len(lines), 4)
            visible = lines[self.scroll:self.scroll+4]
            middle = 211 - 19*(len(visible)-1)
            for i, line in enumerate(visible):
                self.text(200, middle+38*i, line, 29, width=294)
            def swap():
                self.scroll = 0
                self.trip_flipped = not self.trip_flipped
            self.chip(200, 324, 161, 'Swap', swap, CARD, BLUE, 47)
        else:
            self.lines(self.wrapped(body), 6, 125)
            if self.max_scroll:
                self.chip(200, 331, 160, 'More' if self.scroll < self.max_scroll else 'Top',
                          self.more_rows, height=44)


    def sheet_rect(self):
        return (16, 104, 384, 258) if self.panel.square else (51, 105, 349, 258)

    def sheet_gesture(self, x, y, dx, dy):
        item = self.trip_card
        if not item or item.kind != 'Map' or not item.ready or time.time() >= item.valid_until:
            return False
        rect = self.sheet_rect()
        if not (rect[0] <= x < rect[2] and rect[1] <= y < rect[3]):
            return False
        if max(abs(dx), abs(dy)) >= 10:
            item.content.pan(rect, dx, dy)
        else:
            item.content.zoom(rect, 1, (x, y))
        self.dirty = True
        return True

    def draw_tripmapinfo(self, now):
        self.header('Map details')
        item = self.trip_card
        if item and item.kind == 'Map' and item.ready:
            self.lines(self.wrapped(item.content.info), 6, 125)
            self.chip(200, 331, 160, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, height=44)
