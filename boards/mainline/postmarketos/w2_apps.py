"""PostmarketOS applications in a private X display, composed into the panel viewport."""

import configparser
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import time
from collections import namedtuple

from PIL import Image
from Xlib import X, XK, display, error
from Xlib.ext import damage, xtest

App = namedtuple('App', 'name icon argv')


def reader_position(title):
    """Read MuPDF's final page/count suffix, never numbers in the filename."""
    match = re.search(r' - ([0-9]{1,7})/([0-9]{1,7}) \([0-9.eE+-]+ dpi\)\Z', title or '')
    if match:
        page, total = map(int, match.groups())
        if 1 <= page <= total:
            return page, total

WIDTH, HEIGHT = 304, 248
TERM = [
    'xterm',
    '-geometry',
    '33x16+0+0',
    '-fn',
    '9x15',
    '-bg',
    '#10151d',
    '-fg',
    '#e4fff5',
    '-cr',
    '#6ef8bd',
    '-xrm',
    '*color4: #80bdff',
    '-xrm',
    '*color12: #a1d2ff',
    '-b',
    '3',
    '+sb',
]
WIDE_TERM = ['xterm', '-geometry', '80x32+20+20', '-fn', '7x14',
             '-xrm', '*color1: #ff929d', '-xrm', '*color9: #ffb3b8', *TERM[5:]]


def applications(width=WIDTH):
    """Small layouts for bundled apps. Other installed desktop entries use a larger canvas."""
    term = [f'{(width-6)//9}x16+0+0' if arg == '33x16+0+0' else arg for arg in TERM]
    apps = [
        App(
            'Calc',
            'calc',
            [
                'xcalc',
                '-geometry',
                f'{width}x{HEIGHT}+0+0',
                '-xrm',
                '*Command.height: 18',
                '-xrm',
                '*Command.width: 54',
                '-xrm',
                '*background: #182334',
                '-xrm',
                '*foreground: #e3f7ff',
            ],
        ),
        App('Terminal', 'term', term),
        App('Notes', 'notes', term + ['-e', 'nano', '-L', '/home/watch/notes.txt']),
        App('Monitor', 'graph', term + ['-e', 'htop']),
        App('Browser', 'web', ['dillo', '-g', f'{width}x{HEIGHT}+0+0']),
        App(
            'Analog',
            'clock',
            [
                'xclock',
                '-geometry',
                f'244x244+{(width-244)//2}+2',
                '-bg',
                '#141f29',
                '-fg',
                '#91ffca',
                '-hd',
                '#91ffca',
                '-hl',
                '#91ffca',
                '-norender',
            ],
        ),
        App('Mixer', 'sound', term + ['-e', 'alsamixer']),
    ]
    # Use a normal-size canvas. The default desktop-entry canvas shrinks keys by half.
    for name, icon, cmd, terminal in (
        ('Conky', 'graph', ['conky', '-c', '/etc/w2/conky.conf'], False),
        ('Storage', 'notes', ['ncdu', '-r', str(Path.home())], True),
        ('Calcurse', 'calendar', ['calcurse'], True),
        ('Signal', 'wifi', ['wavemon'], True),
        ('Input', 'hand', ['evtest'], True),
        ('Matchbox', 'keyboard', ['matchbox-keyboard'], False),
        ('Sensors', 'graph', ['monitor-sensor'], True),
        ('GPSD', 'gps', ['cgps', '-s'], True),
        (
            'Release',
            'info',
            [
                'yad',
                '--width=280',
                '--height=200',
                '--title=System release',
                '--text-info',
                '--filename=/etc/os-release',
                '--wrap',
                '--button=Close:0',
            ],
            False,
        ),
    ):
        if shutil.which(cmd[0]):
            prefix = WIDE_TERM if name in ('Storage', 'Calcurse', 'GPSD') else term
            apps.append(App(name, icon, prefix + ['-e'] + cmd if terminal else cmd))
    seen = {a.argv[0] for a in apps} | {
        'uxterm',
        'htop',
        'feh',
        'nsxiv',
        'mupdf-x11',
        'calcurse',
        'ncdu',
    }
    found = set()
    for folder in (Path.home() / '.local/share/applications', Path('/usr/share/applications')):
        for path in sorted(folder.glob('*.desktop')):
            if path.name in found:
                continue
            found.add(path.name)
            cfg = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                if not path.is_file() or path.stat().st_size > 128*1024:
                    continue
                cfg.read(path, encoding='utf-8')
                entry = cfg['Desktop Entry']
                if entry.get('Type') != 'Application' or any(
                    entry.getboolean(k, False) for k in ('Hidden', 'NoDisplay')
                ):
                    continue
                args = [
                    s.replace('%%', '%')
                    for s in shlex.split(entry['Exec'])
                    if s not in ('%f', '%F', '%u', '%U', '%i', '%c', '%k')
                ]
                if not args or args[0] in seen or not shutil.which(args[0]):
                    continue
                if entry.get('TryExec') and not shutil.which(entry['TryExec']):
                    continue
                if not entry['Name'].strip() or not entry['Name'].isprintable():
                    continue
                cmd = term + ['-e'] + args if entry.getboolean('Terminal', False) else args
                apps.append(App(entry['Name'][:80], 'grid', cmd))
                seen.add(args[0])
            except (KeyError, ValueError, OSError, configparser.Error):
                continue
    return apps


