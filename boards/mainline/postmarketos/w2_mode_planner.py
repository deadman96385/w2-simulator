"""Edit one weekly window per mode. No override changes until the final review."""
import datetime as dt
import math
import re
import time
from zoneinfo import ZoneInfo

from w2_art import BLUE, CARD, GOLD, INK, MINT, PINK, SOFT
from w2_mode_schedule import clean_plans, current, conflict, days_label, default_plan, span_label, valid, window
from w2_preferences import stage_preferences
from w2_schedule import hhmm


class ModePlanner:
    def init_mode_plans(self):
        self.opts['mode_plans'] = clean_plans(self.opts['mode_plans'])
        self.mode_window = self.mode_checked = None
        self.plan_name = 'Sleep'
        self.plan_draft = default_plan(self.plan_name)
        self.plan_bound = 'start'
        self.plan_error = ''
        self.plan_base = None

    def scheduled_tick(self, wall, force=False):
        if self.active_mode and not self.mode_window:
            return
        plans = self.opts['mode_plans']
        if not plans and not self.mode_window:
            return
        stamp = (int(wall//60),self.clock_zone)
        if stamp==self.mode_checked and not force:
            return
        self.mode_checked = stamp
        match = current(plans,wall,self.clock_zone)
        if match != self.mode_window:
            self.mode_window = match
            self.apply_mode(match.name if match else '')
        if match:
            self.mode_remaining = math.ceil((match.end-wall)/60)
        if self.page in ('quick','modes','modeplans','modepreview','planreview'):
            self.dirty = True

    def alarm_blocker(self, at, wall, elapsed):
        # Resolve the scheduled policy at the intended alarm minute, even
        # if the display loop resumed on the other side of a boundary.
        if (self.active_mode and not self.mode_window and
                (self.mode_due is None or at-wall < self.mode_due-elapsed)):
            name = self.active_mode
        else:
            match = current(self.opts['mode_plans'],at,self.clock_zone)
            name = match.name if match else ''
        return '' if name in self.opts['mode_alarms'] else name

    def skip_window(self, wall):
        # Manual priority lasts through the occurrence being replaced or exited.
        plans = self.opts['mode_plans']
        match = current(plans,wall,self.clock_zone)
        if match:
            plans[match.name]['skip'] = match.day
        self.mode_window = self.mode_checked = None

    def plan_edit(self,name):
        self.plan_name = name
        saved = self.opts['mode_plans'].get(name)
        self.plan_base = saved.copy() if saved else None
        self.plan_draft = saved.copy() if saved else default_plan(name)
        self.plan_error = ''
        self.push('modeplan')

    def draw_modeplans(self, now):
        plans = self.opts['mode_plans']
        self.dial_menu('Schedules',[
            (icon,name,span_label(plans[name]) if name in plans else 'Off',lambda n=name:self.plan_edit(n))
            for name,(icon,_,_) in self.mode_presets.items()])

    def draw_modeplan(self, now):
        name,plan = self.plan_name,self.plan_draft

        def edit(which):
            self.plan_bound = which
            self.plan_error = ''
            self.push('plantime')

        def review():
            self.plan_error = ''
            self.push('planreview')

        def disable():
            self.plan_error = ''
            self.push('planoff')

        self.header(name+' plan')
        for i,(key,title) in enumerate((('start','Start'),('end','End'))):
            self.row_chip(128+i*53,268,title+'   '+hhmm(plan[key]),lambda k=key:edit(k),CARD,BLUE,46,18)
        self.row_chip(234,276,'Days   '+days_label(plan['days']),lambda:self.push('plandays'),CARD,BLUE,46,17)
        if self.plan_base:
            self.pair_chip(132,301,126,'Turn off',disable,CARD,PINK,50,17)
            self.pair_chip(268,301,126,'Review',review,MINT,INK,50,17)
        else:
            self.row_chip(301,210,'Review',review,MINT,INK,50,18)

    def draw_plantime(self, now):
        plan,key = self.plan_draft,self.plan_bound

        def change(delta):
            plan[key] = (plan[key]+delta)%1440
            self.plan_error = ''

        def entered(value):
            if re.fullmatch(r'(?:[01][0-9]|2[0-3])[0-5][0-9]',value):
                change(60*int(value[:2])+int(value[2:])-plan[key])
            else:
                self.plan_error = 'Enter 0000 to 2359'

        self.header('Start time' if key=='start' else 'End time')
        self.text(200,181,hhmm(plan[key]),48,MINT)
        self.button((100,153,300,210),lambda:self.edit('HHMM','',4,entered,numeric=True),'Enter time',hhmm(plan[key]))
        for i,(n,label) in enumerate(((60,'1 h'),(15,'15 m'),(1,'1 m'))):
            for sign,y in ((1,125),(-1,238)):
                self.chip(100+i*100,y,92,('+' if sign==1 else '−')+label,
                          lambda d=sign*n:change(d),CARD,BLUE,44,16)
        self.text(200,281,self.plan_error or 'Tap time for digits',16,GOLD if self.plan_error else SOFT)
        self.row_chip(327,170,'Done',self.back,MINT,INK,44,17)

    def draw_plandays(self, now):
        self.header('Start days')
        plan = self.plan_draft
        self.text(200,115,'Use the day it starts',16,SOFT)
        for i,label in enumerate(('Mo','Tu','We','Th','Fr','Sa','Su')):
            x,y = (92+72*i,164) if i<4 else (128+72*(i-4),226)
            bit = 1<<i
            on = plan['days'] & bit
            self.chip(x,y,64,label,lambda b=bit:plan.update(days=plan['days']^b),
                      MINT if on else CARD,INK if on else SOFT,52,18)
        self.text(200,277,days_label(plan['days']) if plan['days'] else 'Choose a day',17,SOFT if plan['days'] else GOLD)
        self.row_chip(327,170,'Done',self.back if plan['days'] else None,MINT,INK,44,17)

    def plan_problem(self):
        if not self.plan_draft['days']:
            return 'Choose a start day'
        if not valid(self.plan_draft):
            return 'Start and end match'
        other = conflict(self.opts['mode_plans'],self.plan_name,self.plan_draft)
        if other:
            return 'Overlaps '+other
        if not self.compatible:
            return 'Newer settings'
        return ''

    def plan_commit(self,remove=False):
        name = self.plan_name
        plans = self.opts['mode_plans'].copy()
        if (self.page!=('planoff' if remove else 'planreview') or plans.get(name)!=self.plan_base
                or (remove and name not in plans)):
            self.plan_error = 'Schedule changed'
            return
        if remove:
            del plans[name]
        else:
            self.plan_error = self.plan_problem()
            if self.plan_error:
                return
            plans[name] = self.plan_draft.copy()
        try:
            stage_preferences(self,{**self.opts,'mode_plans':plans})
        except (OSError,ValueError) as exc:
            self.plan_error = str(exc) if isinstance(exc,ValueError) else 'Check storage'
            return
        self.opts['mode_plans'] = plans
        self.scheduled_tick(time.time(),force=True)
        self.go(self.parents.get('modeplan','modeplans'))

    def draw_planoff(self, now):
        self.header('Turn off?')
        self.text(200,142,self.plan_name+' schedule',21,MINT)
        self.text(200,185,span_label(self.plan_draft),22)
        active = self.mode_window and self.mode_window.name==self.plan_name
        self.text(200,230,self.plan_error or ('Ends this mode now' if active else 'Other modes stay as set'),17,GOLD)
        self.pair_chip(134,294,116,'Cancel',self.back,height=48,size=17)
        self.pair_chip(266,294,116,'Turn off',lambda:self.plan_commit(True),CARD,PINK,48,17)

    def draw_planreview(self, now):
        name = self.plan_name
        plan = self.plan_draft.copy()
        problem = self.plan_problem()
        self.header(name+' plan')
        self.text(200,121,span_label(plan),25,MINT)
        overnight = plan['start']>plan['end']
        self.text(200,156,days_label(plan['days'])+(' · overnight' if overnight else ' · local'),16,SOFT,width=326)
        if problem:
            self.text(200,211,problem,20,GOLD)
            self.row_chip(291,208,'Edit',self.back,height=50)
            return
        wall = time.time()
        upcoming = window(name,plan,wall,self.clock_zone,upcoming=True)
        if self.active_mode and not self.mode_window:
            info = 'Manual mode first'
        elif upcoming.start<=wall:
            info = 'Active on save'
        else:
            local = dt.datetime.fromtimestamp(upcoming.start,ZoneInfo(self.clock_zone) if self.clock_zone else None)
            info = local.strftime('Next %a %d · %H:%M')
        self.text(200,190,self.plan_error or info,17,GOLD)
        alarms = name in self.opts['mode_alarms']
        quiet = name in self.opts['mode_quiet']
        self.text(200,224,('Alarms on' if alarms else 'Alarms off')+(' · Quiet' if quiet else ' · Usual alerts'),
                  18,MINT if alarms else PINK)
        self.text(200,257,'DST adjustment' if upcoming.adjusted else self.mode_presets[name][2],16,SOFT)
        self.pair_chip(134,312,116,'Back',self.back,height=48,size=17)
        self.pair_chip(266,312,116,'Save',self.plan_commit,MINT,INK,48,17)
