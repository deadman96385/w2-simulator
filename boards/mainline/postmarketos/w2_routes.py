"""Local GPX review. Geographic coordinates are (lat, lon), map coordinates east/north."""
from dataclasses import dataclass
import math
from pathlib import Path
from xml.etree import ElementTree as ET

from w2_activity import MAX_POINTS, distance


MAX_BYTES = 1024 * 1024
MAX_PLACES = 128


def route_files():
    folder = Path.home()/'Documents'
    try:
        paths = []
        for path in folder.iterdir():
            if path.suffix.lower() == '.gpx' and not path.is_symlink() and path.is_file():
                paths.append(path)
                if len(paths) == 100:
                    break
        return sorted(paths, key=lambda p: p.name.casefold())
    except OSError:
        return []


def offset(origin, point):
    lat, lon = origin
    delta = (point[1]-lon+180) % 360 - 180
    return (111195*math.cos(math.radians(lat))*delta, 111195*(point[0]-lat))


def bearing(a, b):
    lat, goal, delta = map(math.radians, (a[0], b[0], b[1]-a[1]))
    y = math.sin(delta)*math.cos(goal)
    x = math.cos(lat)*math.sin(goal) - math.sin(lat)*math.cos(goal)*math.cos(delta)
    return round(math.degrees(math.atan2(y, x))) % 360


def length(m):
    return f'{m:.0f} m' if m < 1000 else f'{m/1000:.2f} km'


@dataclass
class Route:
    title: str
    credit: str
    segments: list
    places: list
    metres: float
    origin: tuple
    centre: tuple
    extent: tuple

    def project(self, point):
        return offset(self.origin, point)


def load_route(path):
    if path.parent != Path.home()/'Documents' or path.is_symlink() or not path.is_file():
        raise ValueError('Choose a local GPX')
    with path.open('rb') as f:
        raw = f.read(MAX_BYTES+1)
    return parse_route(raw, path.stem)


def parse_route(raw, fallback='Route'):
    if len(raw) > MAX_BYTES:
        raise ValueError('Over 1 MiB')
    # Accept UTF-8 only. Exclude DTDs, entity declarations and foreign encodings.
    text = raw.decode('utf-8-sig')
    if '<!' in text or '\0' in text:
        raise ValueError('Use plain GPX')
    root = ET.fromstring(text)
    if root.tag not in ('gpx', '{http://www.topografix.com/GPX/1/0}gpx',
                        '{http://www.topografix.com/GPX/1/1}gpx'):
        raise ValueError('Expected GPX')
    ns = root.tag[:-3]

    def name(node, key='name'):
        return ' '.join((node.findtext(ns+key) or '').split())[:96]

    def point(node):
        lat, lon = float(node.attrib['lat']), float(node.attrib['lon'])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('Bad coordinates')
        return lat, lon

    metadata = root.find(ns+'metadata')
    credit = ''
    title = name(root)
    if metadata is not None:
        title = name(metadata) or title
        author = metadata.find(ns+'author')
        if author is not None:
            credit = name(author)
    credit = credit or ' '.join(root.get('creator', '').split())[:96]
    segments, places = [], []
    count = 0
    metres = 0
    for item in root:
        if item.tag == ns+'wpt':
            places.append((name(item) or 'Waypoint', point(item)))
        elif item.tag in (ns+'trk', ns+'rte'):
            title = title or name(item)
            track = item.tag == ns+'trk'
            for group in item.iterfind(ns+'trkseg') if track else [item]:
                line = []
                for pt in group.iterfind(ns+('trkpt' if track else 'rtept')):
                    count += 1
                    if count > MAX_POINTS:
                        raise ValueError('Simplify route first')
                    position = point(pt)
                    if line:
                        metres += distance(line[-1], position)
                    line.append(position)
                    cue = name(pt) or name(pt, 'desc')
                    if cue:
                        places.append((cue, position))
                if line:
                    segments.append(line)
    if not segments or len(places) > MAX_PLACES:
        raise ValueError('Need a track or route with at most 128 waypoints')
    origin = segments[0][0]
    places = [('Start', origin), *places, ('End', segments[-1][-1])]
    xy = [offset(origin, pos) for line in segments for pos in line]
    xy.extend(offset(origin, pos) for _, pos in places)
    xs, ys = zip(*xy)
    width, height = max(xs)-min(xs), max(ys)-min(ys)
    if max(width, height) > 250000 or abs(origin[0]) > 85:
        raise ValueError('Use a local route')
    centre = (max(xs)+min(xs))/2, (max(ys)+min(ys))/2
    return Route(title or fallback, credit, segments, places, metres, origin,
                 centre, (width, height))


class Viewport:
    """Map centre in metres. Recalculate rotation without mutating the route."""
    def __init__(self, route):
        self.route = route
        self.resize(288, 142)
        self.centre = route.centre
        self.zoom = 0
        self.course_up = False
        self.pan_keys = False
        self.angle = 0
        self.target = 0

    def resize(self, width, height):
        self.width, self.height = width, height
        east, north = self.route.extent
        self.fit_scale = min((width-38)/max(1, east), (height-29)/max(1, north), 3)

    @property
    def scale(self):
        return self.fit_scale * 2**self.zoom

    def pixel(self, point):
        x, y = self.route.project(point)
        a = math.radians(self.angle)
        east, north = x-self.centre[0], y-self.centre[1]
        return (round(self.width/2+self.scale*(east*math.cos(a)-north*math.sin(a))),
                round(self.height/2-self.scale*(east*math.sin(a)+north*math.cos(a))))

    def select_nearest(self, x, y):
        """Select a visible saved cue within a fingertip, never a point in a gap."""
        closest = 22**2
        for i, (_, point) in enumerate(self.route.places):
            px, py = self.pixel(point)
            if 0 <= px < self.width and 0 <= py < self.height:
                dist = (x-px)**2 + (y-py)**2
                if dist < closest:
                    closest, self.target = dist, i

    def pan(self, dx, dy):
        a = math.radians(self.angle)
        x, y = self.centre
        self.centre = (x-(dx*math.cos(a)-dy*math.sin(a))/self.scale,
                       y+(dx*math.sin(a)+dy*math.cos(a))/self.scale)

    def magnify(self, step):
        self.zoom = min(6, max(0, self.zoom + step))

