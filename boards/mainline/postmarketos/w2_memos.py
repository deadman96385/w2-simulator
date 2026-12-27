"""Bounded local marker sheets and explicit private WAV copies."""
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import time
import wave

from w2_art import BLUE, INK, MINT, SOFT
from w2_capture import MemoCapture
from w2_services import durable_home, file_stamp, save
from w2_timers import duration

RESERVE = 2 * 1024 * 1024


def metadata(path):
    return path.with_suffix('.w2-memo.json')


def read_sheet(path):
    if path:
        sheet = metadata(path)
        try:
            if not sheet.is_symlink() and sheet.stat().st_size <= 4096:
                data = json.loads(sheet.read_text(encoding='utf-8'))
                marks = data['marks']
                if (type(data['version']) is int and data['version'] == 1 and isinstance(data['label'], str)
                        and isinstance(marks, list) and len(marks) <= 64
                        and all(type(v) is int and 0 <= v <= 300 for v in marks)):
                    return ' '.join(data['label'].split())[:32], sorted(set(marks))
        except (ValueError, TypeError, KeyError, OSError):
            pass
    return '', []


def store_sheet(path, label, marks):
    save(metadata(path), json.dumps(dict(version=1, label=label, marks=marks), ensure_ascii=False))


def export_memo(path, expected=None):
    stamp = file_stamp(path)
    if not stamp or (expected is not None and stamp != expected):
        return None
    if (path.parent != Path.home()/'Recordings' or path.parent.is_symlink()
            or path.is_symlink() or not path.is_file()):
        return None
    root = Path.home()/'Documents'
    if root.is_symlink():
        return None
    root.mkdir(mode=0o700, exist_ok=True)
    size = path.stat().st_size
    if size <= 44 or shutil.disk_usage(root).free < size + RESERVE:
        return None
    try:
        with wave.open(str(path), 'rb') as wav:
            if not wav.getnframes():
                return None
            wav.setpos(wav.getnframes()-1)
            if len(wav.readframes(1)) != wav.getsampwidth()*wav.getnchannels():
                return None
    except (OSError, wave.Error, EOFError):
        return None
    folder = Path(tempfile.mkdtemp(prefix='Memo-', dir=root))
    copy = folder/'memo.wav'
    try:
        with path.open('rb') as source, copy.open('xb') as target:
            os.fchmod(target.fileno(), 0o600)
            shutil.copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
        if copy.stat().st_size != size or file_stamp(path) != stamp:
            raise OSError('Incomplete memo copy')
        store_sheet(copy, *read_sheet(path))
        return folder.name
    except OSError:
        copy.unlink(missing_ok=True)
        metadata(copy).unlink(missing_ok=True)
        folder.rmdir()
        return None


