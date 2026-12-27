"""Shared review, controls and lifecycle for built-in mini app templates."""
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT, glyph
from w2_minis import LIMIT, CountdownMini
from w2_mini_timers import MiniTimers
from w2_timers import duration
from w2_preferences import stage_preferences


class MiniPages(MiniTimers):
    def init_minis(self):
        self.mini_failures = {}
        self.mini_key = next(iter(self.registry.catalog), '')
        self.mini_error = ''
        active = []
        for key, app in self.registry.catalog.items():
            raw = self.opts['mini_apps'].get(key)
            if not raw or not app.available(self.board, self.registry):
                continue
            try:
                state = app.stage(raw)
            except ValueError:
                continue
            if state['enabled'] and raw == state:
                active.append(key)
        self.registry.activate(active)

    def mini_subscriptions(self, key):
        app = self.registry.minis[key]
        if (app.optional and self.opts['mini_apps'][key]['access']
                and self.providers.supported(app.optional)):
            yield 'mini-'+key, app.optional, 5

    def mini_field(self, key, now=None):
        if isinstance(self.registry.minis[key],CountdownMini):
            return self.mini_timer_field(key,time.monotonic() if now is None else now)
        state = self.opts['mini_apps'][key]
        return f"{self.registry.minis[key].title}  {state['count']}/{state['goal']}"

    def mini_select(self, key):
        self.mini_key, self.mini_error = key, ''
        self.push('miniconfig' if key in self.registry.minis else 'minipreview')

    def draw_minis(self, now):
        rows = []
        for key, app in self.registry.catalog.items():
            state = self.opts['mini_apps'].get(key)
            status = 'Open' if key in self.registry.minis else 'Review'
            if not app.available(self.board, self.registry):
                status = 'Blocked'
            elif state is not None and key not in self.registry.minis:
                status = 'Saved'
            rows.append((app.icon,app.title,status,lambda k=key:self.mini_select(k)))
        self.dial_menu('Mini apps',rows)
        if len(rows) <= 2:
            self.text(200,253,'Built into this image',18,SOFT)
            self.text(200,294,'Find enabled apps in',16,SOFT)
            self.text(200,323,'All apps',20,MINT)

    def draw_minipreview(self, now):
        app = self.registry.catalog[self.mini_key]
        self.header('Preview',action=True)
        self.icon(self.panel.action_x,75,'info',BLUE,lambda:self.push('miniinfo'),22,title='App details')
        glyph(self.im,200,133,app.icon,MINT,40)
        self.text(200,177,app.title,24)
        preview = ('Timer  ·  '+duration(app.goals[0]) if isinstance(app,CountdownMini)
                   else f'Count to {app.goals[0]}  ·  Tap + or −')
        self.text(200,215,preview,17,SOFT)
        self.text(200,250,f'{app.publisher}  ·  Version {app.version}  ·  Offline',16,BLUE)
        self.row_chip(309,206,'Review access',lambda:self.push('minireview'),CARD,MINT,48,17)

    def draw_miniinfo(self, now):
        app = self.registry.catalog[self.mini_key]
        self.header('App details')
        self.text(200,123,app.title+'  ·  v'+str(app.version),20,MINT)
        self.text(200,161,f'Built in  ·  {app.publisher}  ·  API {app.target}',17)
        panels = 'Round + square' if len(app.panels)==2 else app.panels[0].title()
        self.text(200,194,f'{panels}  ·  {app.minimum_size} px+',17,SOFT)
        self.text(200,227,'Requires IIO' if app.required else 'No hardware required',17,BLUE)
        self.text(200,259,'No download or extra files',16,SOFT)
        self.row_chip(311,178,'Back',self.back,height=46,size=17)

    def draw_minireview(self, now):
        app = self.registry.catalog[self.mini_key]
        self.header('Permissions')
        self.text(200,123,'No network or phone',18,MINT)
        timed = isinstance(app,CountdownMini)
        self.text(200,157,'Runs until done or paused' if timed else f'{LIMIT} B  ·  No background use',16,SOFT)
        supported = app.optional and self.providers.supported(app.optional)
        detail = ('Steps optional · Off' if supported else 'Steps unavailable') if app.optional else 'No sensors'
        self.text(200,194,'One system timer' if timed else detail,18,BLUE)
        error = self.mini_error
        raw = self.opts['mini_apps'].get(app.key)
        try:
            state = app.stage(raw)
            if timed:
                note = 'Timer alerts  ·  '+duration(state['seconds'])
            else:
                note = 'New counter' if raw is None else f"Keep count · {state['count']}"
                if raw is not None and state['version'] != raw['version']:
                    note = f"Upgrade · Keep {state['count']}"
        except ValueError as exc:
            error = str(exc)
        if not app.available(self.board,self.registry):
            error = 'Needs another board'
        if not self.compatible:
            error = 'Newer settings'
        self.text(200,236,error or note,17,GOLD)
        if error:
            self.row_chip(299,176,'Back',self.back,height=48)
        else:
            self.pair_chip(134,299,116,'Cancel',self.back,height=48,size=17)
            self.pair_chip(266,299,116,'Enable',lambda:self.switch_mini('enable'),MINT,INK,48,17)

    def mini_impact(self, key):
        pins = sum(self.opts[k] == key for k in ('upper','lower','favorite')) + (key in self.widgets)
        packs = sum(key in p['apps'] for p in self.opts['packs'])
        return pins, packs

    def switch_mini(self, operation):
        key = self.mini_key
        app = self.registry.catalog[key]
        enabling = operation == 'enable'
        if (self.page != ('minireview' if enabling else 'miniremove')
                or enabling == (key in self.registry.minis) or operation not in ('enable','keep','erase')):
            return
        self.mini_error = ''
        draft = {**self.opts, 'mini_apps':self.opts['mini_apps'].copy()}
        active = set(self.registry.minis)
        try:
            state = app.stage(draft['mini_apps'].get(key))
            if enabling:
                if not app.available(self.board, self.registry):
                    raise ValueError('Unsupported board')
                draft['mini_apps'][key] = dict(state,enabled=True,access=False)
                active.add(key)
            else:
                active.remove(key)
                if operation == 'keep':
                    draft['mini_apps'][key] = dict(state,enabled=False,access=False)
                else:
                    del draft['mini_apps'][key]
                for field, default in (('upper','calendar'), ('lower','power'), ('favorite','timer')):
                    if draft[field] == key:
                        draft[field] = default
                draft['glances'] = [g for g in self.widgets if g != key]
                draft['return_apps'] = {k:v for k,v in draft['return_apps'].items() if k != key}
                draft['packs'] = [dict(p,apps=[k for k in p['apps'] if k != key]) for p in draft['packs']
                                  if p['apps'] != [key]]
            stage_preferences(self,draft)
        except (OSError, ValueError) as exc:
            self.mini_error = 'Check storage' if isinstance(exc,OSError) else str(exc)
            return
        self.opts.update(draft)
        self.mini_failures.pop(key,None)
        self.registry.activate(active)
        self.app_list = self.registry.all_apps
        if not enabling:
            if self.wake_app == key:
                self.wake_app = 'notes'
            self.set_glances(self.opts['glances'])
            self.parents.pop(key,None)
            self.parents.pop('miniconfig',None)
        self.parents['minis'] = self.parents.get('minis','directory')
        if enabling:
            self.parents['miniconfig'] = 'minis'
            self.go('miniconfig')
        else:
            self.go('minis')

    def draw_miniconfig(self, now):
        key = self.mini_key
        app = self.registry.minis.get(key)
        if not app:
            self.draw_minis(now)
            return
        state = self.opts['mini_apps'][key]
        def goal():
            state['goal'] = app.goals[(app.goals.index(state['goal'])+1)%len(app.goals)]
        def access():
            state['access'] = not state['access']
        def remove():
            self.mini_error = ''
            self.push('miniremove')
        if isinstance(app,CountdownMini):
            items = [(app.icon,'Open','›',lambda:self.push(key)),
                     ('timer','Duration',duration(self.mini_seconds(key)),lambda:self.push('minitimes')),
                     ('grid','All timers','›',lambda:self.push('timers'))]
        else:
            items = [(app.icon,'Open',str(state['count']),lambda:self.push(key)),
                     ('graph','Goal',str(state['goal']),goal)]
        if app.optional:
            supported = self.providers.supported(app.optional)
            status = ('On' if state['access'] else 'Off') if supported else 'Missing'
            items.append(('hand','Show steps',status,access if supported else None))
        items += [('clock','Shortcuts','›',lambda:self.push('minipins')),('trash','Remove','›',remove)]
        self.dial_menu(app.title,items)

    def draw_minipins(self, now):
        key = self.mini_key
        if key not in self.registry.minis:
            self.draw_minis(now)
            return
        def pin(field):
            if field == 'glance':
                pages = [g for g in self.widgets if g != key]
                self.set_glances(pages if key in self.widgets else [key,*pages])
            elif field == 'favorite':
                was_favorite = self.opts[field] == key and not self.opts['favorite_action']
                self.opts['favorite_action'] = ''
                self.opts[field] = 'timer' if was_favorite else key
            else:
                self.native_face()
                self.opts[field] = ('calendar' if field == 'upper' else 'power') if self.opts[field] == key else key
        def row(field, label):
            shown = key in self.widgets if field == 'glance' else self.opts[field] == key
            if field == 'favorite' and self.opts['favorite_action']:
                shown = False
            return ('clock',label,'On' if shown else 'Off',lambda:pin(field))
        items = [row('glance','Glance'),row('upper','Top field'),row('lower','Bottom field'),row('favorite','Favorite')]
        if self.template:
            items[1:3] = [('clock','Custom face','Active',None)]
        self.dial_menu('Shortcuts',items)

    def draw_miniremove(self, now):
        self.header('Remove app?')
        key = self.mini_key
        pins,packs = self.mini_impact(key)
        self.text(200,125,self.registry.catalog[key].title,21,GOLD)
        self.text(200,163,f'Clear {pins} pins  ·  Edit {packs} packs',17)
        self.text(200,197,'Empty packs disappear',16,SOFT)
        timed = isinstance(self.registry.catalog[key],CountdownMini)
        note = 'Timers stay in All timers' if timed else 'Revoke access and wake rule'
        self.text(200,228,self.mini_error or note,16,GOLD if self.mini_error else SOFT)
        self.pair_chip(126,287,138,'Keep setup' if timed else 'Keep count',lambda:self.switch_mini('keep'),CARD,MINT,50,16)
        self.pair_chip(274,287,138,'Erase data',lambda:self.switch_mini('erase'),CARD,PINK,50,16)
        self.text(200,339,'Back cancels',15,SOFT)

    def paint_mini(self, key, now):
        try:
            self.draw_mini(self.registry.minis[key],now)
        except Exception:
            # Never strand the user on a broken panel. Keep saved data and packs.
            self.mini_failures[key] = self.mini_failures.get(key,0)+1
            failed = self.mini_failures[key] >= 2
            if failed:
                state = self.opts['mini_apps'][key]
                state.update(enabled=False,access=False)
                self.registry.activate(set(self.registry.minis)-{key})
                self.app_list = self.registry.all_apps
                for field, default in (('upper','calendar'),('lower','power'),('favorite','timer')):
                    if self.opts[field] == key:
                        self.opts[field] = default
                self.opts['return_apps'].pop(key,None)
                self.set_glances(list(self.widgets))
                self.native_face()
            self.go('home')
            self.buttons.clear()
            self.face_targets.clear()
            self.im.paste(INK,(0,0,400,400))
            self.draw_home(now)
            self.inbox.post('Mini apps','App disabled' if failed else 'Could not open',key)

    def draw_mini(self, app, now):
        if isinstance(app,CountdownMini):
            self.paint_mini_timer(app,now)
            return
        key = app.key
        state = self.opts['mini_apps'][key]
        count,goal = state['count'],state['goal']
        color = MINT if count >= goal else BLUE
        def settings():
            self.mini_select(key)
        def change(action):
            if self.visible_page == key and self.opts['mini_apps'].get(key) is state:
                self.opts['mini_apps'][key] = app.apply(state,action)
        self.header(app.title, action=True)
        self.icon(self.panel.action_x,75,'gear',BLUE,settings,22,title='App settings')
        self.d.arc((127,107,273,253),-218,38,'#263442',8)
        self.d.arc((127,107,273,253),-218,-218+round(256*min(1,count/goal)),color,8)
        self.text(200,167,str(count),44 if count<1000 else 35,color)
        self.text(200,206,'Goal met' if count>=goal else f'of {goal}',17,SOFT)
        self.button((145,137,255,222),lambda:self.push('minireset'),f'Count {count}, reset')
        note = 'Tap count to reset'
        if state['access'] and app.optional:
            sample = self.providers.read(app.optional,now)
            note = (f'{sample.value} device steps' if sample.usable and str(sample.value).isdigit()
                    else 'Reading steps…' if sample.quality == 'loading' else 'Steps unavailable')
        self.text(200,247,note,16,SOFT,width=286)
        self.pair_chip(133,297,118,'−',lambda:change('subtract') if count else None,CARD,BLUE,52,28)
        self.pair_chip(267,297,118,'+',lambda:change('add'),MINT,INK,52,28)

    def draw_minireset(self, now):
        self.header('Reset count?')
        key = self.parents.get('minireset')
        if key == 'widgets':
            key = self.widgets[self.widget]
        if key not in self.registry.minis:
            self.row_chip(240,190,'Back',self.back)
            return
        state = self.opts['mini_apps'][key]
        app = self.registry.minis[key]
        def reset():
            if self.opts['mini_apps'].get(key) is state:
                self.opts['mini_apps'][key] = app.apply(state,'reset')
            self.back()
        self.text(200,157,app.title,22,MINT)
        self.text(200,206,f"{state['count']} → 0",26)
        self.pair_chip(134,289,116,'Cancel',self.back,height=48,size=17)
        self.pair_chip(266,289,116,'Reset',reset,CARD,PINK,48,17)
