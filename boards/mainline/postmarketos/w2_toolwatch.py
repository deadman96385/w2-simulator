"""Flat magnetic compass and two-axis inclinometer for the W2 BHA250."""
import math
import time

from w2_art import BLUE, CARD, GOLD, INK, MINT, SOFT, TEXT

G = 8192  # Signed raw units at the W2 driver's 4 g range.
FAULT = {'loading': 'Reading…', 'unsupported': 'Unsupported', 'denied': 'Access denied',
         'stale': 'Reading expired', 'off': 'Sensor off', 'unavailable': 'No sample'}


def vector(sample, now):
    if not sample.usable:
        return None, FAULT.get(sample.quality, 'No sample')
    if not 0 <= now - sample.taken < 2:
        return None, FAULT['stale']
    v = sample.value
    if (not isinstance(v, (tuple, list)) or len(v) != 3 or
            any(type(i) is not int or not -32768 <= i <= 32767 for i in v)):
        return None, 'Bad sample'
    return tuple(v), ''


def tilt(v):
    x, y, z = v
    if z <= 0 or not .90 * G <= math.hypot(x, y, z) <= 1.10 * G:
        return None
    # Hardware +X points left, +Y points down. Positive means edge up.
    return math.degrees(math.atan2(-x, z)), math.degrees(math.atan2(-y, z))


def plausible(fit):
    x, y, z, rx, ry = fit
    return (max(abs(x), abs(y), abs(z)) <= 3000 and 70 <= min(rx, ry)
            and max(rx, ry) <= min(900, 1.6 * min(rx, ry)))


def reference(record, magnetic, simulated, wall):
    if not isinstance(record, dict) or record.get('sim') is not simulated:
        return None
    at, values = record.get('at'), record.get('values')
    if not (type(at) is int and 0 < at <= wall and isinstance(values, list)
            and len(values) == (5 if magnetic else 2)
            and all(type(n) in (int, float) and -3000 <= n <= 3000 for n in values)):
        return None
    valid = plausible(values) if magnetic else max(map(abs, values)) <= 10
    if valid:
        return values


def bearing(field, fit):
    x, y, z = field
    cx, cy, cz, rx, ry = fit
    a, b = (x-cx)/rx, (y-cy)/ry
    if not .78 <= math.hypot(a, b) <= 1.22 or abs(z-cz) > 100:
        return None
    return math.degrees(math.atan2(a, -b)) % 360


def fit_turn(points):
    """Require consistent field strength and coverage around the full turn."""
    if len(points) < 8:
        return None
    x, y, z = zip(*points)
    fit = [(max(axis)+min(axis))/2 for axis in (x, y, z)]
    fit.extend((max(axis)-min(axis))/2 for axis in (x, y))
    if not plausible(fit):
        return None
    angles = sorted(a for p in points if (a := bearing(p, fit)) is not None)
    if len(angles) < max(8, len(points)*.85):
        return None
    if max(b-a for a, b in zip(angles, angles[1:]+[angles[0]+360])) <= 60:
        return fit


def age_label(seconds):
    for unit, size in [('d', 86400), ('h', 3600), ('m', 60), ('s', 1)]:
        if seconds >= size:
            return f'{int(seconds//size)}{unit}'
    return '0s'