class Native:
    """One app at a time. Keep its session alive while a drawer or the clock is visible."""

    def __init__(self, size=(WIDTH, HEIGHT)):
        self.width, self.height = size
        self.left = (400 - self.width)//2
        self.app = self.client = self.server = self.x = None
        self.frame = None
        self.pixels = None
        self.keyboard = False
        self.visible = False
        self.damage = None
        self.changed = True
        self.resync = 0
        self.reads = 0
        self.key_geometry = None
        self.reader_window = None
        self.reader_position = None
        self.reader_width = False
        self.fit_after = None
        self.document = None
        self.wide = self.zoomed = False
        self.offset = (20, 20)
        self.canvas = None

    def track(self):
        try:
            if self.x.has_extension('DAMAGE'):
                self.x.damage_query_version()
                self.damage = self.root.damage_create(damage.DamageReportNonEmpty)
                self.x.sync()
        except (AttributeError, error.XError, RuntimeError):
            self.damage = None

    def drain(self):
        while self.x.pending_events():
            event = self.x.next_event()
            if (event.type == X.ConfigureNotify and self.reader_window is not None
                    and event.window == self.reader_window):
                self.center_reader(event)
            if (event.type == X.PropertyNotify and event.window == self.reader_window):
                self.changed = True
            if getattr(event, 'damage', None) == self.damage:
                self.changed = True

    def center_reader(self, geom):
        # MuPDF can shrink its window after zooming out. There is no WM
        # on this display to keep the margins symmetric.
        x, y = max(0, (self.width - geom.width) // 2), max(0, (self.height - geom.height) // 2)
        if (geom.x, geom.y) != (x, y):
            self.reader_window.configure(x=x, y=y)
            self.x.flush()
        self.changed = True

    def fit_reader(self):
        if self.reader_window is not None:
            # W fits to the current window. MuPDF initially shrink-wraps it
            # inside a margin, and zooming out can shrink it again.
            self.reader_window.configure(x=0, y=0, width=self.width, height=self.height)
            self.x.flush()
            # MuPDF batches ConfigureNotify events. A key in the same
            # batch can be evaluated against the old, narrower viewport.
            self.fit_after = time.monotonic() + .15
            self.next_frame = 0

    def launch(self, app):
        if self.app:
            return
        programs = [app.argv[0], 'Xvfb', 'xauth']
        if app.argv[0] == 'xterm' and '-e' in app.argv:
            programs.append(app.argv[app.argv.index('-e')+1])
        if not all(shutil.which(program) for program in programs):
            raise FileNotFoundError('Tool unavailable')
        self.app = app
        self.wide = self.zoomed = app.argv[:3] == WIDE_TERM[:3]
        self.scale = 2 if (app.icon == 'grid' and app.argv[:2] != TERM[:2]) or self.wide else 1
        self.started = time.monotonic()
        self.visible = False
        self.next_frame = 0
        self.env = dict(os.environ, DISPLAY=':9', XAUTHORITY='/run/w2/Xauthority')
        if app.argv[0] in ('yad', 'yad-settings', 'yad-icon-browser'):
            # Keep the editor and all YAD clients on the same persistent backend
            # without requiring a desktop session or a dconf service.
            self.env['GSETTINGS_BACKEND'] = 'keyfile'
        if app.argv[0] == 'matchbox-keyboard':
            self.env['MB_KBD_CONFIG'] = '/etc/w2/matchbox.xml'
        auth = Path(self.env['XAUTHORITY'])
        auth.touch(mode=0o600)
        subprocess.run(
            ['xauth', '-f', str(auth)],
            env=self.env,
            check=True,
            timeout=4,
            input=f'add :9 . {secrets.token_hex(16)}\n'.encode(),
        )
        self.server = subprocess.Popen(
            [
                'Xvfb',
                ':9',
                '-nolisten',
                'tcp',
                '-auth',
                str(auth),
                '-screen',
                '0',
                f'{self.width*self.scale}x{self.height*self.scale}x24',
                '-extension',
                'GLX',
                '-noreset',
            ],
            env=self.env,
            start_new_session=True,
        )

    @staticmethod
    def stop_group(job):
        if job is None:
            return
        # A launcher may already have exited while its children still own the display.
        if isinstance(job.pid, int):
            try:
                os.killpg(job.pid, signal.SIGTERM)
                job.wait(timeout=1)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                pass
            try:
                os.killpg(job.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            job.wait()

    def close(self):
        if self.x:
            try:
                self.x.close()
            except (OSError, error.ConnectionClosedError):
                pass
        self.stop_group(self.client)
        self.stop_group(self.server)
        self.__init__((self.width, self.height))

    def poll(self, now, visible):
        if not self.app:
            return False
        if self.server.poll() is not None:
            raise RuntimeError('X server stopped')
        if not self.x:
            if now - self.started > 25:
                raise TimeoutError('X server timeout')
            if not Path('/tmp/.X11-unix/X9').exists():
                return False
            try:
                self.x = display.Display(':9')
            except error.DisplayConnectionError:
                return False
            self.root = self.x.screen().root
            self.track()
            self.client = subprocess.Popen(self.app.argv, env=self.env, start_new_session=True,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if self.client.poll() is not None:
            if self.app.icon == 'pdf' and not self.reader_position:
                raise RuntimeError('Cannot read document')
            if self.client.returncode == 0:
                self.close()
                return True
            raise RuntimeError(f'{self.app.name} exited ({self.client.returncode})')
        if not visible:
            self.changed = True
            self.next_frame = 0
            return False
        if self.damage or self.reader_window is not None:
            self.drain()
        if self.fit_after is not None and now >= self.fit_after:
            self.fit_after = None
            self.key('W')
        if now < self.next_frame:
            return False
        if self.visible and self.damage and not self.changed and now < self.resync and self.next_frame:
            return False
        self.next_frame = now + (0.10 if self.damage else 0.32)
        if not self.visible:
            windows = [
                w
                for w in self.root.query_tree().children
                if w.get_attributes().map_state == X.IsViewable
            ]
            if not windows and self.app.name != 'Conky':
                if now - self.started > 45:
                    raise TimeoutError('No application window')
                return False
            if windows:
                windows[-1].set_input_focus(X.RevertToParent, X.CurrentTime)
                if self.app.icon == 'pdf':
                    self.reader_window = windows[-1]
                    self.reader_window.change_attributes(event_mask=X.StructureNotifyMask | X.PropertyChangeMask)
                    self.center_reader(self.reader_window.get_geometry())
                if self.app.argv and self.app.argv[0] == 'matchbox-keyboard':
                    # Matchbox draws a fixed-size pixmap. Resizing its X
                    # window tiles it. Fit the mapped client in the shell.
                    geometry = windows[-1].get_geometry()
                    self.key_geometry = self.fit_keyboard(geometry)
            self.visible = True
        if self.damage:
            # Clear first so changes during GetImage generate a new event.
            self.x.damage_subtract(self.damage)
            self.changed = False
            self.resync = now + 8
        self.reads += 1
        size = (self.width * self.scale, self.height * self.scale)
        data = self.root.get_image(0, 0, *size, X.ZPixmap, 0xFFFFFFFF).data
        previous = self.reader_position
        if self.reader_window is not None:
            position = reader_position(self.reader_window.get_wm_name())
            if position:
                self.reader_position = position
            elif not previous and now - self.started > 45:
                raise RuntimeError('Page information unavailable')
        if data == getattr(self, 'pixels', None):
            return previous != self.reader_position
        self.pixels = data
        self.frame = Image.frombytes('RGB', size, data, 'raw', 'BGRX')
        if self.key_geometry:
            src, dst = self.key_geometry
            x, y, w, h = dst
            keys = self.frame.crop(src).resize((w, h), Image.Resampling.LANCZOS)
            self.frame = Image.new('RGB', size, '#080c12')
            self.frame.paste(keys, (x, y))
        if self.wide:
            self.canvas = self.frame
            self.viewport()
        elif self.scale > 1:
            self.frame = self.frame.resize((self.width, self.height), Image.Resampling.BILINEAR)
        return True

    def viewport(self, dx=0, dy=0):
        if self.canvas is None:
            return
        if not self.zoomed:
            self.frame = self.canvas.resize((self.width, self.height), Image.Resampling.LANCZOS)
            return
        x, y = self.offset
        x = max(0, min(self.canvas.width - self.width, x - dx))
        y = max(0, min(self.canvas.height - self.height, y - dy))
        self.offset = x, y
        self.frame = self.canvas.crop((x, y, x + self.width, y + self.height))

    def toggle_zoom(self):
        self.zoomed = not self.zoomed
        if self.zoomed:
            self.offset = (20, 20)
        self.viewport()

    def fit_keyboard(self, g):
        zoom = min(self.width / g.width, self.height / g.height)
        w, h = round(g.width * zoom), round(g.height * zoom)
        return ((g.x, g.y, g.x + g.width, g.y + g.height),
                ((self.width - w) // 2, (self.height - h) // 2, w, h))

    def pointer(self, x, y, button=1):
        if not self.visible:
            return
        if self.key_geometry:
            (left, top, right, bottom), (ox, oy, w, h) = self.key_geometry
            if not (ox <= x < ox + w and oy <= y < oy + h):
                return
            x = left + (x - ox) * (right - left) // w
            y = top + (y - oy) * (bottom - top) // h
        x, y = min(self.width - 1, max(0, x)), min(self.height - 1, max(0, y))
        if self.zoomed:
            x, y = x + self.offset[0], y + self.offset[1]
        else:
            x, y = x * self.scale, y * self.scale
        xtest.fake_input(self.x, X.MotionNotify, x=x, y=y)
        for event in (X.ButtonPress, X.ButtonRelease):
            xtest.fake_input(self.x, event, button)
        self.x.flush()
        self.next_frame = 0

    def pan(self, x, y, dx, dy):
        if not self.visible:
            return
        xtest.fake_input(
            self.x, X.MotionNotify, x=max(0, min(self.width - 1, x)), y=max(0, min(self.height - 1, y))
        )
        xtest.fake_input(self.x, X.ButtonPress, 1)
        xtest.fake_input(
            self.x, X.MotionNotify, x=max(0, min(self.width - 1, x + dx)), y=max(0, min(self.height - 1, y + dy))
        )
        xtest.fake_input(self.x, X.ButtonRelease, 1)
        self.x.flush()
        self.next_frame = 0

    def key(self, name, ctrl=False):
        if not self.visible:
            return
        if name in ('+', '-'):
            self.fit_after = None
        keysym = ord(name) if len(name) == 1 else XK.string_to_keysym(name)
        code = self.x.keysym_to_keycode(keysym)
        if not code:
            return
        modifiers = []
        if ctrl:
            modifiers.append(self.x.keysym_to_keycode(XK.XK_Control_L))
        if self.x.keycode_to_keysym(code, 1) == keysym:
            modifiers.append(self.x.keysym_to_keycode(XK.XK_Shift_L))
        for key in modifiers + [code]:
            xtest.fake_input(self.x, X.KeyPress, key)
        for key in [code] + modifiers[::-1]:
            xtest.fake_input(self.x, X.KeyRelease, key)
        self.x.flush()
        self.next_frame = 0
