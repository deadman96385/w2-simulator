"""Address book browsing, number editing, local portraits and import review."""
import csv
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, RED, SOFT, face
from w2_text import shorten
from w2_contacts import (MAX_NUMBERS, entry_for, favorite, has_number, load_book, numbers,
                         phone_number, preview_csv, valid_name, write_book)
from w2_extras import files, photo


class ContactPages:
    def init_contacts(self):
        self.contacts_file = Path.home()/'contacts.json'
        self.contacts = {}
        self.book_snapshot = None
        self.call_photo = self.call_photo_key = None
        self.photo_choices = []
        self.contact_filter = ''
        self.import_book = {}
        self.import_files = []
        self.import_name = ''
        self.import_checked = set()
        self.import_dupes = self.import_invalid = 0
        self.contact_draft = None
        self.contact_warning = ''
        self.book_error = ''
        self.load_contacts()

    def load_contacts(self):
        try:
            book, raw = load_book(self.contacts_file)
        except (OSError, ValueError):
            self.book_error = 'Check contacts.json'
            return
        if self.book_snapshot is not None and self.book_snapshot != raw:
            self.drop_old_portraits(book)
        self.contacts, self.book_snapshot = book, raw
        self.book_error = ''
        self.contact_warning = ''

    def drop_old_portraits(self, book):
        portraits = self.opts['contact_photos']
        for name in list(portraits):
            if name not in book or book[name] != self.contacts.get(name):
                portraits.pop(name, None)
        self.call_photo_key = self.call_photo = None

    def write_contacts(self, data, *, rename=None, restore=False):
        try:
            raw = write_book(self.contacts_file, data, self.book_snapshot)
        except (OSError, ValueError) as exc:
            if restore:
                raise
            self.contact_warning = str(exc) if isinstance(exc, ValueError) else 'Save failed'
            self.inbox.post('Contacts', self.contact_warning)
            return False
        portraits = self.opts['contact_photos']
        if restore:
            self.drop_old_portraits(data)
        elif rename and rename[0] in portraits:
            portraits[rename[1]] = portraits.pop(rename[0])
        for name in self.contacts.keys()-data.keys():
            portraits.pop(name, None)
        self.contacts, self.book_snapshot = data, raw
        self.contact_warning = self.book_error = ''
        self.call_photo_key = self.call_photo = None
        return True

    def duplicate(self, name, value, previous='', slot=-1):
        for other, entry in self.contacts.items():
            if other != previous and other.casefold() == name.casefold():
                return 'Name already exists'
            for i, (_, number) in enumerate(numbers(entry)):
                if number == value and (other, i) != (previous, slot):
                    return 'Number already saved'
        return ''

    def save_contact(self, name, number):
        name, value = name.strip(), phone_number(number)
        if not valid_name(name) or not value:
            self.contact_warning = 'Check name and number'
        else:
            self.contact_warning = self.duplicate(name, value)
        if self.contact_warning:
            self.inbox.post('Contacts', self.contact_warning)
        elif self.write_contacts({**self.contacts, name: value}):
            self.contact_filter = ''
            self.go('contacts')

    def new_contact(self, name):
        if not valid_name(name.strip()):
            self.inbox.post('Contacts', 'Enter a name')
            return
        self.begin_number(name.strip(), -1, True)

    def begin_number(self, name, slot, new=False):
        label, value = numbers(self.contacts[name])[slot] if slot >= 0 else ('Mobile' if new else 'Other', '')
        self.contact_draft = [name, slot, new, label, value]
        self.contact_warning = ''
        self.push('contactedit')
        self.edit_contact_field(4)

    def edit_contact_field(self, index):
        draft = self.contact_draft

        def change(value):
            draft[index] = value.strip()
            self.contact_warning = ''
        self.edit({0: 'Name', 3: 'Label', 4: 'Number'}[index], draft[index],
                  {0: 64, 3: 18, 4: 21}[index], change, numeric=index == 4)

    def apply_number(self):
        name, slot, new, label, value = self.contact_draft
        value = phone_number(value)
        if not valid_name(name) or not valid_name(label, 18) or not value:
            self.contact_warning = 'Check all fields'
            return
        self.contact_warning = self.duplicate(name, value, '' if new else name, slot)
        if self.contact_warning:
            return
        entry = None if new else self.contacts.get(name)
        rows = numbers(entry).copy()
        if slot == -1:
            rows.append([label, value])
        elif slot < len(rows):
            rows[slot] = [label, value]
        else:
            self.contact_warning = 'Reopen contact'
            return
        if self.write_contacts({**self.contacts, name: entry_for(rows, favorite(entry))}):
            self.contact_draft = None
            self.contact_filter = ''
            self.person, self.number = name, value
            if new:
                self.parents['contact'] = 'contacts'
            self.go('contact')

    def draw_contactedit(self, now):
        draft = self.contact_draft
        if not draft:
            return
        name, slot, new, label, value = draft
        self.header('New contact' if new else 'Add number' if slot < 0 else 'Edit number')
        self.row_chip(126, 266, shorten(name, 258, face(17).getlength), (lambda: self.edit_contact_field(0)) if new else None, height=44, size=17)
        self.row_chip(177, 298, label or 'Label', lambda: self.edit_contact_field(3), height=44, size=17)
        self.row_chip(228, 318, value or 'Enter number', lambda: self.edit_contact_field(4), height=44, size=17)
        self.text(200, 273, self.contact_warning or 'Tap a field to change it', 16, GOLD if self.contact_warning else SOFT, width=281)
        self.pair_chip(140, 318, 112, 'Cancel', self.back, height=45, size=17)
        self.pair_chip(260, 318, 112, 'Save', self.apply_number, MINT, INK, 45, 17)

    def show_person(self, name):
        if name in self.contacts:
            self.person = name
            self.start_number(numbers(self.contacts[name])[0][1], 'contact')

    def find_people(self, term):
        self.contact_filter = term.strip()
        self.scroll = 0

    def person_header(self, name, portrait=False):
        width = 236 if self.panel.square else 122 if portrait else 166
        self.header(shorten(name, width, face(17).getlength), action=portrait)
        self.button((139, 52, 260, 98), lambda: self.read_item(name), 'Full name')

    def book_more(self):
        if self.max_scroll:
            self.chip(200, 356, 134, 'More ↓' if self.scroll < self.max_scroll else 'Top ↑',
                      self.more_rows, CARD, BLUE, 38, 16)

    def draw_contacts(self, now):
        self.header('Contacts', action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('contacttools'), 22)
        term = self.contact_filter.casefold()
        names = sorted(self.contacts, key=lambda n: (not favorite(self.contacts[n]), n.casefold()))
        rows = []
        for name in names:
            entry = self.contacts[name]
            if term in name.casefold() or any(term in s.casefold() for pair in numbers(entry) for s in pair):
                caption = ('★  ' if favorite(entry) else '')+name
                rows.append((shorten(caption, 360 if self.panel.square else 276, face(19).getlength),
                             lambda n=name: self.show_person(n)))
        self.rows([] if self.book_error else rows, self.book_error or ('No matches' if term else 'No contacts yet'))
        if self.book_error:
            self.chip(200, 301, 178, 'Retry', self.load_contacts)
            return
        self.book_more()
        y = 311 if self.max_scroll else 321
        self.pair_chip(137, y, 114, 'Clear' if term else 'Find',
                       (lambda: self.find_people('')) if term else lambda: self.edit('Find', '', 64, self.find_people),
                       CARD, BLUE, 46, 17)
        self.pair_chip(263, y, 114, '+ Add', lambda: self.edit('Name', '', 64, self.new_contact), MINT, INK, 46, 17)

    def draw_contacttools(self, now):
        def reload():
            self.load_contacts()
            self.find_people('')
            self.back()
        self.dial_menu('Contacts', [
            ('person', 'New contact', '›', None if self.book_error else lambda: self.edit('Name', '', 64, self.new_contact)),
            ('notes', 'Import CSV', '›', None if self.book_error else self.choose_contacts_csv),
            ('person', 'Reload', '›', reload),
        ])

    def draw_contact(self, now):
        self.person_header(self.person, True)
        x = self.panel.action_x
        self.caller_portrait(self.person, self.number, x, 44)
        self.button((x-24, 51, x+24, 99), self.choose_contact_photo, 'Photo')
        entry = self.contacts.get(self.person)
        rows = numbers(entry)
        if not has_number(entry, self.number):
            self.text(200, 184, 'Contact changed', 20, GOLD)
            return
        i = next(i for i, pair in enumerate(rows) if pair[1] == self.number)
        label = rows[i][0] + (f'  ·  {i+1}/{len(rows)}  ›' if len(rows) > 1 else '')
        self.text(200, 115, label, 16, BLUE, width=251)
        self.text(200, 141, self.number, 18, width=314)
        self.button((65, 102, 335, 161), lambda: self.push('contactnumbers'), 'Numbers')
        self.pair_chip(130, 195, 128, 'Call', lambda: self.confirm('dial'), CARD, MINT, 49)
        self.pair_chip(270, 195, 128, 'Message', lambda: self.start_number(self.number, 'reply'), CARD, BLUE, 49)
        self.pair_chip(130, 253, 128, 'Edit', lambda: self.push('contactoptions'), height=48)
        self.pair_chip(270, 253, 128, '★ Saved' if favorite(entry) else '☆ Favorite',
                       lambda: self.write_contacts({**self.contacts, self.person: entry_for(rows, not favorite(entry))}),
                       CARD, GOLD, 48, 16)
        self.pair_chip(143, 317, 108, 'Photo', self.choose_contact_photo, CARD, self.action_accent, 46, 17)
        self.pair_chip(257, 317, 108, 'Delete', lambda: self.push('delete'), CARD, RED, 46, 17)

    def draw_contactnumbers(self, now):
        def select(value):
            self.number = value
            self.back()
        rows = numbers(self.contacts.get(self.person))
        items = [('phone', label, value[-6:], lambda n=value: select(n)) for label, value in rows]
        if len(rows) < MAX_NUMBERS:
            items.append(('phone', 'Add number', '›', lambda: self.begin_number(self.person, -1)))
        self.dial_menu('Numbers', items)

    def draw_contactoptions(self, now):
        entry = self.contacts.get(self.person)
        rows = numbers(entry)
        index = next((i for i, row in enumerate(rows) if row[1] == self.number), -1)
        if index < 0:
            self.header('Contact changed')
            return

        def rename(name):
            name = name.strip()
            if not valid_name(name) or any(n != self.person and n.casefold() == name.casefold() for n in self.contacts):
                self.inbox.post('Contacts', 'Check name')
                return
            book = dict(self.contacts)
            book[name] = book.pop(self.person)
            if self.write_contacts(book, rename=(self.person, name)):
                self.person = name
                self.back()

        def first():
            ordered = rows.copy()
            ordered.insert(0, ordered.pop(index))
            if self.write_contacts({**self.contacts, self.person: entry_for(ordered, favorite(entry))}):
                self.back()

        self.dial_menu('Edit contact', [
            ('phone', 'Edit number', '›', lambda: self.begin_number(self.person, index)),
            ('phone', 'Add number', '›' if len(rows) < MAX_NUMBERS else 'Full',
             (lambda: self.begin_number(self.person, -1)) if len(rows) < MAX_NUMBERS else None),
            ('person', 'Rename', '›', lambda: self.edit('Name', self.person, 64, rename)),
            ('person', 'Use first', '›' if index else 'First', first if index else None),
            ('close', 'Remove', '›' if len(rows) > 1 else 'Only',
             (lambda: self.push('contactremove')) if len(rows) > 1 else None),
        ])

    def draw_contactremove(self, now):
        self.header('Remove?')
        self.text(200, 136, shorten(self.person, 260, face(21).getlength), 21, width=260)
        self.text(200, 179, self.number, 18, width=321)

        def remove():
            entry = self.contacts[self.person]
            rows = [pair for pair in numbers(entry) if pair[1] != self.number]
            if rows and self.write_contacts({**self.contacts, self.person: entry_for(rows, favorite(entry))}):
                self.number = rows[0][1]
                self.go('contact')
        self.row_chip(241, 244, 'Remove number', remove, RED, INK, 48)
        self.row_chip(304, 178, 'Cancel', self.back, height=48)

    def draw_delete(self, now):
        self.header('Remove?')
        self.text(200, 133, shorten(self.person, 272, face(24).getlength), 24, width=272)
        self.button((73, 109, 327, 155), lambda: self.read_item(self.person), 'Full name')
        count = len(numbers(self.contacts.get(self.person)))
        self.text(200, 176, self.number if count == 1 else f'All {count} numbers', 18, width=322)

        def remove():
            if self.write_contacts({k: v for k, v in self.contacts.items() if k != self.person}):
                self.person = self.number = ''
                self.go('contacts')
        self.row_chip(238, 224, 'Delete contact', remove, PINK, INK, 50)
        self.row_chip(303, 178, 'Cancel', self.back, height=48)

    def choose_contacts_csv(self):
        folder = Path.home()/'Documents'
        self.import_files = [] if folder.is_symlink() else files('Documents', {'.csv'})
        self.contact_warning = ''
        self.push('contactfiles')

    def draw_contactfiles(self, now):
        self.header('Import CSV')

        def preview(path):
            try:
                self.import_book, self.import_dupes, self.import_invalid = preview_csv(path, self.contacts)
            except (ValueError, OSError, csv.Error):
                self.contact_warning = 'Check CSV and size'
                return
            self.contact_warning = ''
            self.import_checked.clear()
            self.push('contactimport')
        self.rows([(p.name, lambda path=p: preview(path)) for p in self.import_files], 'Add CSV to Documents')
        self.book_more()
        self.text(200, 308, self.contact_warning or 'Name,Number,Label', 16, GOLD if self.contact_warning else SOFT, width=236)

    def draw_contactimport(self, now):
        self.header('Choose')
        self.text(200, 114, f'{self.import_dupes} duplicate · {self.import_invalid} invalid', 16, GOLD, width=277)
        names = list(self.import_book)
        self.scroll_window(len(names), 3)
        if not names:
            self.text(200, 198, 'No new contacts', 20, SOFT)

        def open_card(name):
            self.import_name = name
            self.push('contactpreview')

        def commit():
            data = {**self.contacts, **{k: v for k, v in self.import_book.items() if k in self.import_checked}}
            if self.write_contacts(data):
                count = len(self.import_checked)
                self.contact_filter = ''
                self.go('contacts')
                self.inbox.post('Contacts', f'Imported {count}')
        for i, name in enumerate(names[self.scroll:self.scroll+3]):
            selected = name in self.import_checked
            caption = shorten(('✓  ' if selected else '')+name, 278, face(17).getlength)
            self.row_chip(154+52*i, 286, caption, lambda n=name: open_card(n),
                          CARD, MINT if selected else BLUE, 45, 17)
        self.book_more()
        y = 308 if self.max_scroll else 314
        self.pair_chip(138, y, 114, 'Cancel', self.back, height=46, size=16)
        self.pair_chip(262, y, 114, f'Import {len(self.import_checked)}',
                       commit if self.import_checked else None, MINT, INK, 46, 16)

    def draw_contactpreview(self, now):
        name = self.import_name
        if name not in self.import_book:
            self.header('Choose contact')
            return
        selected = name in self.import_checked
        self.person_header(name)

        def toggle():
            if selected:
                self.import_checked.remove(name)
            else:
                self.import_checked.add(name)
            self.back()
        pairs = numbers(self.import_book[name])
        self.scroll_window(len(pairs), 3)
        for i, (label, value) in enumerate(pairs[self.scroll:self.scroll+3]):
            self.text(200, 118+59*i, label, 16, BLUE, width=259)
            self.text(200, 143+59*i, value, 17, width=301)
        self.book_more()
        self.row_chip(308 if self.max_scroll else 321, 190, 'Deselect' if selected else 'Select', toggle, MINT, INK, 46, 17)

    def choose_contact_photo(self):
        self.photo_choices = files('Pictures', {'.jpg', '.jpeg', '.webp', '.png', '.bmp'})
        self.push('contactphotos')

    def set_contact_photo(self, filename):
        if filename:
            self.opts['contact_photos'][self.person] = filename
        else:
            self.opts['contact_photos'].pop(self.person, None)
        self.call_photo_key = self.call_photo = None
        self.back()

    def draw_contactphotos(self, now):
        self.header('Contact photo')
        selected = self.opts['contact_photos'].get(self.person)
        self.rows([(('✓ ' if p.name == selected else '') + p.name,
                    lambda name=p.name: self.set_contact_photo(name)) for p in self.photo_choices],
                  'Add photos to ~/Pictures')
        self.book_more()
        self.row_chip(311 if self.max_scroll else 322, 185, 'Use initials', lambda: self.set_contact_photo(None),
                  CARD, self.action_accent, 46, 17)

    def caller_portrait(self, name, number, x=200, size=76):
        filename = self.opts['contact_photos'].get(name) if has_number(self.contacts.get(name), phone_number(number)) else None
        if not isinstance(filename, str) or not filename or Path(filename).name != filename:
            filename = None
        key = (name, number, filename)
        if self.call_photo_key != key:
            self.call_photo = None
            self.call_photo_key = key
            if filename:
                def load():
                    path = Path.home() / 'Pictures' / filename
                    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
                        return None
                    picture = photo(path)
                    if picture is not None:
                        return ImageOps.fit(picture, (76, 76))

                def ready(image):
                    if self.call_photo_key == key:
                        self.call_photo = image

                self.submit(('caller', key), load, (), ready)
        r = size//2
        if self.call_photo:
            mask = Image.new('L', (size, size))
            ImageDraw.Draw(mask).ellipse((0, 0, size-1, size-1), fill=255)
            self.im.paste(self.call_photo.resize((size, size)), (x-r, 75-r), mask)
        else:
            self.d.ellipse((x-r, 75-r, x+r, 75+r), BLUE)
            initials = ''.join(word[0] for word in name.split()[:2]).upper() if has_number(self.contacts.get(name), phone_number(number)) else '?'
            self.text(x, 75, initials, size//3, INK, width=size-6)