class Toolwatch:
    def stop_instruments(self):
        self.turn_points = []
        self.optical = []
        self.optical_at = None

    def draw_instruments(self, now):
        self.dial_menu('Field tools', [
            ('sun', 'Compass', '›', lambda: self.push('compass')),
            ('graph', 'Level', '›', lambda: self.push('level')),
            ('hand', 'Step trip', '›', lambda: self.push('daytrip')),
            ('graph', 'Temperature', '›', lambda: self.push('performance')),
        ])

    def iio_label(self, taken, now):
        source = 'Sim IIO' if self.simulated_iio else 'BHA250'
        return source + (' · ' + age_label(now-taken) if taken is not None else '')

    def instrument(self, now, magnetic):
        acc = self.providers.read('accel', now)
        v, error = vector(acc, now)
        if error:
            return None, error, None
        angles = tilt(v)
        if angles is None:
            return None, 'Hold steady · face up', acc.taken
        if not magnetic:
            return angles, '', acc.taken
        if math.hypot(*angles) > 6:
            return None, 'Hold flat', acc.taken
        mag = self.providers.read('magn', now)
        field, error = vector(mag, now)
        if error:
            return None, error, None
        if abs(mag.taken-acc.taken) > 1:
            return None, 'Waiting for pair', None
        stamp = min(acc.taken, mag.taken)
        if not any(field) or max(map(abs, field)) > 4000:
            return None, 'Check magnetic field', stamp
        return field, '', stamp

    def instrument_tick(self, now):
        if self.dimmed or self.visible_page != 'magcal':
            return
        point, _, _ = self.instrument(now, True)
        if point and all(math.dist(point[:2], p[:2]) >= 16 for p in self.turn_points):
            self.turn_points.append(point)
            self.turn_points = self.turn_points[-96:]
            self.dirty = True

    def instrument_reference(self, magnetic):
        record = self.opts['mag_cal' if magnetic else 'level_zero']
        wall = time.time()
        values = reference(record, magnetic, self.simulated_iio, wall)
        return (values, age_label(wall-record['at'])) if values else (None, '')

    def set_reference(self, magnetic):
        value, _, _ = self.instrument(time.monotonic(), magnetic)
        if not value:
            return
        if magnetic:
            fit = fit_turn(self.turn_points)
            if not fit or bearing(value, fit) is None:
                return
        elif max(map(abs, value)) > 10:
            return
        self.opts['mag_cal' if magnetic else 'level_zero'] = {
            'at': int(time.time()), 'sim': self.simulated_iio, 'values': fit if magnetic else list(value)}
        if magnetic:
            self.back()

    def instrument_ring(self):
        self.d.ellipse((151, 103, 249, 201), CARD, SOFT, 2)
        self.d.line((153, 152, 247, 152), SOFT)
        self.d.line((200, 105, 200, 199), SOFT)

    def draw_magcal(self, now):
        self.header('Calibrate')
        field, error, taken = self.instrument(now, True)
        fit = fit_turn(self.turn_points)
        ready = fit and field and bearing(field, fit) is not None
        self.instrument_ring()
        if self.turn_points:
            for x, y, _ in self.turn_points:
                scale = 42 / max(1, math.hypot(x, y))
                a, b = 200-x*scale, 152+y*scale
                self.d.ellipse((a-3, b-3, a+3, b+3), MINT)
        self.text(200, 152, str(len(self.turn_points)), 24)
        self.text(200, 224, error or ('Turn complete' if ready else 'Turn slowly · flat'), 20, MINT if ready else GOLD)
        self.text(200, 253, 'Save to use this turn' if ready else 'Full turn away from metal', 16, SOFT)
        self.text(200, 278, self.iio_label(taken, now), 15, BLUE)
        self.pair_chip(138, 320, 116, 'Cancel', self.back, height=46, size=17)
        self.pair_chip(262, 320, 116, 'Save', (lambda: self.set_reference(True)) if ready else None,
                       MINT if ready else CARD, INK if ready else SOFT, 46, 17)

    def draw_compass(self, now):
        self.header('Compass')
        fit, age = self.instrument_reference(True)
        field, error, taken = self.instrument(now, True)
        self.instrument_ring()
        theta = bearing(field, fit) if field and fit else None
        if theta is None:
            title = error or ('Check magnetic field' if fit else 'Calibrate first')
            self.text(200, 152, '—', 28, SOFT)
            self.text(200, 224, title, 20, GOLD)
        else:
            heading = round(theta + (180 if self.opts['reverse'] else 0)) % 360
            a = math.radians(heading)
            dx, dy = -math.sin(a), -math.cos(a)
            for sign, color in ((-1, SOFT), (1, MINT)):
                self.d.polygon([(200+sign*dx*44, 152+sign*dy*44),
                                (200-dy*8, 152+dx*8), (200+dy*8, 152-dx*8)], color)
            direction = ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')[int((heading+22.5)//45) % 8]
            self.text(200, 224, f'{heading:03}° {direction}', 27, MINT)
        self.text(200, 253, 'Top edge · magnetic', 16, TEXT)
        self.text(200, 278, self.iio_label(taken, now) + (' · Cal '+age if fit else ''), 15, BLUE)
        self.pair_chip(138, 320, 116, 'Calibrate', (lambda: self.push('magcal')) if field else None,
                       height=46, size=17)
        self.pair_chip(262, 320, 116, 'Clear', (lambda: self.opts.update(mag_cal={})) if fit else None,
                       height=46, size=17)

    def draw_level(self, now):
        self.header('Level')
        zero, age = self.instrument_reference(False)
        value, error, taken = self.instrument(now, False)
        self.instrument_ring()
        self.d.ellipse((187, 139, 213, 165), outline=MINT)
        near = value and max(map(abs, value)) <= 10
        if value:
            sign = -1 if self.opts['reverse'] else 1
            x, y = (sign*(v-z) if abs(v-z) >= .05 else 0.0 for v, z in zip(value, zero or (0, 0)))
            scale = min(4, 37/max(.01, math.hypot(x, y)))
            a, b = 200+x*scale, 152-y*scale
            self.d.ellipse((a-9, b-9, a+9, b+9), MINT if math.hypot(x, y) < 1 else GOLD)
            self.text(200, 224, f'Right {x:+.1f}°   Top {y:+.1f}°', 19, TEXT, width=318)
        else:
            self.text(200, 224, error, 19, GOLD)
        self.text(200, 253, 'Positive edge is higher' if near else 'Zero within 10° of flat', 16, SOFT)
        self.text(200, 278, self.iio_label(taken, now) + (' · Zero '+age if zero else ' · Gravity'), 15, BLUE)
        self.pair_chip(138, 320, 116, 'Zero', (lambda: self.set_reference(False)) if near else None,
                       height=46, size=17)
        self.pair_chip(262, 320, 116, 'Reset', (lambda: self.opts.update(level_zero={})) if zero else None,
                       height=46, size=17)
