"""Local SMS conversations, private session drafts and explicit modem review."""
from dataclasses import dataclass
import math
import re
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT, TEXT, face
from w2_text import shorten
from w2_contacts import contact_name, recipient_ok


@dataclass(frozen=True)
class Review:
    number: str
    text: str
    source: object
    person: str = ''


class MessagePages:
    def init_messages(self):
        self.incoming = None
        self.sent_sms = []
        self.sms_thread = []
        self.sms_drafts = {}
        self.sms_selection = self.sms_source = self.sms_review = None
        self.sms_person = ''

    def sms_name(self, number):
        return contact_name(self.contacts, number)

    @property
    def sms_current(self):
        return getattr(self.phone[3], 'selected', None)

    def read_sms(self, message, returning=False, mine=False):
        self.incoming = message
        self.message = ''
        number = message[1]
        self.sms_source = self.sms_current
        self.sms_thread = [(m, False) for m in reversed(self.phone[3]) if number and m[1] == number]
        if not mine and (message, False) not in self.sms_thread:
            self.sms_thread.append((message, False))
        self.sms_thread.extend((m, True) for source, m in self.sent_sms
                               if source == self.sms_source and m[1] == number)
        self.sms_thread.sort(key=lambda pair: pair[0][0])
        if returning:
            self.go('sms')
        else:
            self.push('sms')
        self.scroll = max(0, len(self.sms_lines()) - 5)

    def sms_lines(self):
        return [(line, mine) for (_, _, text), mine in self.sms_thread or [(self.incoming, False)]
                for line in self.wrapped(text, width=330 if self.panel.square else 274)]

    def draw_messages(self, now):
        self.header('Messages', action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, lambda: self.push('smsoptions'), 22)
        records = [(msg, False) for msg in self.phone[3]]
        records += [(msg, True) for source, msg in self.sent_sms if source == self.sms_current]
        messages = []
        seen = set()
        for msg, mine in sorted(records, key=lambda item: item[0][0], reverse=True):
            if not msg[1] or msg[1] not in seen:
                messages.append((msg, mine))
                seen.add(msg[1])
        self.scroll_window(len(messages), 3)
        if not messages:
            label = 'No messages' if self.phone[1] else 'SMS unavailable'
            if not self.phone[1] and getattr(self.phone[3], 'sources', []):
                label = 'Choose modem'
            self.text(200, 165, label, 20, SOFT)
            self.row_chip(229, 248, f'Drafts  ·  {len(self.sms_drafts)}', lambda: self.push('smsoptions'),
                          CARD, BLUE, 48, 17)
        for i, (msg, mine) in enumerate(messages[self.scroll:self.scroll + 3]):
            y = 134 + 63 * i
            x = self.panel.row_inset((50, 40, 50)[i])
            box = (x, y - 29, 400 - x, y + 29)
            self.d.rounded_rectangle(box, 23, CARD)
            self.text(x + 23, y - 11, self.sms_name(msg[1]), 17, BLUE, anchor='lm', width=354 - 2*x)
            body = ('You · ' if mine else '') + ' '.join(msg[2].split())
            preview = shorten(body, 354-2*x, face(16, self.opts['contrast']).getlength)
            self.text(x + 23, y + 11, preview, 16, MINT if mine else TEXT, False, anchor='lm')
            self.button(box, lambda item=msg, sent=mine: self.read_sms(item, mine=sent))
        def new():
            self.edit('Number', '', 21, lambda s: self.start_number(s, 'reply'), numeric=True)

        self.chip(155 if self.max_scroll else 200, 323, 154 if self.max_scroll else 186,
                  'New message', new, CARD, BLUE, 48, 17)
        if self.max_scroll:
            self.chip(278, 323, 76, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, CARD, MINT, 48, 16)

    def draw_smsoptions(self, now):
        current = self.sms_current
        items = [('phone', 'Watch SMS', current.label if current else 'Source', lambda: self.push('smssource')),
                 ('notes', 'Session drafts', str(len(self.sms_drafts)), None)]
        for number in reversed(self.sms_drafts):
            items.append(('message', self.sms_name(number), '›', lambda n=number: self.resume_sms(n)))
        self.dial_menu('Messages', items)

    def resume_sms(self, number):
        draft = self.sms_drafts.get(number)
        if draft:
            self.number, self.message, self.sms_source = draft.number, draft.text, draft.source
            self.sms_person = draft.person
            self.review_sms()

    def draw_smssource(self, now):
        def choose(source):
            if source not in getattr(self.phone[3], 'sources', []):
                self.phone_status = 'Source changed'
                return
            self.sms_selection = self.sms_source = source
            self.phone_status = ''
            if self.parents.get('smssource') == 'confirm':
                self.sms_review = Review(self.number, self.message, source, self.sms_person)
                self.sms_drafts[self.number] = self.sms_review
            self.next_phone = 0
            self.back()

        choices = [('phone', s.label, 'Selected' if self.sms_current == s else '›',
                    lambda src=s: choose(src)) for s in getattr(self.phone[3], 'sources', [])]
        self.dial_menu('Watch SMS', choices)
        if not choices:
            self.text(200, 171, 'No SMS modem', 21, SOFT)
            self.row_chip(242, 183, 'Retry', self.refresh_phone, CARD, BLUE, 50)

    def draw_sms(self, now):
        number = self.incoming[1]
        self.header(self.sms_name(number))
        lines = self.sms_lines()
        self.scroll_window(len(lines), 5)
        size = 23 if self.opts['large'] else 20
        for i, (line, mine) in enumerate(lines[self.scroll:self.scroll+5]):
            if len(lines) <= 2:
                half = min(174 if self.panel.square else 149, 20 + math.ceil(face(size, self.opts['contrast']).getlength(line)/2))
                x, y, h = (400-self.panel.row_inset(50)-half if mine else self.panel.row_inset(50)+half), 153 + i*77, 32
            else:
                x, y, h, half = (210 if mine else 190), 122+i*36, 17, 174 if self.panel.square else 149
            self.d.rounded_rectangle((x-half, y-h, x+half, y+h), min(h, 25), '#13382e' if mine else CARD)
            self.text(x, y, line, size, MINT if mine else TEXT, False, width=332 if self.panel.square else 284)
        valid = re.fullmatch(r'\+?[0-9]{1,20}', re.sub(r'[\s().-]', '', number))
        self.chip(162 if self.max_scroll else 200, 318, 138, 'Reply',
                  (lambda: self.start_number(number, 'reply')) if valid else None, self.action_accent, INK, 48)
        if self.max_scroll:
            self.chip(280, 318, 80, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, CARD, MINT, 48, 16)

    def keep_sms(self, value):
        self.message = value
        if value.strip():
            self.sms_drafts[self.number] = Review(self.number, value, self.sms_source, self.sms_person)
        else:
            self.sms_drafts.pop(self.number, None)

    def draft_sms(self, value):
        self.keep_sms(value)
        if value.strip():
            self.review_sms()
        elif self.page == 'confirm':
            self.back()

    def review_sms(self):
        self.sms_review = self.sms_drafts[self.number]
        self.scroll = 0
        self.confirm('send')

    def edit_sms(self):
        self.edit('Message', self.message, 480, self.draft_sms)

    def draw_reply(self, now):
        if self.parents.get('reply') == 'sms' and self.incoming:
            self.header(self.sms_name(self.incoming[1]))
            self.text(200, 115, ' '.join(self.incoming[2].split()), 17, SOFT, width=272)
            for i, phrase in enumerate(('On my way', 'In 10 minutes', 'Meet me outside')):
                self.chip(200, 161+i*55, 368 if self.panel.square else 248, phrase,
                          lambda v=phrase: self.draft_sms(v), CARD, self.action_accent, 48, 18)
            self.row_chip(328, 180, 'Edit draft' if self.message else 'Write reply',
                          self.edit_sms, CARD, self.action_accent, 44, 16)
            return
        self.header('Write SMS')
        self.text(200, 115, self.number, 19, SOFT, width=275)
        self.row_chip(168, 269, 'Edit draft' if self.message else 'Type a message', self.edit_sms, CARD, BLUE)
        self.row_chip(231, 245, 'On my way', lambda: self.draft_sms('On my way'))
        self.row_chip(294, 235, 'Call you later', lambda: self.draft_sms('Call you later'))

    def sms_ready(self, review):
        return (review is not None and self.page == 'confirm' and self.phone_action == 'send'
                and self.sms_review is review and self.phone[1] and self.sms_current == review.source
                and (self.number, self.message) == (review.number, review.text)
                and review == self.sms_drafts.get(review.number) and 'action' not in self.jobs)

    def submit_sms(self, review, modem):
        if not self.sms_ready(review):
            return
        self.phone_status = 'Sending…'
        generation = self.page_generation

        def send():
            if not recipient_ok(self.contacts_file, review.person, review.number):
                return 'Contact changed'
            modem('send', review.number, review.text, review.source or '')
            return True

        def result(ok):
            if ok == 'Contact changed':
                if self.sms_review is review and self.page_generation == generation:
                    self.phone_status = ok
                self.inbox.post('Phone', ok)
                return
            self.next_phone = 0
            same = self.sms_review is review and self.page_generation == generation
            status = 'SMS accepted' if ok else 'Send unconfirmed'
            if same:
                self.phone_status = status
            if ok:
                row = (time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), review.number, review.text)
                self.sent_sms = (self.sent_sms + [(review.source, row)])[-20:]
                if self.sms_drafts.get(review.number) is review:
                    del self.sms_drafts[review.number]
                if same:
                    self.message = ''
                    if (self.parents.get('confirm') == 'reply' and self.parents.get('reply') == 'sms'
                            and self.incoming and self.sms_current == review.source):
                        self.read_sms(self.incoming, returning=True)
                    else:
                        self.go('messages')
            self.inbox.post('Phone', status)
        self.submit('action', send, (), result)

    def draw_sms_review(self):
        review = self.sms_review
        busy = 'action' in self.jobs
        self.header('Send SMS?', action=True)
        self.chip(self.panel.action_x, 75, 56, 'Clear',
                  None if busy else lambda: self.push('smsactions'), CARD, PINK, 44, 15)
        size = 19
        while size > 14 and face(size).getlength(self.number) > 306:
            size -= 1
        self.text(200, 118, self.number, size, width=306)
        self.lines(self.wrapped(self.message), 3, 148)
        source = review.source if review else None
        missing = source != self.sms_current or not self.phone[1]
        label = source.label if source else 'Choose modem' if getattr(self.phone[3], 'sources', []) else 'Watch SMS'
        source_line = f'{label}  ·  {len(self.message)}/480'
        size = 16 if self.panel.square or face(16).getlength(source_line) <= 290 else 14
        self.row_chip(250, 300, source_line, None if busy else lambda: self.push('smssource'), CARD, BLUE, 42, size)
        status = self.phone_status or ('Check source' if missing and self.phone[1] else
                                       'Modem unavailable' if missing else 'Ready')
        self.text(200, 285, status, 16, GOLD if missing or self.phone_status else SOFT, width=283)
        for i, (label, fn) in enumerate((
            ('Edit', None if busy else self.edit_sms),
            ('Send', (lambda: self.send_review(review)) if self.sms_ready(review) else None),
            ('More' if self.scroll < self.max_scroll else 'Top', self.more_rows if self.max_scroll else None),
        )):
            if i == 2 and not self.max_scroll:
                continue
            if self.panel.square:
                x, width = self.panel.columns(i, 3 if self.max_scroll else 2)
            else:
                x, width = ((120+i*80, 74) if self.max_scroll else (132+i*100, 94))
            self.chip(x, 324, width, label, fn, MINT if i == 1 else CARD,
                      INK if i == 1 else BLUE, 46, 16)

    def draw_smsactions(self, now):
        self.header('Discard?')
        self.text(200, 149, self.number, 18, width=307)
        self.row_chip(216, 224, 'Keep draft', self.back, CARD, BLUE)
        self.row_chip(283, 224, 'Discard draft', self.discard_sms, PINK, INK)

    def discard_sms(self):
        self.keep_sms('')
        self.sms_review = None
        self.editor = None
        self.go('messages')
