"""One keyboard for local editors and X11. T9 keeps the pending word local."""

from functools import lru_cache
import mmap
from pathlib import Path
from collections import deque
from PIL import Image, ImageDraw
from w2_text import move, boundaries
from w2_shaping import Layout, backend, complex_text
from w2_art import INK, CARD, SLATE, MINT, TEXT, SOFT, face, label

from w2_words import GROUPS, REPLIES, local_words

DIGITS = str.maketrans({c: str(i) for i, group in enumerate(GROUPS, 2) for c in group})
COMMON = """i a the to is of it in on and me you we my be do at an no go so too for are
as by with this have what that from or if all can will just here there your they their
please today tomorrow yes now how good home hello hi hey thanks thank ok okay later
out call message back time day watch weather music work meet coming running late
love you see soon where when about postmarketos linux search test quick world""".split()


@lru_cache(maxsize=1)
def lexicon():
    base = b''.join((w.translate(DIGITS) + ' ' + w + '\n').encode() for w in COMMON)
    try:
        with Path(__file__).with_name('t9.txt').open('rb') as stream:
            return base, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return (base,)


def exact_limit(data, length):
    """The packaged English list is ordered by length, then alphabetically."""
    end = 4096
    while end < len(data):
        line = data.rfind(b'\n', 0, end)+1
        if data.find(b' ', line, line+length+1) < 0:
            return line
        end *= 4
    return len(data)


@lru_cache(maxsize=128)
def predictions(digits, language='en'):
    if language != 'en':
        return local_words(digits, language) or [''.join(GROUPS[int(i)-2][0] for i in digits)]
    token = digits.encode()
    words = []
    for match in (token + b' ', token):
        for index, data in enumerate(lexicon()):
            limit = exact_limit(data, len(digits)) if index and match != token else len(data)
            marker = b'\n' + match
            start = 0
            if data[:len(match)] != match:
                start = data.find(marker, 0, limit)+1
                if not start:
                    continue
            while True:
                end = data.find(b'\n', start)
                if end < 0:
                    break
                word = data[start:end].split()[1].decode()[:len(digits)]
                if word not in words:
                    words.append(word)
                    if len(words) == 12:
                        return words
                start = data.find(marker, end, limit)+1
                if not start:
                    break
        if words:
            break
    return words or [''.join(GROUPS[int(i)-2][0] for i in digits)]


