"""Local picture viewer and paged UTF-8 guides for the W2 display."""
from bisect import bisect_right
import time

from PIL import Image, ImageOps
from w2_crop import CropEditor
from w2_services import file_stamp
from w2_art import BLUE, CARD, GOLD, INK, SOFT, TEXT, face, glyph
from w2_extras import files, photo
from w2_podcasts import Podcasts
from w2_text import measured_lines


def tile_set(paths, size=(102, 96)):
    tiles = {}
    for path in paths:
        try:
            image = photo(path)
            if image:
                tiles[path] = ImageOps.fit(image, size)
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return tiles


def guide_pages(path, line_width=280, contrast=False):
    # Keep source offsets so a font size change preserves the reading position.
    with path.open('rb') as f:
        data = f.read(131073)
    if len(data) > 131072:
        return None
    text = data.decode('utf-8-sig').strip()
    if not text or '\0' in text:
        return None
    formats = {}
    for size, count in ((19, 6), (24, 5)):
        # Use a worker-local font while the foreground paints other views.
        font = face(size, contrast).font_variant()
        lines = list(measured_lines(text, line_width, font.getlength))
        formats[size] = [(lines[i][0], [s for _, s in lines[i:i+count]]) for i in range(0, len(lines), count)]
    return formats


class Media(Podcasts, CropEditor):
    def init_media(self):
        self.init_podcasts()
        self.photo_path = None
        self.photo_version = self.photo_crop = None
        self.photo_fit = False
        self.photo_angle = 0
        self.photo_tiles = {}
        self.grid_start = 0
        self.only_stars = False
        self.guide = self.guide_path = None
        self.guide_at = 0
        self.guide_marks = []

    def open_gallery(self):
        self.images = files('Pictures', {'.jpg', '.jpeg', '.webp', '.png', '.bmp'})
        self.frame_index = next((i for i, p in enumerate(self.images) if p.name == self.opts['last_photo']), 0)
        if not self.images:
            self.photo_path = self.picture = None
        elif (self.photo_path != self.images[self.frame_index] or not self.picture
              or file_stamp(self.photo_path) != self.photo_version):
            self.move_image(0)

    def move_image(self, n):
        if not self.images:
            return
        self.frame_index = (self.frame_index+n) % len(self.images)
        path = self.images[self.frame_index]
        self.photo_angle = 0
        self.photo_path, self.picture = path, None
        self.photo_version = version = file_stamp(path)
        self.opts['last_photo'] = path.name

        def ready(result):
            if self.photo_path == path and self.photo_version == version and file_stamp(path) == version:
                self.picture = result
            elif self.page == 'gallery' and self.images:
                self.move_image(0)

        self.submit('picture', photo, (path, (400, 400)), ready)

    def paint_photo(self):
        if self.picture is None:
            y = 116 if self.page == 'photoface' else 181
            self.text(200, y, 'Loading…' if 'picture' in self.jobs else 'Image unavailable', 20, SOFT)
            return
        image = self.picture.rotate(self.photo_angle, expand=True) if self.photo_angle else self.picture
        if self.photo_fit:
            image = ImageOps.contain(image, (384, 384) if self.panel.square else (280, 280))
        else:
            image = ImageOps.fit(image, (400, 400))
        self.im.paste(image, (200-image.width//2, 200-image.height//2))

    def draw_gallery(self, now):
        if not self.images:
            self.header('Gallery')
            glyph(self.im, 200, 158, 'photo', BLUE, 56)
            self.text(200, 222, 'Add images to ~/Pictures', 19, SOFT)
            self.row_chip(292, 168, 'Refresh', self.open_gallery)
            return
        self.paint_photo()
        path = self.images[self.frame_index]
        stars = self.opts['photo_favorites']
        def favorite():
            if path.name in stars:
                stars.remove(path.name)
            else:
                stars.append(path.name)
        square = self.panel.square
        x, y = (44, 66) if square else (97, 84)
        self.icon(x, y, 'back', self.action_accent, self.back, 23)
        self.icon(200, 60, 'grid', TEXT, self.open_grid, 23)
        self.chip(400-x, y, 52, '★' if path.name in stars else '☆', favorite, CARD, GOLD, 48, 23)
        tools = (lambda: self.push('phototools')) if self.picture else None
        if tools:
            self.button((16, 100, 384, 271) if square else (78, 117, 322, 250), tools)
        y = 305 if square else 286
        for delta in (-1, 1):
            self.chip(200+delta*(142 if square else 106), y, 82 if square else 54, '‹' if delta < 0 else '›',
                      lambda step=delta: self.move_image(step), CARD, TEXT, 52, 26)
        title = f'Edit · {self.frame_index+1}/{len(self.images)}' if tools else 'Loading…' if 'picture' in self.jobs else 'Retry'
        self.chip(200, y, 184 if square else 142, title,
                  tools or (None if 'picture' in self.jobs else self.open_gallery), CARD, TEXT, 52, 16)
        x, y = (28, 360) if square else (96, 339)
        self.d.rounded_rectangle((x, y-17, 400-x, y+17), 17, INK)
        self.text(200, y, path.stem, 16, TEXT, width=377-2*x)

    def open_grid(self):
        self.grid_start = self.frame_index//4*4
        self.only_stars = False
        self.push('photogrid')
        self.load_grid()

    def grid_paths(self):
        return [p for p in self.images if p.name in self.opts['photo_favorites']] if self.only_stars else self.images

    @property
    def tile_size(self):
        return (180, 104) if self.panel.square else (102, 96)

    def load_grid(self):
        paths = self.grid_paths()[self.grid_start:self.grid_start+4]
        self.photo_tiles = {}
        def ready(tiles):
            if self.page != 'photogrid':
                return
            if paths == self.grid_paths()[self.grid_start:self.grid_start+4]:
                self.photo_tiles = tiles or {}
            else:
                self.load_grid()
        self.submit('thumbnails', tile_set, (paths, self.tile_size), ready)

    def draw_photogrid(self, now):
        paths = self.grid_paths()
        def toggle():
            self.only_stars = not self.only_stars
            self.grid_start = 0
            self.load_grid()
        def select(path):
            self.opts['last_photo'] = path.name
            self.back()
        def more():
            self.grid_start = self.grid_start+4 if self.grid_start+4 < len(paths) else 0
            self.load_grid()
        self.icon(self.panel.back_x, 75, 'back', self.action_accent, self.back, 23)
        self.chip(200 if self.panel.square else 218, 70, 152, 'Favorites ›' if self.only_stars else 'Gallery ›', toggle, CARD, GOLD, 48, 18)
        if not paths:
            self.text(200, 190, 'No favorites yet', 20, SOFT)
        for n, path in enumerate(paths[self.grid_start:self.grid_start+4]):
            width, height = self.tile_size
            x = self.panel.row_inset(93) + n%2 * (width + (8 if self.panel.square else 10))
            y = 108 + n//2*(height+10)
            box = x, y, x+width, y+height
            self.d.rounded_rectangle(box, 14, CARD)
            if path in self.photo_tiles:
                self.im.paste(self.photo_tiles[path], (x, y))
            else:
                self.text(x+width//2, y+height//2, '…' if 'thumbnails' in self.jobs else '×', 23, SOFT)
            if path.name in self.opts['photo_favorites']:
                self.d.ellipse((x+width-29, y+2, x+width-2, y+29), INK)
                self.text(x+width-16, y+15, '★', 18, GOLD)
            self.button(box, lambda p=path: select(p))
        self.chip(200, 358 if self.panel.square else 343, 148, 'More' if len(paths)>4 else 'Done', more if len(paths)>4 else self.back,
                  CARD, self.action_accent, 43, 17)

    def draw_phototools(self, now):
        self.header('Photo', action=True)
        self.chip(self.panel.action_x, 75, 68, 'Crop',
                  self.begin_crop if self.picture and 'photo-copy' not in self.jobs else None, CARD, BLUE, 44, 16)
        def rotate():
            self.photo_angle = (self.photo_angle-90) % 360
            self.back()
        def fit():
            self.photo_fit = not self.photo_fit
            self.back()
        self.row_chip(134, 215, 'Fill screen' if self.photo_fit else 'Fit image', fit)
        self.row_chip(197, 215, 'Rotate 90°', rotate)
        self.row_chip(260, 215, 'Face preview', lambda: self.push('photoface'))
        if self.registry.supports('x11'):
            for x, name in ((145, 'feh'), (255, 'nsxiv')):
                self.chip(x, 320, 98, name, lambda v=name: self.viewer(v), CARD, BLUE, 45, 16)

    def draw_photoface(self, now):
        self.paint_photo()
        if self.picture:
            self.d.rounded_rectangle((78, 156, 322, 244), 38, INK)
            self.text(200, 200, time.strftime('%H:%M'), 60)
        self.chip(200, 313, 130, 'Back', self.back)

    def open_guide(self, path):
        generation = self.page_generation
        def loaded(pages):
            if self.page_generation != generation:
                return
            if not pages:
                self.inbox.post('Reader', 'Cannot open guide', 'Use UTF-8 text up to 128 KiB.')
                return
            self.guide, self.guide_path = pages, path
            self.remember_document(path)
            saved = self.opts['guide_positions'].get(path.name)
            at, marks = saved if isinstance(saved, list) and len(saved)==2 else (0, [])
            self.guide_at = at if type(at) is int and at >= 0 else 0
            self.guide_marks = [n for n in marks if type(n) is int and n >= 0] if isinstance(marks, list) else []
            self.push('guide')
        self.submit('guide-text', guide_pages, (path, 352 if self.panel.square else 280, self.opts['contrast']), loaded)

    def current_guide(self):
        size = 24 if self.opts['guide_large'] or self.opts['large'] else 19
        pages = self.guide[size]
        index = bisect_right(pages, self.guide_at, key=lambda p:p[0])-1
        return size, pages, index

    def save_guide(self):
        self.opts['guide_positions'][self.guide_path.name] = [self.guide_at, list(self.guide_marks)]

    def turn_guide(self, step):
        if self.guide:
            _, pages, index = self.current_guide()
            self.guide_at = pages[(index+step)%len(pages)][0]
            self.save_guide()

    def draw_guide(self, now):
        if not self.guide:
            self.header('Reader')
            return
        size, pages, i = self.current_guide()
        start, lines = pages[i]
        end = pages[i+1][0] if i+1<len(pages) else float('inf')
        marked = [n for n in self.guide_marks if start<=n<end]
        def bookmark():
            if marked:
                self.guide_marks = [n for n in self.guide_marks if n not in marked]
            else:
                self.guide_marks.append(start)
            self.save_guide()
        square = self.panel.square
        self.icon(44 if square else 104, 78, 'notes', BLUE, lambda: self.push('guidecontents'), 23)
        self.text(200, 73, f'{i+1} / {len(pages)}', 16, BLUE, width=125)
        self.chip(356 if square else 296, 78, 50, '★' if marked else '☆', bookmark, CARD, GOLD, 48, 22)
        for n, line in enumerate(lines):
            y = 128+n*(29 if size==24 else 25)
            self.text(24 if square else 200, y, line, size, TEXT, False, anchor='lm' if square else 'mm')
        for step in (-1, 1):
            self.chip(200+step*(133 if square else 94), 299, 102 if square else 56, '‹' if step<0 else '›', lambda k=step:self.turn_guide(k),
                      CARD, self.action_accent, 52, 25)
        self.chip(200, 299, 104, 'Aa −' if size==24 else 'Aa +',
                  None if self.opts['large'] else lambda: self.cycle('guide_large', (False, True)),
                  CARD, self.action_accent, 52)
        self.chip(200, 358 if square else 352, 180 if square else 126, 'Close', self.back, CARD, BLUE, 40, 16)

    def draw_guidecontents(self, now):
        self.header('Contents')
        if not self.guide:
            return
        _, pages, _ = self.current_guide()
        def jump(at):
            self.guide_at = at
            self.save_guide()
            self.back()
        marked = {bisect_right(pages, n, key=lambda p:p[0])-1 for n in self.guide_marks}
        self.rows([(f"{'★ ' if i in marked else ''}{i+1} · {lines[0]}",
                    lambda n=at: jump(n)) for i,(at,lines) in enumerate(pages)])
        if self.max_scroll:
            self.chip(200, 327, 142, 'More', self.more_rows, height=45)
