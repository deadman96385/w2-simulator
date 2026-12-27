"""Local review always precedes access to a frame."""
from PIL import Image
from w2_art import MINT, INK, BLUE, CARD, GOLD, SOFT, RED
from w2_find_pages import target
from w2_screenshot import REVIEW, READY, SENDING


class ScreenPages:
    def draw_screenshot(self, now):
        self.header('Screenshot',action=True)
        shot = self.link.shot
        if shot.available and self.link.find.online:
            self.icon(self.panel.action_x,75,'phone',MINT,lambda:self.push('livemirror'),22,title='Live view')
        self.text(200, 129, target(self.link) if self.link.find.online else 'Local preview', 20, BLUE, width=256)
        self.text(200, 175, 'Choose a screen', 23, MINT)
        self.text(200, 211, 'Tap Snap within 60s', 18)
        self.text(200, 246, 'Private screens cancel', 17, SOFT)
        if shot.available:
            self.row_chip(308, 184, 'Start', shot.pick, MINT, INK, 52, 19)
        else:
            self.text(200, 308, 'Start W2 Link first', 17, GOLD)

    def draw_livemirror(self, now):
        shot = self.link.shot
        self.header('Live view')
        self.text(200,125,target(self.link) if self.link.find.online else 'Disconnected',19,BLUE,width=260)
        self.text(200,166,'Share for 2 minutes?',21,MINT)
        self.text(200,201,'Clock and public menus',17)
        self.text(200,232,'Private screens stop sharing',16,SOFT,width=306)
        self.text(200,263,'Phone can only view',16,SOFT)
        def start():
            self.back()
            shot.start_live()
        self.pair_chip(137,311,116,'Cancel',self.back,CARD,BLUE,48,17)
        self.pair_chip(263,311,116,'Allow',start if shot.available and self.link.find.online else None,
                       MINT,INK,48,17)

    def draw_shotreview(self, now):
        shot = self.link.shot
        if shot.phase == REVIEW:
            if shot.zoom:
                self.im.paste(shot.image)
                self.button((67, 67, 333, 333), self.zoom_shot)
                return
            self.header('Preview')
            self.im.paste(shot.image.resize((152, 152), Image.Resampling.LANCZOS), (124, 103))
            self.button((124, 103, 276, 255), self.zoom_shot)
            if shot.allowed:
                self.text(200, 273, target(self.link)+' · PNG', 16, BLUE, width=248)
                self.pair_chip(145, 318, 102, 'Cancel', self.back, CARD, RED, 46, 17)
                self.pair_chip(255, 318, 102, 'Share', shot.approve, MINT, INK, 46, 17)
            else:
                self.text(200, 273, 'Tap image to enlarge', 16, SOFT)
                self.row_chip(318, 156, 'Discard', self.back, CARD, RED, 46, 17)
            return
        self.header('Screenshot')
        if shot.phase in (READY, SENDING):
            self.text(200, 131, target(self.link), 20, BLUE, width=250)
            if shot.phase == READY:
                self.text(200, 176, 'Ready to share', 23, MINT)
                self.text(200, 215, 'Tap Receive in W2 Link', 18)
            else:
                self.text(200, 173, str(shot.progress)+'%', 34, MINT)
                self.text(200, 217, 'Waiting for receipt' if shot.progress == 100 else 'Sending', 18)
            self.text(200, 252, f'PNG · {len(shot.data)/1024:.1f} KiB', 17, SOFT)
            self.row_chip(310, 170, 'Cancel', self.back, CARD, RED, 50, 18)
        else:
            self.text(200, 165, shot.result or 'No preview', 22, MINT, width=275)
            self.text(200, 224, 'Watch copy cleared', 18, SOFT)
            self.row_chip(303, 166, 'Done', self.back, CARD, BLUE, 50, 18)

    def zoom_shot(self):
        self.link.shot.zoom = not self.link.shot.zoom
        self.dirty = True