class MemoTools:
    def memo_elapsed(self, now):
        if isinstance(self.take, MemoCapture):
            return self.take.seconds
        return max(0, now-self.record_start)

    @property
    def memo_paused(self):
        return isinstance(self.take, MemoCapture) and self.take.paused

    @property
    def memo_pausing(self):
        return isinstance(self.take, MemoCapture) and self.take.pausing

    @property
    def memo_title(self):
        if self.memo_paused:
            return 'Memo paused'
        return 'Recording' if self.recording else 'Voice memo'

    def pause_capture(self):
        if not isinstance(self.take, MemoCapture) or self.stopping or self.memo_pausing:
            return
        if not self.memo_paused:
            self.take.pause()
            return
        try:
            if shutil.disk_usage(self.track.parent).free < RESERVE:
                self.inbox.post('Recorder', 'Low space · stop to save')
                return
            self.take.start()
        except OSError:
            self.inbox.post('Recorder', 'Resume failed · stop to save')

    def reset_sheet(self):
        self.memo_version = file_stamp(self.track)
        self.memo_label, self.marks = read_sheet(self.track)
        self.memo_length = None
        if self.memo_version and not self.take:
            try:
                with wave.open(str(self.track), 'rb') as wav:
                    self.memo_length = wav.getnframes()/wav.getframerate()
            except (OSError, wave.Error, EOFError, ZeroDivisionError):
                pass

    @property
    def pulse_memo(self):
        return (self.page == 'recorder' and self.recording and not self.live_marks and not self.memo_paused
                and not self.stopping and not self.dimmed)

    def flip_memo(self):
        self.live_marks = not self.live_marks
        self.scroll = 0
        self.focus = -1

    def memo_center(self, now):
        elapsed = self.memo_elapsed(now)
        if self.live_marks:
            self.text(200, 115, duration(int(elapsed)) + '   ·   Markers', 19, self.action_accent)
            self.scroll_window(len(self.marks), 2)
            for i, stamp in enumerate(self.marks[::-1][self.scroll:self.scroll+2]):
                index = len(self.marks) - self.scroll - i
                self.text(200, 150 + i*32, f'Mark {index}     {duration(stamp)}', 19)
            if not self.marks:
                self.text(200, 162, 'No markers yet', 18, SOFT)
        else:
            self.text(200, 129, duration(int(elapsed)), 45)
            # Activity animation only. Never open a second microphone stream.
            phase = elapsed * 6 if self.pulse_memo else 0
            for i in range(-13, 14):
                x = 200 + i * 9
                height = 3 + int((20 - abs(i)) * (.55 + .45*math.sin(phase + i*1.8)))
                self.d.rounded_rectangle((x-2, 180-height, x+2, 180+height), 2, self.action_accent)
        self.button((66, 102, 334, 205), self.flip_memo)

    def mark_memo(self):
        if not self.recording or self.stopping or self.memo_paused or self.memo_pausing or len(self.marks) >= 64:
            return
        stamp = min(300, int(self.memo_elapsed(time.monotonic())))
        if stamp not in self.marks:
            self.marks.append(stamp)
            self.scroll = 0

    def save_sheet(self, label):
        try:
            if self.memo_version and file_stamp(self.track) != self.memo_version:
                raise OSError('Recording changed')
            store_sheet(self.track, label, self.marks)
            self.memo_label = label
        except OSError:
            self.inbox.post('Recorder', 'Could not save markers or label')

    def monitor_space(self, now):
        if self.recording and not self.stopping and not self.memo_paused and now >= self.next_space:
            self.next_space = now + 2
            proc = self.take
            def checked(free):
                if self.take is proc and free is not None and free < RESERVE and not self.stopping:
                    self.low_space_stop = True
                    self.memo(False)
            self.submit('memo-space', lambda: shutil.disk_usage(Path.home()).free, (), checked)

    def draw_memoinfo(self, now):
        if not self.track:
            self.header('No memo')
            return
        def rename(value):
            self.save_sheet(' '.join(value.split())[:32])
        length = duration(self.memo_length) if self.memo_length is not None else '—'
        self.dial_menu('Voice memo', [
            ('notes', 'Label', 'Edit', lambda: self.edit('Label', self.memo_label, 32, rename)),
            ('timer', 'Duration', length, None),
            ('clock', 'Markers', str(len(self.marks)), lambda: self.push('memomarks')),
            ('grid', 'Export', '›', lambda: self.push('memoexport')),
            ('close', 'Delete', '›', lambda: self.push('delete_memo')),
        ])

    def draw_memomarks(self, now):
        self.dial_menu('Markers', [('clock', 'Mark ' + str(i), duration(t), None)
                                  for i, t in enumerate(self.marks, 1)])
        if not self.marks:
            self.text(200, 202, 'No markers', 22, SOFT)

    def draw_memoexport(self, now):
        self.header('Export')
        def done(name):
            title = ('Copied' if durable_home() else 'Copied in RAM') if name else 'Copy failed'
            self.inbox.post('Recorder', title, 'Documents/' + name if name else 'Check storage space')
            if self.page == 'memoexport' and name:
                self.back()
        self.text(200, 132, self.memo_label or (self.track.stem if self.track else '—'),
                  19, BLUE, width=264)
        self.text(200, 177, 'Copy audio, label and markers', 16, SOFT)
        self.text(200, 206, 'to Documents on this watch?', 16, SOFT)
        busy = 'memo-export' in self.jobs
        self.row_chip(262, 192, 'Copying…' if busy else 'Copy',
                  None if busy or not self.track else lambda: self.submit(
                      'memo-export', export_memo, (self.track, self.memo_version), done), MINT, INK, 48)
        self.chip(200, 322, 158, 'Back', self.back, height=48)
