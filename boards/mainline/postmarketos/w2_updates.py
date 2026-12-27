"""Watch controls for the shared download queue and its offline forecast."""
from collections import deque
from copy import deepcopy
from threading import Lock
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT
from w2_delivery import Request, TYPES, candidates, size_label
from w2_maintenance import Scheduler, TERMINAL, MAX_JOBS, OWNER, REFRESH, cached, store_forecast
from w2_services import durable_home


class ManualWeather:
    """Cancel before the new sample is committed, without blocking the display on I/O."""
    def __init__(self, city, switch):
        self.city, self.switch = city, switch
        self.lock = Lock()
        self.state = 'Fetching'

    def cancel(self):
        with self.lock:
            if self.state != 'Fetching':
                return False
            self.state = 'Cancelled'
            return True

    def run(self, fetch):
        result = fetch(self.city)
        with self.lock:
            if not result or self.state == 'Cancelled':
                return None
            self.state = 'Saving'
        when = int(time.time())
        try:
            store_forecast(self.city, result, when)
            saved = True
        except (OSError, ValueError, TypeError):
            saved = False
        return result, when, saved


def fraction(job):
    return min(1, job.offset/job.total) if job.total else float(job.last in ('Updated', 'Unchanged'))


def short_status(job):
    if job.state == 'Copying':
        return f'{fraction(job):.0%}'
    return {'Waiting for charging':'Charger', 'Waiting for Wi-Fi':'Wi-Fi',
            'Check source':'Retry', 'Changed locally':'Conflict',
            'Out of space':'Space', 'Cooling down':'Cooling'}.get(job.state, job.state)


