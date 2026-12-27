"""Phase-locked metronome. Never replay beats that passed while asleep."""
from collections import deque
import math
from statistics import median
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SLATE, SOFT, dial


class Beat:
    def init_beat(self):
        self.beating = self.beat_background = False
        self.beat_fault = False
        self.next_beat = self.beat_start = 0.
        self.beat_index = -1
        self.tempo_taps = deque(maxlen=6)

    @property
    def bpm(self):
        return self.opts['bpm']

    def set_tempo(self, bpm, tapped=False):
        self.opts['bpm'] = min(180, max(40, round(bpm)))
        if not tapped:
            self.tempo_taps.clear()
        if self.beating:
            self.start_bar()

    def tap_tempo(self):
        now = time.monotonic()
        taps = self.tempo_taps
        if taps and now-taps[-1] > 1.8:
            taps.clear()
        if taps and now-taps[-1] < .24:
            return
        taps.append(now)
        if len(taps) >= 2:
            gaps = [b-a for a, b in zip(taps, list(taps)[1:])]
            self.set_tempo(60 / median(gaps), tapped=True)

    def start_bar(self):
        self.beat_index = -1
        self.beat_start = self.next_beat = time.monotonic()

    def stop_beat(self):
        self.cancel_cues(lambda c: not c.preview and c.event in ('pulse', 'downbeat'))
        self.beating = self.beat_background = False
        self.beat_index = -1
        self.tempo_taps.clear()
        self.dirty = True

    def toggle_beat(self):
        if self.beating:
            self.stop_beat()
        else:
            self.beat_fault = False
            self.beating = True
            self.start_bar()

    def beat_tick(self, now):
        if not self.beating:
            return
        if self.ringing or (self.dimmed and not self.beat_background):
            self.stop_beat()
            return
        if now < self.next_beat:
            return
        # Always derive the deadline from the first downbeat. Late wakeups
        # advance phase without squeezing missed pulses into the next bar.
        period = 60 / self.bpm
        self.beat_index = max(self.beat_index+1, math.floor((now-self.beat_start)/period+1e-9))
        self.next_beat = self.beat_start + (self.beat_index+1)*period
        if self.opts['beat_motor'] and self.next_beat-now > period/2:
            accent = self.opts['beat_accent'] and self.beat_index % self.opts['beats_per_bar'] == 0
            self.buzz('downbeat' if accent else 'pulse')
        if not self.dimmed and self.page == 'beat':
            self.dirty = True

    def draw_beat(self, now):
        self.header('Beat', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('beatoptions'), 22)
        square = self.panel.square
        beats = self.opts['beats_per_bar']
        current = self.beat_index % beats if self.beating and self.beat_index >= 0 else -1
        accent = self.opts['beat_accent']
        dial(self.d, (current+1)/beats, GOLD if current == 0 and accent else MINT, square=square)
        spacing = min(42 if square else 35, (338 if square else 260)//beats)
        for i in range(beats):
            x = 200+round((i-(beats-1)/2)*spacing)
            r = 10 if i == current else 6
            color = GOLD if accent and not i else MINT
            self.d.ellipse((x-r, 115-r, x+r, 115+r), color if i == current else SLATE, color, 2)
        self.text(200, 164, self.bpm, 55, MINT)
        active = self.opts['beat_motor'] and not self.inbox.is_quiet and self.opts['engine'] != 'Visual'
        mode = 'Motor failed' if active and self.beat_fault else 'Haptic' if active else 'Visual'
        self.text(200, 205, f'BPM  ·  {beats} beats  ·  {mode}', 16, GOLD if active and self.beat_fault else SOFT)
        step = self.opts['beat_step']
        for d in (-1, 1):
            enabled = self.bpm > 40 if d < 0 else self.bpm < 180
            self.chip(200+d*(134 if square else 103), 249, 100 if square else 76, '−' if d<0 else '+',
                      (lambda n=d*step: self.set_tempo(self.bpm+n)) if enabled else None, height=50, size=25)
        self.chip(200, 249, 150 if square else 114, 'Tap again' if len(self.tempo_taps)==1 else 'Tap tempo',
                  self.tap_tempo, CARD, BLUE, 50, 16)
        self.row_chip(308, 178, 'Stop' if self.beating else 'Start', self.toggle_beat,
                      RED if self.beating else self.action_accent, INK, 52)
        if self.beat_background:
            self.text(200, 351, 'Background on', 15, GOLD)

    def draw_beatoptions(self, now):
        o = self.opts
        def cycle_beats():
            self.cycle('beats_per_bar', range(2, 9))
            if self.beating:
                self.start_bar()
        def background():
            self.beat_background = not self.beat_background
        self.dial_menu('Beat setup', [
            ('music', 'Beats per bar', str(o['beats_per_bar']), cycle_beats),
            ('bell', 'Accent first', 'On' if o['beat_accent'] else 'Off', lambda: self.cycle('beat_accent')),
            ('hand', 'Vibration', 'On' if o['beat_motor'] else 'Off', lambda: self.cycle('beat_motor')),
            ('clock', 'Background', 'On' if self.beat_background else 'Off', background),
            ('sliders', 'BPM step', str(o['beat_step']), lambda: self.cycle('beat_step', (1, 5, 10))),
        ])
