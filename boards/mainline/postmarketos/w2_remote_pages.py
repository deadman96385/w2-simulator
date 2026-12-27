"""Watch controls for one visible W2 Link tab."""
from math import ceil
from PIL import Image

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT
from w2_find import elapsed
from w2_text import shorten
from w2_art import face
from w2_find_pages import target
from w2_remote_control import (CAMERA, SLIDES, ARMED, OPEN, PENDING, SENT, SWITCH, PREVIEW,
                               SHUTTER, FLIP, PREVIOUS, NEXT, WIDTH, HEIGHT)


class RemotePages:
    def draw_pager(self, now):
        link = self.link
        port = link.pager
        stamp = link.control_stamp

        def current(fn):
            def tap():
                if self.page == 'pager' and stamp == link.control_stamp and port is link.pager:
                    fn()
            return tap

        self.header('Page turner')
        if not port:
            self.text(200, 124, link.pager_result or link.failure or 'Slides and readers',
                      19, GOLD if link.failure else MINT, width=270)
            self.text(200, 170, 'Pair with W2 Pages', 20, TEXT)
            self.text(200, 207, 'Page up and down only', 17, SOFT)
            self.text(200, 245, 'Back or dim ends control', 16, SOFT, width=290)
            if link.active or link.attempt or link.gadgetbridge:
                self.row_chip(309, 184, 'Back', self.back, height=48)
            else:
                self.row_chip(309, 192, 'Start pages', current(lambda: link.begin(pages=True)),
                              MINT, INK, 50, 18)
            return

        def action(name):
            return current(lambda: port.action(name)) if not port.task else None

        if not link.allowed:
            self.text(200, 128, 'W2 Pages', 23, MINT)
            self.text(200, 175, 'Pair from your device' if link.active else 'Starting…', 19)
            self.text(200, 206, 'Compare both codes', 16, SOFT)
            self.row_chip(252, 222, 'Saved devices', current(link.consent.manage) if link.active else None,
                          CARD, BLUE, 46, 17)
        else:
            suffix = link.allowed[-5:].replace('_', '')
            title = 'Device'
            if port.target and not self.alerts_private and not self.charging:
                title = shorten(port.target.name, 170, face(18).getlength)
            self.text(200, 124, title + ' · ' + suffix, 18, BLUE, width=258)
            if port.armed:
                self.text(200, 170, 'Checking…' if port.task else port.note, 18, MINT)
                self.pair_chip(122, 231, 142, 'Previous', action('Previous'), CARD, BLUE, 76, 19)
                self.pair_chip(278, 231, 142, 'Next', action('Next'), CARD, MINT, 76, 19)
            elif port.ready():
                label = 'Allow' if port.target else 'Check'
                self.text(200, 173, 'Allow for 5 minutes?' if port.target else 'Verify the target', 19)
                self.text(200, 205, 'Two buttons only', 16, SOFT)
                self.row_chip(252, 192, 'Checking…' if port.task else label, action(label), MINT, INK, 46, 18)
            else:
                self.text(200, 178, 'Waiting for input link', 19, GOLD)
                self.text(200, 219, 'If unavailable, use Slides', 17, SOFT)
                self.text(200, 249, 'in W2 Link instead', 17, SOFT)
        self.row_chip(312, 192, 'Disconnect' if link.allowed else 'Stop',
                      current(lambda: port.action('Disconnect')), RED, INK, 48, 18)

    def draw_remotes(self, now):
        self.header('Remotes', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('phonedesign'), 22)
        self.row_chip(126, 226, 'Screenshot', lambda: self.push('screenshot'), CARD, BLUE, 48, 18)
        self.row_chip(185, 226, 'Camera', lambda: self.push('phonecamera'), CARD, MINT, 52, 19)
        self.row_chip(248, 226, 'Slides', lambda: self.push('phoneslides'), CARD, BLUE, 52, 19)
        self.row_chip(310, 181, 'Devices', lambda: self.push('devices'), CARD, BLUE, 46, 17)

    def remote_setup(self, mode):
        control = self.link.control
        self.header('Camera' if mode == CAMERA else 'Slides', action=mode == CAMERA and control.phase >= OPEN)
        if control.phase in (OPEN, PENDING, SENT) and control.mode == mode:
            return False
        self.text(200, 128, target(self.link), 20, BLUE, width=252)
        if control.phase == ARMED:
            self.text(200, 173, 'Ready for phone', 23, MINT)
            action = 'Open camera' if mode == CAMERA else 'Present slides'
            self.text(200, 215, 'Tap '+action, 18)
            self.text(200, 251, f'W2 Link · {max(0, ceil(control.until-elapsed()))}s', 17, SOFT)
            self.row_chip(310, 174, 'Cancel', control.end, CARD, RED, 50, 18)
        else:
            if mode == CAMERA:
                title, hint = 'Phone shutter', 'Photos stay on phone'
            else:
                title, hint = 'Slide control', 'Select images on phone'
            self.text(200, 177, control.result or title, 22, GOLD if control.result else MINT)
            self.text(200, 219, hint, 18)
            self.text(200, 253, 'One session · W2 Link', 17, SOFT)
            if control.eligible(mode):
                self.row_chip(310, 188, 'Allow once', lambda: control.arm(mode), MINT, INK, 50, 18)
            else:
                self.text(200, 310, 'Connect phone first' if not self.link.find.online else 'Unavailable', 17, GOLD)
        return True

    def draw_phonecamera(self, now):
        if self.remote_setup(CAMERA):
            return
        c = self.link.control
        clock = elapsed()
        lens = ('Camera', 'Rear', 'Front')[c.flags & 3]
        if c.frame:
            frame = Image.frombytes('1', (WIDTH, HEIGHT), c.frame)
            self.im.paste(frame.resize((204, 136), Image.Resampling.NEAREST), (98, 104))
        elif not c.due and c.phase == OPEN:
            self.text(200, 197, 'Waiting for preview' if c.flags & PREVIEW else 'Preview off', 17, SOFT)
        alpha = min(1, max(0, (c.label_until-clock)*4)) if c.frame else 1
        if alpha and not c.due and c.phase == OPEN:
            box = (86, 112, 314, 155)
            before = self.im.crop(box)
            self.d.rounded_rectangle(box, 20, INK)
            self.text(200, 133, target(self.link)+' · '+lens, 17, BLUE, width=220)
            self.im.paste(Image.blend(before, self.im.crop(box), alpha), box)
        if c.due or c.phase != OPEN:
            self.d.rounded_rectangle((113, 146, 287, 229), 35, INK)
            if c.due:
                self.text(200, 188, str(max(1, ceil(c.due-clock))), 43, GOLD)
                self.row_chip(295, 166, 'Cancel', c.cancel, RED, INK, 54, 20)
            else:
                self.text(200, 188, 'Sent' if c.phase == SENT else 'Pending', 23, GOLD)
                self.text(200, 288, 'Waiting for phone', 18, SOFT)
        else:
            self.chip(99, 285, 73, f'{c.delay} s' if c.delay else 'Off', c.cycle, CARD, BLUE, 55, 18)
            self.d.ellipse((160, 248, 240, 328), outline=TEXT, width=4)
            self.d.ellipse((168, 256, 232, 320), TEXT)
            self.button((160, 248, 240, 328), lambda: c.request(SHUTTER))
            if c.flags & SWITCH:
                self.chip(301, 285, 73, 'Flip', lambda: c.request(FLIP), CARD, BLUE, 55, 18)
            self.text(200, 347, c.result or 'Shutter', 16, GOLD if c.result == 'Failed' else MINT)
        self.icon(self.panel.action_x, 75, 'close', RED, c.end, 22)

    def draw_phoneslides(self, now):
        if self.remote_setup(SLIDES):
            return
        c = self.link.control
        self.text(200, 122, target(self.link), 18, BLUE, width=232)
        self.text(200, 170, f'{c.index} / {c.total}', 34)
        seconds = int(max(0, elapsed()-c.started))
        state = {PENDING: 'Pending', SENT: 'Sent'}.get(c.phase, c.result)
        if state == 'Confirmed':
            state = ''
        self.text(200, 210, state or f'{seconds//60:02}:{seconds%60:02} elapsed', 18, GOLD if state else MINT)
        for x, label, op, enabled in ((132, 'Previous', PREVIOUS, c.index > 1),
                                      (268, 'Next', NEXT, c.index < c.total)):
            ready = enabled and c.phase == OPEN
            self.pair_chip(x, 261, 126, label, (lambda n=op: c.request(n)) if ready else None,
                           CARD, MINT if ready else SOFT, 52, 17)
        self.row_chip(321, 172, 'End', c.end, CARD, RED, 44, 18)
