"""Data-only watch faces. Shared validation, logical geometry and painting for the studio and watch."""
import base64
from dataclasses import dataclass
import io
import json
import math
import re
import struct
import unicodedata

from PIL import Image, ImageDraw

from w2_art import INK, CARD, SLATE, TEXT, face, label
from w2_layout import Panel
from w2_minis import CATALOG, FIELD_IDS
from w2_shaping import Layout, backend, complex_text

LIMIT = 256 * 1024
BUFFER = 400 * 400 * 4
# Two frames plus the old image, incoming decoded image and its RGBA conversion.
SWAP_LIMIT = 5 * BUFFER
FIELDS = ('calendar', 'power', 'timer', 'world', 'alarm', 'sensors', 'weather', 'music',
          'workout', 'inbox', 'today', 'schedule')
SAMPLE = dict(zip(FIELDS, ('SAT 26 DEC', '82%', '04:35', 'London  16:30', 'Mon 07:15',
                           '7,528 steps', '18°  Clear', 'Morning light', 'Walk  17:20',
                           '3 unread', 'Today · 26 Dec', 'Gym  20:30')))
FIELDS += FIELD_IDS
SAMPLE.update({k: app.sample for k,app in CATALOG.items()})
NAMES = ('Orbit', 'Signal')


def preset(name):
    analog = name == 'Orbit'
    return dict(version=1, name=name, panels=['circle', 'square'],
                foreground=dict(style='Analog' if analog else 'Digital', x=200, y=178,
                                size=66 if analog else 76, ticks='Hours' if analog else 'All',
                                accent='#ffb675' if analog else '#75edcd', backdrop='#101827'),
                ambient=dict(y=196, size=54, ink='#8b9eab'),
                upper=dict(field='calendar', x=200, y=78, width=184, fallback='Date'),
                lower=dict(field='power' if analog else 'timer', x=200, y=278, width=184,
                           fallback='Battery' if analog else 'Timer'), artwork=None)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def keys(row, names, which):
    require(type(row) is dict and set(row) == set(names.split()), 'Invalid '+which)


def number(value, lo, hi, which):
    require(type(value) is int and lo <= value <= hi, f'{which} {lo}–{hi}')


def check_text(value, name, width):
    require(isinstance(value, str) and 0 < len(value) <= 24 and value == value.strip()
            and all(not unicodedata.category(c).startswith('C') and c.isprintable() for c in value),
            'Invalid '+name)
    if not value.isascii():
        require(complex_text(value) and backend(), name+' needs fonts')
        with Layout(value, 18, True) as run:
            require(not run.missing, name+' missing glyph')
    require(face(18).getlength(value) <= width, name+' too wide')


def color(value, light, which):
    require(isinstance(value, str) and re.fullmatch('#[0-9A-Fa-f]{6}', value), 'Invalid '+which)
    red, green, blue = bytes.fromhex(value[1:])
    brightness = .2126*red+.7152*green+.0722*blue
    require(brightness >= 130 if light else brightness <= 45, 'Low contrast '+which)


def artwork(item):
    if item is None:
        return None
    keys(item, 'name png', 'artwork')
    name = item['name']
    require(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,20}\.png', name),
            'Invalid PNG name')
    try:
        require(isinstance(item['png'], str) and len(item['png']) < LIMIT, name+' too large')
        raw = base64.b64decode(item['png'], validate=True)
        require(raw.startswith(b'\x89PNG\r\n\x1a\n') and raw[12:16] == b'IHDR', 'Invalid PNG')
        width, height = struct.unpack('>II', raw[16:24])
        require(1 <= width <= 400 and 1 <= height <= 400 and
                3*BUFFER + 8*width*height <= SWAP_LIMIT, name+' over budget')
        # Authoring strips metadata. Allow only a single raster and its palette.
        offset = 8
        while offset < len(raw):
            size = int.from_bytes(raw[offset:offset+4], 'big')
            kind = raw[offset+4:offset+8]
            require(kind in (b'IHDR', b'PLTE', b'tRNS', b'IDAT', b'IEND'), 'Unsupported PNG')
            offset += 12+size
            if kind == b'IEND':
                break
        require(offset == len(raw) and kind == b'IEND', 'Invalid PNG')
        with Image.open(io.BytesIO(raw), formats=['PNG']) as image:
            require(image.size == (width, height), 'PNG size changed')
            image.verify()
        with Image.open(io.BytesIO(raw), formats=['PNG']) as image:
            return image.convert('RGBA')
    except (OSError, SyntaxError, ValueError, struct.error, Image.DecompressionBombError) as error:
        raise ValueError(name+' over budget' if 'over budget' in str(error) else 'Check '+name) from error


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), 'Duplicate key')
    return dict(pairs)


def parse(raw):
    require(len(raw) <= LIMIT, 'File over 256 KiB')
    try:
        return json.loads(raw.decode('utf8'), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError('Invalid JSON') from error


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=True)


@dataclass
class Dial:
    data: dict
    boxes: dict
    image: object

    @property
    def decoded(self):
        return self.image.width*self.image.height*4 if self.image else 0


