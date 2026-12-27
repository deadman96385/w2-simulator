"""One Pango layout for measuring, caret placement and painting complex text.

The image provides PangoCairo. Load it only for shaped runs. Desktop previews
without it can still draw the original Pillow interface. Never cache user text.
"""
import ctypes as c
from functools import lru_cache
import re
import sys
from types import SimpleNamespace

from PIL import Image, ImageColor

# Keep the established pixel metrics for ASCII, arrows, bullets and UI symbols.
COMPLEX = re.compile(r'[\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u1fff\u200b-\u200f\u202a-\u202e\u2066-\u2069\u20e3'
                     r'\u2e80-\uffff\U00010000-\U0010ffff]')
PHONE = re.compile(r'\+[0-9](?:[ ()0-9.-]*[0-9])?')
RTL = re.compile(r'[\u0590-\u08ff]')
SAMPLES = ('ليلى +44 20 7946 0123', 'בעוד 250 מ׳ פנה ימינה', 'नमस्ते · क्ष',
           'Café · Cafe\u0301', '👩‍💻   🇺🇸   👍🏿   1️⃣')


def complex_text(value):
    return not value.isascii() and COMPLEX.search(value) is not None


def display_text(value, pos=None):
    """Isolate phone digits in mixed RTL labels. Map the logical caret to UTF-8."""
    value = value.replace('\0', '\ufffd')
    cursor = len(value) if pos is None else pos
    if '+' in value and RTL.search(value):
        for part in reversed(list(PHONE.finditer(value))):
            left, right = part.span()
            value = value[:left] + '\u2066' + value[left:right] + '\u2069' + value[right:]
            cursor += (cursor > left) + (cursor >= right)
    return value.encode('utf8', 'replace'), len(value[:cursor].encode('utf8', 'replace')) if pos is not None else None


class Rect(c.Structure):
    _fields_ = [(key, c.c_int) for key in ('x', 'y', 'width', 'height')]


@lru_cache(1)
def backend():
    # Declare all pointers explicitly for both armv7 and 64-bit hosts.
    obj, integer, double, string = c.c_void_p, c.c_int, c.c_double, c.c_char_p
    api = SimpleNamespace()
    try:
        for library, prefix, entries in (
            ('libpangocairo-1.0.so.0', 'pango_cairo_', (
                ('font_map_get_default', obj), ('show_layout', None, obj, obj))),
            ('libpango-1.0.so.0', 'pango_', (
                ('font_map_create_context', obj, obj), ('layout_new', obj, obj),
                ('font_description_from_string', obj, string),
                ('font_description_set_absolute_size', None, obj, double),
                ('font_description_free', None, obj),
                ('layout_set_font_description', None, obj, obj),
                ('layout_set_single_paragraph_mode', None, obj, integer),
                ('layout_set_text', None, obj, string, integer),
                ('layout_get_pixel_extents', None, obj, obj, obj),
                ('layout_get_cursor_pos', None, obj, integer, obj, obj),
                ('layout_get_unknown_glyphs_count', integer, obj))),
            ('libgobject-2.0.so.0', 'g_object_', (('unref', None, obj),)),
            ('libcairo.so.2', 'cairo_', (
                ('image_surface_create', obj, integer, integer, integer),
                ('image_surface_get_data', obj, obj), ('surface_flush', None, obj),
                ('surface_destroy', None, obj), ('create', obj, obj), ('destroy', None, obj),
                ('set_source_rgba', None, obj, double, double, double, double),
                ('move_to', None, obj, double, double)))):
            lib = c.CDLL(library)
            for name, result, *args in entries:
                fn = getattr(lib, prefix + name)
                fn.restype, fn.argtypes = result, args
                setattr(api, name, fn)
    except (OSError, AttributeError):
        return None
    return api


class Layout:
    def __init__(self, value, size, bold, cursor=None):
        api = backend()
        encoded, index = display_text(value, cursor)
        context = api.font_map_create_context(api.font_map_get_default())
        self.handle = api.layout_new(context)
        api.unref(context)
        desc = api.font_description_from_string(b'DejaVu Sans Bold' if bold else b'DejaVu Sans')
        api.font_description_set_absolute_size(desc, size * 1024)
        api.layout_set_font_description(self.handle, desc)
        api.font_description_free(desc)
        api.layout_set_single_paragraph_mode(self.handle, 1)
        api.layout_set_text(self.handle, encoded, len(encoded))
        ink, logical = Rect(), Rect()
        api.layout_get_pixel_extents(self.handle, c.byref(ink), c.byref(logical))
        self.left, self.top = min(0, ink.x), ink.y
        self.width = max(logical.width, ink.x + ink.width) - self.left
        self.height = ink.height
        self.limit = 2 * size
        self.caret = None
        if index is not None:
            strong = Rect()
            api.layout_get_cursor_pos(self.handle, index, c.byref(strong), None)
            self.caret = round(strong.x / 1024) - self.left

    def __enter__(self):
        return self

    def __exit__(self, *_):
        backend().unref(self.handle)

    @property
    def missing(self):
        return backend().layout_get_unknown_glyphs_count(self.handle)

    def box(self, x, y, anchor):
        left = round(x - {'l': 0, 'm': self.width/2, 'r': self.width}[anchor[0]])
        top = round(y - self.height/2)
        return left, top, left+self.width, top+self.height

    def paint(self, draw, x, y, anchor, color):
        # Clip to the frame before allocating a temporary ARGB32 surface.
        dest = draw._image
        x0, y0, x1, y1 = self.box(x, y, anchor)
        left, top = max(x0, 0), max(y0, 0, round(y - self.limit/2))
        w = min(dest.width, x1) - left
        h = min(dest.height, y1, round(y + self.limit/2)) - top
        if w > 0 and h > 0:
            api = backend()
            surface = api.image_surface_create(0, w, h)
            cr = api.create(surface)
            try:
                rgba = ImageColor.getcolor(color, 'RGBA') if isinstance(color, str) else (*color[:3], 255)
                api.set_source_rgba(cr, *(n/255 for n in rgba))
                api.move_to(cr, x0-left-self.left, y0-top-self.top)
                api.show_layout(cr, self.handle)
                api.surface_flush(surface)
                data = api.image_surface_get_data(surface)
                if not data:
                    raise MemoryError('Cairo text surface')
                raw = 'BGRa' if sys.byteorder == 'little' else 'aRGB'
                im = Image.frombytes('RGBa', (w, h), c.string_at(data, w*h*4), 'raw', raw).convert('RGBA')
                dest.paste(im, (left, top), im)
            finally:
                api.destroy(cr)
                api.surface_destroy(surface)
        if self.caret is not None:
            cx = x0 + self.caret
            draw.line((cx, y-11, cx, y+11), color, 2)


@lru_cache(1)
def coverage():
    if backend() is None:
        return None
    counts = []
    for value in SAMPLES:
        with Layout(value, 21, True) as run:
            counts.append(run.missing)
    return tuple(counts)
