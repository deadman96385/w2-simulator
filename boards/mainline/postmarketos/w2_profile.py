"""Opt-in watch shell trace. All timestamps are monotonic unless labelled."""
from collections import Counter
import json
import os
from pathlib import Path
import resource
import w2_render
from time import monotonic_ns, process_time_ns


def idle_counts(root=Path('/sys/devices/system/cpu/cpu0/cpuidle')):
    result = {}
    for folder in root.glob('state*'):
        try:
            name = (folder / 'name').read_text().strip()
            result[name] = int((folder / 'usage').read_text())
        except (ValueError, OSError):
            continue
    return result or None


def rss_kib():
    try:
        pages = int(Path('/proc/self/statm').read_text().split()[1])
        return pages * os.sysconf('SC_PAGE_SIZE') // 1024
    except (IndexError, ValueError, OSError):
        return None


class Trace:
    """Bounded tmpfs file, no timers, no input contents or rendered pixels."""
    def __init__(self, panel, path=Path('/run/w2/profile.jsonl'), limit=2 << 20):
        self.fd = None
        self.remaining = limit
        self.panel = panel
        self.pending = []
        self.wakes = Counter()
        self.frames = self.ticks = self.cost = 0
        self.last_sample = None
        self.meter = None
        try:
            self.fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError:
            return

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            try:
                os.close(fd)
            except OSError:
                pass

    def emit(self, kind, at, **fields):
        if self.fd is None:
            return
        data = (json.dumps(dict(kind=kind, ns=at, panel=self.panel, **fields),
                           separators=(',', ':'), allow_nan=False) + '\n').encode()
        if len(data) > self.remaining or os.write(self.fd, data) != len(data):
            self.close()
        self.remaining -= len(data)

    def input(self, watch):
        if self.fd is not None:
            self.pending.append((monotonic_ns(), watch.page, watch.dimmed))

    def finish(self, watch, reason, start, paint, submit, sent, submission=None):
        # Instrumentation must never interrupt the UI, even on a full tmpfs.
        if self.fd is None:
            return
        try:
            self.record(watch, reason, start, paint, submit, sent, submission)
        except (OSError, ValueError, TypeError, AttributeError, OverflowError):
            self.close()
        finally:
            self.cost += monotonic_ns() - sent
            self.pending.clear()

    def record(self, watch, reason, start, paint, submit, sent, submission):
        self.wakes[reason] += 1
        self.ticks += 1
        page = watch.page
        meter = getattr(watch, 'meter', None)
        if meter is not self.meter:
            if self.meter is not None:
                self.emit('meter', sent, buffers=self.meter.buffers, bytes_read=self.meter.bytes_read,
                          compute_ns=self.meter.compute_ns, native_buffers=self.meter.native_buffers)
            self.meter = meter
            if meter is not None:
                meter.profiling = True
        if paint is not None:
            self.frames += 1
            mode, written = submission or (None, None)
            self.emit('frame', sent, page=page, dim=watch.dimmed, tick_ns=paint-start,
                      draw_ns=submit-paint, present_ns=sent-submit,
                      write_mode=mode, written=written,
                      sheet_draws=watch.keys.sheet_draws,
                      clipped_exports=w2_render.clipped_exports,
                      projected_segments=w2_render.calls)
        for first, old, dim in self.pending:
            self.emit('input', sent, page=page, previous=old, wake=dim and not watch.dimmed,
                      coalesced=len(self.pending), dispatch_to_frame_ns=sent-first if paint is not None else None)
        # Reuse the shell's power sampler, including its first reading after resume.
        sample = watch.history[-1] if watch.history else None
        if sample is None or sample is self.last_sample:
            return
        self.last_sample = sample
        row = sample['reading']
        usage = resource.getrusage(resource.RUSAGE_SELF)
        self.emit('sample', sent, page=page, dim=watch.dimmed, ticks=self.ticks,
                  frames=self.frames, loop_wakes=dict(self.wakes), cpu_ns=process_time_ns(),
                  rss_kib=rss_kib(), peak_kib=usage.ru_maxrss, trace_ns=self.cost,
                  cpu0_idle=idle_counts(), resumes=watch.resumes, sleep_s=watch.slept,
                  screen_wakes=dict(watch.screen_wakes), brightness=3 if watch.dimmed else watch.level,
                  boot_s=row.taken, percent=sample['percent'], plugged=sample['plugged'],
                  status=sample['status'], ma=row.ma, volts=row.volts, mah=row.mah, mwh=row.mwh)
