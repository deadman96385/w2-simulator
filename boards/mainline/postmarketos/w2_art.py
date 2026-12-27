"""OLED palette and reusable 400px drawing primitives."""
from functools import lru_cache
from w2_text import shorten
from w2_shaping import Layout, backend, complex_text
from math import cos, sin, tau
from PIL import Image, ImageDraw, ImageFont

INK = '#080c12'
CARD = '#18212d'
SLATE = '#263344'
TEXT = '#f1f6fc'
SOFT = '#a8b6ca'
MINT = '#69efb3'
BLUE = '#80bdff'
ORANGE = '#ffad6d'
LILAC = '#c5a2ff'
PINK = '#ff8198'
RED = '#ff5b58'
GOLD = '#ffdc75'
ACCENTS = (MINT, BLUE, ORANGE, LILAC, PINK, GOLD)


class WatchFont(ImageFont.FreeTypeFont):
    def __init__(self, size, bold):
        super().__init__(font_path(bold), size, layout_engine=ImageFont.Layout.BASIC)
        self.bold = bold

    def font_variant(self):
        # Reader workers use independent FreeType faces.
        return WatchFont(self.size, self.bold)

    def getlength(self, text, *args, **kwargs):
        if complex_text(text) and backend():
            with Layout(text, self.size, self.bold) as run:
                return run.width
        return super().getlength(text, *args, **kwargs)

    def getbbox(self, text, mode='', direction=None, features=None, language=None,
                stroke_width=0, anchor=None):
        if anchor in ('mm', 'lm', 'rm') and complex_text(text) and backend():
            with Layout(text, self.size, self.bold) as run:
                return run.box(0, 0, anchor)
        return super().getbbox(text, mode, direction, features, language, stroke_width, anchor)


@lru_cache(2)
def font_path(bold):
    name = 'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'
    return ImageFont.truetype(name, 16, layout_engine=ImageFont.Layout.BASIC).path


# Use canonical control strings only. Arbitrary document text, search strings,
# messages and predictions must never become mask cache keys.
_CONTROLS = {s: s for s in (
    '›', 'Cancel', '+', 'Play', '−', 'More  ↓', 'Edit', 'Save', 'Off', 'Timer',
    'Brightness', 'Back', 'Today', 'Notes', 'Start', 'Inbox', 'Power', 'Battery',
    'Volume', 'Quiet', 'Torch', 'Modes', 'Retry', '—', 'Terminal', 'Resume',
    'Reset', 'Find', 'Done', 'Go', 'QWERTY', 'T9', 'Hide', 'Audio', 'Stop',
    'Pause', 'Next', 'Settings', 'Music', 'Alarm', 'Close', 'On', 'Add',
    'Stopwatch', 'More', 'OK', 'Calendar', 'All', 'Options', 'Home', 'Delete',
    'Refresh', 'Select', 'Remove', 'Zoom', 'Fit', 'Map', 'Info', 'Search',
    'Tools', 'Phone', 'Wi-Fi', 'Bluetooth', 'Watch', 'Clear', 'Library', 'Record',
    'Export', 'Share', 'Accept', 'Decline', 'Reader', 'Companion', 'History',
    'Current', 'GPS', 'Help', 'Open', 'Undo', 'Skip', 'Calculator', 'Send',
    'Switch', 'System', 'Serial', 'Status', 'USB', 'Disconnect', 'Earlier',
    'Later', 'Speaker', 'Weather', 'Contacts', 'Messages',
)}


@lru_cache(96)
def _control_mask(size, bold, legend, *args, **kwargs):
    # Keep masks independent of the font cache's object lifetime.
    return ImageFont.FreeTypeFont.getmask2(face(size, bold), legend, *args, **kwargs)


class InterfaceFont(WatchFont):
    def getmask2(self, text, *args, **kwargs):
        if type(text) is str and text in _CONTROLS and self.size <= 26:
            try:
                return _control_mask(self.size, self.bold, _CONTROLS[text], *args, **kwargs)
            except TypeError:
                # Pillow accepts unhashable parameters such as a features list.
                pass
        return super().getmask2(text, *args, **kwargs)


@lru_cache(36)
def face(size, bold=True):
    return InterfaceFont(size, bold)


def label(d, x, y, text, size=18, color=TEXT, bold=True, width=None, anchor='mm'):
    font = face(size, bold)
    value = str(text)
    if width:
        value = shorten(value, width, font.getlength)
    if complex_text(value) and backend():
        with Layout(value, size, bold) as run:
            run.paint(d, x, y, anchor, color)
    else:
        d.text((x, y), value, fill=color, font=font, anchor=anchor)


