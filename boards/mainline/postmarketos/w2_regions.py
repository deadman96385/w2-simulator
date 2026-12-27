"""Offline geographic sheets with explicit location ownership and segment boundaries."""
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, RED, SOFT, TEXT
from w2_records import documents, INVALID
from w2_routes import Route, Viewport
from w2_trail import Trail
from w2_trip import load_item
from w2_trip_map import read_map


def available():
    choices = []
    for path in documents().glob('*.w2map'):
        if len(choices) >= 64:
            break
        if path.is_symlink() or not path.is_file() or path.name.startswith('.'):
            continue
        try:
            data = read_map(path, time.time(), metadata=True)
            choices.append((data['title'],path.name,True))
        except INVALID:
            choices.append((path.stem,path.name,False))
    return sorted(choices)


def workout_lines(run):
    lines = []
    for _,lat,lon,start in run.points:
        if start or not lines:
            lines.append([])
        lines[-1].append((lat,lon))
    return lines


class Regions:
    def init_regions(self):
        self.region_card = self.region_route = self.region_run = None
        self.region_list = []
        self.region_notice = ''
        self.region_follow = self.region_pan = False

    def browse_regions(self, route=None, run=None):
        self.region_route = route
        self.region_run = run
        self.region_notice = ''
        self.region_list = []
        if self.page != 'regions':
            self.push('regions')
        generation = self.page_generation
        def loaded(rows):
            if generation == self.page_generation:
                self.region_list = rows or []
                if rows is None:
                    self.region_notice = 'Check Documents'
        self.submit('map-list',available,(),loaded)

    def open_region(self, name):
        generation = self.page_generation
        def loaded(item):
            if generation != self.page_generation or self.dimmed or self.concealed:
                return
            if not item or item.kind != 'Map' or not item.ready or not item.content.bounds:
                self.inbox.post('Maps','Check file or expiry')
                return
            if self.page != 'regions':
                self.region_route = self.region_run = None
            self.region_card = item
            self.region_follow = self.region_pan = False
            self.push('region')
        self.submit('map-open',load_item,(name,),loaded)

    def draw_regions(self, now):
        if not self.region_list:
            self.header('Offline maps')
            self.text(200,146,self.region_notice or ('Reading…' if 'map-list' in self.jobs else 'Add a .w2map file'),
                      21,GOLD if self.region_notice else TEXT)
            self.text(200,196,'W2 Link or Documents',17,SOFT)
            self.row_chip(265,210,'Refresh',lambda: self.browse_regions(self.region_route,self.region_run),
                          CARD,BLUE,48)
            return
        items = [('web',title,'Open' if ready else 'Check file',lambda file=name:self.open_region(file))
                 for title,name,ready in self.region_list]
        self.dial_menu('Offline maps',items)

    def workout_return(self):
        run = self.training
        if not run or not run.gps or run.truncated or not run.points:
            return
        lines = workout_lines(run)
        start, end = lines[0][0], lines[-1][-1]
        route = Route('Workout','',lines,[('Start',start),('Last point',end)],run.metres,
                      start,(0,0),(0,0))
        t = Trail(Viewport(route))
        t.start, t.lines, t.size, t.gaps = start,lines,len(run.points),len(lines)-1
        t.retrace()
        if not t.reverse:
            self.region_notice = t.reverse_error
            return
        self.trail = t
        self.trail_map = False
        self.push('trailguide')
        self.location('route', True)

    def draw_runmaps(self, now):
        run = self.training
        if not run:
            self.header('Workout')
            return
        usable = run.gps and bool(run.points) and not run.truncated
        self.dial_menu('Workout map',[
            ('web','Offline maps','Track' if run.points else 'Browse',lambda:self.browse_regions(run=run)),
            ('gps','Retrace','Use GPS' if usable else 'Full' if run.truncated else 'No track',
             self.workout_return if usable else None),
            ('grid','Routes','GPX',self.open_routes)])
        self.text(200,308,self.region_notice or 'Retrace stops at gaps',16,GOLD,width=260)

    def region_rect(self):
        return (16,103,384,240) if self.panel.square else (53,103,347,240)

    def region_touch(self,x,y,dx,dy):
        rect = self.region_rect()
        if not (rect[0]<=x<rect[2] and rect[1]<=y<rect[3]) or not self.region_card or time.time() >= self.region_card.valid_until:
            return False
        sheet = self.region_card.content
        self.region_follow = False
        if max(abs(dx),abs(dy)) >= 10:
            sheet.pan(rect,dx,dy)
        else:
            sheet.zoom(rect,1,(x,y))
        self.dirty = True
        return True

    def region_fix(self, now):
        if 'route' not in self.gps_owners:
            return None,None,''
        sample = self.route_fix(now)
        if not sample or now >= sample.expiry:
            return None,None,'Waiting for GPS'
        error = 6 if sample.quality == 'simulated' else getattr(sample.value,'error_m',None)
        if not error or not 0 < error <= 50:
            return None,None,'Check accuracy'
        label = ('Sim ' if sample.quality == 'simulated' else '')+f'±{error:.0f} m · {int(now-sample.taken)}s'
        return sample.value[:2],error,label

    def draw_region(self, now):
        item = self.region_card
        if not item or time.time() >= item.valid_until:
            self.header('Map expired')
            self.row_chip(220,206,'Choose map',self.back)
            return
        sheet,rect = item.content,self.region_rect()
        fix,error,status = self.region_fix(now)
        if self.region_follow and fix and sheet.project(fix):
            sheet.cx,sheet.cy = sheet.project(fix)
        layers,points = [],[]
        if self.region_route:
            layers.append((self.region_route.segments,BLUE))
            points = [point for _,point in self.region_route.places]
        if self.region_run and self.region_run is self.training:
            layers.append((workout_lines(self.region_run),MINT))
        self.header(item.title,action=True)
        self.icon(self.panel.action_x,75,'sliders',BLUE,lambda:self.push('regionmenu'),22,title='Map tools')
        self.d.rounded_rectangle(rect,12,CARD)
        note = sheet.paint_layers(self.im,rect,layers,fix,error,points)
        label = note or status or ('GPS trail' if self.region_run and layers and layers[0][0] else
                                  'GPX' if self.region_route else 'Offline')
        self.text(200,255,f'N ↑  ·  {2**sheet.level}×  ·  '+label,16,GOLD if note else TEXT,width=305)
        live = 'route' in self.gps_owners
        def power():
            self.region_follow = not live
            self.location('route',not live)
        if self.region_pan:
            for index,(title,dx,dy) in enumerate((('←',80,0),('↑',0,60),('↓',0,-60),('→',-80,0))):
                def pan(x=dx,y=dy):
                    self.region_follow = False
                    sheet.pan(rect,x,y)
                self.chip(200+(index*2-3)*(45 if self.panel.square else 35),294,
                          82 if self.panel.square else 62,title,pan,CARD,BLUE,44,20)
        else:
            span = 124 if self.panel.square else 100
            self.chip(200-span,294,span-8,'−',lambda:sheet.zoom(rect,-1),CARD,BLUE,44,23)
            def fit():
                self.region_follow = False
                sheet.fit()
            self.chip(200,294,span-8,'Fit',fit,CARD,MINT,44,17)
            self.chip(200+span,294,span-8,'+',lambda:sheet.zoom(rect,1),CARD,BLUE,44,23)
        if self.registry.supports('gnss'):
            self.row_chip(345,166,'Stop GPS' if live else 'Use GPS',power,RED if live else MINT,INK,44,17)
        else:
            self.text(200,341,'Offline only',16,SOFT)

    def draw_regionmenu(self, now):
        def toggle():
            self.region_pan = not self.region_pan
            self.back()
        def follow():
            self.region_follow = True
            self.back()
            self.location('route', True)
        items = [('sliders','Controls','Zoom' if self.region_pan else 'Pan',toggle),
                 ('info','Map details','›',lambda:self.push('regioninfo'))]
        if self.registry.supports('gnss'):
            items.insert(1,('gps','Centre on me','Use GPS',follow))
        self.dial_menu('Map tools',items)

    def draw_regioninfo(self, now):
        self.header('Map details')
        self.lines(self.wrapped(self.region_card.content.info),6,125)
        self.chip(200,331,160,'More' if self.scroll < self.max_scroll else 'Top',self.more_rows,height=44)
