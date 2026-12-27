"""Watch-side permissions, compact differences, conflict choice and Undo."""
from w2_art import BLUE, CARD, INK, MINT, GOLD, RED, SOFT
from w2_design import (EDITING, REVIEW, APPLIED, UNDONE, KEPT, EXPIRED, FIELDS, TICKS,
                       FACE, PLAN, BOTH, MANAGE, duration, previous, snapshot, DEFAULT_PLAN, LIMITS, update)
from w2_find_pages import target
from w2_packs import COLORS

SCOPES = {FACE: 'Watch face', PLAN: 'Intervals', BOTH: 'Face + intervals',
          4: 'Display & keys', 8: 'Alerts & touch', 16: 'Daily routines', 32: 'Inbox & privacy'}
LABELS = ('Style', 'Accent', 'Ticks', 'Upper field', 'Lower field',
          'Warm up', 'Run', 'Walk', 'Rounds', 'Cool down')
RESULTS = {APPLIED: 'Changes saved', KEPT: 'Watch kept', EXPIRED: 'Request expired', UNDONE: 'Restored'}


def description(w, values, i):
    n = values[i]
    if i == 0:
        return ('Analog' if n & 1 else 'Digital')+(' · 12 h' if n & 2 else ' · 24 h')+(' · Apps' if n & 4 else '')
    if i == 1:
        return COLORS[n]
    if i == 2:
        return TICKS[n]
    if i in (3, 4):
        return w.registry.fields.get(FIELDS[n], 'Unavailable')
    if not any(values[5:]):
        return 'No plan'
    if i in (5, 9):
        return f'{n} min'
    return str(n) if i == 8 else f'{n*15} s'


