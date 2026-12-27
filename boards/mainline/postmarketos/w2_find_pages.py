"""Local approval, targets and acknowledgements for the companion locator."""
from w2_art import INK, CARD, MINT, BLUE, GOLD, RED, SOFT
from w2_find import ACTIVE, READY, REQUEST, QUIET, EXPIRED, STOPPED, BUSY, LOST, STOPPING, VISUAL, LIVE

RESULT = {QUIET: 'Quiet mode', EXPIRED: 'Timed out', STOPPED: 'Stopped', BUSY: 'Watch busy',
          LOST: 'Contact lost'}


def target(link):
    return 'Phone · '+link.allowed.split('/')[-1].replace('_', '')[-4:] if link.find.online else link.state


class FindPages:
    def draw_finddevices(self, now):
        self.header('Find')
        link = self.link
        self.text(200, 133, target(link), 22, MINT if link.find.online else GOLD, width=260)
        if link.gadgetbridge:
            self.text(200, 177, 'Gadgetbridge', 19, BLUE)
            self.text(200, 212, 'Phone alerts only', 18, SOFT)
            self.row_chip(266, 220, 'Phone alerts', lambda: self.push('findwatch'), CARD, MINT, 52, 19)
        else:
            self.row_chip(195, 224, 'Find phone', lambda: self.push('findphone'), CARD, BLUE, 52, 19)
            self.row_chip(260, 224, 'Find watch', lambda: self.push('findwatch'), CARD, MINT, 52, 19)
        self.text(200, 320, '12 seconds max', 17, SOFT)

    def draw_findwatch(self, now):
        self.header('Find watch')
        link = self.link
        find = link.find
        ready = find.watch == READY
        self.text(200, 128, target(link), 20, BLUE, width=245)
        if link.gadgetbridge:
            hint = 'Next ringtone alert'
            desc = 'Calls may trigger this' if link.enabled('messages') else 'Enable messages first'
        else:
            hint = 'Tap Find watch in W2 Link' if ready else 'Allow one request'
            desc = 'Honors quiet mode'
        self.text(200, 175, f'Ready · {find.seconds(True)}s' if ready else
                  RESULT.get(find.watch, '12-second alert'), 23, MINT)
        self.text(200, 217, hint, 18, width=296)
        self.text(200, 251, desc, 17, SOFT)
        if ready:
            self.row_chip(310, 180, 'Cancel', find.dismiss, CARD, RED, 50, 18)
        elif not find.online:
            self.text(200, 310, 'Connect phone first', 17, GOLD)
        elif not link.gadgetbridge or link.enabled('messages'):
            self.row_chip(310, 180, 'Allow 5 min', find.arm, MINT, INK, 50, 18)

    def draw_findphone(self, now):
        self.header('Find phone')
        link = self.link
        find = link.find
        state = find.phone
        status = {READY: 'Ready', REQUEST: 'Waiting for reply', ACTIVE: 'Sound requested',
                  STOPPING: 'Stopping…', VISUAL: 'Visual only', STOPPED: 'Stop confirmed'}
        self.text(200, 128, target(link), 20, BLUE, width=252)
        self.text(200, 178, status.get(state, RESULT.get(state, 'Allow on phone')), 22, MINT, width=296)
        if state in LIVE:
            caption = 'Phone confirmed' if state in (ACTIVE, VISUAL) else 'Unconfirmed'
            self.text(200, 223, caption, 18)
            self.text(200, 259, f'{find.seconds(False)} seconds left', 17, SOFT)
            if state != STOPPING:
                self.row_chip(311, 168, 'Stop', find.stop_phone, RED, INK, 50, 19)
        elif state == READY:
            self.text(200, 221, 'Alert for up to 12s', 19)
            self.text(200, 258, f'Permission · {find.seconds(False)}s', 17, SOFT)
            self.row_chip(311, 168, 'Start', find.start_phone, MINT, INK, 50, 19)
        else:
            self.text(200, 224, 'Keep W2 Link open', 18)
            self.text(200, 262, 'Tap Allow phone alert', 17, SOFT)
            if not find.online or state == LOST:
                self.text(200, 311, 'Check connection', 17, GOLD)

    def draw_finding(self, now):
        # Keep the underlying screen, backlight and lock state intact.
        find = self.link.find
        self.text(200, 107, 'Phone alert' if find.notice else 'Find watch', 24, MINT)
        self.text(200, 184, f'{find.seconds(True)}s', 50)
        self.text(200, 244, 'Tap anywhere to stop', 18, SOFT)
        self.row_chip(306, 184, 'Stop', find.dismiss, RED, INK, 54, 20)
