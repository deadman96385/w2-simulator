"""One audio policy for the shell. Only the built-in speaker has a verified path."""
from dataclasses import dataclass
from io import BytesIO
import time

from PIL import Image, ImageOps

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, RED, SOFT, face, glyph
from w2_device import audio_route
from w2_timers import duration
from w2_meter import MeterPage
from w2_music import MusicLibrary


MAX_COVER = 4 * 1024 * 1024


def thumbnail(stream):
    with Image.open(stream, formats=('JPEG', 'PNG')) as image:
        if image.width * image.height > 4096 * 4096:
            return None
        image.thumbnail((160, 160))
        return ImageOps.fit(ImageOps.exif_transpose(image).convert('RGB'), (76, 76))


def album_cover(track):
    """Run on the worker pool. Prefer a track-specific file, then ID3, then folder art."""
    for stem in (track.stem, 'cover', 'folder'):
        for suffix in ('.jpg', '.png', '.jpeg'):
            path = track.with_name(stem + suffix)
            try:
                if path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_COVER:
                    cover = thumbnail(path)
                    if cover:
                        return cover
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
        if stem == track.stem and track.suffix.lower() == '.mp3':
            try:
                from mutagen import MutagenError
                from mutagen.id3 import ID3
            except ImportError:
                continue
            try:
                # Limit the tag read as well as the decoded image on low-memory watches.
                with track.open('rb') as stream:
                    tag = stream.read(10)
                    if len(tag) != 10 or tag[:3] != b'ID3':
                        continue
                    size = 0
                    for byte in tag[6:]:
                        size = (size << 7) | byte
                    if size > MAX_COVER or max(tag[6:]) > 127:
                        continue
                    tags = ID3(BytesIO(tag + stream.read(size)), load_v1=False)
                pictures = sorted(tags.getall('APIC'), key=lambda p: p.type != 3)
                for pic in pictures:
                    cover = thumbnail(BytesIO(pic.data))
                    if cover:
                        return cover
            except (MutagenError, OSError, ValueError, Image.DecompressionBombError):
                continue
    return None


@dataclass(frozen=True)
class Source:
    page: str
    name: str
    token: object
    paused: bool = False


