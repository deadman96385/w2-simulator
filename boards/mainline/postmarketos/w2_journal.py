"""Workout history, field entries and local export previews for the round dial."""
import time

import w2_records as records
from w2_activity import utc
from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_timers import duration
from w2_training import plural
from w2_training_log import describe, log_rows


def position(point):
    return f'{point[0]:.5f}, {point[1]:.5f}' if point else 'No coordinates'


def origin(data):
    return 'Simulated' if data['simulated'] else data['source'].title()


class Journal:
    def init_journal(self):
        self.sessions = []
        self.session_info = self.phone_preview = None
        self.field_marks = []
        self.mark_index = 0
        self.mark_location = ('Time only', None)
        self.mark_choices = []
        self.media_kind = 'Photo'
        self.media_names = []
        self.training_rows = []
        self.bundle_log = False
        self.bundle_mark = None
        self.bundle_track = False
        self.track_radii = self.trim_choices = (0,0)
        self.trim_counts = None
        self.journal_status = ''

    def journal_job(self, fn, args, done, error='Check file and retry'):
        if 'journal' in self.jobs:
            return
        generation = self.page_generation
        self.journal_status = ''
        def complete(result):
            if generation != self.page_generation:
                return
            if result is None:
                self.journal_status = error
                self.inbox.post('Workout', error)
            else:
                done(result)
        self.submit('journal', fn, args, complete)

    def open_sessions(self):
        self.sessions = []
        self.push('sessions')
        self.journal_job(records.catalogue, (), lambda items: setattr(self, 'sessions', items))

    def show_session(self, info):
        self.session_info = info
        self.field_marks = info[2]
        path, data = info[:2]
        self.training_rows = log_rows(data)
        self.sessions = [(p, data if p == path else d) for p, d in self.sessions]
        if self.page == 'phonewalk':
            self.back()
            if all(p != path for p, _ in self.sessions):
                self.sessions.insert(0, (path, data))
        self.push('sessioninfo')

    def draw_sessions(self, now):
        self.header('History')
        items = []
        for path, data in self.sessions:
            label = data['start'][5:10] + '  ' + data['title']
            items.append((label, lambda p=path: self.journal_job(records.details, (p,), self.show_session)))
        waiting = 'journal' in self.jobs
        self.rows(items, 'Loading…' if waiting else self.journal_status or 'No sessions')
        def preview(result):
            self.phone_preview = result
            self.push('phonewalk')
        self.row_chip(322, 206, 'Import phone file',
                  lambda: self.journal_job(records.incoming, (), preview, 'Check Incoming.json'),
                  CARD, BLUE, 48, 17)

    def draw_phonewalk(self, now):
        self.header('Phone file')
        if not self.phone_preview:
            return
        _, data, state = self.phone_preview
        self.text(200, 133, data['title'], 22, width=272)
        self.text(200, 173, data['start'][:16].replace('T', ' ')+' UTC', 16, SOFT)
        self.text(200, 209, data['sport']+' · '+duration(int(data['active_seconds'])), 20, BLUE)
        self.text(200, 250, state+' · v'+str(data['revision']), 17, GOLD, width=280)
        if state in ('New', 'Correct title'):
            self.row_chip(311, 184, 'Import', lambda: self.journal_job(
                records.accept, (self.phone_preview,), self.show_session), MINT, INK, 50)

    def draw_sessioninfo(self, now):
        self.header('Session')
        if not self.session_info:
            return
        path, data, marks, segments, _ = self.session_info
        def rename():
            self.edit('Title', data['title'], 48, lambda v: self.journal_job(
                records.rename, (path, data['revision'], v), self.show_session, 'Check title or reload'))
        editable = data['source'] == 'watch'
        self.row_chip(130, 276, data['title']+('  ›' if editable else ''), rename if editable else None,
                  CARD, BLUE, 48, 19)
        self.text(200, 176, origin(data)+' · '+data['start'][:16].replace('T', ' ')+' UTC', 16, SOFT, width=328)
        self.text(200, 205 if self.training_rows else 211, duration(int(data['active_seconds']))+' active',
                  24 if self.training_rows else 26, MINT, width=318)
        value = ('No steps' if data.get('steps') is None else
                 ('≥ ' if data['partial_steps'] else '')+str(data['steps'])+' steps')
        if data['sport'] == 'Cycle':
            wheel = data.get('wheel_metres')
            value = 'Wheel —' if wheel is None else f'Wheel {wheel/1000:.2f} km'
            value += ' · ' + str(data.get('crank_turns') if data.get('crank_turns') is not None else '—') + ' turns'
        else:
            value += ' · '+str(sum(segments))+' points'
        if self.training_rows:
            self.row_chip(248, 265, 'Training log · '+str(len(self.training_rows))+'  ›',
                          lambda: self.push('sessionlog'), CARD, BLUE, 42, 17)
        else:
            self.text(200, 247, value, 17, SOFT, width=302)
        self.chip(128, 300, 137, 'Notes · '+str(len(marks)), lambda: self.push('fieldlog'), height=49, size=17)
        self.chip(272, 300, 133, 'Export', self.preview_bundle, MINT, INK, 49, 17)

    def draw_sessionlog(self, now):
        self.header('Training log')
        count = len(self.training_rows)
        if not count:
            self.text(200, 184, 'No entries', 20, SOFT)
            return
        self.scroll_window(count, 1)
        row = self.training_rows[self.scroll]
        title, main, first, last = describe(row)
        self.text(200, 123, title+'  ·  '+str(self.scroll+1)+' of '+str(count), 18, BLUE, width=265)
        self.text(200, 164, main, 25, MINT, width=315)
        self.text(200, 206, first, 18, width=320)
        self.text(200, 238, last, 17, SOFT, width=302)
        if row.get('goal_km'):
            self.text(200, 267, f"Goal {row['goal_km']} km in "+duration(row['goal_seconds']), 16, BLUE, width=273)
        def move(step):
            self.scroll = (self.scroll+step) % count
        if count > 1:
            self.pair_chip(136, 315, 116, 'Previous', lambda: move(-1), CARD, BLUE, 46, 16)
            self.pair_chip(264, 315, 116, 'Next' if self.scroll+1 < count else 'First',
                           lambda: move(1), MINT, INK, 46, 17)
        else:
            self.row_chip(315, 167, 'Done', self.back, height=46)

    def live_journal(self):
        self.session_info = None
        self.field_marks = self.training.marks
        self.push('fieldlog')

    def draw_fieldlog(self, now):
        self.header('Field notes')
        def select(i):
            self.mark_index = i
            self.push('fieldentry')
        self.rows([(m['at'][11:16]+'  '+m['kind']+' · '+m['label'], lambda i=i: select(i))
                   for i, m in enumerate(self.field_marks)], 'No entries')
        full = len(self.field_marks) >= records.MAX_MARKS
        self.row_chip(322, 208, 'Full' if full else 'Add entry', None if full else self.start_mark,
                  MINT, INK, 49)

    def start_mark(self):
        now = time.monotonic()
        self.mark_time = utc(time.time())
        self.mark_choices = [('Time only', None)]
        if self.map_view:
            self.mark_choices.extend(self.map_view.route.places)
        if not self.session_info and 'workout' in self.gps_owners:
            sample = self.providers.read('gps', now)
            if sample.usable and sample.taken <= now < sample.expiry:
                try:
                    point = records.location(sample.value[:2])
                    self.mark_choices.insert(1, ('Simulated' if sample.quality == 'simulated' else 'GPS', point))
                except (ValueError, TypeError):
                    pass
        self.mark_location = self.mark_choices[0]
        self.push('fieldadd')

    def draw_fieldadd(self, now):
        self.header('New entry')
        self.text(200, 122, getattr(self, 'mark_time', '')[11:19]+' UTC', 17, SOFT)
        self.row_chip(169, 284, self.mark_location[0]+'  ›', lambda: self.push('fieldplace'),
                  CARD, BLUE, 50, 18)
        self.text(200, 214, position(self.mark_location[1]), 17, SOFT)
        self.row_chip(261, 231, 'Write note', lambda: self.edit(
            'Field note', '', 120, lambda value: self.add_mark('Note', value)), MINT, INK, 47)
        for i, name in enumerate(('Memo', 'Photo')):
            self.chip(139+122*i, 317, 115, name, lambda k=name: self.pick_media(k), height=46, size=17)

    def draw_fieldplace(self, now):
        def choose(place):
            self.mark_location = place
            self.back()
        self.dial_menu('Location', [('gps' if p[1] else 'clock', p[0], '', lambda v=p: choose(v))
                                    for p in self.mark_choices])

    def pick_media(self, kind):
        self.media_kind = kind
        self.media_names = []
        self.push('fieldmedia')
        self.journal_job(records.media_files, (kind,), lambda files: setattr(self, 'media_names', files))

    def draw_fieldmedia(self, now):
        self.header(self.media_kind)
        self.rows([(name, lambda n=name: self.add_mark(self.media_kind, n)) for name in self.media_names],
                  'Loading…' if 'journal' in self.jobs else 'No files up to 16 MiB')
        self.text(200, 319, 'Private link to original', 16, SOFT, width=234)

    def add_mark(self, kind, value):
        args = (self.mark_time, *self.mark_location, kind, value)
        self.journal_job(records.create_mark, args, lambda m: self.change_marks(self.field_marks+[m]))

    def change_marks(self, marks):
        def display(result):
            self.field_marks = result
            if self.session_info:
                path, data, _, segments, digest = self.session_info
                self.session_info = path, data, result, segments, digest
            else:
                self.training.marks = result
            self.go('fieldlog')
        if self.session_info:
            self.journal_job(records.update_marks, (self.session_info[0], self.field_marks, marks), display)
        else:
            display(marks)

    def draw_fieldentry(self, now):
        self.header('Entry')
        if not self.field_marks:
            return
        index = self.mark_index
        item = self.field_marks[index]
        self.text(200, 119, item['at'][:16].replace('T', ' ')+' UTC', 16, BLUE)
        self.lines(self.wrapped(item.get('text') or item.get('name', '')), 2, 150)
        self.text(200, 213, item['label'], 18, GOLD, width=300)
        self.text(200, 241, position(item['point']), 16, SOFT)
        def clear_place():
            updated = self.field_marks[:]
            updated[index] = dict(item, point=None, label='Time only')
            self.change_marks(updated)
        if item['point']:
            self.chip(136, 283, 137, 'Clear place', clear_place, height=44, size=16)
        self.chip(273 if item['point'] else 200, 283, 118, 'Remove', lambda: self.push('fieldremove'),
                  CARD, RED, 44, 16)
        if self.session_info:
            self.chip(200, 337, 166, 'Export entry', lambda: self.preview_bundle(item), MINT, INK, 42, 16)

    def draw_fieldremove(self, now):
        self.header('Remove?')
        self.text(200, 159, 'Remove this entry?', 21)
        self.text(200, 205, 'Original files are kept', 17, SOFT)
        def remove():
            self.change_marks([m for i, m in enumerate(self.field_marks) if i != self.mark_index])
        self.chip(130, 273, 123, 'Keep', self.back, height=50)
        self.chip(270, 273, 135, 'Remove', remove, RED, INK, 50, 17)

    def preview_bundle(self, mark=None):
        self.bundle_mark = mark
        self.bundle_log = False
        self.bundle_track = False
        self.track_radii = self.trim_choices = (0,0)
        self.trim_counts = None
        self.push('sessionexport')

    def trim_track(self):
        # Entering privacy settings withdraws the previous permission. Back
        # without preview must never share the full track by accident.
        self.bundle_track = False
        self.trim_choices = self.track_radii
        self.trim_counts = None
        self.journal_status = ''
        self.push('sessiontrim')

    def draw_sessiontrim(self, now):
        self.header('Trim GPX')
        if not self.session_info or not self.session_info[3]:
            self.text(200, 182, 'No saved track', 21, SOFT)
            return
        busy = 'journal' in self.jobs
        def cycle(i):
            radii = list(self.trim_choices)
            values = records.RADII
            radii[i] = values[(values.index(radii[i])+1)%len(values)]
            self.trim_choices = tuple(radii)
            self.journal_status = ''
        self.text(200, 122, 'Hide fixes within each radius', 17, width=281)
        for i, title in enumerate(('Start','End')):
            metres = self.trim_choices[i]
            caption = str(metres)+' m' if metres else 'Off'
            self.row_chip(168+54*i, 238, title+' · '+caption+'  ›',
                          None if busy else lambda i=i: cycle(i), CARD, BLUE, 47, 18)
        self.text(200, 270, self.journal_status or ('Also hides return visits' if any(self.trim_choices)
                  else 'All points visible'), 17, GOLD, width=300)
        def preview():
            def accept(counts):
                if not counts:
                    self.journal_status = 'All points hidden'
                    return
                self.track_radii = self.trim_choices
                self.trim_counts = counts
                self.bundle_track = True
                self.back()
            self.journal_job(records.preview_track, (self.session_info,self.trim_choices),
                             accept, 'Track unavailable')
        self.row_chip(322, 204, 'Checking…' if busy else 'Preview GPX',
                      None if busy else preview, MINT, INK, 49, 18)

    def draw_sessionexport(self, now):
        self.header('Local copy')
        if not self.session_info:
            return
        _, data, _, segments, _ = self.session_info
        item = self.bundle_mark
        self.text(200, 123, 'CSV · '+data['title'], 19, width=265)
        self.text(200, 158, 'Time, source and totals', 17, SOFT)
        if item:
            self.text(200, 192, item.get('name') or '1 note', 18, BLUE, width=319)
            self.text(200, 224, position(item['point']) if item['point'] else 'No entry pin', 17, GOLD)
            self.text(200, 254, item.get('warning', 'Note text included'), 17, GOLD)
            if item['kind'] != 'Note':
                self.text(200, 279, 'May include location', 16, GOLD)
        else:
            if segments:
                def toggle():
                    if self.bundle_track:
                        self.bundle_track = False
                    elif any(self.track_radii):
                        self.trim_track()
                    else:
                        self.bundle_track = True
                radius = 'Trim ends' if not any(self.track_radii) else 'Trim · %d / %d m' % self.track_radii
                busy = 'journal' in self.jobs
                self.row_chip(193, 255, radius+'  ›', None if busy else self.trim_track, CARD, BLUE, 39, 17)
                label = ('Trimmed' if any(self.track_radii) else 'Full') if self.bundle_track else 'Off'
                self.row_chip(238, 255, 'GPX · '+label, None if busy else toggle,
                              CARD, GOLD if self.bundle_track else BLUE, 43, 18)
                if self.bundle_track and self.trim_counts:
                    segments = self.trim_counts
            else:
                self.text(200, 194, 'No notes, audio or photos', 17, BLUE)
            if not segments and self.training_rows:
                def toggle_log():
                    self.bundle_log = not self.bundle_log
                self.row_chip(236, 277, 'Training CSV · '+(plural(len(self.training_rows), 'row') if self.bundle_log else 'Off'),
                              toggle_log, CARD, GOLD if self.bundle_log else BLUE, 45, 17)
            label = (plural(sum(segments), 'point')+' · '+plural(len(segments), 'segment')
                     if self.bundle_track else 'No location')
            self.text(200, 277 if segments or self.training_rows else 239, label, 17, GOLD if self.bundle_track else SOFT)
        def write():
            def success(name):
                self.back()
                self.inbox.post('Workout', 'In Documents/Exports', name)
            self.journal_job(records.export, (self.session_info, self.bundle_track, item and item['id'],
                             self.bundle_log, self.track_radii if self.bundle_track else (0,0)),
                             success, 'Changed or unavailable')
        self.row_chip(324, 196, 'Saving…' if 'journal' in self.jobs else 'Save copy', write, MINT, INK, 47)