@lru_cache(maxsize=64)
def key_art(key, width, half, on, shift, large, contrast):
    """Cache only the fixed key legends. Never store editor pixels or predictions."""
    tile = Image.new('RGBA', (width, 2*half))
    draw = ImageDraw.Draw(tile)
    draw.rounded_rectangle((1, 2, width-2, 2*half-2), 10, SLATE if on else CARD)
    legend = key.upper() if shift and len(key) == 1 else key
    if key in GROUPS:
        legend = str(GROUPS.index(key) + 2) + '  ' + key.upper()
    size = (19 if len(key) == 1 or key in GROUPS else 14) + (3 if large else 0)
    while size > 13 and face(size).getlength(legend) > width-4:
        size -= 1
    color = MINT if len(key)>1 or on else '#ffffff' if contrast else TEXT
    label(draw, width//2, half, legend, size, color)
    return tile


def letter_rows(t9):
    if t9:
        return (GROUPS[:3], GROUPS[3:6], (*GROUPS[6:], '⌫'))
    return ('qwertyuiop', 'asdfghjkl', 'zxcvbnm⌫')


def key_boxes(square, rows):
    half = 25 if square else 23
    for r, row in enumerate(rows):
        width = 384 if square else (360, 368, 334, 276)[r]
        y = 143 + half + 2*half*r
        for col, key in enumerate(row):
            left = 200 - width // 2 + round(width * col / len(row))
            right = 200 - width // 2 + round(width * (col + 1) / len(row))
            yield r, key, left, right, y, half


def sheet_path(square, t9):
    return Path(__file__).with_name(f'w2-keys-v1-{int(square)}-{int(t9)}.z')


def build_sheets(square):
    """Run in the ARM image at build time with the shipping fonts."""
    import zlib
    for t9 in (False, True):
        sheet = Image.new('RGBA', (400, 150 if square else 138))
        for _, key, left, right, y, half in key_boxes(square, letter_rows(t9)):
            tile = key_art(key, right-left, half, False, False, False, False)
            sheet.paste(tile, (left, y-half-143))
        sheet_path(square, t9).write_bytes(zlib.compress(sheet.tobytes()))


@lru_cache(2)
def key_sheet(square, t9):
    import zlib
    size = 400, 150 if square else 138
    limit = size[0]*size[1]*4
    try:
        packed = sheet_path(square, t9).read_bytes()
        decoder = zlib.decompressobj()
        raw = decoder.decompress(packed, limit+1)
        if decoder.eof and len(raw) == limit:
            return Image.frombytes('RGBA', size, raw)
    except (OSError, zlib.error):
        pass
    return None


class Keyboard:
    def __init__(self):
        self.t9 = False
        self.sheet_draws = 0
        self.language = 'en'
        self.reset()

    def reset(self):
        self.digits = ''
        self.index = 0
        self.ctrl = self.shift = False
        self.symbols = 0

    def pending(self):
        if not self.digits:
            return ''
        word = predictions(self.digits, self.language)[self.index]
        return word.capitalize() if self.shift else word

    def commit(self, emit, editor=None):
        if self.digits:
            if editor is None:
                for ch in self.pending():
                    emit(ch, False)
            else:
                editor.add(self.pending())
            self.digits = ''
            self.index = 0
            self.shift = False

    def press(self, key, emit, editor=None):
        if editor:
            editor.warning = ''
        if key in GROUPS:
            if editor and editor.secret:
                return
            if editor is None:
                self.language = 'en'
            if editor and len(editor.value) + len(self.digits) >= editor.limit:
                editor.rejected = editor.exact
                editor.warning = 'Field full'
                return
            if len(self.digits) < 20:
                self.digits += str(GROUPS.index(key) + 2)
                self.index = 0
            elif editor:
                editor.rejected = editor.exact
                editor.warning = 'Word full'
        elif key == 'Next' and self.digits:
            self.index = (self.index + 1) % len(predictions(self.digits, self.language))
        elif key == '⌫' and self.digits:
            self.digits = self.digits[:-1]
            self.index = 0
        elif key == '⇧':
            self.shift = not self.shift
        else:
            self.commit(emit, editor)
            if key == 'Layout':
                self.t9 = not self.t9
                self.reset()
            elif key in ('123', 'ABC', '#+='):
                self.symbols = {'123': 1, '#+=': 2, 'ABC': 0}[key]
            elif key == 'Ctrl':
                self.ctrl = not self.ctrl
            elif key != 'Next':
                value = {
                    '⏎': 'Return',
                    '⌫': 'BackSpace',
                    'Esc': 'Escape',
                    '←': 'Left',
                    '→': 'Right',
                    '↑': 'Up',
                    '↓': 'Down',
                    'Space': ' ',
                }.get(key, key)
                emit(value.upper() if self.shift and len(value) == 1 else value, self.ctrl)
                self.ctrl = self.shift = False

    def keycap(self, w, key, left, right, y, half):
        on = (self.ctrl and key == 'Ctrl') or (self.shift and key == '⇧')
        tile = key_art(key, right-left, half, on, self.shift, w.opts['large'], w.opts['contrast'])
        w.im.paste(tile, (left, y-half), tile)
        w.button((left, y-half, right-1, y+half-1), lambda: w.press(key))

    def draw_reply(self, w):
        editor = w.editor
        square = w.panel.square
        for i, word in enumerate(REPLIES[self.language]):
            x, width = w.panel.columns(i, 3) if square else (104+i*96, 90)
            w.chip(x, 128 if square else 124, width, word, lambda v=word: editor.quick_word(v),
                   INK, MINT, 42 if square else 38, 18 if square else 16)
        pitch, half = (38, 25) if square else (34, 23)
        for i, row in enumerate(('qwertyuiop', 'asdfghjkl', 'zxcvbnm')):
            y = 177 + i * 52 if square else 169 + i * 46
            for j, key in enumerate(row):
                x = 200 + pitch*j - pitch//2*(len(row)-1)
                self.keycap(w, key, x-pitch//2, x+pitch//2, y, half)
        shift, y, size = (36, 281, 48) if square else (56, 261, 42)
        w.chip(shift, y, size, '⇧', lambda: w.press('⇧'), CARD, MINT if self.shift else TEXT, size)
        w.chip(400-shift, y, size, '.', lambda: w.press('.'), CARD, TEXT, size)
        row = ((49, 66, '123'), (164, 148, 'Space'), (279, 66, '⌫')) if square else (
               (102, 56, '123'), (179, 90, 'Space'), (255, 54, '⌫'))
        y = 347 if square else 317
        for x, width, key in row:
            w.chip(x, y, width, key, lambda k=key: w.press(k), CARD, MINT, 48, 16)
        w.chip(352 if square else 312, y, 64 if square else 50, '✓', w.finish_edit, MINT, INK, 48, 22)

    def draw(self, w, local=False):
        if self.symbols == 1:
            rows = ['1234567890', '+-*/=.:_?', ['Esc', '←', '↑', '↓', '→', '⌫']]
        elif self.symbols == 2:
            rows = ['!@#$%^&*()', '[]{}<>|~\\', list('\'",;' + chr(96)) + ['Tab', '⌫']]
        else:
            rows = list(letter_rows(self.t9 and not self.ctrl))
        rows.append(
            [
                ('ABC' if self.symbols else '123'),
                '#+=' if self.symbols else '⇧',
                ('Next' if self.digits else ('.' if local else 'Ctrl')),
                'Space',
                '⏎',
            ]
        )
        square = w.panel.square
        w.d.rectangle((8, 141, 392, 344) if square else (42, 141, 358, 327), INK)
        if self.digits:
            choices = predictions(self.digits, self.language)
            x = w.panel.row_inset(48)
            box = (x, 102, 400-x, 141)
            w.d.rounded_rectangle(box, 14, SLATE)
            w.text(200, 121, f'{self.pending()}   {self.index + 1}/{len(choices)}', 19, MINT, width=386-2*x)
            w.button(box, lambda: w.press('Next'))
        sheet = None
        if not (self.symbols or self.ctrl or self.shift or w.opts['large'] or w.opts['contrast']):
            sheet = key_sheet(square, self.t9)
        if sheet is not None:
            w.im.paste(sheet, (0, 143), sheet)
            self.sheet_draws += 1
        for r, key, left, right, y, half in key_boxes(square, rows):
            if sheet is not None and r < 3:
                w.button((left, y-half, right-1, y+half-1), lambda k=key: w.press(k))
            else:
                self.keycap(w, key, left, right, y, half)
        y, height = (368, 44) if square else (348, 40)
        secret = local and w.editor.secret
        if not secret:
            w.chip(106 if square else 152, y, 180 if square else 88, 'QWERTY' if self.t9 else 'T9',
                   lambda: w.press('Layout'), SLATE, MINT, height, 15)
        done = 'Go' if local and w.editor.title == 'Search or URL' else 'Done'
        w.chip(200 if secret else 294 if square else 244, y, 180 if square else 92,
               done if local else 'Hide', w.finish_edit if local else w.keyboard, CARD, MINT, height, 16)
        # Pending T9 draws have no caret. From the first key row down the
        # entire area is fixed artwork, Next, Space and the two bottom chips.
        if local and sheet is not None and self.t9 and self.digits and not secret:
            w.fixed_keys = (square, done)


class Editor:
    def __init__(self, title, value, limit, done, multiline=False):
        self.title, self.value, self.limit, self.done = title, value, limit, done
        self.pos = len(value)
        self.multiline = multiline
        self.editing = False
        self.secret = title == 'Wi-Fi key'
        self.exact = self.secret or title in ('Number', 'Dial')
        self.rejected = False
        self.warning = ''
        self.history = deque(maxlen=0 if self.secret else 8)

    def undo(self):
        self.warning = ''
        if self.history:
            self.value, self.pos = self.history.pop()
            self.rejected = False

    def add(self, addition):
        """A prediction or suggestion is one undoable edit."""
        if self.secret and (any(ch in addition for ch in '\r\n\0') or
                            len((self.value+addition).encode('utf8')) > self.limit):
            self.rejected = True
            self.warning = 'Check key'
            return
        if len(self.value) + len(addition) > self.limit:
            self.rejected = self.exact
            self.warning = 'Field full' if len(self.value) >= self.limit else 'Too long'
            return
        self.warning = ''
        self.history.append((self.value, self.pos))
        self.value = self.value[:self.pos] + addition + self.value[self.pos:]
        self.pos = move(self.value, self.pos + len(addition))

    def insert(self, key, ctrl=False):
        self.warning = ''
        if ctrl and key.lower() == 'z':
            self.undo()
        elif key in ('Left', 'Right', 'Up', 'Down'):
            self.pos = move(self.value, self.pos, {'Left': -1, 'Right': 1, 'Up': -15, 'Down': 15}[key])
        elif key == 'BackSpace' and self.pos:
            self.history.append((self.value, self.pos))
            start = move(self.value, self.pos, -1)
            self.rejected = False
            self.value = self.value[:start] + self.value[self.pos:]
            self.pos = move(self.value, start)
        elif len(key) == 1:
            self.add(key)

    def preview(self, width=228):
        if self.secret:
            return '•' * min(14, len(boundaries(self.value[:self.pos])) - 1), ''
        s = self.value[move(self.value, self.pos, -32):self.pos].replace('\n', '↵')
        while s and face(21).getlength(s) > width:
            s = s[move(s, 0, 1):]
        tail = self.value[self.pos:move(self.value, self.pos, 5)].replace('\n', '↵')
        return s, tail

    def quick_word(self, word):
        prefix = ' ' if self.pos and not self.value[self.pos-1].isspace() else ''
        self.add(prefix + word)

    def caret(self, w, y, size, width):
        before, after = self.preview(width-36)
        font = face(size)
        if complex_text(before + after) and backend():
            # A literal bar inside a run changes joining and bidirectional order.
            while after and font.getlength(after) > width//2:
                after = after[:move(after, len(after), -1)]
            while before and font.getlength(before + after) > width-4:
                before = before[move(before, 0, 1):]
            with Layout(before + after, size, True, len(before)) as run:
                run.paint(w.d, 200, y, 'mm', '#ffffff' if w.opts['contrast'] else TEXT)
            return
        # Reserve the caret and nearby text on both sides before drawing.
        while after and font.getlength('│'+after) > width//2:
            after = after[:move(after, len(after), -1)]
        while before and font.getlength(before+'│'+after) > width:
            before = before[move(before, 0, 1):]
        w.text(200, y, before+'│'+after, size, width=width)

    def draw(self, w):
        square = w.panel.square
        if self.editing:
            def resume():
                self.editing = False
            w.icon(w.panel.back_x, 75, 'back', MINT, resume, 23)
            w.text(200, 75, 'Edit text', 21)
            self.caret(w, 122, 21, 368 if square else 307)
            for x, label, key in ((134, 'Earlier', 'Left'), (266, 'Later', 'Right')):
                w.pair_chip(x, 181, 125, label, lambda k=key: self.insert(k))
            w.pair_chip(134, 245, 125, 'Undo', self.undo if self.history else None)
            w.pair_chip(266, 245, 125, 'Clear', lambda: self.clear(w))
            w.chip(200, 313, 161, 'Keyboard', resume, MINT, INK, 50)
            return
        if self.title in ('Message', 'Reply') and not w.keys.t9 and not w.keys.symbols:
            w.icon(44 if square else 128, 56, 'back', MINT, w.back, 17)
            w.chip(356 if square else 272, 56, 40, 'T9', lambda: w.press('Layout'),
                   CARD, MINT, 40, 16)
            w.text(200, 48, self.warning or f'{len(self.value)} / {self.limit}', 16, SOFT, width=98)
            self.caret(w, 90, 20, 254 if square else 245)
            w.button((74, 77, 326, 104), lambda: setattr(self, 'editing', True))
            w.keys.draw_reply(w)
            return
        address = self.title == 'Search or URL'
        can_undo = bool(self.history) and not w.keys.digits
        clear = address and (bool(self.value) or not can_undo)
        title = 'Address' if address else self.title
        if title in ('Message', 'Reply'):
            title = f'{len(self.value)+len(w.keys.digits)} / {self.limit}'
        w.header(self.warning or title, action=clear or can_undo)
        if clear:
            w.chip(w.panel.action_x, 75, 48, '×', lambda: self.clear(w), CARD, SOFT, 44, 23)
        elif can_undo:
            w.chip(w.panel.action_x, 75, 56, 'Undo', self.undo, CARD, MINT, 44, 15)
        if not w.keys.digits:
            self.caret(w, 119, 21, 368 if square else 307)
            if not self.secret:
                x = w.panel.row_inset(53)
                w.button((x, 103, 400-x, 142), lambda: setattr(self, 'editing', True))
        w.keys.draw(w, True)

    def can_finish(self):
        if not self.exact:
            return True
        if self.secret:
            invalid = any(ch in self.value for ch in '\r\n\0') or len(self.value.encode('utf8')) > self.limit
        else:
            invalid = len(self.value) > self.limit
        if invalid or self.rejected:
            self.warning = 'Check key' if self.secret else 'Check number'
            return False
        return True

    def clear(self, w):
        self.rejected = False
        self.warning = ''
        self.history.append((self.value, self.pos))
        self.value = ''
        self.pos = 0
        w.keys.reset()
