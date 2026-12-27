"""Calendar editing, date navigation and dated alerts in the watch shell."""
import calendar
import datetime as dt
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_calendar import change_event, event_key, make_event, snapshot, calendar_path, split_record, MODES
from w2_clock import calendar_span
from w2_schedule import MAX_REMINDERS, clean_alarm


def spans(event, day):
    start = dt.datetime.combine(day, dt.time())
    return event.when.date() == day or (event.end is not None and event.when < start < event.end)


def stamp(event):
    if not event.end:
        return 'All day'
    end = event.end.strftime('%H:%M')
    if event.end.date() > event.when.date():
        end += ' +'+str((event.end.date()-event.when.date()).days)
    return event.when.strftime('%H:%M')+' – '+end


def reminder(event, lead):
    at = event.when-dt.timedelta(minutes=lead)
    return clean_alarm(dict(label=event.title, date=at.date().isoformat(), repeat='Once',
                            alarm=at.hour*60+at.minute, event_key=event_key(event),
                            event_lead=lead), 'Reminder', True)


def still_current(event):
    try:
        return snapshot(calendar_path()).splitlines().count(event.source) == 1
    except (ValueError, OSError):
        return False


class EventPages:
    def init_event_pages(self):
        self.selected_event = self.event_before = self.event_proposal = None
        self.event_origin = 'agenda'
        self.event_repeat = 'Once'
        self.event_title = self.event_message = ''
        self.event_series = False
        self.month_first = None
        self.month_events = None
        self.month_checked = 0
        self.picked_day = dt.date.today()
        self.agenda_checked = 0
        self.calendar_context = None

    def calendar_changed(self):
        # Drop reads which began before the write, including pending Today data.
        for name in ('calendar', 'timeline', 'month'):
            job = self.jobs.pop(name, None)
            if job:
                job[0].cancel()
        self.month_first = self.month_events = None
        self.events = None
        self.today_items = []
        self.collection_today = []
        self.calendar_state = 'Loading…'
        self.today_generation += 1
        self.today_refresh = self.today_checked = self.agenda_checked = 0
        self.dirty = True

    def month_base(self):
        day = dt.date.fromtimestamp(time.time())
        year, month = divmod(day.year*12+day.month-1+self.month, 12)
        return dt.date(year, month+1, 1)

    def calendar_tick(self, now):
        if self.dimmed:
            return
        if self.visible_page not in ('calendar', 'today', 'briefing', 'month', 'monthday', 'agenda', 'openings'):
            return
        context = dt.date.fromtimestamp(time.time()), self.clock_zone
        if self.calendar_context and self.calendar_context != context:
            self.calendar_changed()
            if self.plan_date < context[0]:
                self.plan_date = context[0]
        self.calendar_context = context
        if self.page in ('calendar', 'agenda', 'openings') and now >= self.agenda_checked:
            self.read_agenda()
        if self.page not in ('month', 'monthday') and not (self.page == 'widgets' and self.visible_page == 'calendar'):
            return
        first = self.month_base()
        if self.month_first == first and now < self.month_checked:
            return
        if 'month' in self.jobs:
            return
        self.month_first, self.month_checked = first, now+60
        self.month_events = None
        days = calendar.monthrange(first.year, first.month)[1]
        self.submit('month', calendar_span, (first, days), lambda entries: setattr(self, 'month_events', entries))

    def pick_day(self, date):
        self.picked_day = date
        self.push('monthday')

    def occupied_days(self, first):
        if self.month_first == first and self.month_events is not None:
            return {n for n in range(1, calendar.monthrange(first.year, first.month)[1]+1)
                    if any(spans(e, first.replace(day=n)) for e in self.month_events)}
        return set()

    def draw_monthday(self, now):
        day = self.picked_day
        self.header(day.strftime('%a %d %b'), action=True)
        self.icon(self.panel.action_x, 75, 'calendar', MINT, lambda: self.new_entry(day), 22)
        items = [e for e in self.month_events or () if spans(e, day)]
        state = 'Loading…' if 'month' in self.jobs else 'Calendar unavailable' if self.month_events is None else 'No plans'
        self.rows([(('All day' if not e.end else e.when.strftime('%H:%M') if e.when.date() == day else 'Overnight')
                    +'  '+e.title, lambda event=e: self.show_event(event)) for e in items], state)
        self.row_chip(325, 163, '+ Event', lambda: self.new_entry(day), MINT, INK, 46)

    def show_event(self, event):
        if event.desktop:
            self.collection_show(*event.desktop)
            return
        self.event_message = ''
        self.event_origin = self.page
        self.selected_event = event
        self.push('eventview')

    def new_entry(self, day=None):
        self.event_origin = self.page
        self.event_day = day or dt.date.today()
        self.event_title = self.event_message = ''
        self.event_start = self.event_before = None
        self.event_minutes, self.event_repeat = 30, 'Once'
        self.push('event_day')

    def edit_entry(self):
        event = self.selected_event
        self.event_before = event
        self.event_day = event.when.date()
        self.event_title, self.event_message = event.title, ''
        self.event_repeat = 'Once'
        self.event_start = event.when.time() if event.end else None
        self.event_minutes = int((event.end-event.when).total_seconds()/60) if event.end else 30
        self.push('event_day')

    def linked_rule(self, event):
        key = event_key(event)
        return next((r for r in self.opts['reminders'] if key and r.get('event_key') == key), None)

    def draw_eventview(self, now):
        event = self.selected_event
        if not event:
            return
        can_plan = bool(event.end and event.when.timestamp() > time.time() and event_key(event))
        self.header('Repeat' if event.recurring else 'Event', action=can_plan)
        if can_plan:
            self.icon(self.panel.action_x, 75, 'clock', MINT, lambda: self.edit_context(event), 22,
                      title='Event plan')
        self.text(200, 122, event.when.strftime('%a %d %b %Y'), 18, BLUE)
        self.text(200, 159, stamp(event), 24, width=313)
        self.row_chip(207, 310, event.title, lambda: self.read_item(event.title), height=45)
        busy = 'add_event' in self.jobs
        allowed = split_record(event) and not busy
        self.pair_chip(130, 262, 128, 'Edit', self.edit_entry if allowed else None, height=48)
        self.pair_chip(270, 262, 128, 'Remove', self.review_removal if allowed else None, CARD, RED, 48, 17)
        if self.linked_rule(event):
            self.row_chip(321, 202, 'Reminder', lambda: self.propose_alert(event), height=46)
        elif event.end and event.when.timestamp() > time.time() and allowed:
            self.row_chip(321, 202, 'Remind me', lambda: self.propose_alert(event), MINT, INK, 46)
        else:
            self.text(200, 316, 'Saving…' if busy else 'Use Calcurse' if not allowed else 'No upcoming alert', 16, SOFT)

    def draw_event_day(self, now):
        self.header('Edit event' if self.event_before else 'New event')

        def enter(value):
            if len(value) == 4 and value.isascii() and value.isdigit():
                try:
                    self.event_start = dt.time(int(value[:2]), int(value[2:]))
                    self.event_message = ''
                    return
                except ValueError:
                    pass
            self.event_message = 'Use HHMM'

        def cycle():
            steps = (15, 30, 45, 60, 90, 120)
            if self.event_minutes >= steps[-1]:
                self.event_start = None
                self.event_minutes = 30
            else:
                self.event_minutes = next(m for m in steps if m > self.event_minutes)

        def step(delta):
            target = self.event_day+dt.timedelta(days=delta)
            if 1970 <= target.year <= 2099:
                self.event_day = target

        def title(value):
            cleaned = ' '.join(value.split())
            if not cleaned:
                self.event_message = 'Enter a title'
                return
            self.event_title = cleaned
            self.event_message = ''
            self.push('eventreview')

        self.text(200, 119, self.event_day.strftime('%a, %d %b %Y'), 21, MINT)
        self.pair_chip(130, 171, 116, '− Day', lambda: step(-1), height=44)
        self.pair_chip(270, 171, 116, '+ Day', lambda: step(1), height=44)
        def change():
            self.edit('HHMM', '', 4, enter, numeric=True)

        if self.event_start:
            self.pair_chip(132, 230, 121, self.event_start.strftime('%H:%M'), change, height=48)
            self.pair_chip(268, 230, 121, str(self.event_minutes)+' min', cycle, height=48)
        else:
            self.row_chip(230, 246, 'All day  ·  Set time', change, height=48, size=17)
        self.row_chip(292, 218, 'Edit title' if self.event_title else 'Enter title',
                      lambda: self.edit('Event title', self.event_title, max(52, len(self.event_title)), title),
                      MINT, INK, 50)
        self.text(200, 342, self.event_message or self.event_title, 15, SOFT, width=193)

    def draft_entry(self):
        return make_event(self.event_day, self.event_title, self.event_start, self.event_minutes, self.event_repeat)

    def draw_eventreview(self, now):
        self.header('Review')
        if not self.event_title:
            return
        self.text(200, 117, self.event_title, 21, width=280)
        self.text(200, 152, self.event_day.strftime('%a %d %b %Y'), 17, BLUE)
        try:
            entry = self.draft_entry()
        except ValueError:
            entry = None
        self.text(200, 184, stamp(entry) if entry else 'Check time', 21, GOLD)
        single = self.event_before and self.event_before.recurring
        busy = 'add_event' in self.jobs

        def cycle():
            self.event_repeat = MODES[(MODES.index(self.event_repeat)+1) % len(MODES)]

        self.row_chip(232, 262, 'This date only' if single else 'Repeat  ·  '+self.event_repeat,
                      None if single or busy else cycle, height=46, size=17)
        self.pair_chip(133, 291, 121, 'Back', None if busy else self.back, height=48)
        self.pair_chip(267, 291, 121, 'Save', (lambda: self.write_entry(self.event_before, entry))
                       if entry and not busy else None, MINT, INK, 48)
        linked = self.event_before and self.linked_rule(self.event_before)
        note = 'Move alert too' if entry and entry.end else 'Clear alert too'
        self.text(200, 340, 'Saving…' if busy else self.event_message or (note if linked else ''), 15, SOFT, width=205)

    def review_removal(self):
        self.event_series = False
        self.event_message = ''
        self.push('eventremove')

    def draw_eventremove(self, now):
        event = self.selected_event
        if not event:
            return
        self.header('Remove?')
        self.text(200, 126, event.title, 22, width=288)
        self.text(200, 163, event.when.strftime('%a %d %b')+'  '+stamp(event), 17, SOFT)
        busy = 'add_event' in self.jobs
        if event.recurring:
            self.row_chip(218, 255, 'Entire series' if self.event_series else 'This date only',
                          (lambda: setattr(self, 'event_series', not self.event_series)) if not busy else None,
                          CARD, GOLD, 48, 17)
        self.pair_chip(130, 277, 128, 'Cancel', None if busy else self.back, height=49)
        self.pair_chip(270, 277, 128, 'Remove', (lambda: self.write_entry(event, None, self.event_series))
                       if not busy else None, RED, INK, 49, 17)
        self.text(200, 329, 'Saving…' if busy else self.event_message or 'Clears linked alerts', 15, SOFT, width=224)

    def write_entry(self, old, new, series=False):
        if self.native.app and self.native.app.name == 'Calcurse':
            self.event_message = 'Close Calcurse'
            return
        generation = self.page_generation

        def done(result):
            if result in ('Saved', 'Removed'):
                self.move_alerts(old, new, series)
                self.calendar_changed()
                if generation == self.page_generation:
                    self.go(self.event_origin)
                else:
                    self.inbox.post('Calendar', result)
            elif generation == self.page_generation:
                self.event_message = result or 'Cannot save'
            else:
                self.inbox.post('Calendar', result or 'Cannot save')

        self.submit('add_event', change_event, (old, new, self.event_repeat, series), done)

    def move_alerts(self, old, new, series):
        if not old:
            return
        self.move_plans(old, new, series)
        key = event_key(old)
        for row in self.opts['reminders'][:]:
            linked = row.get('event_key')
            if not linked or not key or not (linked == key or (series and linked[10:] == key[10:])):
                continue
            if new and new.end and row['repeat'] == 'Once':
                lead = row.get('event_lead', 0)
                if new.when.timestamp() - lead*60 > time.time():
                    revised = reminder(new, lead)
                    if revised:
                        revised.update(rule_id=row['rule_id'], snooze_min=row['snooze_min'])
                        row.update(revised)
                        continue
            self.opts['reminders'].remove(row)
        self.alarm_index = min(self.alarm_index, len(self.rules)-1)

    def propose_alert(self, event, lead=0):
        current = self.linked_rule(event)
        if current:
            lead = current.get('event_lead', 0)
        proposal = reminder(event, lead)
        if not proposal:
            self.inbox.post('Calendar', 'Date unavailable')
            return
        self.event_message = ''
        self.event_proposal = event, proposal
        self.push('reminderdate')

    def alert_review(self):
        event, proposal = self.event_proposal
        lead = proposal.get('event_lead', 0)
        at = event.when-dt.timedelta(minutes=lead)
        current = self.linked_rule(event)
        busy = 'alertcheck' in self.jobs
        self.header('Reminder')
        self.text(200, 117, event.title, 19, width=280)
        self.text(200, 154, at.strftime('%a %d %b'), 17, BLUE)
        self.text(200, 192, at.strftime('%H:%M'), 36, GOLD)

        def change():
            self.event_proposal = event, reminder(event, 0 if lead else 5)
            self.event_message = ''

        def apply(valid):
            if self.page != 'reminderdate' or self.event_proposal is None or proposal is not self.event_proposal[1]:
                return
            if not valid:
                self.event_message = 'Reopen event'
                return
            if at.timestamp() <= time.time():
                self.event_message = 'Time has passed'
                return
            if current is None and len(self.opts['reminders']) >= MAX_REMINDERS:
                self.event_message = '16 reminders saved'
                return
            if current:
                proposal.update(rule_id=current['rule_id'], snooze_min=current['snooze_min'])
                current.update(proposal)
            else:
                self.opts['reminders'].append(proposal)
            self.back()

        def confirm():
            self.submit('alertcheck', still_current, (event,), apply)

        def cancel():
            if current:
                self.opts['reminders'].remove(current)
                self.alarm_index = min(self.alarm_index, len(self.rules)-1)
            self.back()

        self.row_chip(242, 236, '5 min early' if lead else 'At start', None if busy else change, height=45)
        self.pair_chip(133, 295, 123, 'Remove' if current else 'Cancel', None if busy else cancel,
                       CARD, RED if current else SOFT, 47, 17)
        future = at.timestamp() > time.time()
        self.pair_chip(267, 295, 123, 'Save', confirm if future and not busy else None, MINT, INK, 47, 17)
        info = 'Checking…' if busy else self.event_message or ('Time passed' if not future else 'Once')
        self.text(200, 341, info, 15, SOFT, width=204)