@lru_cache(96)
def symbol(kind, color, size):
    # Icons share a 32-unit grid. Rasterise once so live redraws stay cheap on ARM.
    im = Image.new('RGBA', (96, 96))
    p = ImageDraw.Draw(im)
    def line(*xy):
        p.line([3*n for n in xy], color, 7, joint='curve')
    def circle(x, y, r, solid=False):
        p.ellipse(((x-r)*3, (y-r)*3, (x+r)*3, (y+r)*3), color if solid else None, color, 6)
    def box(x, y, w, h, r=3):
        p.rounded_rectangle((3*x, 3*y, 3*(x+w), 3*(y+h)), r*3, outline=color, width=6)
    if kind == 'gear':
        circle(16,16,10)
        circle(16,16,4)
        for i in range(8):
            a=i*tau/8
            line(16+10*cos(a),16+10*sin(a),16+14*cos(a),16+14*sin(a))
    elif kind == 'mic':
        box(11,2,10,18,5)
        p.arc((20,13,76,72),0,180,color,7)
        line(16,24,16,30)
        line(10,30,22,30)
    elif kind == 'wifi':
        for r in (12,21,30):
            p.arc((48-r*2,82-r*2,48+r*2,82+r*2),225,315,color,7)
        circle(16,27,2,True)
    elif kind == 'bt':
        line(6,8,24,23,15,30,15,2,24,9,6,24)
    elif kind == 'gps':
        circle(16,16,11)
        circle(16,16,4,True)
        line(16,1,16,6)
        line(16,26,16,31)
        line(1,16,6,16)
        line(26,16,31,16)
    elif kind == 'photo':
        box(2,5,28,22)
        circle(10,12,3,True)
        line(4,23,11,17,16,22,23,14,29,21)
    elif kind == 'hand':
        line(10,16,10,6,13,4,16,6,16,13,24,15,27,18,24,29,12,29,3,17,5,14,10,18)
    elif kind == 'radio':
        box(2,10,28,17)
        line(6,10,24,2)
        circle(11,19,5)
        line(20,16,26,16)
        line(20,21,26,21)
    elif kind == 'bell':
        p.arc((21, 15, 75, 72), 180, 360, color, 7)
        line(8, 14, 8, 18, 5, 23, 27, 23, 24, 18, 24, 14)
        line(13, 27, 19, 27)
    elif kind == 'play':
        p.polygon([(22, 12), (82, 48), (22, 84)], fill=color)
    elif kind == 'grid':
        for x in (9, 23):
            for y in (9, 23):
                box(x-5, y-5, 10, 10)
    elif kind in ('clock', 'timer', 'stop'):
        circle(16, 18, 11)
        line(16, 11, 16, 18, 21, 21)
        if kind != 'clock':
            line(12, 3, 20, 3)
            line(24, 9, 27, 6)
    elif kind == 'calendar':
        box(4, 6, 24, 22, 4)
        line(5, 13, 27, 13)
        for x in (11, 21):
            line(x, 3, x, 9)
            circle(x, 20, 1.6, True)
    elif kind == 'power':
        box(3, 9, 24, 14)
        line(30, 14, 30, 18)
        for x in (8, 13, 18):
            line(x, 13, x, 19)
    elif kind == 'calc':
        line(4, 9, 14, 9)
        line(9, 4, 9, 14)
        line(19, 9, 29, 9)
        line(5, 19, 13, 27)
        line(5, 27, 13, 19)
        for y in (21, 26):
            line(19, y, 29, y)
    elif kind == 'term':
        line(4, 7, 13, 16, 4, 25)
        line(15, 25, 28, 25)
    elif kind == 'notes':
        box(6, 3, 20, 26)
        for y in (10, 16, 22):
            line(10, y, 20 if y == 22 else 23, y)
    elif kind == 'graph':
        line(2, 17, 9, 17, 13, 6, 19, 26, 23, 14, 30, 14)
    elif kind == 'web':
        circle(16, 16, 13)
        p.ellipse((33, 9, 63, 87), outline=color, width=6)
        line(3, 16, 29, 16)
    elif kind in ('sound', 'sliders'):
        for y, x in ((7, 12), (16, 21), (25, 14)):
            line(3, y, x-3, y)
            circle(x, y, 3)
            line(x+3, y, 29, y)
    elif kind == 'heart':
        line(16, 28, 5, 17, 4, 12, 6, 7, 11, 6, 16, 10, 21, 6, 26, 7, 28, 12, 27, 17, 16, 28)
    elif kind == 'music':
        line(10, 24, 10, 8, 26, 5, 26, 21)
        line(10, 13, 26, 10)
        circle(7, 24, 4, True)
        circle(23, 21, 4, True)
    elif kind == 'person':
        circle(16, 10, 6)
        p.arc((15, 55, 81, 114), 180, 360, color, 7)
    elif kind == 'phone':
        line(4, 8, 9, 4, 14, 10, 10, 14, 18, 22, 22, 18, 28, 23,
             24, 28, 17, 26, 6, 15, 4, 8)
    elif kind == 'message':
        line(4, 5, 28, 5, 28, 23, 15, 23, 8, 28, 8, 23, 4, 23, 4, 5)
        line(9, 11, 22, 11)
        line(9, 17, 17, 17)
    elif kind == 'video':
        box(3, 9, 19, 15)
        line(22, 14, 29, 10, 29, 23, 22, 19)
    elif kind == 'moon':
        p.arc((9, 9, 87, 87), 22, 248, color, 7)
        p.arc((31, -4, 100, 64), 51, 175, color, 7)
    elif kind == 'sun':
        circle(16, 16, 7)
        for i in range(8):
            dx, dy = cos(i*tau/8), sin(i*tau/8)
            line(16+10*dx, 16+10*dy, 16+14*dx, 16+14*dy)
    elif kind == 'lamp':
        line(6, 4, 26, 4, 26, 10, 21, 15, 21, 28, 11, 28, 11, 15, 6, 10, 6, 4)
        line(6, 10, 26, 10)
        circle(16, 19, 1.5, True)
    elif kind == 'refresh':
        p.arc((14,14,82,82), -35, 263, color, 7)
        line(11, 2, 17, 5, 12, 10)
    elif kind == 'download':
        line(16, 3, 16, 21)
        line(8, 13, 16, 21, 24, 13)
        line(4, 23, 4, 28, 28, 28, 28, 23)
    elif kind == 'minus':
        line(5, 16, 27, 16)
    elif kind == 'plus':
        line(16, 5, 16, 27)
        line(5, 16, 27, 16)
    elif kind == 'back':
        line(20, 6, 10, 16, 20, 26)
    elif kind == 'close':
        line(7, 7, 25, 25)
        line(7, 25, 25, 7)
    elif kind == 'trash':
        line(4, 8, 28, 8)
        line(12, 8, 12, 4, 20, 4, 20, 8)
        line(7, 9, 9, 28, 23, 28, 25, 9)
        for x in (13, 19):
            line(x, 13, x, 23)
    elif kind == 'info':
        circle(16, 16, 13)
        circle(16, 10, 1.5, True)
        line(16, 14, 16, 23)
    elif kind == 'keyboard':
        box(2, 6, 28, 20)
        for x in range(7, 27, 6):
            for y in (12, 17):
                circle(x, y, 1.2, True)
        line(10, 22, 22, 22)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def glyph(im, x, y, kind, color=TEXT, size=32):
    icon = symbol(kind, color, size)
    im.paste(icon, (x-size//2, y-size//2), icon)


def rim_segment(d, start, stop, color, width=5):
    # Clip five straight edges to the interval measured clockwise from noon.
    lo = 3 + width//2
    hi = 399-lo
    n = 4*(hi-lo)
    a, b = round(n*start), round(n*stop)
    path = []
    x, y = 200, lo
    for dx, dy, length in ((1, 0, hi-200), (0, 1, hi-lo), (-1, 0, hi-lo),
                           (0, -1, hi-lo), (1, 0, 200-lo)):
        if max(0, a) < min(length, b):
            if not path:
                path.append((x+dx*max(0, a), y+dy*max(0, a)))
            path.append((x+dx*min(length, b), y+dy*min(length, b)))
        x, y = x+dx*length, y+dy*length
        a, b = a-length, b-length
    if path:
        d.line(path, color, width, joint='curve')


def dial(d, ratio, color, inset=9, *, square=False):
    if square:
        rim_segment(d, 0, 1, SLATE)
        rim_segment(d, 0, ratio, color)
        return
    box = (inset, inset, 399-inset, 399-inset)
    d.arc(box, -90, 270, SLATE, 5)
    if ratio > 0:
        d.arc(box, -90, -90+360*min(1, ratio), color, 5)


def dots(d, index, count, y=356):
    for i in range(count):
        x = 200 + (i-(count-1)/2)*18
        r = 5 if i == index else 3
        d.ellipse((x-r, y-r, x+r, y+r), MINT if i == index else SOFT)
