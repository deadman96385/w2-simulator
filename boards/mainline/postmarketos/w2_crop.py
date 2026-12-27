"""Non-destructive square framing with a full-resolution private PNG export."""
from dataclasses import dataclass, replace
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import uuid

from PIL import Image, ImageOps

from w2_art import BLUE, CARD, INK, MINT, SOFT, TEXT
from w2_services import durable_home, file_stamp

SCALES = (1, 1.25, 1.5, 2, 2.5, 3, 4)
MAX_PIXELS = 16_000_000


@dataclass(frozen=True)
class Crop:
    step: int = 0
    x: float = .5
    y: float = .5

    def box(self, size):
        w, h = size
        side = max(1, round(min(w, h) / SCALES[self.step]))
        x = min(w-side, max(0, round(w*self.x-side/2)))
        y = min(h-side, max(0, round(h*self.y-side/2)))
        return x, y, x+side, y+side

    def move(self, size, dx=0, dy=0, zoom=0):
        w, h = size
        step = min(len(SCALES)-1, max(0, self.step+zoom))
        side = min(w, h)/SCALES[step]
        def center(pos, delta, length):
            edge = side / (2*length)
            return min(1-edge, max(edge, pos-delta*side/(400*length)))
        return replace(self, step=step, x=center(self.x, dx, w), y=center(self.y, dy, h))


def export_crop(path, stamp, angle, selection):
    if (path.parent != Path.home()/'Pictures' or not stamp or file_stamp(path) != stamp
            or angle not in (0, 90, 180, 270)):
        return None
    with Image.open(path) as source:
        if source.width * source.height > MAX_PIXELS:
            return None
        ImageOps.exif_transpose(source, in_place=True)
        if angle:
            # Rotate only the selected pixels, even for a multi-megapixel original.
            w, h = source.size
            size = (h, w) if angle in (90, 270) else source.size
            x, y, right, bottom = selection.box(size)
            box = {90: (w-bottom, x, w-y, right), 180: (w-right, h-bottom, w-x, h-y),
                   270: (y, h-right, bottom, h-x)}[angle]
            tile = source.crop(box).rotate(angle, expand=True)
        else:
            tile = source.crop(selection.box(source.size))
        tile = tile.convert('RGB')
    # Do not transfer EXIF location, comments, or embedded thumbnails.
    tile.info.clear()
    dest = path.with_name('Crop-'+uuid.uuid4().hex[:12]+'.png')
    with NamedTemporaryFile(dir=path.parent) as tmp:
        tile.save(tmp, format='PNG', compress_level=3)
        tmp.flush()
        os.fsync(tmp.fileno())
        if file_stamp(path) != stamp:
            return None
        os.link(tmp.name, dest)
    return dest


class CropEditor:
    def begin_crop(self):
        if self.picture is None or not self.photo_version or 'photo-copy' in self.jobs:
            return
        self.photo_crop = Crop()
        self.crop_pan_keys = self.crop_hidden = False
        self.crop_error = ''
        self.push('photocrop')

    def move_crop(self, dx=0, dy=0, zoom=0):
        if self.picture is None or 'photo-copy' in self.jobs:
            return
        self.crop_error = ''
        size = self.picture.size
        if self.photo_angle in (90, 270):
            size = size[::-1]
        self.photo_crop = self.photo_crop.move(size, dx, dy, zoom)
        self.dirty = True

    def save_crop(self):
        old = self.photo_path
        generation = self.page_generation
        def done(dest):
            here = self.page == 'photocrop' and self.page_generation == generation
            if not dest:
                if here:
                    self.crop_pan_keys = False
                    self.crop_error = 'Check file or space'
                else:
                    self.inbox.post('Gallery', 'Could not save copy')
                return
            if here:
                self.opts['last_photo'] = dest.name
                self.photo_fit = False
                self.go('gallery')
            self.inbox.post('Gallery', 'Saved to Pictures' if durable_home() else 'Copy in RAM until reboot')
        self.crop_error = ''
        self.submit('photo-copy', export_crop, (old, self.photo_version, self.photo_angle, self.photo_crop), done)

    def draw_photocrop(self, now):
        if not self.picture or not self.photo_crop:
            self.header('Crop')
            self.text(200, 191, 'Image unavailable', 20, SOFT)
            return
        image = self.picture.rotate(self.photo_angle, expand=True) if self.photo_angle else self.picture
        crop = self.photo_crop
        self.im.paste(image.crop(crop.box(image.size)).resize((400, 400), Image.Resampling.BILINEAR))
        busy = 'photo-copy' in self.jobs
        def show():
            self.crop_hidden = not self.crop_hidden
        if self.crop_hidden:
            self.button((90, 90, 310, 310), show)
            return
        def reset():
            self.photo_crop = Crop()
            self.crop_pan_keys = False
        def toggle_keys():
            self.crop_error = ''
            self.crop_pan_keys = not self.crop_pan_keys
        square = self.panel.square
        x, y = (44, 64) if square else (105, 86)
        self.icon(x, y, 'back', MINT, self.back, 23)
        self.chip(400-x, y, 68, 'Reset', reset if not busy else None, CARD, BLUE, 44, 15)
        self.chip(200, 62, 120, f'Crop {SCALES[crop.step]:g}×', show, INK, TEXT, 42, 16)
        if self.crop_pan_keys:
            for x, y, label, dx, dy in ((103, 188, '←', -48, 0), (297, 188, '→', 48, 0),
                                         (200, 128, '↑', 0, -48), (200, 238, '↓', 0, 48)):
                self.chip(x, y, 63, label, (lambda a=dx,b=dy: self.move_crop(a,b)) if not busy else None,
                          CARD, MINT, 48, 22)
        else:
            self.button((72, 113, 328, 258), show)
        for direction in (-1, 1):
            enabled = not busy and 0 <= crop.step+direction < len(SCALES)
            self.chip(200+direction*(142 if square else 100), 293, 84 if square else 58,
                      '−' if direction < 0 else '+', (lambda z=direction: self.move_crop(zoom=z)) if enabled else None,
                      CARD, BLUE, 49, 24)
        self.chip(200, 293, 128, 'Hide arrows' if self.crop_pan_keys else 'Pan keys',
                  toggle_keys if not busy else None, CARD, TEXT, 49, 16)
        if self.crop_error:
            self.chip(200, 188, 170, self.crop_error, None, INK, SOFT, 42, 15)
        self.row_chip(349, 166, 'Saving…' if busy else 'Retry copy' if self.crop_error else 'Save copy',
                      None if busy else self.save_crop, self.action_accent, INK, 44, 17)
