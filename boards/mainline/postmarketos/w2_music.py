"""On-watch music queue, favorites, named playlists and playback transitions."""
from pathlib import Path

from w2_art import BLUE, INK, PINK, SOFT, face
from w2_services import file_stamp
from w2_remote import PhoneMusic
from w2_text import measured_lines

REPEAT = ('Off', 'All', 'One')
LIST_LIMIT = 24
TRACK_LIMIT = 512


def song_names(values):
    """Saved names are references only. The library scan supplies the paths."""
    if not isinstance(values, list):
        return []
    return list(dict.fromkeys(v for v in values if isinstance(v, str)
                             and 0 < len(v) <= 255 and Path(v).name == v and v.isprintable()
                             and v.lower().endswith(('.wav', '.mp3'))))[:TRACK_LIMIT]


class MusicLibrary(PhoneMusic):
    def init_music(self):
        self.init_remote()
        o = self.opts
        for key in ('music_queue', 'music_stars'):
            o[key] = song_names(o[key])
        if o['music_repeat'] not in REPEAT:
            o['music_repeat'] = 'Off'
        clean = {}
        for title, entries in o['music_lists'].items():
            if (title.strip() and title.isprintable() and len(title) <= 24
                    and isinstance(entries, list) and len(clean) < LIST_LIMIT):
                clean[title] = song_names(entries)
        o['music_lists'] = clean
        self.collection = 'all'
        self.playlist_name = self.song_name = ''

    def follow_music(self, old):
        # Keep the original deadline, even if a skip replaced the process.
        if old and self.sleep_source and self.sleep_source.page == 'music' and self.sleep_source.token is old:
            self.sleep_source = self.source() if self.player.job else None
            if not self.sleep_source:
                self.sleep_at = None

    def poll_music(self, now):
        p = self.player
        old = p.job
        paused = p.paused
        if not p.poll():
            return False
        expired = (self.sleep_source and self.sleep_source.token is old and self.sleep_at is not None
                   and now + self.slept >= self.sleep_at)
        if (p.tracks and not p.error and not expired and not self.opts['private_audio']
                and not paused and not self.ringing and not self.media_busy()
                and p.advance(self.opts['music_repeat'])):
            self.opts['music_last'] = p.current
            p.toggle()
        self.follow_music(old)
        return True

    def collection_names(self):
        if self.collection == 'list':
            return self.opts['music_lists'].get(self.playlist_name, [])
        if self.collection == 'stars':
            return self.opts['music_stars']
        if self.collection == 'queue' and self.opts['music_queue']:
            return self.opts['music_queue']
        return list(self.player.library)

    def show_collection(self, kind, title=''):
        self.collection, self.playlist_name = kind, title
        self.push('musiccollection')

    def visit_song(self, name, queue=False):
        if queue:
            self.collection = 'queue'
        self.song_name = name
        self.push('musicsong')

    def play_collection(self, chosen=None):
        if not self.may_play('music') or self.ringing:
            return
        p = self.player
        names = self.collection_names()
        ready = [n for n in names if n in p.library]
        if chosen is None:
            chosen = next((n for n in ready if file_stamp(p.library[n])), None)
        if chosen not in ready or not file_stamp(p.library[chosen]):
            self.inbox.post('Music', 'Rescan the library')
            return
        order = [] if self.collection == 'all' else ready
        if self.collection == 'queue' and not self.opts['music_queue']:
            order = []
        old = p.job
        p.stop()
        self.opts.update(music_queue=order, music_last=chosen)
        p.arrange(order, chosen)
        self.go('music')
        if p.current == chosen:
            if old:
                p.toggle()
                self.follow_music(old)
            else:
                self.music_control()

    def toggle_star(self):
        names = self.opts['music_stars']
        if self.song_name in names:
            names.remove(self.song_name)
            if self.collection == 'stars':
                self.back()
        elif len(names) < TRACK_LIMIT:
            names.append(self.song_name)
        else:
            self.inbox.post('Music', 'Favorites full')

    def queue_next(self):
        p = self.player
        order = [path.name for path in p.tracks if path.name != self.song_name]
        if len(order) >= TRACK_LIMIT:
            self.inbox.post('Music', 'Queue full')
            return
        if self.song_name not in p.library or self.song_name == p.current:
            return
        order.insert(order.index(p.current)+1 if p.current else 0, self.song_name)
        self.opts['music_queue'] = order
        p.arrange(order, p.current)
        self.inbox.post('Music', 'Next in queue', Path(self.song_name).stem)

    def change_order(self, move):
        names = list(self.collection_names())
        if self.song_name not in names:
            return
        pos = names.index(self.song_name)
        names.pop(pos)
        if move:
            names.insert(max(0, pos+move), self.song_name)
        if self.collection == 'list':
            self.opts['music_lists'][self.playlist_name] = names
        elif self.collection == 'queue':
            if not names or len(names) > TRACK_LIMIT:
                self.inbox.post('Music', 'Keep 1–512 songs')
                return
            p = self.player
            self.opts['music_queue'] = names
            p.arrange(names, p.current)
            self.opts['music_last'] = p.current
        self.back()
        if move:
            self.scroll = max(0, names.index(self.song_name)-1)

    def name_music_list(self, entries, rename=False):
        lists = self.opts['music_lists']
        if not rename and len(lists) >= LIST_LIMIT:
            self.inbox.post('Music', '24 playlists saved')
            return
        if len(entries) > TRACK_LIMIT:
            self.inbox.post('Music', '512 songs per list')
            return
        old = self.playlist_name if rename else ''
        def save(value):
            title = ' '.join(value.split())
            if rename and old == title:
                return
            if not title or not title.isprintable() or len(title) > 24 or title in lists:
                self.inbox.post('Music', 'Choose a new name')
                return
            if rename:
                lists.pop(old)
                self.playlist_name = title
            lists[title] = list(entries)
            if self.page == 'musicadd':
                self.back()
            self.inbox.post('Music', 'Playlist saved', title)
        self.edit('Playlist', old, 24, save)

    def add_to_list(self, title):
        entries = self.opts['music_lists'][title]
        if self.song_name in entries:
            self.inbox.post('Music', 'Already on list')
        elif len(entries) >= TRACK_LIMIT:
            self.inbox.post('Music', 'Playlist full')
        else:
            entries.append(self.song_name)
            self.back()
            self.inbox.post('Music', 'Added to '+title)

    def song_items(self, names, queue=False):
        result = []
        for name in names:
            if name not in self.player.library:
                value = 'Missing'
            elif name == self.player.current:
                value = 'Paused' if self.player.paused else 'Playing' if self.player.job else 'Selected'
            else:
                value = '★' if name in self.opts['music_stars'] else '›'
            result.append(('music', name, value, lambda n=name: self.visit_song(n, queue)))
        return result

    def draw_musicqueue(self, now):
        def cycle():
            self.opts['music_repeat'] = REPEAT[(REPEAT.index(self.opts['music_repeat'])+1) % len(REPEAT)]
        names = self.opts['music_queue'] or list(self.player.library)
        items = [('grid', 'Library', '›', lambda: self.push('musiclibrary')),
                 ('clock', 'Repeat', self.opts['music_repeat'], cycle)]
        self.dial_menu('Queue', items+self.song_items(names, True), action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE,
                  (lambda: self.name_music_list(names)) if names else None, 23)

    def draw_musiclibrary(self, now):
        def rescan():
            self.refresh_music()
            self.inbox.post('Music', f'{len(self.player.library)} songs found')
        def restore():
            self.opts['music_queue'] = []
            self.refresh_music()
            self.go('music')
        items = [
            ('music', 'All songs', str(len(self.player.library)), lambda: self.show_collection('all')),
            ('heart', 'Favorites', str(len(self.opts['music_stars'])), lambda: self.show_collection('stars')),
            ('notes', 'Playlists', str(len(self.opts['music_lists'])), lambda: self.push('musiclists')),
            ('grid', 'Rescan', '›', rescan)]
        if self.opts['music_queue']:
            items.append(('back', 'Reset queue', 'All songs', restore))
        phone = self.registry.supports('bluetooth')
        self.dial_menu('Library', items, action=phone)
        if phone:
            self.icon(self.panel.action_x, 75, 'phone', BLUE, lambda: self.push('musicphone'), 23)

    def draw_musiclists(self, now):
        self.dial_menu('Playlists', [
            ('notes', title, str(len(songs)), lambda t=title: self.show_collection('list', t))
            for title, songs in self.opts['music_lists'].items()])
        if not self.opts['music_lists']:
            self.text(200, 167, 'No playlists', 21)
            self.text(200, 209, 'Save a queue or add a song', 16, SOFT)

    def draw_musicadd(self, now):
        self.dial_menu('Add to list', [('notes', 'New playlist', '+', lambda: self.name_music_list([self.song_name]))] + [
            ('notes', title, '✓' if self.song_name in entries else '+', lambda t=title: self.add_to_list(t))
            for title, entries in self.opts['music_lists'].items()])

    def draw_musiccollection(self, now):
        name = {'all': 'All songs', 'stars': 'Favorites', 'list': self.playlist_name}.get(self.collection, 'Queue')
        names = self.collection_names()
        items = [('music', 'Play all', str(len(names)), self.play_collection if names else None)]
        if self.collection == 'list':
            items.append(('sliders', 'Manage list', '›', lambda: self.push('musicmanage')))
        self.dial_menu(name, items+self.song_items(names))
        if not names:
            self.text(200, 247, 'Choose a song in Library', 17, SOFT, width=285)

    def draw_musicmanage(self, now):
        self.dial_menu('Playlist', [
            ('notes', 'Rename', '›', lambda: self.name_music_list(self.collection_names(), True)),
            ('close', 'Delete playlist', '›', lambda: self.push('musicdelete'))])

    def draw_musicdelete(self, now):
        def delete():
            self.opts['music_lists'].pop(self.playlist_name, None)
            self.go('musiclists')
        self.header('Delete list?')
        self.text(200, 141, self.playlist_name, 21, width=282)
        self.text(200, 183, 'Song files stay in Music', 16, SOFT)
        self.row_chip(241, 188, 'Delete list', delete, PINK, INK)
        self.chip(200, 308, 144, 'Keep', self.back)

    def draw_musicsong(self, now):
        names = self.collection_names()
        name = self.song_name
        present = name in self.player.library
        star = name in self.opts['music_stars']
        items = [('music', 'Play from here' if present else 'Missing', '›' if present else '',
                  (lambda: self.play_collection(name)) if present else None),
                 ('heart', 'Favorite', 'On' if star else 'Off', self.toggle_star if star or present else None),
                 ('clock', 'Play next', '›', self.queue_next if present and name != self.player.current else None),
                 ('notes', 'Add to playlist', '›', (lambda: self.push('musicadd')) if present else None)]
        if self.collection in ('queue', 'list') and name in names:
            i = names.index(name)
            items.extend([('back', 'Move earlier', '↑', (lambda: self.change_order(-1)) if i else None),
                          ('back', 'Move later', '↓', (lambda: self.change_order(1)) if i+1 < len(names) else None),
                          ('close', 'Remove', '›', lambda: self.change_order(0))])
        self.dial_menu(Path(name).stem or 'Song', items, action=True)
        self.icon(self.panel.action_x, 75, 'info', BLUE, lambda: self.push('musicinfo'), 23)

    def draw_musicinfo(self, now):
        self.header('Song file')
        path = self.player.library.get(self.song_name)
        stamp = file_stamp(path)
        size = 21 if self.opts['large'] else 18
        lines = list(measured_lines(self.song_name, 360 if self.panel.square else 272,
                                    face(size).getlength))
        self.scroll_window(len(lines), 5)
        for i, (_, text) in enumerate(lines[self.scroll:self.scroll+5]):
            self.text(200, 124+29*i, text, size)
        self.text(200, 286, f'{stamp[2]:,} bytes' if stamp else 'File unavailable', 17, SOFT)
        if self.max_scroll:
            self.chip(200, 342, 142, 'More' if self.scroll < self.max_scroll else 'Top', self.more_rows, height=44)
