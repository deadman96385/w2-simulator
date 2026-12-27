"""Local MP3 podcasts. Use existing audio routing and ID3 chapter metadata."""
from dataclasses import dataclass
from pathlib import Path
import subprocess
import time

from w2_art import BLUE, CARD, GOLD, INK, PINK, SOFT, dial, glyph
from w2_audio import album_cover, MAX_COVER
from w2_device import audio_route
from w2_extras import files
from w2_timers import duration
from w2_services import file_stamp


@dataclass
class Episode:
    path: Path
    seconds: int
    frames_per_second: float
    chapters: list
    cover: object = None


def episode_info(path):
    from mutagen.mp3 import MP3

    with path.open('rb') as stream:
        header = stream.read(10)
    if header.startswith(b'ID3'):
        if len(header) != 10 or max(header[6:]) > 127:
            return None
        size = 0
        for byte in header[6:]:
            size = size*128 + byte
        if size > MAX_COVER:
            return None
    track = MP3(path)
    info = track.info
    seconds = int(info.length)
    if seconds <= 0 or info.layer != 3:
        return None
    chapters = {0: 'Beginning'}
    if track.tags:
        for frame in track.tags.getall('CHAP')[:256]:
            at = frame.start_time//1000
            if 0 <= at < seconds:
                title = str(frame.sub_frames.get('TIT2', '')).strip()
                chapters[at] = title[:120] or duration(at)
    # MPEG-1 layer III uses 1152 samples per frame, MPEG-2 and 2.5 use 576.
    fps = info.sample_rate / (1152 if info.version == 1 else 576)
    return Episode(path, seconds, fps, sorted(chapters.items()), album_cover(path))


