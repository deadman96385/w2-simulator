"""Elapsed-time recovery and a private, immutable export of completed laps."""
import csv
import math
import os
from pathlib import Path
import tempfile
import time
import uuid

from w2_art import BLUE, CARD, GOLD, INK, MINT, SOFT
from w2_services import durable_home


def restored(record, boot, uptime):
    """Only extrapolate from a timestamp on the current Linux boot."""
    laps = record.get('laps')
    elapsed, origin = record.get('elapsed'), record.get('origin')
    def valid(x):
        return type(x) in (int, float) and 0 <= x <= 10**10 and math.isfinite(x)
    if not (isinstance(laps, list) and len(laps) <= 40 and valid(elapsed)
            and all(valid(x) for x in laps)
            and all(a < b for a, b in zip([0] + laps, laps))
            and (not laps or elapsed >= laps[-1])):
        return [], 0, False, False
    if origin is None:
        return laps.copy(), elapsed, False, bool(record.get('interrupted'))
    if boot and record.get('boot') == boot and valid(origin) and origin <= uptime:
        return laps.copy(), elapsed + uptime-origin, True, False
    return laps.copy(), elapsed, False, True


def export_splits(stamps):
    """Publish only complete CSV files, preserving any earlier exports."""
    folder = Path.home()/'Documents'
    if folder.is_symlink() or not stamps:
        raise ValueError('Cannot write splits')
    folder.mkdir(mode=0o700, exist_ok=True)
    dest = folder/('Laps-'+uuid.uuid4().hex[:10]+'.csv')
    with tempfile.NamedTemporaryFile(mode='w', newline='', dir=folder, encoding='utf8') as f:
        rows = csv.writer(f)
        rows.writerow(('lap', 'split_ms', 'total_ms', 'best'))
        best = min(range(len(stamps)), key=lambda i: stamps[i] - (stamps[i-1] if i else 0))
        last = 0
        for i, stamp in enumerate(stamps):
            total = round(1000*stamp)
            rows.writerow((i+1, total-last, total, int(i==best)))
            last = total
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, dest)
    return dest.name


class Stopwatch:
    def init_stopwatch(self):
        now = time.monotonic()
        self.laps, self.elapsed, running, self.stop_interrupted = restored(
            self.opts['stopwatch'], self.boot_id, now+self.slept)
        self.stop_session = object()
        self.started = now if running else None
        self.split_index = 0
        self.split_result = ''
        self.split_snapshot = ()
        if self.stop_interrupted:
            self.save_stopwatch(now)

    def save_stopwatch(self, now):
        running = self.started is not None
        self.opts['stopwatch'] = dict(boot=self.boot_id, laps=self.laps.copy(),
                                      elapsed=self.elapsed+(now-self.started if running else 0),
                                      origin=now+self.slept if running else None,
                                      interrupted=self.stop_interrupted)

    def toggle_stop(self):
        now = time.monotonic()
        if self.started is None:
            self.stop_session = object()
            self.started = now
        else:
            self.elapsed += now - self.started
            self.started = None
        self.stop_interrupted = False
        self.save_stopwatch(now)

    def reset_stop(self):
        self.laps.clear()
        self.started = None
        self.elapsed = 0
        self.stop_interrupted = False
        self.opts['stopwatch'] = {}

    def lap(self):
        if self.started is not None and len(self.laps) < 40:
            now = time.monotonic()
            stamp = self.elapsed + now - self.started
            if stamp - (self.laps[-1] if self.laps else 0) >= .1:
                self.laps.append(stamp)
                self.save_stopwatch(now)

    @property
    def lap_key(self):
        return self.opts['lap_key'] and not self.opts['focus_keys']

    def draw_lapkey(self, now):
        self.header('Lap key')
        focus = self.opts['focus_keys']
        on = self.lap_key
        self.text(200, 139, 'Back key', 23, BLUE)
        self.text(200, 185, 'Reserved for focus' if focus else 'Mark a lap while running', 18)
        self.text(200, 217, 'Use the on-screen Lap' if focus else 'Tap ‹ to leave Stopwatch', 17, SOFT)
        self.row_chip(284, 230, 'Off' if not on else 'On', None if focus else lambda: self.cycle('lap_key'),
                      MINT if on else CARD, INK if on else BLUE, 52)

    def preview_splits(self):
        if 'splits-export' in self.jobs:
            return
        self.split_snapshot = tuple(self.laps)
        self.split_result = ''
        self.push('splitexport')

    def draw_splitexport(self, now):
        self.header('Save splits')
        busy = 'splits-export' in self.jobs
        snapshot = self.split_snapshot
        def ready(name):
            self.split_result = name or 'Save failed'
        def write():
            self.split_result = ''
            self.submit('splits-export', export_splits, (snapshot,), ready)
        saved = self.split_result.endswith('.csv')
        self.text(200, 138, f'{len(snapshot)} completed', 22, BLUE)
        self.text(200, 182, '~/Documents', 20)
        self.text(200, 218, self.split_result or 'Lap, split, total, best', 18, GOLD if self.split_result else SOFT)
        self.text(200, 252, 'Private CSV' if durable_home() else 'In RAM until reboot', 16, SOFT)
        title = 'Done' if saved else 'Saving…' if busy else 'Retry' if self.split_result else 'Save CSV'
        self.row_chip(305, 188, title, self.back if saved else None if busy or not snapshot else write, MINT, INK, 50)
