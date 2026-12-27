"""Session-only, offline Explore speech on the W2's named speaker."""
from pathlib import Path
import re
import subprocess as sp
import time

from w2_minis import CATALOG
from w2_registry import Registry

# Never hand screen strings, inbox text, names, timer titles or arbitrary app
# labels to a reader. Only this vocabulary and selected typed values can leave.
LABELS = frozenset({
    'Access', 'Accessibility', 'Add one to counter', 'Add timer', 'All tasks', 'All timers',
    'Always on', 'Analog', 'App buttons', 'Apps', 'Automations', 'Back', 'Battery', 'Briefing',
    'Brightness', 'By app', 'Calendar', 'Cancel', 'Check timer', 'Clock', 'Connections',
    'Controls', 'Convert', 'Countdown', 'Customize', 'Date & time', 'Date math', 'Departure',
    'Digital', 'Dim after', 'Dim clock', 'Directory', 'Display', 'Done', 'Explore', 'Face', 'Find',
    'Face studio', 'Date', 'Next alarm', 'Unread', 'Steps', 'Next due', 'Weather', 'Music', 'Today', 'Favorite', 'Fields', 'Gestures', 'Glances', 'Haptic time', 'Hide now', 'High contrast',
    'Inbox', 'Key focus', 'Large text', 'Live shortcuts', 'Live tasks', 'Lock', 'More',
    'Navigation', 'Next apps', 'Nightstand', 'On wake', 'Options', 'Pause', 'Personalize',
    'Phone apps', 'Phone editor', 'Photo', 'Playback', 'Power', 'Preview', 'Privacy',
    'Raise to wake', 'Repeat', 'Reset', 'Reset layout', 'Resume', 'Retry', 'Return to clock',
    'Reverse wrist', 'Settings', 'Sound & haptics', 'Split bill', 'Spoken labels', 'Start',
    'Start tea timer', 'Stopwatch', 'Style', 'System', 'Tap to wake', 'Tap wake', 'Tea', 'Time',
    'Time remaining', 'Timer', 'Timer limit', 'Turn off', 'Turn on', 'Undo', 'Use on face',
    'Wake', 'Workout', 'World time', 'Wrist', 'Mini apps', 'App settings', 'Review access',
    'Keep setup', 'View timer', 'Duration', 'Restart', 'Dismiss',
    'Watch settings', 'Vibration only', 'Visual only', 'Timer alerts',
    'Enable', 'Keep count', 'Erase data', 'Show steps', 'Shortcuts', 'Glance', 'Top field', 'Bottom field',
    *(app.title for app in CATALOG.values()),
})
APPS = {a.page: a.title for a in Registry().index.values()}
APPS.update({k:a.title for k,a in CATALOG.items()})
DARK_PAGES = frozenset(('home', 'launcher', 'settings', 'display', 'access', 'timer'))
CARD = 'mt6580mt6350'
TEST = 'Watch speaker. Can you hear me?'


def phrase(page, spec):
    if page == 'timers' and spec.role not in ('link', 'switch') and spec.name not in ('Back', 'Add timer'):
        return 'Timer'
    if spec.key.startswith('open.') and spec.key[5:] in APPS:
        return APPS[spec.key[5:]]
    name = ' '.join(spec.name.split())
    aliases = {'More ↓': 'More', 'Top ↑': 'Top', 'Aa': 'Text test', 'Count +1': 'Counter',
               '+1 min': 'Add one minute', 'Tea · 3 min': 'Three minute tea', 'Digital ✓': 'Digital selected',
               'Analog ✓': 'Analog selected'}
    if name in aliases:
        return aliases[name]
    if page == 'timer' and re.fullmatch(r'[+-](?:10|60)s', name):
        return ('Add ' if name[0] == '+' else 'Subtract ') + name[1:-1] + ' seconds'
    if page == 'wakeprivacy' and name.startswith('Cover · '):
        delay = {'Off': 'Off', 'At dim': 'At dim', '15 sec': '15 seconds',
                 '1 min': '1 minute', '5 min': '5 minutes'}.get(name.removeprefix('Cover · '))
        if delay:
            return 'Cover. ' + delay
    if page == 'favorites' and name in APPS.values():
        return name + ('. Selected' if spec.value == '✓' else '')
    if name not in LABELS:
        return 'Control'
    value = spec.value
    if page in ('timer', *CATALOG) and name in ('Time remaining','View timer','Duration') and re.fullmatch(r'\d\d:[0-5]\d', value, re.ASCII):
        minutes, seconds = map(int, value.split(':'))
        return f'Time remaining. {minutes} minute{"s" if minutes != 1 else ""}. {seconds} seconds.'
    if name == 'Wrist' and value in ('Left', 'Right'):
        return name + '. ' + value
    if name == 'Favorite' and value in APPS.values():
        return name + '. ' + value
    if name in ('All tasks', 'By app', 'Live tasks') and re.fullmatch('[0-9]{1,3}', value):
        return name + '. ' + value
    if value in ('On', 'Off', 'Auto', 'Digital', 'Analog', 'Resume', 'Check timer'):
        return name + '. ' + value
    if value == '✓':
        return name + '. Selected'
    if name in ('Brightness', 'Dim after', 'Battery') and re.fullmatch('[0-9]{1,3}[%s]', value):
        return name + '. ' + value[:-1] + (' percent' if value.endswith('%') else ' seconds')
    return name