class Updates:
    def init_updates(self):
        self.city, self.forecast, self.forecast_when = cached()
        self.updater = Scheduler()
        self.downloads = deepcopy(list(self.updater.jobs.values()))
        self.update_error = self.updater.error
        self.update_choices = []
        self.update_commands = deque()
        self.selected_job = None
        self.selected_source = None
        self.next_update = 0
        self.update_blocker = ''

    def fresh_forecast(self):
        return self.forecast and (not self.forecast_when or 0 <= time.time()-self.forecast_when < REFRESH)

    def update_priority(self):
        if self.recording or 'memo' in self.jobs:
            return 'Recording'
        if self.ringing:
            return 'Alarm'
        if 'weather' in self.jobs:
            return 'Weather in use'
        if self.update_commands:
            return 'Waiting'
        return ''

    def updates_tick(self, now):
        if 'maintenance' in self.jobs or self.updater.error:
            return
        if not self.update_commands:
            if not self.downloads:
                return
            wall = time.time()
            expired = any(j.state not in TERMINAL and j.request.expires and wall >= j.request.expires
                          for j in self.downloads)
            if not expired and not any(j.state not in TERMINAL and not j.paused and
                                       (j.state != 'Scheduled' or wall >= max(j.request.earliest, 0 if j.once else j.due))
                                       for j in self.downloads):
                return
            blocker = self.update_priority()
            if not expired and self.update_blocker == blocker and now < self.next_update:
                return
            self.update_blocker = blocker
        command = self.update_commands.popleft() if self.update_commands else None

        def delivered(report):
            if not report:
                self.update_error = 'Queue unavailable'
                self.next_update = time.monotonic()+60
                return
            self.downloads, self.update_error, forecast = report
            if forecast and 'weather' not in self.jobs and forecast[2] >= self.forecast_when:
                self.city, self.forecast, self.forecast_when = forecast
                self.weather_error = ''
                self.weather_hour = 0
            if self.update_error:
                self.inbox.post('Updates', self.update_error)
            delay = 30
            for j in self.downloads:
                if j.paused or j.state in TERMINAL:
                    continue
                if j.state in ('Copying', 'Queued', 'Waiting'):
                    delay = 0
                elif j.state == 'Scheduled':
                    delay = min(delay, max(1, max(j.due, j.request.earliest)-time.time()))
                elif self.page in ('updates', 'download'):
                    delay = min(delay, 3)
            self.next_update = time.monotonic() + delay

        self.submit('maintenance', self.updater.advance, (command, self.update_priority), delivered)

    def update_action(self, op, arg):
        if not self.update_commands:
            self.update_commands.append((op, arg))
            self.next_update = 0

    def choose_update(self):
        self.update_choices = []
        self.update_error = ''
        self.push('updatefiles')
        generation = self.page_generation
        def ready(result):
            if self.page_generation != generation:
                return
            if not result:
                self.update_error = 'Check Inbox'
                return
            items, bad = result
            if bad:
                self.update_error = f'{bad} invalid in Inbox'
            if self.city:
                items.insert(0, Request('Weather', self.city, self.city[:48].strip(), 1048576, 'Wi-Fi'))
            self.update_choices = items
        self.submit('update-files', candidates, (), ready)

    def draw_updates(self, now):
        self.header('Updates', action=True)
        if not self.updater.error:
            self.icon(self.panel.action_x, 75, 'plus', BLUE, self.choose_update, 22)
        if not self.downloads:
            self.text(200, 150, self.update_error or 'No updates queued', 20, SOFT)
            self.text(200, 197, 'Choose a city in Weather', 17)
            self.text(200, 228, 'or put files in ~/Inbox', 17)
            if not self.updater.error:
                self.chip(200, 296, 202, 'Add update', self.choose_update, MINT, INK, 50)
            return
        def open_job(job):
            self.selected_job = job.ident
            self.push('download')
        items = self.downloads
        self.scroll_window(len(items), 3)
        for i, job in enumerate(items[self.scroll:self.scroll+3]):
            y = 136 + 62*i
            inset = 46 if i == 1 else 57
            rect = (inset, y-28, 400-inset, y+28)
            self.d.rounded_rectangle(rect, 20, CARD)
            self.text(200, y-10, job.request.label, 17, width=365-2*inset)
            self.text(200, y+11, short_status(job), 15, MINT if job.state == 'Complete' else BLUE,
                      width=365-2*inset)
            self.button(rect, lambda j=job: open_job(j))
        self.chip(200, 321, 194, 'Add update' if len(items) < MAX_JOBS else 'Queue full',
                  self.choose_update if len(items) < MAX_JOBS else None, CARD, BLUE, 45, 17)
        if self.update_error:
            self.text(200, 357, self.update_error, 14, GOLD, width=170)

    def draw_updatefiles(self, now):
        def choose(spec):
            self.selected_source = spec
            self.push('updatesource')
        self.header('Add update')
        rows = [(OWNER[item.kind]+' · '+item.label, lambda s=item: choose(s))
                for item in self.update_choices]
        self.rows(rows, 'Reading…' if 'update-files' in self.jobs else 'No sources found')
        self.text(200, 320, self.update_error or 'Weather and ~/Inbox', 16, SOFT, width=232)

    def draw_updatesource(self, now):
        self.header('Review')
        spec = self.selected_source
        if not spec:
            return
        lines = [spec.kind+' · '+spec.label, 'From '+spec.origin, spec.source,
                 spec.network+' · '+size_label(spec.estimated or spec.limit),
                 'On device' if durable_home() else 'Until reboot']
        for caption, stamp in (('From', spec.earliest), ('Until', spec.expires)):
            if stamp:
                lines.append(caption+' '+time.strftime('%d %b %H:%M', time.localtime(stamp)))
        if spec.network == 'Wi-Fi':
            lines.append('Uses Wi-Fi only')
        lines.append('Auto checks every 2 h while charging. Run once can use battery.')
        self.lines(self.wrapped('\n'.join(lines)), 5, 119)
        def enqueue(op):
            self.update_action(op, spec)
            self.go('updates')
        self.pair_chip(131, 287, 129, 'Run once', lambda: enqueue('download'), MINT, INK, 48, 17)
        self.pair_chip(269, 287, 129, 'Auto · 2 h', lambda: enqueue('schedule'), CARD, BLUE, 48, 17)
        if self.max_scroll:
            self.chip(200, 342, 146, 'Details' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, height=42, size=16)

    def draw_download(self, now):
        job = next((j for j in self.downloads if j.ident == self.selected_job), None)
        self.header('Update', action=True)
        if not job:
            return
        self.icon(self.panel.action_x, 75, 'info', BLUE, lambda: self.push('updateinfo'), 22)
        self.text(200, 122, job.request.label, 22, width=267)
        self.text(200, 163, job.state, 20, MINT if job.state == 'Complete' else GOLD, width=310)
        level = fraction(job)
        self.d.rounded_rectangle((69, 191, 331, 201), 5, CARD)
        if level:
            self.d.rounded_rectangle((69, 191, 69+max(2, round(262*level)), 201), 5, MINT)
        mode = 'Auto' if job.automatic and not job.once else 'Once'
        self.text(200, 227, f'{mode} · {size_label(job.offset)} / {size_label(job.total or job.request.estimated or job.request.limit)}',
                  16, SOFT, width=304)
        def run(op):
            self.update_action(op, job.ident)
            if op == 'forget':
                self.back()
        if job.state not in TERMINAL:
            pause = 'resume' if job.paused else 'pause'
            self.pair_chip(129, 275, 130, pause.title(), lambda: run(pause), height=46, size=17)
            self.pair_chip(271, 275, 130, 'Cancel', lambda: run('cancel'), CARD, RED, 46, 17)
        else:
            self.chip(200, 275, 207, 'Remove from list', lambda: run('forget'), height=46, size=17)
        if job.state not in ('Expired', 'Changed locally', 'Copying', 'Cancelled'):
            self.chip(200, 331, 164, 'Run once', lambda: run('once'), MINT, INK, 44, 17)

    def draw_updateinfo(self, now):
        job = next((j for j in self.downloads if j.ident == self.selected_job), None)
        self.header('Status')
        if not job:
            return
        spec = job.request
        lines = [OWNER[spec.kind]+' · '+spec.label, spec.origin, spec.network,
                 'Charging · 2 h' if job.automatic else 'On request', 'Last '+(job.last or '—'),
                 'Received '+size_label(job.transferred), 'Checks '+str(job.starts)]
        upcoming = max(job.due if not job.once else 0, spec.earliest) if job.state == 'Scheduled' else 0
        for caption, stamp in (('Updated', job.finished), ('Next', upcoming),
                               ('Expires', spec.expires)):
            if stamp:
                lines.append(caption+' '+time.strftime('%d %b %H:%M', time.localtime(stamp)))
        if spec.kind != 'Weather':
            lines.append('Saved in '+TYPES[spec.kind][2])
        self.lines(self.wrapped('\n'.join(lines)), 6, 124)
        if self.max_scroll:
            self.chip(200, 335, 148, 'More' if self.scroll < self.max_scroll else 'Top',
                      self.more_rows, height=44, size=17)