def compile_face(data, panel=None):
    keys(data, 'version name panels foreground ambient upper lower artwork', 'template')
    require(type(data['version']) is int and data['version'] == 1, 'Unknown version')
    check_text(data['name'], 'Name', 188)
    panels = data['panels']
    require(isinstance(panels, list) and 1 <= len(panels) <= 2 and
            all(p in ('circle', 'square') for p in panels) and len(set(panels)) == len(panels),
            'Invalid panels')
    require(panel is None or panel.value in panels, 'Wrong panel')
    fg, dim = data['foreground'], data['ambient']
    keys(fg, 'style ticks accent backdrop x y size', 'foreground')
    keys(dim, 'y size ink', 'ambient')
    require(fg['style'] in ('Analog', 'Digital') and fg['ticks'] in ('All', 'Hours', 'Off'),
            'Invalid style')
    color(fg['accent'], True, 'accent')
    color(fg['backdrop'], False, 'backdrop')
    color(dim['ink'], True, 'ambient')
    number(dim['size'], 36, 70, 'Dim size')
    number(dim['y'], 124, 260, 'Dim y')
    number(fg['x'], 100, 300, 'Clock x')
    number(fg['y'], 134, 226, 'Clock y')
    number(fg['size'], 42, 80, 'Clock size')
    x, y, size = fg['x'], fg['y'], fg['size']
    analog = fg['style'] == 'Analog'
    half = size+6 if analog else math.ceil(face(size).getlength('88:88')/2)+10
    tall = size+6 if analog else size//2+12
    boxes = dict(clock=(x-half, y-tall, x+half, y+tall))
    for key in ('upper', 'lower'):
        slot = data[key]
        keys(slot, 'field x y width fallback', key)
        require(slot['field'] in FIELDS, 'Unknown '+key+' field')
        number(slot['width'], 116, 308, key+' width')
        number(slot['x'], 60, 340, key+' x')
        number(slot['y'], 65, 284, key+' y')
        check_text(slot['fallback'], key, slot['width']-22)
        x, y, half = slot['x'], slot['y'], slot['width']//2
        boxes[key] = x-half, y-22, x+half, y+22
    for key, box in boxes.items():
        require(box[1] >= 43 and box[3] <= 308, key+' hits status or Now')
        for p in panels:
            require(Panel(p).contains(box), key+' clips '+p)
    require(boxes['upper'][3]+4 <= boxes['clock'][1] and boxes['clock'][3]+4 <= boxes['lower'][1],
            'Overlapping fields')
    image = artwork(data['artwork'])
    require(len(encode(data).encode()) <= LIMIT, 'File over 256 KiB')
    return Dial(data, boxes, image)


def paint(im, dial, panel, tm, values, *, ambient=False, contrast=False, twelve=False, departure=None):
    """Paint only the public clock when dim. The shell owns alerts, Now and indicators."""
    data = dial.data
    d = ImageDraw.Draw(im)
    fg, dim = data['foreground'], data['ambient']
    ink = '#ffffff' if contrast else TEXT
    clock = f'{(tm.tm_hour%12 or 12) if twelve else tm.tm_hour:02d}:{tm.tm_min:02d}'
    if ambient:
        d.rectangle((0, 0, 399, 399), 'black')
        label(d, 200, dim['y']+tm.tm_min%9, clock, dim['size'], ink if contrast else dim['ink'])
        return
    accent = ink if contrast else fg['accent']
    d.rectangle((0, 0, 399, 399), 'black' if contrast else fg['backdrop'])
    if dial.image and not contrast:
        im.paste(dial.image, (200-dial.image.width//2, 200-dial.image.height//2), dial.image)
        # Leave the microphone and GPS indicators on a predictable dark surface.
        d.rounded_rectangle((164, 8, 270, 42), 16, INK)
    if fg['ticks'] != 'Off':
        for i in range(0, 60, 5 if fg['ticks'] == 'Hours' else 1):
            major = i%5 == 0
            d.line(panel.tick(i, 13 if major else 6), accent if major or i <= tm.tm_min else SLATE,
                   4 if major else 2)
    x, y, size = fg['x'], fg['y'], fg['size']
    if fg['style'] == 'Analog':
        d.ellipse(dial.boxes['clock'], INK, SLATE, 2)
        def point(n, r):
            angle = math.tau*n/60
            return round(x+math.sin(angle)*r), round(y-math.cos(angle)*r)
        for i in range(0, 60, 5):
            d.line([point(i, size-5), point(i, size-1)], accent if not i%15 else '#869ab5', 3)
        hour = (tm.tm_hour%12+tm.tm_min/60)*5
        d.line([(x,y), point(hour, size*.54)], ink, 8)
        d.line([(x,y), point(tm.tm_min, size*.82)], accent, 4)
        d.ellipse((x-5,y-5,x+5,y+5), ink)
    else:
        d.rounded_rectangle(dial.boxes['clock'], 26, INK)
        label(d, x, y, clock, size, ink)
        d.rounded_rectangle((x-17, y+size//2+2, x+17, y+size//2+6), 2, accent)
    for key in ('upper', 'lower'):
        slot = data[key]
        d.rounded_rectangle(dial.boxes[key], 22, INK if contrast else CARD)
        text = values.get(slot['field']) or slot['fallback']
        if key == 'upper' and departure:
            text = departure.text
            if departure.compact and face(18).getlength(text) > slot['width']-22:
                text = departure.compact
        label(d, slot['x'], slot['y'], text, 18, accent, width=slot['width']-22)
