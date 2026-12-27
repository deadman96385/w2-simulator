"""Shared notification preview policy and binding between a gesture and its target."""
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT, TEXT
from w2_preferences import stage_preferences

LEVELS = ('Full', 'Sender', 'Count')


class AlertViews:
    def init_previews(self):
        # The original Hide titles preference also protects other watch surfaces.
        if self.opts['count_only']:
            self.opts['private'] = True
        self.senders_revealed = False
        self.sender_error = ''
        self.alert_contact = None
        self.wake_banner = 0

    @property
    def preview_level(self):
        return 'Count' if self.opts['count_only'] else 'Sender' if self.opts['private'] else 'Full'

    def choose_preview(self, level):
        self.opts.update(private=level != 'Full', count_only=level == 'Count')
        self.senders_revealed = False
        self.back()

    def draw_previews(self, now):
        self.header('Previews')
        for i, (level, label) in enumerate(zip(LEVELS, ('Full preview', 'Sender only', 'Count only'))):
            active = level == self.preview_level
            self.row_chip(136 + 57*i, 260, label + ('  ✓' if active else ''),
                          lambda v=level: self.choose_preview(v),
                          MINT if active else CARD, INK if active else BLUE, 49, 18)
        self.text(200, 306, 'On charge or auto wake', 16, SOFT, width=270)
        self.text(200, 330, 'Banners show counts', 16, SOFT, width=232)

    @property
    def count_inbox(self):
        return (self.opts['count_only'] or self.charging) and not self.senders_revealed

    @property
    def hidden_titles(self):
        return self.alerts_private or self.charging

    def count_banner(self, item):
        return self.opts['count_only'] or self.charging or self.dimmed or self.wake_banner == item.order

    def alert_count(self):
        count = sum(n.unread for n in self.inbox.items)
        return f'{count} unread'

    def review_senders(self):
        self.senders_revealed = True
        self.scroll = 0
        self.inbox_filter = None
        self.search_term = ''
        self.focus = -1
        self.buttons = []
        self.dirty = True

    def draw_alert_count(self):
        self.header('Inbox', action=bool(self.inbox.pending))
        if self.inbox.pending:
            self.chip(self.panel.action_x, 75, 58, 'Undo', self.inbox.undo, CARD, MINT, 44, 15)
        self.scroll_window(0, 4)
        self.alert_rows = []
        total = len(self.inbox.items)
        self.text(200, 156, self.alert_count(), 40, MINT, width=315)
        self.text(200, 210, f'{total} in inbox', 19, SOFT)
        if total:
            self.row_chip(276, 243, 'Show senders', self.review_senders, CARD, BLUE, 51, 18)
        self.text(200, 333, 'Count only', 16, SOFT)

    def open_banner(self, item):
        if not self.inbox.items or item is not self.inbox.items[0] or time.monotonic() >= self.inbox.banner_until:
            return
        if self.count_banner(item):
            self.senders_revealed = False
            self.search_term = ''
            self.inbox_filter = None
            self.go('inbox')
        else:
            self.open_note(item)

    def set_sender_mute(self, name, muted):
        # App names are the existing persistent preference. Source IDs are
        # ephemeral and can distinguish two simultaneous senders only.
        current = self.inbox.muted
        if muted == (name in current):
            return
        if muted and len(current) >= 64:
            self.sender_error = '64 apps muted'
            return
        updated = [*current, name] if muted else [key for key in current if key != name]
        self.capture_settings()
        try:
            stage_preferences(self, {**self.opts, 'muted': updated})
        except (OSError, ValueError):
            self.sender_error = 'Check storage' if self.compatible else 'Newer settings'
            return
        self.sender_error = ''
        self.opts['muted'] = self.inbox.muted = updated
        if muted and self.inbox.items and self.inbox.items[0].app == name:
            self.inbox.banner_until = 0

    def draw_alertoptions(self, now):
        self.header('App alerts')
        note = self.note
        def active():
            return (self.page == 'alertoptions' and self.note is note and not self.dimmed
                    and any(n is note for n in self.inbox.items))
        if not active():
            self.text(200, 187, 'No longer in Inbox', 20, SOFT)
            self.chip(200, 266, 180, 'Inbox', lambda: self.go('inbox'))
            return
        def filter_source():
            if active():
                self.inbox_filter = note.group_key
                self.search_term = ''
                self.go('inbox')
                self.scroll = 0
        muted = note.app in self.inbox.muted
        def toggle():
            if active():
                self.set_sender_mute(note.app, not muted)
        self.text(200, 127, self.inbox.group_label(note), 21, BLUE, width=270)
        self.row_chip(173, 252, 'Only this source', filter_source, height=49)
        self.text(200, 221, 'All senders with this name', 16, SOFT, width=304)
        self.row_chip(266, 240, 'Unmute app' if muted else 'Mute app', toggle, CARD, MINT, 50)
        self.text(200, 316, self.sender_error or ('Muted' if muted else 'Alerts on'), 17,
                  GOLD if self.sender_error else SOFT)
        self.text(200, 340, 'Kept in Inbox', 15, SOFT)

    def alert_footer(self, label, action, *, detail=False):
        y = 330 if detail else 341
        if self.max_scroll:
            self.pair_chip(151, y, 118, label, action, CARD, PINK if detail else TEXT, 44, 16)
            self.pair_chip(265, y, 94, 'More' if self.scroll < self.max_scroll else 'Top',
                           self.more_rows, CARD, MINT, 44, 16)
        else:
            self.chip(200, y, 158, label, action, CARD, PINK if detail else TEXT, 46)

    def alert_targets(self):
        # No text or peer identity in input state. Order is unique per post,
        # including replacements that reuse the same ID and action label.
        box = self.inbox
        banner = None
        if box.items and box.banner_until and time.monotonic() < box.banner_until:
            item = box.items[0]
            banner = (item.order, self.count_banner(item), self.hidden_titles)
        if self.page not in ('inbox', 'detail', 'alertoptions', 'senders'):
            return banner
        return (banner, self.page_generation, self.scroll, self.count_inbox, self.hidden_titles,
                bool(self.inbox_filter), bool(self.search_term), tuple(n.order for n in self.matching_alerts()),
                tuple((n.order, n.offline, n.action_lost) for n in box.items),
                tuple(n.order for n in box.pending))