def mixer_ok(output, require_route=True):
    controls = {}
    for block in re.split(r'(?m)^numid=', output):
        name = re.search(r"name='([^']+)'", block)
        value = re.search(r'(?m)^\s*:\s*values=([^\n]+)', block)
        if name and value:
            controls[name[1]] = value[1].strip()
    gain = controls.get('Speaker Playback Volume', '')
    return gain.isdigit() and 0 < int(gain) <= 11 and (not require_route or all(
        controls.get(f'ADDA_DL_CH{n} DL1_CH{n} Switch') == 'on' for n in (1, 2)))


def probe(setup=False):
    """Worker only. Never change gain, repair a lost route or follow the default."""
    if Path('/proc/asound/card0/id').read_text().strip() != CARD:
        return None
    device = Path('/dev/snd/pcmC0D0p').stat()
    def mixer(*args):
        return sp.check_output(['amixer', '-c', CARD, *args], text=True, timeout=2,
                               stdin=sp.DEVNULL, stderr=sp.DEVNULL)
    if setup:
        if not mixer_ok(mixer('contents'), require_route=False):
            return None
        for n in (1, 2):
            mixer('-q', 'cset', f'name=ADDA_DL_CH{n} DL1_CH{n} Switch', '1')
    if mixer_ok(mixer('contents')):
        return device.st_dev, device.st_ino, device.st_rdev


