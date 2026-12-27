"""Wrist-sized frontends for local files, calcurse, ALSA and MPD."""

from pathlib import Path
import datetime as dt
import json
import tempfile
import uuid
import shutil
import signal
import subprocess
import time
from PIL import Image, ImageOps
from w2_services import durable_home, file_stamp
from w2_apps import App
from w2_clock import calendar_span, Occurrence
from w2_art import INK, CARD, SOFT, MINT, BLUE, PINK, RED, GOLD, dial, glyph
from w2_device import audio_route, command, Receiver
from w2_radio import RadioPages
from w2_documents import DocumentPages
from w2_crop import MAX_PIXELS
from w2_memos import MemoTools, metadata, read_sheet
from w2_capture import MemoCapture
from w2_space_pages import SpacePages

SCROLLABLE = {
    'space', 'spacecopies',
    'calendar',
    'openings',
    'contactphotos',
    'reader',
    'recentdocs',
    'calchistory',
    'guidecontents',
    'podqueue',
    'podchapters',
    'recordings',
    'memoinfo',
    'memomarks',
    'routes',
    'routepoints',
    'sportlog',
    'triplist',
    'triplibrary',
    'tripview',
    'newphrase',
    'sessions',
    'fieldlog',
    'updates',
    'updatefiles',
    'updatesource',
    'updateinfo',
    'fieldplace',
    'fieldentry',
    'fieldmedia',
    'wifi',
    'bluetooth',
    'sensors',
    'evdev',
    'storage',
    'idle',
    'usb',
    'agenda',
    'monthday',
    'item_detail',
    'disk',
    'devices',
    'mediafiles',
    'steps',
    'dayoptions',
    'daydetail',
    'services',
}


def files(folder, types):
    if folder in ('Pictures', 'Recordings') and (Path.home() / folder).is_symlink():
        return []
    return sorted(
        p
        for p in (Path.home() / folder).glob('*')
        if p.is_file() and not p.is_symlink() and p.suffix.lower() in types
    )


def photo(path, size=(286, 182)):
    if not file_stamp(path):
        return None
    with Image.open(path) as im:
        if im.width * im.height > MAX_PIXELS:
            return None
        im.thumbnail(size)
        return ImageOps.exif_transpose(im).convert('RGB')


def agenda():
    return calendar_span(dt.date.today(), 14)


def disk_tree(node):
    """Convert ncdu's JSON export once. Never turn its labels into paths."""
    directory = isinstance(node, list)
    meta = node[0] if directory else node
    children = [disk_tree(item) for item in node[1:]] if directory else None
    size = meta.get('dsize', 0)
    if directory:
        children.sort(key=lambda child: (-child[1], child[0].casefold()))
        size += sum(child[1] for child in children)
    return meta['name'], size, children


def scan_disk():
    ok, raw = command('ncdu', '-0', '-r', '-x', '-o', '-', str(Path.home()),
                      timeout=20, limit=4 * 1024 * 1024)
    if ok:
        return disk_tree(json.loads(raw)[3])


def format_size(size):
    for unit in ('B', 'KiB', 'MiB', 'GiB'):
        if size < 1024 or unit == 'GiB':
            return f'{size:.0f} {unit}' if size >= 10 or not size else f'{size:.1f} {unit}'
        size /= 1024


def add_event(day, title, start=None, minutes=30):
    title = ' '.join(title.split()).replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,')
    dates = [day.strftime('DTSTART;VALUE=DATE:%Y%m%d')]
    if start is not None:
        begin = dt.datetime.combine(day, start)
        end = begin + dt.timedelta(minutes=minutes)
        dates = [begin.strftime('DTSTART:%Y%m%dT%H%M%S'), end.strftime('DTEND:%Y%m%dT%H%M%S')]
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//W2//Agenda//EN',
        'BEGIN:VEVENT',
        f'UID:{uuid.uuid4()}@w2',
        dt.datetime.now(dt.timezone.utc).strftime('DTSTAMP:%Y%m%dT%H%M%SZ'),
        *dates,
        'SUMMARY:' + title,
        'END:VEVENT',
        'END:VCALENDAR',
        '',
    ]
    with tempfile.NamedTemporaryFile(suffix='.ics') as ics:
        ics.write('\r\n'.join(lines).encode())
        ics.flush()
        return command('calcurse', '-q', '-i', ics.name, stdin='')[0]


