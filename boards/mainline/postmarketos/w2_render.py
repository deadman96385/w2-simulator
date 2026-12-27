"""Optional batched native rendering. Never pass a Pillow private pointer."""
from array import array
import ctypes as c
from functools import lru_cache
from itertools import chain
import math
import os
import sys
from pathlib import Path

# A sibling w2_render.so would shadow this Python module on import.
LIBRARY = Path(__file__).with_name('libw2_render.so')
calls = 0
clipped_exports = 0


@lru_cache(1)
def library():
    try:
        lib = c.CDLL(str(LIBRARY))
        lib.w2_project_v1.argtypes = [c.POINTER(c.c_double), c.c_uint, c.POINTER(c.c_int)] + [c.c_double]*10
        lib.w2_project_v1.restype = c.c_int
        lib.w2_pack_v1.argtypes = [c.c_char_p, c.c_void_p, c.c_uint, c.c_uint,
                                   c.c_uint, c.c_bool, c.POINTER(c.c_uint)]
        lib.w2_pack_v1.restype = c.c_int
        lib.w2_peak_v1.argtypes = [c.c_char_p, c.c_uint]
        lib.w2_peak_v1.restype = c.c_int
        return lib
    except (OSError, AttributeError):
        return None


def project(view, segment):
    """Keep Python's reference projection for small segments and older images."""
    global calls
    lib = library() if len(segment) >= 16 else None
    if lib is not None:
        size = 2*len(segment)
        points = array('d', chain.from_iterable(segment))
        pixels = array('i', [0])*size
        if len(points) == size:
            lat, lon = view.route.origin
            angle = math.radians(view.angle)
            if lib.w2_project_v1((c.c_double*size).from_buffer(points), len(segment),
                                 (c.c_int*size).from_buffer(pixels), lat, lon,
                                 111195*math.cos(math.radians(lat)), *view.centre, view.scale,
                                 math.cos(angle), math.sin(angle), view.width/2, view.height/2):
                calls += 1
                pairs = iter(pixels)
                return list(zip(pairs, pairs))
    return [view.pixel(point) for point in segment]


class Framebuffer:
    """One tty1 owner. Keep only a successfully presented frame for comparison."""
    def __init__(self, fd, width, height, stride, offset):
        if stride < width*4 or width < 1 or height < 1:
            raise ValueError('Bad framebuffer dimensions')
        self.fd, self.width, self.height = fd, width, height
        self.offset, self.stride = offset, stride
        self.previous = None
        self.fixed_keys = None
        self.lib = library() if sys.byteorder == 'little' and height*stride < 2**32 else None
        self.span = (c.c_uint*2)()

    def __call__(self, image, refresh=False, *, fixed_keys=None):
        global clipped_exports
        if image.size != (self.width, self.height):
            raise ValueError('Unexpected framebuffer image size')
        size = self.stride*self.height
        first, end = 0, size
        # Invalidate before changing the buffer. A failed submission must
        # force a full refresh even if the next image has identical pixels.
        data, self.previous = self.previous, None
        previous_keys, self.fixed_keys = self.fixed_keys, None
        mode = 'full'
        if self.lib:
            refresh = refresh or data is None
            if data is None:
                data = c.create_string_buffer(size)
            region = image
            if (not refresh and fixed_keys is not None and fixed_keys == previous_keys
                    and image.size == (400, 400)):
                # Keep the previously submitted keys. Only export the dynamic
                # header and prediction strip through Pillow on repeat inputs.
                region = image.crop((0, 0, 400, 143))
                clipped_exports += 1
            if not self.lib.w2_pack_v1(region.tobytes('raw', 'RGBX'), data, self.width*4,
                                        self.stride, region.height, refresh, self.span):
                self.lib = None
            elif not refresh:
                first, end = self.span
                mode = 'compared'
        if not self.lib:
            data = image.tobytes('raw', 'BGRX', self.stride)
        written = 0
        if end-first < size:
            if first == end:
                self.previous = data
                self.fixed_keys = fixed_keys
                return mode, 0
            try:
                written = os.pwrite(self.fd, memoryview(data)[first:end], self.offset+first)
            except OSError:
                written = 0
            if written == end-first:
                self.previous = data
                self.fixed_keys = fixed_keys
                return mode, written
            # A partial write may already have changed pixels. Recover with a
            # complete frame and use full writes for the rest of this session.
            self.lib = None
            mode = 'recovered'
        if os.pwrite(self.fd, data, self.offset) != size:
            raise IOError('short framebuffer write')
        if self.lib:
            self.previous = data
            self.fixed_keys = fixed_keys
        return mode, written+size