class DesignPages:
    def edit_intervals(self):
        self.interval_index = 0
        self.interval_error = ''
        self.interval_draft = list(self.opts['custom_intervals'] or DEFAULT_PLAN)
        self.push('intervaledit')

    def draw_intervaledit(self, now):
        self.header('Intervals')
        draft = getattr(self, 'interval_draft', None)
        if not draft:
            self.text(200, 190, 'Open from Workout', 18, SOFT)
            return
        i = self.interval_index
        lo, hi = LIMITS[i]

        def advance(step):
            self.interval_index = (i+step) % 5

        def adjust(step):
            draft[i] = max(lo, min(hi, draft[i]+step))
            self.interval_error = ''

        def commit():
            try:
                undo = self.opts['design_undo']
                keep = previous(self)
                update(self, PLAN, (0,)*5+tuple(draft), undo if keep and keep[0] == FACE else {})
            except (OSError, ValueError):
                self.interval_error = 'Cannot save · retry'
                return
            self.plan = 'Custom'
            self.back()

        self.chip(94, 142, 52, '‹', lambda: advance(-1), CARD, BLUE, 50, 27)
        self.chip(306, 142, 52, '›', lambda: advance(1), CARD, BLUE, 50, 27)
        self.text(200, 130, LABELS[5+i], 20, MINT)
        self.text(200, 157, f'{i+1} of 5', 15, SOFT)
        self.chip(96, 212, 64, '−', lambda: adjust(-1), CARD, BLUE, 56, 29)
        self.chip(304, 212, 64, '+', lambda: adjust(1), CARD, BLUE, 56, 26)
        self.text(200, 212, description(self, [0]*5+draft, 5+i), 27)
        seconds = duration(draft)
        self.text(200, 266, self.interval_error or f'Total · {seconds//60}:{seconds%60:02}', 18, SOFT)
        self.row_chip(319, 182, 'Save custom', commit, MINT, INK, 48, 17)

    def draw_phonedesign(self, now):
        self.header('Phone editor')
        d = self.link.design
        self.text(200, 123, target(self.link) if d.online else 'W2 Link', 18, BLUE, width=242)
        if d.phase in (EDITING, REVIEW):
            self.text(200, 163, SCOPES[d.scope], 21)
            if d.phase == EDITING:
                self.text(200, 207, 'Tap Load on phone', 19, MINT)
                self.text(200, 249, 'One edit · 5 minutes', 17, SOFT)
            else:
                conflict = snapshot(self, d.scope) != d.base
                self.text(200, 201, 'Watch changed' if conflict else 'Phone draft ready', 18, GOLD if conflict else MINT)
                self.row_chip(249, 226, 'Compare', lambda: self.push('designdiff'), CARD, BLUE, 48, 18)
            self.row_chip(310, 188, 'Keep watch' if d.phase == REVIEW else 'Cancel',
                          lambda: d.reset(KEPT), CARD, RED, 46, 17)
            return

        def cycle():
            order = tuple(SCOPES)
            d.scope = order[(order.index(d.scope)+1) % len(order)]

        self.row_chip(168, 236, SCOPES[d.scope], cycle, CARD, BLUE, 48, 18)
        hint = 'Uses built-in face' if self.template and d.scope & FACE else 'Tap to choose access'
        self.text(200, 212, d.error or RESULTS.get(d.phase, hint), 17, SOFT, width=286)
        if d.online and self.compatible:
            self.row_chip(258, 214, 'Allow once', d.allow, MINT, INK, 48, 18)
        else:
            self.text(200, 258, 'Connect W2 Link first' if self.compatible else 'Newer settings version', 18, GOLD)
        if previous(self):
            self.row_chip(316, 176, 'Undo last edit', lambda: self.push('designundo'), CARD, BLUE, 46, 17)
        else:
            self.text(200, 311, 'Review before save', 16, SOFT)

    def draw_designdiff(self, now):
        self.header('Compare')
        d = self.link.design
        if d.phase != REVIEW:
            self.text(200, 181, 'Draft closed', 20, GOLD)
            return
        changes = d.changes()
        remaining = []
        fields = MANAGE.get(d.scope)
        if changes:
            pos = d.selected % len(changes)
            i = changes[pos]
            current = snapshot(self, d.scope)
            label = fields[i][1] if fields else LABELS[i]
            if fields:
                if d.review_snapshot != current:
                    d.reviewed.clear()
                    d.review_snapshot = current
                d.reviewed.add(i)
                remaining = [pos for pos,k in enumerate(changes) if k not in d.reviewed]
            def describe(values):
                return str(fields[i][3][values[i]]) if fields else description(self,values,i)
            self.text(200, 121, f'{label} · {pos+1}/{len(changes)}', 18, SOFT)
            self.text(200, 155, 'Watch', 15, BLUE)
            self.text(200, 181, describe(current), 19, width=302)
            self.text(200, 211, 'Phone', 15, MINT)
            self.text(200, 237, describe(d.draft), 19, width=302)
            if len(changes) > 1:
                def step(n):
                    d.selected = (pos+n) % len(changes)
                self.pair_chip(138, 279, 114, 'Previous', lambda: step(-1), CARD, BLUE, 44, 16)
                self.pair_chip(262, 279, 114, 'Next', lambda: step(1), CARD, BLUE, 44, 16)
        else:
            self.text(200, 195, 'Already matches', 20, MINT)

        def confirm():
            if remaining:
                d.selected = remaining[0]
            elif d.check():
                self.push('designconfirm')
        self.row_chip(332, 168, 'See next' if remaining else 'Review', confirm, MINT, INK, 44, 17)

    def draw_designconfirm(self, now):
        self.header('Save edit?')
        d = self.link.design
        if d.phase != REVIEW or d.checked is None or d.checked != snapshot(self, d.scope):
            self.text(200, 173, 'Review again' if d.phase == REVIEW else 'Draft closed', 21, GOLD)
            self.row_chip(279, 182, 'Back', self.back, CARD, BLUE, 50, 18)
            return
        conflict = d.checked != d.base
        self.text(200, 131, 'Watch changed' if conflict else 'Ready to apply', 22, GOLD if conflict else MINT)
        self.text(200, 171, SCOPES[d.scope], 19)
        if d.scope in MANAGE:
            count = len(d.changes())
            detail = '1 setting reviewed' if count == 1 else f'{count} settings reviewed'
        elif d.scope & PLAN:
            plan = d.draft[5:]
            seconds = duration(plan) if any(plan) else 0
            detail = f'{seconds//60}:{seconds%60:02} · {plan[3]} rounds' if seconds else 'Remove custom plan'
        else:
            detail = COLORS[d.draft[1]]+' · '+TICKS[d.draft[2]]+' ticks'
        self.text(200, 206, detail, 17, BLUE)
        self.text(200, 239, d.error or ('Replace local edits?' if conflict else 'Replaces previous undo'),
                  16, GOLD if d.error or conflict else SOFT, width=283)

        def finish(apply):
            if apply:
                d.apply(conflict)
            else:
                d.reset(KEPT)
            if d.phase != REVIEW:
                self.go('phonedesign')
        self.row_chip(282, 200, 'Use phone' if conflict else 'Apply', lambda: finish(True),
                      GOLD if conflict else MINT, INK, 46, 18)
        self.row_chip(335, 162, 'Keep watch', lambda: finish(False), CARD, BLUE, 42, 16)

    def draw_designundo(self, now):
        self.header('Undo edit?')
        d = self.link.design
        saved = previous(self)
        if not saved:
            self.text(200, 180, 'Settings changed', 20, GOLD)
            return
        self.text(200, 146, SCOPES[saved[0]], 23, MINT)
        self.text(200, 193, 'Restore prior settings', 18)
        self.text(200, 231, d.error or ('Undo phone settings' if saved[0] in MANAGE else 'Current workout stays'), 16, SOFT)

        def restore():
            if previous(self) == saved:
                d.undo()
                if d.phase == UNDONE:
                    self.back()
        self.row_chip(303, 180, 'Restore', restore, CARD, GOLD, 50, 18)