class Utterance:
    """A bounded pipe. No files, microphone, cloud, shell or speech text in argv."""
    def __init__(self, text):
        self.children = []
        if not text.isascii() or not 1 <= len(text) <= 90:
            raise ValueError('Invalid label')
        try:
            synth = sp.Popen(['espeak-ng', '-v', 'en-us', '-s', '160', '-a', '55', '--stdin', '--stdout'],
                             stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
            self.children.append(synth)
            try:
                self.children.append(sp.Popen(['aplay', '-q', '-D', 'plughw:'+CARD+',0'],
                                              stdin=synth.stdout, stdout=sp.DEVNULL, stderr=sp.DEVNULL))
                synth.stdin.write((text+'\n').encode('ascii'))
            finally:
                synth.stdout.close()
                synth.stdin.close()
        except (OSError, ValueError):
            self.stop()
            raise

    def poll(self):
        status = [child.poll() for child in self.children]
        if any(code not in (None, 0) for code in status):
            return False
        return True if None not in status else None

    def stop(self):
        for child in reversed(self.children):
            if child.poll() is None:
                child.kill()
            child.wait()
        self.children.clear()


class Reader:
    """The shell owns speech. Only route inspection happens on a worker."""
    def __init__(self):
        self.route = self.pending = self.sound = self.ready = self.spoken = None
        self.curtain = self.deadline = self.next_check = self.confirm_until = 0
        self.generation = 0
        self.armed = 0
        self.entering = False
        self.status = ''

    def cancel(self):
        self.generation += 1
        self.armed = 0
        self.entering = False
        if self.sound:
            self.sound.stop()
        self.pending = self.sound = self.spoken = None
        self.deadline = 0

    def off(self, w, reason=''):
        dark = self.curtain
        self.cancel()
        self.route = self.ready = None
        self.curtain = self.confirm_until = 0
        self.status = reason
        w.dirty = True
        if dark and not w.ringing and not w.link.find.ringing:
            w.hide_content()

    def escape(self, w):
        self.cancel()
        self.curtain = 0
        w.focus = -1
        w.face_press = None
        w.page_generation += 1
        w.buttons = []
        w.last = time.monotonic()
        w.dirty = True

    def block(self, w):
        if not w.target:
            return 'Watch only'
        if w.opts['private_audio'] or w.inbox.is_quiet or w.mode_dim:
            return 'Speaker blocked'
        if w.concealed or w.dimmed or w.ringing or w.link.find.ringing:
            return 'Screen inactive'
        if w.media_busy() or w.recording or w.phone[2] or w.voice_request:
            return 'Audio busy'
        if w.link.pending or w.link.control.phase or w.link.shot.phase or w.link.app_access.sid:
            return 'Sharing active'
        return ''

    def test(self, w):
        self.off(w)
        self.status = self.block(w)
        if not self.status:
            self.pending = TEST
            self.status = 'Testing speaker'
            self.deadline = time.monotonic()+10

    def enable(self, w):
        if not self.ready or time.monotonic() >= self.confirm_until or self.block(w):
            self.off(w, 'Test again')
            return
        self.route, self.ready = self.ready, None
        w.opts['explore_keys'] = True
        self.status = 'Speech on'
        w.dirty = True

    def arm(self, w):
        if (self.route and w.page == 'spoken' and w.opts['explore_keys'] and not self.block(w)
                and w.inbox.banner_until <= time.monotonic()):
            self.armed = time.monotonic()+10
            w.dirty = True

    def confirm_key(self, w, code):
        # Prove the physical exit works before darkening. Keep the panel
        # visible until playback on the same verified route has completed.
        if (code == w.board.power and self.armed > time.monotonic()
                and not self.available(w, time.monotonic()) and w.page == 'spoken'):
            self.request('Screen curtain. Press power to exit.')
            self.entering = True
        else:
            self.cancel()
        w.focus = -1
        w.last = time.monotonic()
        w.dirty = True

    def request(self, text):
        self.cancel()
        self.pending = text
        self.deadline = time.monotonic()+10

    def inspect(self, w, spec):
        if self.route and w.exploring():
            self.request(phrase(w.page, spec))

    def leave(self, w, page):
        self.cancel()
        self.ready = None
        if not self.route:
            self.status = ''
        if self.curtain and page not in DARK_PAGES:
            self.curtain = 0
            if page != 'ring':
                w.hide_content()

    def available(self, w, now):
        if self.route and not w.opts['explore_keys']:
            return 'Explore off'
        if (self.armed or self.entering) and (w.page != 'spoken' or now < w.inbox.banner_until):
            return 'Curtain cancelled'
        if self.curtain and (now >= self.curtain or w.page not in DARK_PAGES or
                             now < w.inbox.banner_until or not w.exploring()):
            return 'Curtain ended'
        return self.block(w)

    def checked(self, w, generation, result):
        now = time.monotonic()
        if generation != self.generation:
            return
        blocked = self.available(w, now)
        if blocked or not result or (self.route and result != self.route):
            self.off(w, blocked or 'Check speaker')
            return
        if self.pending:
            if now >= self.deadline:
                self.off(w, 'Test again')
                return
            try:
                self.sound = Utterance(self.pending)
            except (OSError, ValueError):
                self.off(w, 'Speech unavailable')
                return
            self.pending = None
            self.playing_route = result
        self.next_check = now + 1

    def tick(self, w, now):
        if not (self.pending or self.sound or self.route or self.ready):
            return
        reason = self.available(w, now)
        if reason or (self.deadline and now >= self.deadline):
            self.off(w, reason or 'Speech timed out')
            return
        if self.armed and now >= self.armed:
            self.cancel()
            w.dirty = True
        if self.ready and now >= self.confirm_until:
            self.off(w, 'Test again')
            return
        if self.sound:
            done = self.sound.poll()
            if done is False:
                self.off(w, 'Check speaker')
                return
            if done:
                self.sound.stop()
                self.sound = None
                self.deadline = 0
                if not self.route:
                    self.ready = self.playing_route
                    self.confirm_until = now+20
                    self.status = 'Did you hear it?'
                elif self.entering:
                    w.go('home')
                    self.curtain = now+30
                    w.buttons = []
                else:
                    self.spoken = w.focus_stamp if w.focus >= 0 else None
                w.dirty = True
        if self.pending or ((self.curtain or self.sound) and now >= self.next_check):
            gen = self.generation
            w.submit('speech-route', probe, (not self.route and bool(self.pending),),
                     lambda result: self.checked(w, gen, result))

