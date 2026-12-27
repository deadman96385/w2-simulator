"""Sensor-optional training sessions. Elapsed arguments use Linux boottime."""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
from uuid import uuid4
from xml.etree import ElementTree as ET

from w2_atomic import save
from w2_providers import step_delta


INTERVALS = (('Warm up', 300),) + (('Run', 60), ('Walk', 120)) * 4 + (('Cool down', 180),)
PLANS = {'Free': (), '10 min': (('Goal', 600),), 'Intervals': INTERVALS}
MAX_POINTS = 7200


def utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def distance(a, b):
    lat, lon = map(math.radians, a)
    other, east = map(math.radians, b)
    h = math.sin((other-lat)/2)**2 + math.cos(lat)*math.cos(other)*math.sin((east-lon)/2)**2
    return 12742000 * math.asin(min(1, math.sqrt(max(0, h))))


class Session:
    def __init__(self, sport, plan, gps, now, wall, simulated=False, *, custom=None):
        self.ident = uuid4().hex
        self.start = self.since = now
        self.date = utc(wall)
        self.start_offset = int(datetime.fromtimestamp(wall).astimezone().utcoffset().total_seconds() / 60)
        self.marks = []
        self.restores = 0
        self.active = 0
        self.sport, self.plan, self.gps = sport, plan, gps
        self.simulated = gps and simulated
        self.stages = tuple(custom) if plan == 'Custom' else PLANS[plan]
        self.stage = 0
        self.stage_start = 0
        self.splits = []
        self.steps = self.baseline = None
        self.step_source = None
        self.partial = False
        self.metres = 0
        self.points = []
        self.gaps = 0
        self.last_point = None
        self.last_step = None
        self.truncated = False
        self.bike_source = self.bike_stream = None
        self.wheel_mm = self.crank_turns = None

    @property
    def running(self):
        return self.since is not None

    def seconds(self, now):
        return self.active + (max(0, now-self.since) if self.running else 0)

    def deadline(self):
        if self.running and self.stage < len(self.stages):
            return self.since + (self.stage_start + self.stages[self.stage][1] - self.active)

    def advance(self, now, skip=False):
        elapsed = self.seconds(now)
        old = self.stage
        while self.stage < len(self.stages):
            end = self.stage_start + self.stages[self.stage][1]
            # Compare to the same absolute time the scheduler uses. Subtracting
            # the start at a power-of-two boundary can lose a fraction of a tick.
            if not skip and (now < self.deadline() if self.running else elapsed < end):
                break
            self.stage_start = elapsed if skip else end
            self.stage += 1
            if skip:
                break
        return self.stage != old

    def sample_bike(self, source, raw, stamp, simulated):
        # Use a session-only baseline, even if the live dashboard started earlier.
        if self.sport != 'Cycle' or not self.running or stamp < self.since:
            return
        if source is not self.bike_source:
            self.bike_source = source
            self.bike_stream = type(source)(source.mm)
        result = self.bike_stream.receive(raw, stamp)
        if not result:
            return
        wheel, crank = result
        self.simulated |= simulated
        if wheel is not None:
            self.wheel_mm = (self.wheel_mm or 0) + wheel * source.mm
        if crank is not None:
            self.crank_turns = (self.crank_turns or 0) + crank

    def pause(self, now):
        self.bike_source = self.bike_stream = None
        if self.running:
            self.active = self.seconds(now)
            self.since = None
            self.last_point = self.baseline = self.last_step = None
        else:
            self.since = now

    def lap(self, now):
        if self.running and len(self.splits) < 100:
            self.splits.append(round(self.seconds(now), 2))

    def sample_steps(self, sample, slept):
        taken = sample.taken + slept
        if not self.running or taken < self.since or (taken == self.last_step and sample.usable):
            return
        if not sample.usable:
            if self.baseline is not None:
                self.partial = True
            self.baseline = None
            return
        count = int(sample.value)
        source = getattr(sample.value, 'epoch', ''), getattr(sample.value, 'bits', 0)
        if self.baseline is not None:
            delta, _ = step_delta(self.baseline, count, taken-self.last_step, 10, source[1])
            if delta is None or source != self.step_source:
                self.partial = True
            else:
                self.steps += delta
        elif self.steps is None:
            self.steps = 0
        self.step_source = source
        self.baseline, self.last_step = count, taken

    def gap(self):
        if self.last_point is not None:
            self.gaps += 1
        self.last_point = None

    def sample_position(self, sample, slept, wall):
        if not self.gps or not self.running:
            return
        if not sample.usable:
            self.gap()
            return
        stamp = sample.taken + slept
        if stamp < self.since or (self.last_point and stamp <= self.last_point[0]):
            return
        lat, lon = sample.value[:2]
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            self.gap()
            return
        if len(self.points) >= MAX_POINTS:
            self.truncated = True
            return
        if self.last_point:
            t, prev, previous_wall = self.last_point
            metres = distance(prev, (lat, lon))
            if stamp-t > 10 or wall <= previous_wall or metres > 15*(stamp-t):
                self.gap()
            else:
                self.metres += metres
        self.points.append((utc(wall), lat, lon, self.last_point is None))
        self.last_point = stamp, (lat, lon), wall

    def summary(self, now):
        end = datetime.now().astimezone()
        cycling = {}
        if self.restores:
            cycling["restores"] = self.restores
        sensor = self.points or self.steps is not None
        if self.sport == 'Cycle':
            cycling.update(wheel_metres=None if self.wheel_mm is None else round(self.wheel_mm/1000, 3),
                           crank_turns=self.crank_turns)
            sensor = sensor or self.wheel_mm is not None or self.crank_turns is not None
        return dict(version=1, id=self.ident, start=self.date, sport=self.sport, plan=self.plan,
                    end=utc(end.timestamp()), start_offset_min=self.start_offset,
                    end_offset_min=int(end.utcoffset().total_seconds() / 60),
                    source='watch', method='sensor' if sensor else 'timer',
                    revision=1, title=self.sport, edits=[], units=dict(time='s', distance='m', load='per set'),
                    active_seconds=round(self.seconds(now), 2), elapsed_seconds=round(now-self.start, 2),
                    stages=self.stage, splits_seconds=list(self.splits), steps=self.steps,
                    partial_steps=self.partial, metres=round(self.metres, 1) if self.points else None,
                    gps=self.gps, simulated=self.simulated, gaps=self.gaps, fixes=len(self.points),
                    truncated=self.truncated, **cycling)

    def gpx(self):
        if not self.points:
            raise ValueError('No positions')
        root = ET.Element('gpx', version='1.1', creator='W2', xmlns='http://www.topografix.com/GPX/1/1')
        track = ET.SubElement(root, 'trk')
        ET.SubElement(track, 'name').text = ('Simulated ' if self.simulated else '') + self.sport
        for stamp, lat, lon, new in self.points:
            if new:
                segment = ET.SubElement(track, 'trkseg')
            point = ET.SubElement(segment, 'trkpt', lat=str(lat), lon=str(lon))
            ET.SubElement(point, 'time').text = stamp
        return ET.tostring(root, encoding='unicode', xml_declaration=True)

    def export(self, now, track=False):
        from w2_records import documents, read_bytes, require, sidecar, validate_marks
        folder = documents()
        folder.mkdir(mode=0o700, exist_ok=True)
        base = ('sim-' if self.simulated else '') + self.sport.lower() + '-' + self.ident
        summary = folder / (base + '.json')
        journal = sidecar(summary)
        route = summary.with_suffix('.gpx')
        text = json.dumps(self.summary(now), indent=2)
        files = []
        adding_track = os.path.lexists(summary)
        if adding_track:
            # A caller may attach a track to its own unchanged saved summary.
            # Never replace a record edited in History or restored from elsewhere.
            prior = getattr(self, '_published', None)
            require(track and prior and read_bytes(summary, len(prior)) == prior)
            old, new = json.loads(prior), json.loads(text)
            require(all(old.get(k) == v for k, v in new.items()
                        if k not in ('end', 'elapsed_seconds', 'end_offset_min')))
            files.append((route, self.gpx()))
        else:
            require(not os.path.lexists(route) and not os.path.lexists(journal))
            if self.marks:
                validate_marks(self.marks)
                journal.parent.mkdir(mode=0o700, exist_ok=True)
                files.append((journal, json.dumps(self.marks)))
            if track:
                files.append((route, self.gpx()))
            files.append((summary, text))
        # Prepare private, synced files on the same filesystem. Link the summary
        # last so History never lists a record before its attachments exist.
        with tempfile.TemporaryDirectory(dir=folder, prefix='.workout-') as tmp:
            staged = []
            for index, (target, contents) in enumerate(files):
                source = Path(tmp)/str(index)
                save(source, contents)
                staged.append((source, target))
            linked = []
            try:
                for source, target in staged:
                    os.link(source, target)
                    linked.append((source, target))
                    fd = os.open(target.parent, os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            except OSError:
                for source, target in reversed(linked):
                    try:
                        if os.path.samestat(source.stat(), target.lstat()):
                            target.unlink()
                    except FileNotFoundError:
                        pass
                raise
        if not adding_track:
            self._published = text.encode()
        return summary.name