class Audio(MeterPage, MusicLibrary):
    def init_audio(self):
        self.init_music()
        self.setup_meter()
        self.cover_track = self.cover = None
        self.record_request = None
        self.resume_source = None
        self.sleep_source = None
        self.sleep_at = None
        self.sleep_minutes = 15
        self.mpd_session = None
        self.radio_session = None
        self.chiming = False
        self.stopping = False
        from w2_fm import valid
        self.opts['stations'] = list(dict.fromkeys(n for n in self.opts['stations'] if valid(n)))[:12]
        if not valid(self.opts['fm_station']):
            self.opts['fm_station'] = 9850
        self.radio.station = self.opts['fm_station']

    def source(self):
        if self.take:
            return Source('recorder', self.memo_title, self.take, self.memo_paused)
        if self.radio.fd is not None:
            return Source('fm', 'FM radio', self.radio_session)
        if self.mpd_playing:
            return Source('mpd', 'MPD', self.mpd_session, '[paused]' in self.mpd_status)
        if self.pod_job:
            return Source('podcasts', 'Podcasts', self.pod_token)
        if self.player.job:
            return Source('music', 'Music', self.player.job, self.player.paused)
        return None

    def audio_pending(self):
        return self.chiming or self.meter is not None or bool({'meter', 'meter-close', 'memo', 'radio', 'mpd', 'playback', 'handoff'} & self.jobs.keys())

    def media_busy(self):
        return self.audio_pending() or self.source() is not None

    def may_play(self, page):
        if self.opts['private_audio']:
            self.inbox.post('Audio', 'Speaker blocked', 'Open Audio center to allow the speaker.')
            return False
        source = self.source()
        if self.audio_pending():
            self.inbox.post('Audio', 'Audio busy', 'Wait for the current operation to finish.')
            return False
        if source and source.page != page:
            self.inbox.post('Audio', 'Stop ' + source.name, 'Open Audio center to switch sources.')
            return False
        return True

    def music_control(self, step=0):
        p = self.player
        if not p.tracks:
            return
        if step and not p.job:
            p.skip(step)
            self.opts['music_last'] = p.current
            return
        if not self.may_play('music'):
            return
        if step:
            old = p.job
            p.skip(step)
            self.follow_music(old)
            self.opts['music_last'] = p.current
        elif not self.target or p.job:
            p.toggle()
        else:
            track = p.tracks[p.index]
            generation = self.page_generation

            def ready(ok):
                if not ok:
                    self.inbox.post('Music', 'Speaker unavailable')
                elif (self.page_generation == generation and p.tracks and p.tracks[p.index] == track
                      and not self.ringing and not self.media_busy() and not self.opts['private_audio']):
                    p.toggle()

            self.submit('playback', lambda: audio_route() or True, (), ready)

    def stop_source(self, expected):
        current = self.source()
        if not expected or not current or current.token is not expected.token or expected.page != current.page:
            return
        if self.audio_pending():
            return
        self.sleep_at = self.sleep_source = None
        if current.page == 'music':
            self.player.stop()
        elif current.page == 'podcasts':
            self.stop_podcast()
        elif current.page == 'recorder':
            self.memo(False)
        elif current.page == 'fm':
            self.fm_stop()
        elif current.page == 'mpd':
            self.mpd('stop')

    def interrupt_playback(self, source):
        if source.page == 'recorder':
            return
        self.record_request = source
        self.push('recordprompt')

    def confirm_record(self, resume=False):
        source, self.record_request = self.record_request, None
        self.back()
        if not source or self.source() != source or self.audio_pending():
            self.inbox.post('Recorder', 'Source changed', 'Check the audio source and try again.')
            return
        if source.page == 'music':
            if not source.paused:
                self.player.toggle()
                if not self.player.paused:
                    self.inbox.post('Recorder', 'Could not pause music')
                    return
                if resume:
                    self.resume_source = source
            self.begin_memo(True)
            return
        if source.page == 'podcasts':
            self.stop_podcast()
            self.begin_memo(True)
            return
        if source.page == 'mpd' and source.paused:
            self.begin_memo(True)
            return

        # Direct FM has no pause capability. MPD must acknowledge its pause.
        generation = self.page_generation
        def done(ok):
            if not ok:
                self.inbox.post('Recorder', 'Check audio source')
            elif generation == self.page_generation and self.page == 'recorder':
                self.begin_memo(True)
        if source.page == 'fm':
            self.fm_stop(done)
        elif source.page == 'mpd':
            self.mpd('pause', done)

    def finish_interruption(self):
        source, self.resume_source = self.resume_source, None
        if (source and source.page == 'music' and self.player.job is source.token
                and self.player.paused and not self.opts['private_audio'] and not self.ringing
                and (not self.sleep_at or self.sleep_at > time.monotonic() + self.slept)):
            self.player.toggle()

    def draw_recordprompt(self, now):
        self.header('Record?')
        s = self.record_request
        if not s:
            return
        title = ('Stop FM radio' if s.page == 'fm' else
                 'Keep ' + s.name + ' paused' if s.paused else 'Pause ' + s.name)
        self.text(200, 138, title, 23, GOLD)
        self.text(200, 174, 'Use the microphone for a memo', 16, SOFT)
        self.row_chip(222, 234, 'Record only', self.confirm_record, PINK, INK, 49)
        if s.page == 'music' and not s.paused:
            self.row_chip(278, 246, 'Resume after memo', lambda: self.confirm_record(True),
                      CARD, MINT, 48, 17)
        self.chip(200, 333, 142, 'Cancel', self.back, height=42, size=17)

    def audio_tick(self, now):
        self.podcast_tick(now)
        if self.sleep_source:
            s = self.sleep_source
            # A paused player can still have a deadline while recording.
            if s.page == 'music' and self.player.job is s.token:
                if now + self.slept >= self.sleep_at:
                    self.resume_source = None
                    self.player.stop()
                    self.sleep_source = self.sleep_at = None
                    self.dirty = True
            elif s.page == 'mpd' and self.mpd_playing and self.mpd_session is s.token:
                if now + self.slept >= self.sleep_at and not self.audio_pending():
                    self.mpd('stop')
                    self.sleep_source = self.sleep_at = None
            else:
                current = self.source()
                if not current or current.token is not s.token or current.page != s.page:
                    self.sleep_at = self.sleep_source = None
                elif now + self.slept >= self.sleep_at and not self.audio_pending():
                    self.stop_source(current)

    def draw_track(self, track, subtitle):
        if self.cover_track != track:
            def ready(image):
                self.cover_track, self.cover = track, image
            self.submit('album-cover', album_cover, (track,), ready)
        x = self.panel.row_inset(74)
        width = 400 - 2*x - 87
        if self.cover_track == track and self.cover:
            self.im.paste(self.cover, (x, 107))
        else:
            glyph(self.im, x+38, 145, 'music', BLUE, 48)
        size = 21
        while size > 15 and face(size).getlength(track.stem) > width:
            size -= 1
        self.text(x+90, 130, track.stem, size, anchor='lm', width=width)
        self.text(x+90, 161, subtitle, 16, SOFT, anchor='lm', width=width)

    def draw_audiocenter(self, now):
        source = self.source()
        busy = self.audio_pending()
        page = source.page if source else 'music'
        self.header('Audio center')
        if page == 'music' and self.player.tracks:
            state = 'Paused' if source and source.paused else 'Playing' if source else 'Music'
            self.draw_track(self.player.tracks[self.player.index], 'Working…' if busy else state)
        else:
            title = source.name if source else 'Open Music'
            if page == 'mpd':
                title = self.mpd_status.partition('\n')[0] or 'MPD'
            self.text(200, 134, title, 23, BLUE, width=270)
            self.text(200, 166, 'Working…' if busy else 'Tap for controls', 16, SOFT)
        x = self.panel.row_inset(69)
        self.button((x, 106, 400-x, 184), lambda: self.push(page))
        gain = str(self.volume[0]) if self.volume else '—'
        self.chip(87, 226, 100, 'Level ' + gain, lambda: self.push('sound'), CARD, self.action_accent, 51, 16)
        if page == 'music' and self.player.tracks:
            action = self.music_control
        elif page == 'podcasts':
            action = self.play_podcast
        elif page == 'mpd':
            action = lambda: self.mpd('toggle')
        else:
            action = None
        label = ('Pause' if source and not source.paused else 'Play') if action else 'Open'
        self.chip(200, 226, 110, label, None if busy else action or (lambda: self.push(page)),
                  GOLD if action and source and not source.paused else self.action_accent, INK, 65, 21)
        can_stop = source and not busy
        self.chip(313, 226, 100, 'Sleep', (lambda: self.push('audiosleep'))
                  if can_stop and not self.recording else None, CARD, self.action_accent, 51, 17)
        output = 'Blocked' if self.opts['private_audio'] else 'Speaker'
        self.chip(151, 297, 135, output + '  ›', lambda: self.push('audiooutput'), CARD, self.action_accent, 50, 17)
        self.chip(270, 297, 88, 'Stop', (lambda: self.stop_source(source)) if can_stop else None,
                  RED, INK, 50, 17)
        if self.sleep_at:
            self.text(200, 348, 'Stops in ' + duration(self.sleep_at - now - self.slept), 15, SOFT)

    def draw_audiooutput(self, now):
        self.header('Output')
        private = self.opts['private_audio']
        def toggle():
            if not self.media_busy():
                self.opts['private_audio'] = not private
        self.text(200, 130, 'Private playback', 22, MINT)
        self.text(200, 169, 'No verified headset route', 17, SOFT)
        self.text(200, 201, 'Alarms stay independent', 17, SOFT)
        label = 'Allow speaker' if private else 'Block speaker'
        self.row_chip(257, 240, label, None if self.media_busy() else toggle, BLUE, INK, 50)
        self.text(200, 311, 'Stop audio first' if self.media_busy() else
                  'Speaker blocked' if private else 'Speaker allowed', 16, SOFT)

    def draw_audiosleep(self, now):
        self.header('Sleep timer')
        def start():
            s = self.source()
            if s and not self.recording and not self.audio_pending():
                self.sleep_source = s
                self.sleep_at = time.monotonic() + self.slept + self.sleep_minutes * 60
                self.back()
        def cancel():
            self.sleep_source = self.sleep_at = None
            self.back()
        def cycle():
            values = (15, 30, 45, 60, 5, 10)
            self.sleep_minutes = values[(values.index(self.sleep_minutes)+1) % len(values)]
        self.row_chip(150, 215, str(self.sleep_minutes)+' min', cycle, height=58)
        self.text(200, 202, 'Stops this source only', 17, SOFT)
        self.row_chip(254, 192, 'Set timer', start, self.action_accent, INK, 51)
        self.chip(200, 317, 172, 'Cancel timer', cancel if self.sleep_at else None, RED, INK, 45, 17)
