"""One motor owner. Replace obsolete signals rather than building up a queue."""
from dataclasses import dataclass, field
from threading import Event
import time

from w2_art import CARD, GOLD, MINT, PINK, SLATE, SOFT
from w2_device import PATTERNS, vibrate, vibrate_digit


ENGINES = ('Motor', 'Feedbackd', 'Visual')
TITLES = dict(timer='Timer', interval='Interval', turn='Turn', urgent='Urgent',
              tap='Tap', notice='Message', alarm='Alarm', downbeat='Downbeat', pulse='Beat')
RANK = dict(pulse=0, downbeat=0, tap=1, notice=2, timer=3, interval=3, turn=4, urgent=5, alarm=6)
PULSES = ('pulse', 'downbeat')


@dataclass
class Cue:
    event: str
    force: bool = False
    preview: bool = False
    digit: int | None = None
    at: float = field(default_factory=time.monotonic)
    cancel: Event = field(default_factory=Event)
    allow_chime: bool = True

    @property
    def priority(self):
        # A preview of an alarm never acquires real alarm privileges.
        return 1.5 if self.preview else RANK[self.event]


class Haptics:
    def init_haptics(self):
        self.current_cue = self.next_cue = None
        self.preview_event, self.preview_digit = 'timer', None
        self.preview_state, self.preview_start = 'Ready', None

    def buzz(self, event, force=False, *, allow_chime=True):
        if event in ('alarm', 'timer', 'urgent') and (self.speech.sound or self.speech.pending):
            if self.speech.curtain:
                self.speech.off(self)
            else:
                self.speech.cancel()
        self.request_cue(Cue(event, force, allow_chime=allow_chime))

    def request_cue(self, cue):
        if self.opts['engine'] == 'Visual' or (self.inbox.is_quiet and not cue.force):
            return 'Quiet' if self.inbox.is_quiet else 'Visual only'
        if not self.target or not self.registry.supports('motor'):
            return 'No motor'
        if (self.ringing and (cue.event != 'alarm' or cue.preview)) or (
                cue.priority <= 1 and cue.at - self.last_buzz < .09):
            return 'Busy'
        current = self.current_cue
        if current:
            pending = self.next_cue or (None if current.cancel.is_set() else current)
            if pending and pending.priority >= cue.priority:
                return 'Busy'
            # Never queue low-value touches or metronome pulses behind a stop.
            if not pending and cue.priority <= 1:
                return 'Busy'
            if pending and pending.preview:
                self.stop_preview('Interrupted')
            current.cancel.set()
            self.next_cue = cue
        else:
            self.start_cue(cue)
        return 'Playing'

    def start_cue(self, cue):
        self.current_cue = cue
        pulse = cue.event in PULSES
        if not pulse and not cue.preview:
            self.last_buzz = time.monotonic()
        engine = self.opts['engine']
        self.chiming = bool(self.opts['chime'] and cue.allow_chime and not pulse
                            and not cue.preview and cue.event != 'tap'
                            and engine == 'Motor' and not self.media_busy())

        def finished(ok):
            self.current_cue = None
            self.chiming = False
            if cue.preview and not cue.cancel.is_set():
                if ok == 'Motor' and engine == 'Feedbackd':
                    self.preview_state = 'Motor fallback'
                else:
                    self.preview_state = 'Finished' if ok else 'Motor unavailable'
            if pulse and not cue.preview:
                self.beat_fault = not ok
            pending, self.next_cue = self.next_cue, None
            if pending:
                if time.monotonic() - pending.at < 1 and (pending.preview or pending.event != 'alarm' or self.ringing):
                    result = self.request_cue(pending)
                    if pending.preview:
                        self.preview_state = result
                elif pending.preview:
                    self.preview_state = 'Try again'

        if cue.digit is None:
            self.submit('vibration', vibrate, (cue.event, self.opts['haptic'], engine, self.chiming, cue.cancel), finished)
        else:
            self.submit('vibration', vibrate_digit, (cue.digit, self.opts['haptic'], cue.cancel), finished)

    def cancel_cues(self, matches):
        if self.next_cue and matches(self.next_cue):
            self.next_cue = None
        if self.current_cue and matches(self.current_cue):
            self.current_cue.cancel.set()

    def preview(self, event, digit=None):
        self.preview_event, self.preview_digit = event, digit
        self.push('buzzpreview')
        self.play_preview()

    def play_preview(self):
        self.preview_state = self.request_cue(Cue(self.preview_event, preview=True, digit=self.preview_digit))
        self.preview_start = time.monotonic()
        self.dirty = True

    def stop_preview(self, state='Stopped'):
        self.cancel_cues(lambda c: c.preview)
        self.preview_start = None
        self.preview_state = state
        self.dirty = True

    def haptics_tick(self, now):
        if self.inbox.is_quiet or self.opts['engine'] == 'Visual':
            self.cancel_cues(lambda c: not c.force or self.opts['engine'] == 'Visual')
            if self.preview_state == 'Playing':
                self.preview_state = 'Quiet' if self.inbox.is_quiet else 'Visual only'
        if self.page == 'buzzpreview' and self.preview_start is not None:
            if self.dimmed:
                self.stop_preview()
            elif now-self.preview_start >= .32*self.preview_shape()[1] + .45:
                self.preview_start = None
                self.dirty = True
            else:
                step = int((now-self.preview_start)/.32)
                if getattr(self, 'preview_step', None) != step:
                    self.preview_step = step
                    self.dirty = True

    def preview_shape(self):
        if self.preview_digit is not None:
            return (65, self.preview_digit) if self.preview_digit else (360, 1)
        return PATTERNS[self.preview_event]

    def draw_buzzpreview(self, now):
        self.header('Pattern')
        digit = self.preview_digit
        title = TITLES[self.preview_event] if digit is None else f'Digit {digit}'
        duration, count = self.preview_shape()
        self.text(200, 128, title, 30, width=265)
        # Stretch the visual score for readability even for a 22 ms tap.
        active = self.preview_start is not None
        position = int((now-self.preview_start)/.32) if active else count
        gap = 9
        span = min(320 if self.panel.square else 272, (32 + duration//3 + gap)*count-gap)
        for n in range(count):
            x = 200-span//2+round(n*(span+gap)/count)
            right = 200-span//2+round((n+1)*(span+gap)/count)-gap
            r = 17 if n == position else 11
            self.d.rounded_rectangle((x, 182-r, right, 182+r), 7,
                                     GOLD if n == position else MINT if n < position else SLATE)
        kind = 'short' if duration < 100 else 'long'
        self.text(200, 222, f'{count} {kind} pulse' + ('s' if count > 1 else ''), 19, SOFT)
        state = self.preview_state
        if state in ('Playing', 'Finished'):
            engine = 'Motor' if digit is not None else self.opts['engine']
            state = engine + ' · ' + state
        self.text(200, 257, state, 17, GOLD if state == 'Motor unavailable' else MINT, width=260)
        if active or self.preview_state == 'Playing':
            self.row_chip(315, 208, 'Stop', self.stop_preview, CARD, PINK, height=50)
        else:
            self.row_chip(315, 208, 'Replay', self.play_preview, CARD, MINT, height=50)

    def draw_patterns(self, now):
        self.dial_menu('Patterns', [('hand', title, 'Play', lambda key=event: self.preview(key))
                                    for event, title in TITLES.items()])

    def draw_haptics(self, now):
        o = self.opts
        motor = o['engine'] == 'Motor'
        self.dial_menu('Haptics', [
            ('sliders', 'Engine', o['engine'], lambda: self.cycle('engine', ENGINES)),
            ('graph', 'Strength' if motor else 'Motor strength', o['haptic'],
             lambda: self.cycle('haptic', ('Light', 'Medium', 'Strong'))),
            ('hand', 'Tap feedback', 'On' if o['taps'] else 'Off', lambda: self.cycle('taps')),
            ('bell', 'Test buzz', 'Play', lambda: self.preview('timer')),
            ('hand', 'Patterns', '›', lambda: self.push('patterns')),
            ('clock', 'Haptic time', '›', lambda: self.push('touchclock')),
        ])
