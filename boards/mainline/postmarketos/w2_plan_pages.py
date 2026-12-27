"""Edit a dated plan or a completion rule. Back leaves the draft unapplied."""
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT
from w2_preferences import stage_preferences
from w2_plans import PlanEngine, MAX_PLANS, FOCUS, WHEN, EFFECTS, ON_FINISH, draft, valid, journey, resolve, same_source


def saved(w, key):
    return next((r for r in w.opts['plans'] if r['key'] == key), None)


def effect_name(row):
    if row['effect'] == 'Quiet':
        return 'Quiet 10m' if row['kind'] == FOCUS else 'Quiet'
    return row['effect']


class PlanPages(PlanEngine):
    def open_plans(self):
        self.plan_check = 0
        self.push('plans')

    def draw_plans(self, now):
        rows = []
        for row in self.opts['plans']:
            key = row['key']
            item = self.plan_sources.get(key)
            if row['kind'] == FOCUS:
                continue
            j = journey(row, item, time.time())
            title = item.title if item else row['source']
            note = ('Checking' if 'plan-sources' in self.jobs else 'Unavailable') if not j else (
                'Ended' if time.time() >= j.start else 'Leave '+j.clock(j.leave) if row['leave']
                else effect_name(row))
            rows.append(('clock', title, note, lambda r=row, obj=item: self.edit_context(obj, r)))
        focus = saved(self, FOCUS)
        self.dial_menu('My plans', [
            ('timer', 'Focus ends', effect_name(focus) if focus else 'Off', lambda: self.edit_context(FOCUS)),
            ('calendar', 'From event', 'Agenda', lambda: self.push('agenda')),
            ('web', 'From trip', 'Pinned', self.open_trip),
            *rows])

    def edit_context(self, item, existing=None):
        base = existing or draft(item)
        old = saved(self, base['key'])
        self.context_draft = (old or base).copy()
        self.context_old = old
        self.plan_item = item
        self.context_error = ''
        self.push('planedit')

    def draw_planedit(self, now):
        row = self.context_draft
        def toggle():
            row['leave'] = not row['leave']
        def number(key):
            self.context_number = key
            self.push('planminutes')
        items = []
        if self.plan_item:
            if row['kind'] == 'Event':
                items.append(('sun','Leave by','On' if row['leave'] else 'Off',toggle))
            if row['leave']:
                items += [('web', 'Travel', str(row['walk'])+' min', lambda: number('walk')),
                          ('clock', 'Get ready', str(row['prep'])+' min', lambda: number('prep')),
                          ('bell', 'Alert once', 'On' if row['alert'] else 'Off',
                           lambda: row.update(alert=not row['alert']))]
            if row['kind'] != 'Trip':
                items.append(('grid','At start' if row['kind']=='Event' else 'On finish',
                              effect_name(row),lambda: self.push('planeffect')))
                if row['effect'] != 'Off':
                    items.append(('clock','Only if',row['when'],lambda: self.push('planwhen')))
            items.append(('info','Review','›' if valid(row) else 'Pick action',
                          self.review_context if valid(row) else None))
        else:
            items.append(('info','Source missing','',None))
        if self.context_old:
            items.append(('close','Remove plan','›',lambda: self.push('planremove')))
        self.dial_menu('Focus ends' if row['kind']==FOCUS else 'Leave by' if row['kind']=='Trip' else 'Event plan',
                       items,action=bool(self.plan_item and valid(row)))
        if self.plan_item and valid(row):
            self.icon(self.panel.action_x,75,'info',MINT,self.review_context,22,title='Review plan')

    def draw_planminutes(self, now):
        row, key = self.context_draft, self.context_number
        self.header('Travel time' if key=='walk' else 'Get ready')
        self.text(200,130,'Before arrival' if key=='walk' else 'Before leaving',17,SOFT)
        self.text(200,187,str(row[key])+' min',36,MINT)
        for i, step in enumerate((-5,-1,1,5)):
            value = row[key]+step
            action = (lambda n=value: row.update({key:n})) if int(key=='walk') <= value <= 120 else None
            dx = 92 if self.panel.square else 76
            self.chip(int(200+(i-1.5)*dx),247,dx-8,f'{step:+}',action,CARD,TEXT,50)
        self.row_chip(313,180,'Done',self.back,MINT,INK,46)

    def context_options(self, title, key, choices):
        row = self.context_draft
        def choose(value):
            row[key] = value
            self.back()
        self.dial_menu(title,[('clock',effect_name(dict(row,effect=v)) if key=='effect' else v,
                                 '✓' if row[key]==v else '',lambda val=v: choose(val)) for v in choices])

    def draw_planeffect(self, now):
        options = ON_FINISH if self.context_draft['kind']==FOCUS else EFFECTS
        self.context_options('Action','effect',options)

    def draw_planwhen(self, now):
        self.context_options('Only if','when',WHEN)

    def review_context(self):
        self.context_error = ''
        self.context_review = journey(self.context_draft, self.plan_item, time.time())
        self.push('contextreview')

    def draw_contextreview(self, now):
        row, j = self.context_draft, self.context_review
        self.header('Preview')
        focus = row['kind'] == FOCUS
        title = 'Focus complete' if focus else self.plan_item.title
        self.text(200,119,title,19,BLUE,width=276)
        ready = focus or (j and j.start > time.time())
        if not ready:
            self.text(200,180,'Check date or source',20,GOLD)
        elif row['leave']:
            self.text(200,159,'Get ready '+j.clock(j.ready),22)
            self.text(200,199,'Leave '+j.clock(j.leave),26,MINT)
            self.text(200,237,j.source+' '+j.clock(j.start)+' · Local time',16,SOFT,width=315)
        else:
            label = effect_name(row)
            if row['effect'] == 'Quiet':
                label = 'Quiet 10 min' if focus else 'Quiet until end'
            self.text(200,166,label,24,MINT)
            self.text(200,207,row['when'],18)
            if j:
                self.text(200,239,'Starts '+j.clock(j.start),17,BLUE)
        note = 'Runs after last block' if focus else 'At event start'
        if row['leave']:
            note = 'Date field'+(' · Alert once' if row['alert'] else '')
            if self.face_keys[0] != 'calendar':
                note = 'Set Top to Date for face'
            if row['effect'] != 'Off':
                note = effect_name(row)+' · '+row['when']
        if self.opts['auto_paused'] and row['effect'] != 'Off':
            note = 'Rules paused'
        self.text(200,268,self.context_error or note,16,GOLD if self.context_error else SOFT,width=290)
        self.pair_chip(141,316,109,'Back',self.back,CARD,BLUE,46,17)
        self.pair_chip(259,316,109,'Save',self.save_context if ready and 'verify-plan' not in self.jobs else None,
                       MINT,INK,46,17)

    def draw_planremove(self, now):
        self.header('Remove plan')
        self.text(200,148,'Keep the original item',20)
        self.text(200,206,self.context_error or 'End any rule for this plan',17,SOFT,width=318)
        self.pair_chip(136,286,118,'Cancel',self.back,height=48)
        self.pair_chip(264,286,118,'Remove',lambda: self.commit_context(True),RED,INK,48,17)

    def save_context(self):
        row = self.context_draft.copy()
        generation = self.page_generation
        def checked(items):
            if generation != self.page_generation or self.dimmed or self.concealed:
                return
            item = (items or {}).get(row['key'])
            j = journey(row,item,time.time())
            if not item or not same_source(item, self.plan_item) or j != self.context_review or (j and j.start <= time.time()):
                self.context_error = 'Changed · reopen source'
                return
            self.commit_context(False)
        self.submit('verify-plan',resolve,([row],time.time()),checked)

    def commit_context(self, remove):
        row = self.context_draft.copy()
        key = row['key']
        old = saved(self,key)
        if old is not self.context_old:
            self.context_error = 'Plan changed'
            return
        rows = [r for r in self.opts['plans'] if r['key'] != key]
        if not remove:
            if not valid(row) or len(rows) >= MAX_PLANS:
                self.context_error = 'Check plan limit'
                return
            if old:
                row.update(notified=old['notified'], ran=old['ran'], muted=old['muted'])
            rows.append(row)
        self.capture_settings()
        try:
            stage_preferences(self,{**self.opts,'plans':rows})
        except (OSError, ValueError):
            self.context_error = 'Check storage · retry'
            return
        self.opts['plans'] = rows
        if key == FOCUS:
            self.focus_quiet_until = 0
        self.invalidate_plans()
        self.plan_zone = self.clock_zone
        if not remove:
            self.plan_sources[key] = self.plan_item
        self.update_plan_quiet(time.time())
        self.go(self.parents.get('planedit','home'))
        self.inbox.post('Plans','Plan removed' if remove else 'Plan saved',silent=True)
