"""A bounded raster map with a native, fit-relative viewport. No GPS access."""
from datetime import date

from io import BytesIO
from hashlib import sha256
import json
import math

from PIL import Image, ImageDraw

from w2_records import read_bytes
from w2_trip import check, string, Item, epoch


MAX_MAP = 4*1024*1024+32768


def region(data):
    bounds = data['bounds']
    check(isinstance(bounds, list) and len(bounds) == 4
          and all(type(x) in (int,float) and math.isfinite(x) for x in bounds))
    west,south,east,north = bounds
    check(-180 <= west <= 180 and -180 <= east <= 180 and -85 <= south < north <= 85)
    check(.0001 <= (east-west)%360 <= 30 and .0001 <= north-south <= 30)
    check(data['projection'] in ('latlon','mercator'))
    return west,south,east,north


def read_map(path, now, *, metadata=False):
    """A single metadata line and the unmodified raster. No archive extraction."""
    raw = read_bytes(path, MAX_MAP)
    header, sep, payload = raw.partition(b'\n')
    check(sep and 0 < len(header) < 32768 and 0 < len(payload) <= 4*1024*1024)
    data = json.loads(header.decode())
    check(data['version'] == 1 and data['kind'] == 'Map' and string(data['title']))
    Sheet.validate(data)
    region(data)
    check(sha256(payload).hexdigest() == data['image_sha256'])
    until = epoch(data['expires']) if data.get('expires') else math.inf
    check(now < until)
    if metadata:
        return data
    with Image.open(BytesIO(payload), formats=('JPEG','PNG')) as src:
        check(src.width*src.height <= 4_000_000 and src.getexif().get(274,1) == 1)
        image = src.convert('RGB')
    return Item(path.name, data['title'], 'Map', 'Ready', Sheet(image,data,len(raw)), until)


class Sheet:
    @staticmethod
    def validate(data):
        if 'bounds' in data or 'projection' in data:
            region(data)
        date.fromisoformat(string(data['date'], 10))
        for field in ('coverage', 'scale', 'license', 'attribution'):
            string(data[field], 180)

    def __init__(self, image, data, size):
        self.bounds = region(data) if 'bounds' in data else None
        self.projection = data.get('projection')
        self.image = image
        self.info = '\n'.join((data['title'], 'Area · '+data['coverage'], 'Map · '+data['date'],
                              'Source scale · '+data['scale'], 'Image · '+str((size+1023)//1024)+' KiB',
                              'Routing unavailable', 'Credit · '+data['attribution'],
                              'License · '+data['license']))
        if self.bounds:
            self.info += '\nNorth up · '+self.projection+'\nW S E N · '+' '.join(map(str,self.bounds))
        self.fit()

    def project(self, point):
        if not self.bounds:
            return
        lat,lon = point[:2]
        west,south,east,north = self.bounds
        span = (east-west)%360
        dx = (lon-west)%360
        if not (south <= lat <= north and dx <= span and -180 <= lon <= 180):
            return
        if self.projection == 'mercator':
            north,lat,south = (math.asinh(math.tan(math.radians(y))) for y in (north,lat,south))
        return self.image.width*dx/span, self.image.height*(north-lat)/(north-south)

    def paint_layers(self, canvas, rect, layers, fix=None, error=None, waypoints=()):
        """Project only covered samples. Break strokes at gaps and at sheet edges."""
        scale,sw,sh = self.window(rect)
        size = max(1,round(sw*scale)),max(1,round(sh*scale))
        view = Image.new('RGB',size)
        self.paint(view,(0,0,*size))
        pen = ImageDraw.Draw(view)

        def pixel(point):
            result = self.project(point)
            if result:
                x,y = result
                return round(size[0]/2+(x-self.cx)*scale),round(size[1]/2+(y-self.cy)*scale)

        def dot(pos, radius, color):
            x,y = pos
            pen.ellipse((x-radius,y-radius,x+radius,y+radius),color,'black',2)

        covered = missing = False
        for segments, color in layers:
            for segment in segments:
                prior = None
                for point in segment:
                    here = pixel(point)
                    if here is None:
                        missing = True
                    elif prior:
                        pen.line((prior,here),color,4)
                    else:
                        covered = True
                        dot(here,3,color)
                    prior = here
        for point in waypoints:
            pos = pixel(point)
            if pos:
                dot(pos,5,'#ffdc75')
        note = ('Partial track' if covered else 'Track outside') if missing else ''
        if fix:
            pos = pixel(fix)
            if not pos:
                note = 'Outside map'
            else:
                x,y = pos
                if 0 <= x < size[0] and 0 <= y < size[1]:
                    west,south,east,north = self.bounds
                    rx = error*scale*self.image.width/(111195*((east-west)%360)*math.cos(math.radians(fix[0])))
                    ry = error*scale*self.image.height/(111195*(north-south))
                    if self.projection == 'mercator':
                        span = math.asinh(math.tan(math.radians(north)))-math.asinh(math.tan(math.radians(south)))
                        ry *= math.radians(north-south)/(span*math.cos(math.radians(fix[0])))
                    pen.ellipse((x-rx,y-ry,x+rx,y+ry),outline='white',width=2)
                    dot(pos,6,'#69efb3')
                else:
                    note = 'Off screen'
        canvas.paste(view, ((rect[0]+rect[2]-size[0])//2,(rect[1]+rect[3]-size[1])//2))
        return note

    def fit(self):
        self.level = 0
        self.cx, self.cy = self.image.width/2, self.image.height/2

    def window(self, rect):
        left, top, right, bottom = rect
        width, height = right-left, bottom-top
        scale = min(width/self.image.width, height/self.image.height) * 2**self.level
        sw = min(self.image.width, width/scale)
        sh = min(self.image.height, height/scale)
        self.cx = max(sw/2, min(self.image.width-sw/2, self.cx))
        self.cy = max(sh/2, min(self.image.height-sh/2, self.cy))
        return scale, sw, sh

    def pan(self, rect, dx, dy):
        scale, _, _ = self.window(rect)
        self.cx -= dx/scale
        self.cy -= dy/scale
        self.window(rect)

    def zoom(self, rect, step, point=None):
        if point and self.level < 4:
            scale, _, _ = self.window(rect)
            self.cx += (point[0]-(rect[0]+rect[2])/2)/scale
            self.cy += (point[1]-(rect[1]+rect[3])/2)/scale
        self.level = max(0, min(4, self.level+step))
        self.window(rect)

    def paint(self, canvas, rect):
        scale, sw, sh = self.window(rect)
        x, y = self.cx-sw/2, self.cy-sh/2
        box = max(0, x), max(0, y), min(self.image.width, x+sw), min(self.image.height, y+sh)
        # Resample the viewport directly, including at maximum zoom.
        size = max(1, round(sw*scale)), max(1, round(sh*scale))
        view = self.image.resize(size, Image.Resampling.BILINEAR, box=box)
        canvas.paste(view, ((rect[0]+rect[2]-view.width)//2, (rect[1]+rect[3]-view.height)//2))