class Podcasts:
    def init_podcasts(self):
        self.pod_files = []
        self.episode = self.pod_job = self.pod_token = None
        self.pod_offset = self.pod_since = 0
        self.pod_mark = self.pod_checkpoint = 0
        self.pod_version = None
        self.pod_error = ''

    def open_podcasts(self):
        self.pod_files = [path for path in files('Podcasts', {'.mp3'}) if file_stamp(path)]
        if self.pod_job or 'episode' in self.jobs:
            return
        if not self.pod_files:
            self.episode = None
            self.pod_error = ''
        elif (not self.episode or self.episode.path not in self.pod_files
              or self.pod_version != file_stamp(self.episode.path)):
            chosen = next((p for p in self.pod_files if p.name == self.opts['last_episode']), self.pod_files[0])
            self.load_episode(chosen)

    def load_episode(self, path):
        if 'episode' in self.jobs:
            return
        version = file_stamp(path)
        def ready(episode):
            if not episode or not version or version != file_stamp(path):
                self.episode = None
                self.pod_error = 'Cannot read MP3'
                return
            self.pod_error = ''
            self.pod_version = version
            self.episode = episode
            versions = self.opts['podcast_versions']
            if path.name in versions and versions[path.name] != list(version[2:]):
                self.opts['podcast_positions'].pop(path.name, None)
                self.opts['podcast_marks'].pop(path.name, None)
            versions[path.name] = list(version[2:])
            self.opts['last_episode'] = path.name
            offset = self.opts['podcast_positions'].get(path.name, 0)
            self.pod_offset = min(offset, episode.seconds) if type(offset) is int and offset >= 0 else 0
        self.stop_podcast()
        self.submit('episode', episode_info, (path,), ready)

    def pod_position(self, now):
        if not self.episode:
            return 0
        elapsed = max(0, now-self.pod_since) if self.pod_job else 0
        return min(self.episode.seconds, self.pod_offset+int(elapsed))

    def remember_position(self, position):
        self.pod_offset = max(0, min(self.episode.seconds, position))
        self.opts['podcast_positions'][self.episode.path.name] = self.pod_offset

    def stop_podcast(self):
        if self.pod_job:
            self.remember_position(self.pod_position(time.monotonic()))
            self.pod_job.kill()
            self.pod_job.wait()
            self.pod_job = self.pod_token = None

    def podcast_tick(self, now):
        if self.pod_job:
            code = self.pod_job.poll()
            if code is not None:
                self.remember_position(self.pod_position(now) if code else self.episode.seconds)
                self.pod_job = self.pod_token = None
                self.pod_error = 'Playback failed' if code else ''
                self.dirty = True
            elif now >= self.pod_checkpoint:
                self.opts['podcast_positions'][self.episode.path.name] = self.pod_position(now)
                self.pod_checkpoint = now+30

    def start_podcast(self, episode, token):
        if not self.pod_version or file_stamp(episode.path) != self.pod_version:
            self.pod_error = 'File changed · reopen'
            return
        if self.pod_offset >= episode.seconds:
            self.remember_position(0)
        frame = int(self.pod_offset*episode.frames_per_second)
        try:
            self.pod_job = subprocess.Popen(['mpg123', '-q', '-k', str(frame), str(episode.path)],
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
        except OSError:
            self.pod_error = 'Player unavailable'
            return
        self.pod_error = ''
        self.pod_since = time.monotonic()
        self.pod_checkpoint = self.pod_since+30
        self.pod_token = token

    def play_podcast(self):
        if self.pod_job:
            self.stop_podcast()
            return
        episode = self.episode
        if not episode or 'episode' in self.jobs or not self.may_play('podcasts'):
            return
        generation = self.page_generation
        def ready(ok):
            if not ok:
                self.pod_error = 'Speaker unavailable'
            elif (self.episode is episode and self.page_generation == generation
                  and not self.ringing and not self.media_busy() and not self.opts['private_audio']):
                self.start_podcast(episode, object())
        if self.target:
            self.submit('playback', lambda: audio_route() or True, (), ready)
        else:
            ready(True)

    def seek_podcast(self, position):
        token = self.pod_token
        self.stop_podcast()
        self.remember_position(position)
        if token and self.pod_offset < self.episode.seconds and self.may_play('podcasts'):
            self.start_podcast(self.episode, token)

    def draw_podcasts(self, now):
        episode = self.episode
        if not episode or 'episode' in self.jobs:
            self.header('Podcasts')
            self.text(200, 159, 'Loading…' if 'episode' in self.jobs else self.pod_error or 'Add MP3 files', 22)
            self.text(200, 202, '~/Podcasts', 18, SOFT)
            self.chip(200, 269, 166, 'Queue' if self.pod_files else 'Refresh',
                      (lambda: self.push('podqueue')) if self.pod_files else self.open_podcasts)
            return
        at = self.pod_position(now)
        square = self.panel.square
        if square:
            self.d.rounded_rectangle((16, 254, 384, 260), 3, CARD)
            if at:
                self.d.rounded_rectangle((16, 254, 16+round(368*min(1, at/episode.seconds)), 260), 3, self.action_accent)
        else:
            dial(self.d, at/episode.seconds, self.action_accent)
        self.icon(44 if square else 105, 86, 'back', self.action_accent, self.back, 23)
        self.icon(356 if square else 295, 86, 'sliders', BLUE, lambda: self.push('audiocenter'), 23)
        if episode.cover:
            self.im.paste(episode.cover, (162, 44))
        else:
            glyph(self.im, 200, 83, 'music', BLUE, 54)
        self.button((159, 40, 241, 122), lambda: self.push('podqueue'))
        self.text(200, 145, episode.path.stem, 23, width=368 if square else 286)
        chapter = next(title for start, title in reversed(episode.chapters) if start <= at)
        self.chip(200, 193, 368 if square else 238, chapter+'  ›', lambda: self.push('podchapters'), CARD, BLUE, 46, 17)
        self.text(200, 239, self.pod_error or duration(at)+' / '+duration(episode.seconds), 18, SOFT)
        y = 296 if square else 286
        offset = 134 if square else 93
        for x, delta in ((200-offset, -15), (200+offset, 30)):
            self.chip(x, y, 100 if square else 62, '−15' if delta<0 else '+30',
                      lambda d=delta: self.seek_podcast(self.pod_position(time.monotonic())+d), height=52)
        self.chip(200, y, 140 if square else 108, 'Pause' if self.pod_job else 'Play',
                  None if self.audio_pending() else self.play_podcast,
                  GOLD if self.pod_job else self.action_accent, INK, 58)
        self.chip(200, 358 if square else 344, 137, 'Queue', lambda: self.push('podqueue'), CARD, BLUE, 42, 17)

    def draw_podqueue(self, now):
        self.header('Queue')
        def choose(path):
            if not self.episode or path != self.episode.path:
                self.load_episode(path)
            self.back()
        self.rows([(p.stem, lambda path=p: choose(path)) for p in self.pod_files], 'No episodes')
        if self.max_scroll:
            self.chip(200, 326, 136, 'More', self.more_rows, height=46)

    def draw_podchapters(self, now):
        self.header('Chapters', action=True)
        if not self.episode:
            return
        self.chip(self.panel.action_x, 75, 55, '★', lambda: self.push('podmarks'), CARD, GOLD, 44, 22)
        def jump(start):
            self.seek_podcast(start)
            self.back()
        self.rows([(duration(at)+' · '+title, lambda n=at: jump(n)) for at,title in self.episode.chapters])
        if self.max_scroll:
            self.chip(200, 326, 136, 'More', self.more_rows, height=46)

    def episode_marks(self):
        marks = self.opts['podcast_marks'].get(self.episode.path.name, [])
        if not isinstance(marks, list):
            return []
        return sorted({n for n in marks if type(n) is int and 0 <= n < self.episode.seconds})[:64]

    def draw_podmarks(self, now):
        if not self.episode:
            self.header('Bookmarks')
            return
        marks = self.episode_marks()
        at = self.pod_position(now)
        def add():
            self.opts['podcast_marks'][self.episode.path.name] = sorted(marks+[at])
            self.opts['podcast_positions'][self.episode.path.name] = at
        def choose(stamp):
            self.pod_mark = stamp
            self.push('podmark')
        can_add = at not in marks and at < self.episode.seconds and len(marks) < 64
        caption = 'Saved' if at in marks else 'Full' if len(marks) >= 64 else 'Add mark'
        self.dial_menu('Bookmarks', [('plus', caption, duration(at), add if can_add else None)] + [
            ('clock', duration(t), '›', lambda n=t: choose(n)) for t in marks])

    def draw_podmark(self, now):
        self.header('Bookmark')
        if not self.episode or self.pod_mark not in self.episode_marks():
            return
        def jump():
            self.seek_podcast(self.pod_mark)
            self.go('podcasts')
        def remove():
            marks = self.episode_marks()
            marks.remove(self.pod_mark)
            self.opts['podcast_marks'][self.episode.path.name] = marks
            self.back()
        self.text(200, 138, self.episode.path.stem, 18, SOFT, width=275)
        self.text(200, 186, duration(self.pod_mark), 30)
        self.row_chip(248, 200, 'Jump here', jump, self.action_accent, INK, 49)
        self.chip(200, 312, 178, 'Remove mark', remove, CARD, PINK, 46, 17)
