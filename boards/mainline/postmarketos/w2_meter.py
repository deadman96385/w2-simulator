"""Transient 16-bit microphone meter. Only peak and clipping leave the sampler."""
import os
import subprocess
import time
from w2_render import library

from w2_art import BLUE, CARD, INK, MINT, PINK, RED, SOFT
from w2_device import audio_route


def peak_level(data, stats=None):
    usable = len(data) - len(data) % 2
    if not usable:
        return None
    lib = library()
    if lib is not None and isinstance(data, bytes) and usable <= 32768:
        peak = lib.w2_peak_v1(data, usable)
        if peak >= 0:
            if stats is not None:
                stats.native_buffers += 1
            return round(100 * peak / 32768), peak == 32768
    samples = memoryview(data)[:usable].cast('h')
    low, high = min(samples), max(samples)
    return round(100 * max(-low, high) / 32768), low == -32768 or high == 32767


class Meter:
    def __init__(self):
        self.profiling = False
        self.buffers = self.native_buffers = self.bytes_read = self.compute_ns = 0
        audio_route(record=True)
        self.proc = subprocess.Popen(
            ['arecord', '-q', '-D', 'hw:0,1', '-c', '1', '-r', '16000', '-f', 'S16_LE',
             '-t', 'raw', '-d', '30'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        try:
            os.set_blocking(self.proc.stdout.fileno(), False)
        except OSError:
            self.close()
            raise

    def sample(self):
        # arecord writes complete little-endian frames on the W2.
        try:
            data = os.read(self.proc.stdout.fileno(), 32768)
        except BlockingIOError:
            return None
        if len(data) < 2:
            return None
        if not self.profiling:
            return peak_level(data)
        start = time.monotonic_ns()
        result = peak_level(data, self)
        self.compute_ns += time.monotonic_ns() - start
        self.buffers += 1
        self.bytes_read += len(data)
        return result

    def close(self):
        self.proc.stdout.close()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=1)


class MeterPage:
    def setup_meter(self):
        self.meter = None
        self.meter_result = None
        self.meter_status = '30 seconds · no file'
        self.meter_token = None

    def start_meter(self):
        if (not self.registry.supports('microphone') or self.page != 'meter'
                or self.dimmed or self.media_busy() or self.phone[2]):
            return
        ticket = self.meter_token = object()
        self.meter_status = 'Starting…'

        def ready(meter):
            if not meter:
                self.meter_status = 'Microphone unavailable'
                self.meter_token = None
                return
            self.meter = meter
            if ticket is not self.meter_token or self.page != 'meter' or self.dimmed:
                self.stop_meter()
            else:
                self.meter_status = 'Listening · no file'

        self.submit('meter', Meter, (), ready)

    def stop_meter(self):
        self.meter_token = None
        self.meter_result = None
        self.meter_status = '30 seconds · no file'
        if self.meter:
            meter, self.meter = self.meter, None
            self.submit('meter-close', meter.close, (), lambda _: None)
        self.dirty = True

    def meter_tick(self):
        if not self.meter and not self.meter_token:
            return
        if self.page != 'meter' or self.dimmed or self.phone[2] or self.ringing:
            self.stop_meter()
            return
        if self.meter:
            try:
                if self.meter.proc.poll() is not None:
                    failed = self.meter.proc.returncode != 0
                    self.stop_meter()
                    if failed:
                        self.meter_status = 'Capture stopped'
                    return
                sample = self.meter.sample()
                if sample and sample != self.meter_result:
                    self.meter_result = sample
                    self.dirty = True
            except OSError:
                self.stop_meter()
                self.meter_status = 'Capture stopped'

    def draw_meter(self, now):
        self.header('Mic level')
        result = self.meter_result
        peak, clipped = result or (0, False)
        active = self.meter_token is not None
        self.text(200, 147, f'{peak}%' if result else '—', 51, PINK if clipped else MINT)
        for i in range(20):
            x = 62 + i * 14
            self.d.rounded_rectangle((x, 193, x+10, 218), 4,
                                     (PINK if i >= 18 else MINT) if peak > i*5 else CARD)
        self.text(200, 245, 'Clipping' if clipped else 'Relative peak', 18, PINK if clipped else BLUE)
        busy = self.media_busy() or self.phone[2]
        self.text(200, 274, 'Audio busy' if busy and not active else self.meter_status, 16, SOFT)
        self.chip(200, 324, 172, 'Stop' if active else 'Measure',
                  self.stop_meter if active else None if busy else self.start_meter,
                  RED if active else self.action_accent, INK, 49)
