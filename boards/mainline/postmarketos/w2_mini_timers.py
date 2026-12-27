"""A countdown mini app is a view of a named system timer, never a second clock."""
from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT
from w2_minis import CountdownMini
from w2_timers import MAX_TIMERS, MAX_DURATION, countdown, duration, field_duration


class MiniTimers:
    def mini_timer_visible(self):
        return isinstance(self.registry.minis.get(self.visible_page),CountdownMini)

    def mini_timer(self, key):
        state = self.opts['mini_apps'].get(key)
        if not state or key not in self.registry.minis:
            return None
        if state['instance']:
            return next((t for t in self.timers if t['id']==state['instance']),None)
        # Reuse the existing three-minute favorite by identity, never by label.
        if key == 'tea' and state['seconds']==180:
            return self.tea_row()

    def detach_mini_timer(self, row):
        for key,app in self.registry.catalog.items():
            state = self.opts['mini_apps'].get(key)
            if isinstance(app,CountdownMini) and isinstance(state,dict) and state.get('instance')==row['id']:
                if state.get('version')==app.version:
                    state['instance']=''
        if self.opts['tea_id'] == row['id']:
            self.opts['tea_id']=''

    def mini_seconds(self,key):
        row = self.mini_timer(key)
        return row['preset'] if row else self.opts['mini_apps'][key]['seconds']

    def mini_timer_field(self, key, now):
        row = self.mini_timer(key)
        title = self.registry.minis[key].title
        if row and row['uncertain']:
            return title+' · Check'
        left = self.time_left(row,now) if row else self.mini_seconds(key)
        separator = '  Ⅱ ' if row and self.timer_paused(row) else '  '
        return title+separator+field_duration(left, self.dimmed and row is not None and row['due'] is not None)

    def open_mini_timer(self, key):
        row = self.mini_timer(key)
        if row and self.choose_timer(row['id']):
            self.push('timer')
        elif len(self.timers)>=MAX_TIMERS:
            self.push('timers')
        else:
            self.mini_key = key
            self.push('minitimes')

    def draw_minitimes(self, now):
        app = self.registry.minis.get(self.mini_key)
        if not isinstance(app,CountdownMini):
            self.draw_minis(now)
            return
        key = app.key
        row = self.mini_timer(key)
        if row and (row['due'] is not None or row['uncertain'] or self.timer_paused(row)):
            self.header('Duration')
            self.text(200,158,'Reset before editing',20,GOLD)
            self.text(200,201,'Your timer is unchanged',17,SOFT)
            self.row_chip(276,219,'View timer',lambda:self.open_mini_timer(key),height=50)
            return
        def choose(seconds):
            if key not in self.registry.minis or self.mini_timer(key) is not row:
                return
            if row:
                if row['due'] is not None or row['uncertain'] or self.timer_paused(row):
                    return
                self.invalidate_timer_alert(row)
                self.opts['mini_apps'][key]['instance']=row['id']
                row.update(preset=seconds,left=seconds)
            self.opts['mini_apps'][key]['seconds']=seconds
            self.back()
        selected = self.mini_seconds(key)
        self.dial_menu('Duration', [
            ('timer',duration(n),'✓' if n==selected else '',lambda s=n:choose(s)) for n in app.goals])

    def paint_mini_timer(self, app, now):
        key = app.key
        state = self.opts['mini_apps'][key]
        row = self.mini_timer(key)
        running = row is not None and row['due'] is not None
        paused = row is not None and self.timer_paused(row)
        check = row is not None and row['uncertain']
        seconds = self.mini_seconds(key)
        left = self.time_left(row,now) if row else seconds
        full = row is None and len(self.timers)>=MAX_TIMERS
        label = ('Timer list full' if full else 'Restart · time unknown' if check else
                 'Paused' if paused else 'Repeating' if running and row['loop'] else
                 'Running' if running else 'Ready')
        def act(command):
            if (self.visible_page!=key or self.mini_timer(key) is not row
                    or self.opts['mini_apps'].get(key) is not state):
                return
            target = row
            if target is None:
                if command!='toggle' or len(self.timers)>=MAX_TIMERS:
                    return
                target = countdown(app.title, seconds)
                self.timers.append(target)
            state['instance'] = target['id']
            if key=='tea' and seconds==180 and not self.tea_row() and target['name']=='Tea' and not target['loop']:
                self.opts['tea_id'] = target['id']
            self.command_timer(target,command)

        self.header(app.title,action=True)
        self.icon(self.panel.action_x,75,'gear',BLUE,lambda:self.mini_select(key),22,title='App settings')
        color = GOLD if check or paused else MINT if running else BLUE
        self.text(200,144,duration(left),54,color)
        width = 320 if self.panel.square else 256
        x = 200-width//2
        self.d.rounded_rectangle((x,182,x+width,189),4,CARD)
        if left>0:
            self.d.rounded_rectangle((x,182,x+max(1,round(width*min(1,left/seconds))),189),4,color)
        self.text(200,211,label,17,GOLD if check or full else SOFT)
        self.button((55,108,345,227),lambda:self.open_mini_timer(key),
                    'View timer' if row else 'Timers' if full else 'Duration',duration(left))
        if full:
            self.row_chip(285,204,'All timers',lambda:self.push('timers'),height=52)
            return
        if running or paused or check:
            self.pair_chip(130,260,130,'Reset',lambda:self.review_timer_reset(row,key),CARD,PINK,46,17)
            extend = running and left<MAX_DURATION
            self.pair_chip(270,260,130,'+1 min' if running else 'View timer',
                           (lambda:act('extend')) if extend else None if running else lambda:self.open_mini_timer(key),
                           CARD,BLUE if extend or not running else SOFT,46,17)
        else:
            def edit():
                self.mini_key = key
                self.push('minitimes')
            self.row_chip(260,204,'Duration',edit,CARD,BLUE,46,17)
        title = 'Pause' if running else 'Resume' if paused else 'Restart' if check else 'Start'
        self.row_chip(311,174,title,lambda:act('toggle'),GOLD if running else MINT,INK,44,18)