def mpd_action(mode):
    path = '/run/w2/mpd.sock'

    def mpc(*args):
        return command('mpc', '-h', path, *args, timeout=30 if 'update' in args else 5)

    if mode == 'start':
        if not mpc('status')[0]:
            audio_route()
            # A cold ARM start loads codecs from SquashFS. Keep the longer
            # timeout off the UI thread and limited to the explicit Load action.
            ok, out = command('mpd', '/etc/w2/mpd.conf', timeout=60)
            if not ok:
                return False, out
        ok, out = mpc('update', '--wait')
        if not ok:
            return False, out
        # This MPD rejects an empty base URI. Use the server's indexed
        # relative paths, preserving spaces and keeping argv batches small.
        ok, library = command('mpc', '-h', path, 'listall', limit=None, timeout=30)
        if not ok:
            return False, library
        tracks = library.splitlines()
        ok, out = mpc('clear')
        if not ok:
            return False, out
        for i in range(0, len(tracks), 64):
            ok, out = mpc('add', '--', *tracks[i:i+64])
            if not ok:
                return False, out
    elif mode != 'status':
        ok, out = mpc(mode)
        if not ok:
            return False, out
    return mpc('status')


class Extras(SpacePages, MemoTools, RadioPages, DocumentPages):
    def setup_extras(self):
        self.setup_space()
        self.track = None
        self.recordings = []
        self.memo_titles = {}
        self.recording = False
        self.memo_requested = False
        self.live_marks = False
        self.take = None
        self.record_start = 0
        self.audio_status = ''
        self.next_space = 0
        self.low_space_stop = False
        self.reset_sheet()
        self.images = []
        self.frame_index = 0
        self.picture = None
        self.pdf = []
        self.events = []
        self.disk_stack = []
        self.disk_node = None
        self.item_detail = ''
        self.event_day = dt.date.today()
        self.event_start = None
        self.event_minutes = 30
        self.mpd_status = ''
        self.mpd_playing = False
        self.next_track = 0
        self.radio = Receiver()
        self.setup_radio()

    def read_agenda(self):
        self.agenda_checked = time.monotonic()+60
        self.submit('calendar', agenda, (), lambda events: setattr(self, 'events', events))

    def enter_extra(self, page):
        self.space_enter(page)
        if page == 'disk' and self.disk_node is None:
            self.rescan_disk()
        if page in ('calendar', 'agenda'):
            self.read_agenda()
        if page == 'reader':
            self.refresh_documents()
        if page == 'podcasts':
            self.open_podcasts()
        if page == 'gallery':
            self.open_gallery()
        if page in ('recorder', 'recordings'):
            self.recordings = files('Recordings', {'.wav'})[::-1]
            if page == 'recordings':
                self.memo_titles = {p: read_sheet(p)[0] for p in self.recordings}
            if not self.take and 'memo' not in self.jobs:
                if self.track not in self.recordings:
                    self.track = self.recordings[0] if self.recordings else None
                self.reset_sheet()
        if page == 'night' and not self.docked:
            self.docked = self.charging
            self.brightness(min(12, self.level))
        if page == 'mpd':
            self.mpd('status')
        if page == 'idle':
            self.data['idle'] = [
                (p.parent / 'name').read_text().strip() + '  ·  ' + p.read_text().strip()
                for p in Path('/sys/devices/system/cpu/cpu0/cpuidle').glob('state*/usage')
            ]

    def extras_tick(self, now):
        was_pausing = self.memo_pausing
        if self.take and self.take.poll() is not None:
            failed = self.take.returncode not in (0, -signal.SIGINT) and not self.stopping
            if self.recording:
                try:
                    playable = self.track.is_file() and not self.track.is_symlink() and self.track.stat().st_size > 44
                except OSError:
                    playable = False
                if not playable or isinstance(self.take, MemoCapture) and not self.take.saved:
                    self.audio_status = 'Recording failed'
                    self.track = None
                else:
                    self.audio_status = 'Saved' if durable_home() else 'Saved in RAM'
                    if self.low_space_stop:
                        self.audio_status = 'Low space · partial take'
                    elif failed:
                        self.audio_status = 'Interrupted · check take'
                    if self.marks:
                        self.save_sheet(self.memo_label)
                self.recordings = files('Recordings', {'.wav'})[::-1]
            else:
                self.audio_status = 'Playback failed' if failed else ''
            self.recording = False
            self.take = None
            self.reset_sheet()
            self.finish_interruption()
            self.dirty = True
        elif was_pausing and self.memo_paused:
            self.dirty = True
            if self.marks:
                self.save_sheet(self.memo_label)
        if self.recording:
            self.monitor_space(now)
        if self.mpd_playing and now >= self.next_track:
            self.mpd('status')
        if self.radio.fd is not None and 'radio' not in self.jobs:
            if self.radio.output and not self.radio.output.running():
                self.fm_stop()
                self.inbox.post('FM', 'Audio stopped')
            elif self.page == 'fm' and not self.dimmed:
                try:
                    old = self.radio.ps.copy()
                    self.radio.rds()
                    self.dirty |= old != self.radio.ps
                except OSError:
                    self.fm_stop()
        self.companion_tick()

    def app_named(self, name):
        if name == 'GPSD' and not self.gps_enabled:
            self.push('gps')
            return
        tool = next((app for app in self.apps if app.name == name), None)
        if tool:
            self.open_entry(tool)
        else:
            self.inbox.post('Tools', name + ' unavailable')

    def read_item(self, text):
        self.item_detail = text
        self.push('item_detail')

    def draw_item_detail(self, now):
        self.header('Details')
        self.lines(self.wrapped(self.item_detail), 6, 133)
        self.chip(200, 335, 130, 'Done', self.back, height=46)

    def draw_agenda(self, now):
        self.header('Agenda', action=True)
        self.icon(self.panel.action_x, 75, 'clock', BLUE, lambda: self.push('today'), 23)
        self.text(200, 112, 'NEXT 14 DAYS  ·  CALCURSE', 14, MINT)
        events = self.events or []
        self.scroll_window(len(events), 3)
        for i, s in enumerate(events[self.scroll : self.scroll + 3]):
            y = 148 + i * 47
            if isinstance(s, Occurrence):
                stamp = s.when.strftime('%a %d') if not s.end else s.when.strftime('%a %H:%M')
                x = self.panel.row_inset(51)
                box = (x, y-21, 400-x, y+21)
                self.d.rounded_rectangle(box, 19, CARD)
                self.text(x+14, y, stamp, 15, MINT if s.end else BLUE, anchor='lm')
                self.text(x+114, y, s.title, 17, width=274-2*x, anchor='lm')
                self.button(box, lambda item=s: self.show_event(item))
            elif s.endswith(':'):
                self.text(200, y, s, 19, BLUE, width=280)
            else:
                date = next((row for row in reversed(events[:self.scroll+i]) if row.endswith(':')), '')
                self.chip(200, y, 288, s.removeprefix('* '), lambda t=date + '\n' + s: self.read_item(t.strip()),
                          height=44, size=19)
        if not events:
            msg = (
                'Loading…'
                if 'calendar' in self.jobs
                else 'No upcoming events' if self.events == [] else 'Calendar unavailable'
            )
            self.text(200, 193, msg, 20, SOFT)
        self.pair_chip(135, 296, 116, 'Month', lambda: self.push('month'), height=52)

        self.pair_chip(265, 296, 116, '+ Event', self.new_entry, MINT, INK, height=52)
        if self.registry.supports('x11'):
            self.chip(200, 349, 164, 'Calcurse X11', lambda: self.app_named('Calcurse'), height=40, size=15)

    def draw_month(self, now):
        self.draw_calendar(now)

    def refresh_documents(self):
        formats = {'.txt'}
        if self.registry.supports('x11'):
            formats.update(('.pdf', '.epub', '.cbz'))
        self.pdf = files('Documents', formats)

    def remember_document(self, path):
        recent = self.opts['recent_documents']
        self.opts['recent_documents'] = [path.name] + [s for s in recent if isinstance(s, str) and s != path.name][:7]

    def open_document(self, path):
        if not path.is_file() or path.is_symlink():
            self.refresh_documents()
            self.inbox.post('Reader', 'File unavailable')
        elif path.suffix.lower() == '.txt':
            self.open_guide(path)
        elif self.registry.supports('x11'):
            self.open_mupdf(path)

    def draw_recentdocs(self, now):
        # Resolve only entries still visible in the current document library.
        by_name = {p.name: p for p in self.pdf}
        paths = [by_name[n] for n in self.opts['recent_documents'] if isinstance(n, str) and n in by_name]
        def clear():
            self.opts['recent_documents'] = []
            self.back()
        items = [('notes', p.name, '›', lambda f=p: self.open_document(f)) for p in paths]
        if self.opts['recent_documents']:
            items.append(('back', 'Clear recent list', '', clear))
        self.dial_menu('Recent', items)

    def draw_reader(self, now):
        recent = bool(self.opts['recent_documents'])
        self.header('Documents', action=recent)
        if recent:
            self.icon(self.panel.action_x, 75, 'clock', BLUE, lambda: self.push('recentdocs'), 22)
        if not self.pdf:
            glyph(self.im, 200, 149, 'notes', BLUE, 52)
            self.text(200, 205, '~/Documents', 23)
            formats = 'TXT, PDF, EPUB or CBZ' if self.registry.supports('x11') else 'UTF-8 TXT · up to 128 KiB'
            self.text(200, 240, formats, 18, SOFT)
            self.row_chip(299, 168, 'Refresh', self.refresh_documents)
            return
        self.rows([(p.name, lambda f=p: self.open_document(f)) for p in self.pdf])



    def viewer(self, name):
        if self.images:
            size = f'{self.native.width}x{self.native.height}+0+0'
            arg = ['-g', size, '--scale-down' if name == 'feh' else '-b']
            self.open_entry(App(name, 'photo', [name, *arg, str(self.images[self.frame_index])]))



    def memo(self, record):
        if self.take:
            self.stopping = True
            self.take.send_signal(signal.SIGINT)
            return
        if record:
            if self.audio_pending():
                self.inbox.post('Recorder', 'Audio busy')
                return
            source = self.source()
            if source:
                self.interrupt_playback(source)
                return
        elif not self.may_play('recorder'):
            return
        self.begin_memo(record)

    def begin_memo(self, record):
        path = self.track
        if record:
            path = (
                Path.home()
                / 'Recordings'
                / (time.strftime('%Y%m%d-%H%M%S') + f'-{time.time_ns()%10000:04}.wav')
            )
            if path.exists() or path.is_symlink() or path.parent.is_symlink():
                self.audio_status = 'Check recording folder'
                self.finish_interruption()
                return
        if not path:
            return

        generation = self.page_generation
        self.memo_requested = True
        def prepare():
            if path.parent.is_symlink() or path.is_symlink():
                raise OSError('Invalid recording path')
            if record:
                path.parent.mkdir(mode=0o700, exist_ok=True)
                if shutil.disk_usage(path.parent).free < 12 * 1024 * 1024:
                    return 'low-space'
            audio_route(record=record)
            return 'ready'

        def ready(status):
            # Mixer setup can finish after an alarm, cancellation or Home.
            # The microphone stays closed until this request is still current.
            current = self.memo_requested and self.page_generation == generation and not self.ringing
            self.memo_requested = False
            if not current or self.dimmed or (not record and self.opts['private_audio']):
                self.audio_status = 'Cancelled'
                self.finish_interruption()
                return
            if status == 'low-space':
                self.audio_status = 'Low space · need 12 MiB'
                self.finish_interruption()
                return
            try:
                if status != 'ready' or path.is_symlink() or path.parent.is_symlink():
                    raise OSError('Unavailable')
                if not record and (not self.memo_version or file_stamp(path) != self.memo_version):
                    raise OSError('Recording changed')
                proc = MemoCapture(path) if record else subprocess.Popen(
                    ['aplay', '-q', '-D', 'plughw:0,0', str(path)], stdin=subprocess.DEVNULL, umask=0o077)
                self.track = path
                self.stopping = False
                self.take = proc
                self.recording = record
                self.record_start = time.monotonic()
                self.audio_status = ''
                self.low_space_stop = False
                self.next_space = self.record_start + 2
                if record:
                    self.memo_version = None
                    self.live_marks = False
                    self.memo_label, self.marks, self.memo_length = '', [], None
            except OSError:
                self.audio_status = 'Check audio or free space'
                self.finish_interruption()

        self.submit('memo', prepare, (), ready)

    def delete_take(self):
        if not self.take and not {'memo', 'memo-export'} & self.jobs.keys() and self.track and self.track.parent == Path.home() / 'Recordings':
            try:
                if not self.memo_version or file_stamp(self.track) != self.memo_version:
                    raise OSError('Recording changed')
                self.track.unlink()
                metadata(self.track).unlink(missing_ok=True)
                self.track = None
                self.reset_sheet()
                self.audio_status = 'Deleted'
            except OSError:
                self.audio_status = 'Could not delete'
        self.back()
        if self.page == 'memoinfo' and not self.track:
            self.back()

    def draw_delete_memo(self, now):
        self.header('Delete memo?')
        self.text(200, 132, self.memo_label or (self.track.name if self.track else ''), 18, SOFT, width=286)
        self.text(200, 162, f'{len(self.marks)} markers · cannot undo', 15, SOFT)
        self.row_chip(216, 198, 'Delete', self.delete_take, PINK, INK)
        self.chip(200, 293, 156, 'Keep', self.back)

    def draw_recorder(self, now):
        self.header('Paused' if self.memo_paused else self.memo_title if self.recording else 'Recorder', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('audiocenter'), 22)
        if self.take:
            seconds = int(self.memo_elapsed(now))
            dial(self.d, seconds / 300, self.action_accent, square=self.panel.square)
            if self.recording:
                self.memo_center(now)
                active = not self.stopping and not self.memo_pausing
                self.chip(117 if self.panel.square else 151, 230, 202 if self.panel.square else 144,
                          'Mark  ·  ' + str(len(self.marks)),
                          self.mark_memo if len(self.marks) < 64 and active and not self.memo_paused else None,
                          self.action_accent, INK, 42, 17)
                self.chip(305 if self.panel.square else 280, 230, 158 if self.panel.square else 102,
                          'Wait…' if self.memo_pausing else 'Resume' if self.memo_paused else 'Pause',
                          self.pause_capture if active else None, CARD, BLUE, 42, 17)
            else:
                self.text(200, 125, 'Playing', 21, self.action_accent)
                self.text(200, 174, f'{seconds//60:02}:{seconds%60:02}', 49)
            self.chip(200, 287, 174, 'Stopping…' if self.stopping else 'Stop',
                      None if self.stopping else lambda: self.memo(False), RED, INK)
            if self.resume_source:
                self.chip(200, 343, 170, 'Cancel resume', lambda: setattr(self, 'resume_source', None),
                          CARD, MINT, 40, 15)
            return
        if 'memo' in self.jobs:
            self.text(200, 149, 'Starting…' if self.memo_requested else 'Cancelling…', 20, SOFT)
            self.row_chip(235, 180, 'Cancel', (lambda: setattr(self, 'memo_requested', False))
                          if self.memo_requested else None)
            return
        self.text(200, 125, self.audio_status or '16 kHz  ·  5 min max', 16, SOFT)
        self.chip(
            200,
            182,
            208,
            '●  Record',
            lambda: self.memo(True),
            self.action_accent,
            INK,
            66,
            22,
        )
        if self.track:
            self.text(200, 238, (self.memo_label or self.track.stem) + '  ›', 16, BLUE, width=276)
            if 'memo' not in self.jobs:
                self.button((65, 216, 335, 256), lambda: self.push('memoinfo'))
            self.pair_chip(135, 285, 116, 'Play', lambda: self.memo(False))
            self.pair_chip(265, 285, 116, 'Delete', lambda: self.push('delete_memo'), CARD, PINK)
        self.chip(200, 342, 166, 'Recordings', lambda: self.push('recordings'), CARD, BLUE, 44)

    def draw_recordings(self, now):
        def select(p):
            self.track = p
            self.audio_status = ''
            self.back()

        self.header('Recordings')
        self.rows([(self.memo_titles.get(p) or p.stem, lambda f=p: select(f)) for p in self.recordings], 'No voice memos')

    def mpd(self, mode, after=None):
        if 'mpd' in self.jobs:
            return
        if mode not in ('status', 'stop', 'pause') and not self.may_play('mpd'):
            return
        self.next_track = time.monotonic() + 5

        def done(result):
            old = self.mpd_status.splitlines()[:1]
            ok, txt = result or (False, '')
            self.mpd_status = txt if ok else ('Check MPD · retry' if self.mpd_playing else 'Start the local library')
            if not ok and mode != 'status':
                self.inbox.post('MPD', 'Library unavailable', txt or 'Check audio and library')
            if ok:
                self.mpd_playing = '[playing]' in txt or '[paused]' in txt
                if self.mpd_playing and self.mpd_session is None:
                    self.mpd_session = object()
                elif not self.mpd_playing:
                    self.mpd_session = None
            if after:
                after(ok and '[paused]' in txt)
            if ok and self.mpd_playing and self.page != 'mpd' and old != txt.splitlines()[:1]:
                self.inbox.post('MPD', 'Now playing', txt.splitlines()[0])

        self.submit('mpd', mpd_action, (mode,), done)

    def draw_mpd(self, now):
        self.header('MPD', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('audiocenter'), 22)
        lines = self.mpd_status.splitlines()
        if lines and lines[0].startswith('volume:'):
            # mpc flattens every playback option into one 80-column row.
            volume = lines[0].split('repeat:', 1)[0].split(':', 1)[1].strip()
            lines = ['Playback stopped', 'Volume  ' + volume]
        if 'mpd' in self.jobs and not self.mpd_playing:
            lines = ['Reading library…']
        self.text(200, 134, lines[0] if lines else 'Reading…', 19, MINT, width=277)
        self.text(200, 169, lines[1] if len(lines) > 1 else '~/Music', 16, SOFT, width=300)
        playing = self.mpd_playing and '[paused]' not in self.mpd_status
        for x, label, mode in [(95, '|‹', 'prev'), (200, 'Pause' if playing else 'Play', 'toggle'), (305, '›|', 'next')]:
            self.chip(x, 225, 97, label, lambda m=mode: self.mpd(m),
                      GOLD if mode != 'toggle' or playing else self.action_accent, INK)
        self.pair_chip(137, 295, 120, 'Refresh' if self.mpd_playing else 'Load',
                       lambda: self.mpd('status' if self.mpd_playing else 'start'))
        self.pair_chip(263, 295, 120, 'Stop', lambda: self.mpd('stop'), RED, INK)

    @staticmethod
    def lap_time(seconds):
        tenths = int(max(0, seconds)*10 + 1e-8)
        return f'{tenths//600:02}:{tenths//10%60:02}.{tenths%10}'

    def split_time(self, index):
        return self.laps[index] - (self.laps[index-1] if index else 0)

    def show_split(self, index):
        self.split_index = index
        self.push('splitdetail')

    def draw_laplist(self, now):
        self.header('Splits', action=bool(self.laps))
        if self.laps:
            self.icon(self.panel.action_x, 75, 'download', self.action_accent, self.preview_splits, 22)
        best = min(range(len(self.laps)), key=self.split_time, default=None)
        self.rows([(f'Lap {i+1}   {self.lap_time(self.split_time(i))}' + ('  ★' if i == best else ''),
                    lambda n=i: self.show_split(n)) for i in reversed(range(len(self.laps)))], 'No laps yet')
        if best is not None:
            self.chip(200, 323, 167, 'Best lap', lambda: self.show_split(best), CARD, self.action_accent, 46)

    def draw_splitdetail(self, now):
        if not self.laps:
            self.header('No laps')
            return
        i = self.split_index
        self.header(f'Lap {i+1}')
        self.text(200, 138, self.lap_time(self.split_time(i)), 45, self.action_accent)
        self.text(200, 194, 'Total  '+self.lap_time(self.laps[i]), 21)
        delta = round(self.split_time(i) - self.split_time(i-1), 1) if i else 0
        comparison = 'Same as previous' if i else 'First lap'
        if delta:
            comparison = f'{abs(delta):.1f}s ' + ('faster' if delta < 0 else 'slower')
        self.text(200, 235, comparison, 18, SOFT)
        for direction, label in ((-1, '‹'), (1, '›')):
            n = i + direction
            self.chip(200+direction*89, 297, 55, label, (lambda k=n: self.show_split(k))
                      if 0 <= n < len(self.laps) else None, CARD, self.action_accent, 48, 24)
        self.chip(200, 297, 106, 'Best', lambda: self.show_split(min(range(len(self.laps)), key=self.split_time)),
                  CARD, self.action_accent, 48, 17)


    def open_disk(self):
        self.disk_node = None
        self.disk_stack = []
        self.push('disk')

    def rescan_disk(self):
        self.disk_stack = []
        self.scroll = 0
        self.disk_node = None
        self.submit('disk', scan_disk, (), lambda node: setattr(self, 'disk_node', node))

    def open_node(self, node):
        name, size, children = node
        if children is None:
            self.read_item(name + '\n\n' + format_size(size) + ' on disk')
        else:
            self.disk_stack.append((self.disk_node, self.scroll))
            self.disk_node = node
            self.scroll = 0

    def draw_disk(self, now):
        self.header('Storage', action=True)
        self.icon(self.panel.action_x, 75, 'download', BLUE, lambda: self.push('updates'), 22)
        if self.disk_node:
            name, total, items = self.disk_node
            title = name if self.disk_stack else 'Home'
            self.text(200, 115, title + '  ·  ' + format_size(total), 17, MINT, width=265)
            self.scroll_window(len(items), 3)
            for i, node in enumerate(items[self.scroll:self.scroll + 3]):
                name, size, children = node
                y = 157 + 54 * i
                left = 51 if i == 2 else 42
                box = (left, y-24, 400-left, y+24)
                self.d.rounded_rectangle(box, 21, CARD)
                self.text(left+15, y, name + ('/' if children is not None else ''), 18,
                          BLUE if children is not None else SOFT, anchor='lm', width=181)
                self.text(385-left, y, format_size(size), 15, MINT, anchor='rm', width=86)
                self.button(box, lambda entry=node: self.open_node(entry))
            if not items:
                self.text(200, 206, 'Empty folder', 20, SOFT)
            if self.max_scroll:
                self.text(200, 305, f'{self.scroll+1}–{self.scroll+3} of {len(items)}', 14, SOFT)
        else:
            self.text(200, 200, 'Scanning…' if 'disk' in self.jobs else 'Scan unavailable', 20, SOFT)
        self.pair_chip(148, 338, 98, 'Rescan', self.rescan_disk, height=42, size=15)
        if self.registry.supports('x11'):
            self.pair_chip(252, 338, 98, 'ncdu X11', lambda: self.app_named('Storage'), height=42, size=15)

    def draw_idle(self, now):
        self.header('Idle entries')
        self.rows([(s, None) for s in self.data.get('idle', [])], 'No idle counters')
        self.chip(200, 329, 150, 'Refresh', lambda: self.enter_extra('idle'), height=44)

    def draw_labs(self, now):
        self.dial_menu(
            'Hardware tools',
            [
                (icon, name, '›', lambda n=name: self.app_named(n))
                for icon, name in [
                    ('graph', 'Conky'),
                    ('hand', 'Input'),
                    ('keyboard', 'Matchbox'),
                    ('wifi', 'Signal'),
                    ('graph', 'Sensors'),
                    ('gps', 'GPSD'),
                    ('calendar', 'Calcurse'),
                ]
            ],
        )
