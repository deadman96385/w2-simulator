"""Explicit controls for radios, position and Toolwatch. No startup scans."""

from w2_fm import Search
from w2_actions import Action
import time
from os import fstat
from pathlib import Path
import re
from w2_art import INK, CARD, MINT, BLUE, GOLD, PINK, RED, SOFT, TEXT, glyph
from w2_sports import ManualSession
from w2_device import command, control, gps, read, sensors, optical, motion, attitude
from w2_companion import Companion
from w2_connected import ConnectedPages
from w2_providers import Providers, StepCount
from w2_everyday import Everyday
from w2_wifi import scan_rows as scan_rows
from w2_wifi_pages import WifiPages
from w2_usb import USBPages
from w2_link_pages import LinkPages
from w2_collection_pages import CollectionPages
from w2_link_consent import ConsentPages
from w2_link_activity import age as link_age
from w2_bt_pages import BluetoothPages
from w2_bt_power import status as radio_status
from w2_toolwatch import Toolwatch, vector, age_label
from w2_turns import TurnPages
from w2_transfer_pages import TransferPages
from w2_access import AppAccessPages
from w2_design_pages import DesignPages
from w2_screenshot_pages import ScreenPages
from w2_remote_pages import RemotePages
from w2_find_pages import FindPages
from w2_phone_time import PhoneClockPages
from w2_bike import Bike, BikePages, DEFAULT_MM


def bt_devices(out):
    return re.findall(r'^Device ((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}) (.+)$', out, re.M)


def bt_info():
    ok, data = command('bluetoothctl', 'show')
    return radio_status(data) if ok else 'No controller'


AXES = (('accel', 'Accelerometer'), ('anglvel', 'Gyroscope'), ('magn', 'Magnetometer'))


def step_reading(p):
    name = read(p.parent/'name')
    # A stopped BHA250 can still return its last valid sample. Its enable
    # flag also distinguishes startup ENODATA from a disabled counter.
    if name == 'bha250-steps' and p.with_name('in_steps_en').read_text().strip() == '0':
        return ''
    with p.open() as stream:
        stat = fstat(stream.fileno())
        return StepCount(stream.read().strip(), f'{name}:{stat.st_dev}:{stat.st_ino}',
                         16 if name == 'bha250-steps' else 0)


def read_sensor(key):
    if key == 'steps':
        return next((step_reading(p) for p in Path('/sys/bus/iio/devices').glob(
                    'iio:device*/in_steps_input')), None)
    if key == 'gps':
        return gps()
    return motion(key)


class RadioPages(USBPages, ConsentPages, LinkPages, CollectionPages, BluetoothPages, WifiPages, Toolwatch, Everyday, ConnectedPages, TurnPages, TransferPages, PhoneClockPages, BikePages, FindPages, RemotePages, ScreenPages, DesignPages, AppAccessPages):
    read_sensor = staticmethod(read_sensor)

    def setup_radio(self):
        self.collection_notice = ""
        self.collection_data = None
        self.link = Companion(self)
        self.link_contact = None
        self.link_key = 'messages'
        self.bike = Bike(self, 'w2.sim_csc=1' in read('/proc/cmdline').split())
        self.wheel_mm = DEFAULT_MM
        self.home_slot = 0
        self.init_wifi()
        self.init_usb()
        self.init_bt()
        self.simulated_iio = 'w2.sim_iio=1' in read('/proc/cmdline').split()
        self.stop_instruments()
        self.gps_enabled = False
        self.gps_owners = set()
        self.simulated_gps = 'w2.sim_gps=1' in read('/proc/cmdline').split()
        self.providers = Providers(self.registry, self.data, self.simulated_gps)
        self.page_generation = 0
        self.axis_index = 0
        self.channel_error = ''
        self.fm_task = None
        self.simulated_fm = 'w2.sim_fm=1' in read('/proc/cmdline').split()
        self.fm_results = ()
        self.fm_replace = None
        self.next_rds = 0

    def companion_tick(self):
        self.bt.tick()
        self.bike_tick()
        self.link.files.refresh(self.link)
        if self.link.weather_offer.expire():
            self.dirty = True
        if self.link.preview.expire():
            self.dirty = True
        if self.link.turns.expire(time.clock_gettime(time.CLOCK_BOOTTIME)):
            self.dirty = True
        if self.link.active and (not self.link.bus or not self.link.bus.connected):
            self.link.unavailable('Bluetooth disconnected')
        if self.link.pager:
            self.link.pager.tick()
        self.link.switch.tick()
        self.link.find.tick()
        self.link.control.tick()
        self.link.shot.tick()
        self.link.backup_out.tick()
        self.link.design.tick()
        self.link.app_access.tick()
        if self.link.battery:
            self.link.battery.update()

    def location(self, owner, wanted):
        if not self.registry.supports('gnss'):
            return
        if wanted:
            self.gps_owners.add(owner)
        else:
            self.gps_owners.discard(owner)
        self.sync_location()

    def sync_location(self):
        desired = bool(self.gps_owners)
        if 'gpsd' in self.jobs or desired == self.gps_enabled:
            return

        def done(result):
            if result and result[0]:
                self.gps_enabled = desired
                self.providers.invalidate('gps')
                self.sync_location()
            else:
                # Failed stop must stay visible and offer another Stop.
                self.gps_owners = set() if desired else {'manual'}
                self.inbox.post('GPS', 'Service unavailable', result[1] if result else '')

        self.submit('gpsd', control, ('gps-on' if desired else 'gps-off',), done)

    def subscriptions(self):
        if self.daily.tracking or self.daily.trip:
            yield 'daily', 'steps', 60
        if self.training and self.training.running and not isinstance(self.training, ManualSession):
            if self.training.sport != 'Cycle':
                yield 'workout', 'steps', 2
            if self.training.gps and self.gps_enabled and 'workout' in self.gps_owners:
                yield 'workout', 'gps', 2
        if self.dimmed:
            return
        page = self.visible_page
        if page in self.registry.minis:
            yield from self.mini_subscriptions(page)
        elif page == 'activity':
            yield 'activity', 'steps', 2
            yield 'activity', 'accel', 2
        elif page in ('steps', 'daylog', 'daytrip'):
            yield 'steps', 'steps', 2
        elif page == 'motion':
            yield 'motion', AXES[self.axis_index][0], .5
        elif page in ('magcal', 'compass', 'level'):
            yield page, 'accel', .5
            if page != 'level':
                yield page, 'magn', .5
        elif page in ('routemap', 'trailguide', 'region') and self.gps_enabled and 'route' in self.gps_owners:
            yield 'route', 'gps', 2
        elif page == 'gps' and self.gps_enabled:
            yield 'gps', 'gps', 2
        elif page in ('home', 'facepreview', 'facestatus') and 'sensors' in self.face_keys and 'sensors' in self.registry.fields:
            yield 'face', 'steps', 10

    def page_request(self, key, fn, args, callback):
        generation = self.page_generation
        def deliver(value):
            if self.page_generation == generation and not self.dimmed:
                callback(value)
        self.submit(key, fn, args, deliver)

    def refresh_hardware(self, key):
        if key == 'usb':
            self.usb_refresh()
            return
        if key == 'wifi':
            self.wifi_refresh()
            return
        fn = {
            'sensors': sensors,
            'bluetooth': bt_info,
        }.get(key)
        if fn:
            self.page_request(key, fn, (), lambda v: self.data.update({key: v}))

    def show_axis(self, index=0):
        self.axis_index = index
        self.push('motion')

    def draw_sensors(self, now):
        items = [
            ('graph', 'Optical sample', '›', lambda: self.push('optics')),
            ('hand', 'Step counter', '›', lambda: self.push('steps')),
            ('sun', 'Orientation', 'IIO', self.show_axis),
            ('graph', 'Field tools', '›', lambda: self.push('instruments')),
        ]
        for key, value in self.data.get('sensors') or []:
            for index, (axis, name) in enumerate(AXES):
                if key == axis:
                    items.append(('graph', name, 'XYZ', lambda i=index: self.show_axis(i)))
                    break
            else:
                if key == 'Steps':
                    items[1] = ('hand', 'Step counter', value, lambda: self.push('steps'))
                else:
                    items.append(('info', key, value, None))
        has_meter = self.registry.supports('microphone')
        self.dial_menu('Toolwatch', items, action=has_meter)
        if has_meter:
            self.icon(self.panel.action_x, 75, 'mic', PINK, lambda: self.push('meter'), 22, title='Sound meter')

    def draw_motion(self, now):
        self.header('Sensors')
        axis, label = AXES[self.axis_index]
        sample = self.providers.read(axis, now)
        axes, status = vector(sample, now)
        self.text(200, 121, label, 21, BLUE)
        for i, name in enumerate('XYZ'):
            x = 96 + 104 * i
            self.text(x, 163, name, 16, SOFT)
            self.text(x, 194, str(axes[i]) if axes else '—', 22, MINT, width=99)
        if axes:
            status = attitude(axes) if not self.axis_index else 'Raw IIO samples'
        self.text(200, 225, status, 19, SOFT if axes else GOLD)
        self.text(200, 249, self.iio_label(sample.taken if axes else None, now), 15, BLUE)

        def cycle():
            self.axis_index = (self.axis_index + 1) % 3
            self.next_stats = 0

        self.pair_chip(138, 289, 116, 'Next', cycle, height=50)
        if self.registry.supports('x11'):
            self.pair_chip(262, 289, 116, 'Proxy', lambda: self.app_named('Sensors'), height=50)
        else:
            self.pair_chip(262, 289, 116, 'Field tools', lambda: self.push('instruments'), height=50, size=16)
        self.chip(200, 345, 132, 'Toolwatch', lambda: self.push('sensors'), height=40, size=16)

    def draw_steps(self, now):
        self.header('Steps', action=True)
        self.icon(self.panel.action_x, 75, 'hand', BLUE, lambda: self.push('daytrip'), 22, title='Step trip')
        count = self.data.get('steps')
        busy = 'control' in self.jobs
        sample = self.providers.read('steps', now)
        quality = sample.quality
        if 'steps' in self.providers.owners:
            count = sample.value
        if busy:
            title = 'Applying…'
        elif quality == 'denied':
            title = 'Access denied'
        elif quality == 'stale':
            title = 'Reading expired'
        elif quality == 'waiting':
            title = 'Waiting for steps'
        elif 'steps' not in self.data:
            title = 'Reading…'
        elif count is None:
            title = 'Hub unavailable'
        else:
            # A disabled BHA250 counter exposes its IIO file but has no sample.
            title = count or 'No step data'
        size = 54 if title.isdigit() and len(title) < 9 else 23
        self.text(200, 167, title, size, MINT if count else SOFT, width=337)
        hint = 'Tap On to start' if count == '' and not busy else self.iio_label(sample.taken if sample.usable else None, now)
        self.text(200, 214, hint, 18, SOFT)
        for x, mode in ((133, 'on'), (267, 'off')):
            action = None if busy else lambda m=mode: self.action_job('steps-' + m)
            self.chip(x, 281, 118, mode.title(), action)

        self.chip(200, 342, 156, 'Daily  ›', lambda: self.push('daylog'), CARD, BLUE, 43, 17)

    def draw_optics(self, now):
        self.header('Sim optical' if self.simulated_iio else 'Optical')
        if self.optical:
            values = [v for v, _ in self.optical]
            low = min(values)
            self.d.line(
                [
                    (
                        65 + 270 * i / max(1, len(values) - 1),
                        225 - 91 * (v - low) / max(1, max(values) - low),
                    )
                    for i, v in enumerate(values)
                ],
                MINT,
                3,
            )
            self.text(200, 256, 'Contact' if self.optical[-1][1] else 'No contact', 17, BLUE)
            self.text(200, 112, 'Raw PAH8001 · '+age_label(now-self.optical_at), 16, SOFT)
        elif self.optical_at is not None:
            self.text(200, 183, 'No optical frames', 20, GOLD)
            self.text(200, 220, 'Check sensor and retry', 17, SOFT)
        else:
            self.text(200, 183, 'Raw PAH8001 signal', 20, SOFT)
            self.text(200, 220, 'No pulse estimate', 17, SOFT)

        def sample():
            def done(values):
                self.optical = values or []
                self.optical_at = time.monotonic()

            self.optical = []
            self.optical_at = None
            self.page_request('optical', optical, (), done)

        busy = 'optical' in self.jobs
        self.chip(200, 314, 166, 'Reading…' if busy else 'Sample', None if busy else sample)

    def draw_gps(self, now):
        self.header('Sim GPS' if self.simulated_gps else 'GPS', action=True)
        self.icon(self.panel.action_x, 75, 'grid', BLUE, self.open_routes, 22)
        sample = self.providers.read('gps', now)
        if sample.usable and self.gps_enabled:
            fix = sample.value
            lat, lon, speed, track = fix
            self.text(200, 129, f'{lat:.6f}°', 27, MINT)
            self.text(200, 165, f'{lon:.6f}°', 27, MINT)
            error = 6 if sample.quality == 'simulated' else getattr(fix, 'error_m', None)
            accuracy = f'±{error:.0f} m' if error else 'No accuracy'
            origin = 'Sim' if sample.quality == 'simulated' else 'gpsd'
            age = max(0, int(now-sample.taken))
            self.text(200, 205, f'{origin} · {age}s old · {accuracy}', 17, BLUE, width=330)
            if speed is not None:
                self.text(
                    200,
                    239,
                    f'{speed*3.6:.1f} km/h' + (f'   {track:.0f}°' if track is not None else ''),
                    18,
                    SOFT,
                )
        else:
            glyph(self.im, 200, 157, 'gps', BLUE, 55)
            quality = sample.quality
            status = {'denied': 'Access denied', 'stale': 'Fix expired',
                      'unavailable': 'GPS unavailable'}.get(quality, 'Waiting for a fix')
            self.text(200, 220, status if self.gps_enabled else 'Location off', 21, SOFT)

        manual = 'manual' in self.gps_owners
        tracking = 'workout' in self.gps_owners
        busy = 'gpsd' in self.jobs or 'control' in self.jobs
        label = 'Wait…' if busy else 'Release' if manual and tracking else 'Stop' if manual else 'Keep on' if tracking else 'Start'
        self.pair_chip(138, 299, 117, label, None if busy else lambda: self.location('manual', not manual),
                  RED if manual else self.action_accent, INK, size=17)
        if tracking:
            self.text(200, 349, 'Workout active', 15, BLUE)
        client = self.gps_enabled and not busy
        if self.registry.supports('x11'):
            self.pair_chip(262, 299, 117, 'cgps', (lambda: self.app_named('GPSD')) if client else None)

    def fm(self, step=0, seek=False):
        if seek:
            self.find_stations(1 if step > 0 else -1)
            return
        if not self.registry.supports('fm') or not self.may_play('fm'):
            return

        def ready(ok):
            self.channel_error = '' if ok else 'Check FM firmware and audio'
            if ok:
                self.opts['fm_station'] = self.radio.station
                if self.radio_session is None:
                    self.radio_session = object()
            else:
                self.radio_session = None

        self.submit('radio', self.radio.tune, (step,), ready)

    def find_stations(self, direction=0):
        if not self.registry.supports('fm') or not self.may_play('fm'):
            return
        task = self.fm_task = Search(direction)
        self.channel_error = ''
        self.push('fmprogress')

        def done(found):
            self.fm_task = None
            here = self.page == 'fmprogress'
            if self.radio.fd is None:
                self.radio_session = None
            if here:
                self.back()
            if found is None:
                self.channel_error = 'Search failed · Retry Seek'
            elif task.cancel.is_set() or not here:
                self.channel_error = 'Search cancelled'
            elif direction:
                if not found:
                    self.channel_error = 'No other station'
                elif not self.dimmed:
                    self.fm(found[0]-self.radio.station)
            else:
                self.fm_results = found
                self.push('fmresults')

        self.submit('radio', self.radio.search, (task,), done)

    def draw_fmprogress(self, now):
        task = self.fm_task
        direction = task.direction if task else 0
        self.header('Seek' if direction else 'FM scan')
        self.text(200, 134, '87.50 – 108.00 MHz', 22, self.action_accent)
        if direction:
            message = 'Next station' if direction > 0 else 'Previous station'
        else:
            message = f'Found {task.count if task else 0}'
        self.text(200, 196, message, 26, width=316)
        self.text(200, 249, 'Presets stay saved', 17, SOFT)
        self.row_chip(312, 203, 'Cancel', self.back, CARD, PINK, 52)

    def listen_station(self, station):
        if not self.may_play('fm'):
            return
        self.go('fm')
        self.fm(station-self.radio.station)

    def draw_fmresults(self, now):
        if not self.fm_results:
            self.header('FM scan')
            self.text(200, 147, 'No stations found', 22)
            self.text(200, 201, 'Check wired antenna', 17, SOFT)
            def retry():
                self.back()
                self.find_stations()
            self.row_chip(285, 228, 'Scan again', retry, CARD, BLUE)
            return
        self.dial_menu('Found ' + str(len(self.fm_results)), [
            ('radio', f'{f/100:.2f} MHz', 'Saved' if f in self.opts['stations'] else 'Play',
             lambda n=f: self.listen_station(n)) for f in self.fm_results])

    def fm_stop(self, after=None):
        def close():
            self.radio.close()
            return True
        def done(ok):
            self.radio_session = None
            self.channel_error = '' if ok else 'Check speaker route'
            if after:
                after(ok)
        self.submit('radio', close, (), done)

    def draw_fm(self, now):
        self.header('FM · Sim' if self.simulated_fm else 'FM radio', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('audiocenter'), 22, title='Audio center')
        playing = self.radio.fd is not None
        info = ''.join(self.radio.ps).strip() if playing else ''
        if info and self.radio.last_rds is not None:
            info += '  ·  ' + str(max(0, int(now-self.radio.last_rds))) + 's ago'
        station = self.radio.station
        busy = 'radio' in self.jobs
        spacing = self.opts['fm_step']
        frequency = f'{station/100:.2f}'.removesuffix('0')
        self.text(200, 136, frequency, 46 if len(frequency)<6 else 40, TEXT, width=182)
        saved = station in self.opts['stations']
        self.chip(48 if self.panel.square else 86, 136, 60, '★' if saved else '☆',
                  None if busy else self.save_station, CARD, GOLD, 52, 23,
                  spec=Action('fm.preset', 'Remove preset' if saved else 'Save preset', 'fm', value=frequency))
        self.chip(352 if self.panel.square else 314, 136, 60, 'Seek', None if busy else lambda: self.push('fmseek'),
                  CARD, self.action_accent, 52, 16)
        self.text(200, 182, self.channel_error or (info or 'Tuned' if playing else 'MHz · Off'),
                  16, SOFT, width=300)
        extent = 18 if self.panel.square else 15
        for offset in range(-extent, extent+1):
            if 8750 <= station + spacing*offset <= 10800:
                x = 200 + 10*offset
                height = 30 if not offset else 22 if offset % 5 == 0 else 10
                self.d.line((x, 231-height, x, 231), self.action_accent if not offset else BLUE,
                            4 if not offset else 2)
        for step in (-1, 1):
            self.chip(200+step*(134 if self.panel.square else 91), 284, 100 if self.panel.square else 58, '−' if step<0 else '+',
                      None if busy else lambda n=step: self.fm(n*spacing, False), CARD, self.action_accent, 54, 26,
                      spec=Action(f'fm.step.{step}', 'Tune down' if step < 0 else 'Tune up', 'fm',
                                  value=f'{spacing*10} kHz'))
        self.chip(200, 284, 108, 'Wait…' if busy else 'Stop' if playing else 'Play',
                  None if busy else self.fm_stop if playing else self.fm, RED if playing else self.action_accent, INK, 54)
        self.chip(200, 343, 144, 'Stations', None if busy else lambda: self.push('stations'), CARD, BLUE, 44, 17)

    def draw_fmseek(self, now):
        self.header('Seek')
        def seek(step):
            self.back()
            self.find_stations(step)
        self.text(200, 129, f'{self.radio.station/100:.2f} MHz', 28)
        self.pair_chip(132, 195, 126, 'Previous', lambda: seek(-1), CARD, BLUE, 54, 17)
        self.pair_chip(268, 195, 126, 'Next', lambda: seek(1), CARD, BLUE, 54, 17)
        self.text(200, 247, 'May need wired antenna', 17, SOFT)
        self.pair_chip(132, 301, 126, 'Scan all', lambda: seek(0), self.action_accent, INK, 50, 17)
        self.pair_chip(268, 301, 126, 'Sound', lambda: self.push('sound'), CARD, BLUE, 50, 17)

    def save_station(self):
        n = self.radio.station
        stations = self.opts['stations']
        if n in stations:
            stations.remove(n)
        elif len(stations) >= 12:
            self.fm_replace = n, None
            self.push('fmreplace')
        else:
            stations.append(n)
            stations.sort()

    def draw_fmreplace(self, now):
        def choose(old):
            self.fm_replace = self.fm_replace[0], old
            self.push('fmswap')
        self.dial_menu('Replace', [('radio', f'{n/100:.2f} MHz', 'Review', lambda f=n: choose(f))
                                   for n in self.opts['stations']])

    def draw_fmswap(self, now):
        new, old = self.fm_replace or (self.radio.station, self.radio.station)
        def replace():
            stations = self.opts['stations']
            if old in stations and new not in stations:
                stations[stations.index(old)] = new
                stations.sort()
            self.go('fm')
        self.header('Preset')
        self.text(200, 136, f'Remove {old/100:.2f} MHz?', 20, SOFT)
        self.text(200, 189, f'Save {new/100:.2f} MHz', 23)
        self.row_chip(258, 222, 'Replace', replace, self.action_accent, INK, 52)
        self.row_chip(321, 185, 'Cancel', self.back, CARD, BLUE, 46)

    def draw_stations(self, now):
        items = [('sliders', 'Step', str(self.opts['fm_step']*10) + ' kHz',
                  lambda: self.cycle('fm_step', (5, 10, 20))),
                 ('info', 'Reception', '›', lambda: self.read_item(
                     'Manual tuning uses the selected step. Seek uses the tuner default. '
                     'Real FM reception may require a wired antenna. QEMU simulates reception.'))]
        if self.fm_results:
            items.append(('radio', 'Last scan', str(len(self.fm_results)), lambda: self.push('fmresults')))
        for n in self.opts['stations']:
            items.append(('radio', f'{n/100:.2f} MHz', 'Play', lambda f=n: self.listen_station(f)))
        self.dial_menu('Presets', items)

    def draw_airplane(self, now):
        self.header('Airplane')
        self.text(200, 156, 'Turn off Wi-Fi, Bluetooth', 20)
        self.text(200, 190, 'and GPS services?', 20)

        busy = bool({'control', 'gpsd', 'radio', 'join', 'scan'} & self.jobs.keys())

        def disable():
            if self.training:
                self.training.gap()
                self.training.gps = False
            self.track_gps = False
            self.gps_owners.clear()
            if self.gps_enabled:
                self.gps_owners.add('manual')
            self.fm_stop()
            self.action_job('airplane')

        self.row_chip(268, 204, 'Working…' if busy else 'Turn off radios', None if busy else disable)

    def draw_companion(self, now):
        self.header('Companion', action=True)
        self.icon(self.panel.action_x, 75, 'sliders', BLUE, lambda: self.push('linkstatus'), 22)
        link = self.link
        stamp = link.control_stamp
        busy = link.active or link.attempt is not None

        def change():
            if stamp != link.control_stamp:
                return
            link.gadgetbridge = not link.gadgetbridge
            self.opts['gadgetbridge'] = link.gadgetbridge

        profile = 'Gadgetbridge' if link.gadgetbridge else 'W2 Link'
        if link.active and not link.gadgetbridge:
            self.row_chip(134, 254, 'W2 Link · Remotes ›', lambda: self.push('remotes'), CARD, BLUE, 50, 18)
        else:
            self.row_chip(134, 222, profile, None if busy else change, CARD, BLUE, 50)
        self.text(200, 189, link.state, 23, MINT if link.connected else TEXT, width=241)
        glyph(self.im, 336, 189, 'info', BLUE, 24)
        self.button((47, 164, 353, 233), lambda: self.push('linkinfo'), 'Link details', link.state)
        unavailable = link.status == 'BLE unavailable'
        if unavailable:
            hint = (link.failure or 'Check Bluetooth') + '  ›'
        elif link.activity.reason:
            hint = link.activity.reason + '  ›'
        elif link.activity.issues:
            hint = 'Check features  ›'
        elif link.activity.last:
            latest = max(t for t, kind in link.activity.last.values())
            hint = 'Activity · ' + link_age(latest) + '  ›'
        else:
            hint = 'Link details  ›' if busy else 'Link details · Tap profile to switch'
        self.text(200, 222, hint, 15, GOLD if unavailable or link.activity.issues else SOFT, width=306)
        self.pair_chip(132, 264, 126, 'Sharing', lambda: self.push('linkstatus'), CARD, self.action_accent, 44, 17)
        if link.active:
            self.pair_chip(268, 264, 126, 'Find', lambda: self.push('finddevices'), CARD, BLUE, 44, 17)
        else:
            self.pair_chip(268, 264, 126, 'Devices', lambda: self.push('devices'), CARD, BLUE, 44, 17)

        def toggle():
            if stamp != link.control_stamp:
                return
            if busy:
                link.stop()
            else:
                link.begin()

        label = 'Stop sharing' if link.active else 'Cancel' if busy else (
            'Retry' if link.status in ('BLE unavailable', 'Ready to retry') else 'Start BLE')
        self.row_chip(319, 182, label, toggle, RED if busy else self.action_accent, INK, 50, 18)

    def draw_linkstatus(self, now):
        link = self.link
        self.header('This phone' if link.allowed else 'Defaults', action=True)
        if not link.gadgetbridge:
            self.icon(self.panel.action_x, 75, 'download', BLUE, lambda: self.push('phonefile'), 22)
        else:
            self.icon(self.panel.action_x, 75, 'sun', GOLD, lambda: self.push('phoneweather'), 22)
        label = 'Time received' if link.preview.sample else 'Phone time'
        self.chip(200, 123, 218, label+'  ›', lambda: self.push('phonetime'), CARD, MINT, 40, 17)
        for y, key, name in ((169, 'messages', 'Messages in'), (246, 'charge', 'Battery out')):
            on = link.enabled(key)
            offline = link.allowed and link.connected is False and not on
            def toggle(feature=key, session=link.message_session, peer=link.allowed):
                if session is link.message_session and peer == link.allowed:
                    link.toggle_feature(feature)
            self.row_chip(y, 270, name + (' · On' if on else ' · Off'), None if offline else toggle,
                      CARD, BLUE if on else SOFT, height=48, size=17)
            event = link.activity.last.get(key)
            info = link_age(event[0]) if event else 'No exchange'
            if key in link.activity.stale:
                info = 'Stale · ' + info
            elif key == 'charge' and link.battery and link.battery.enabled:
                info = 'Subscribed · ' + info
            issue = link.activity.issues.get(key)
            self.text(200, y+38, (issue or info) if on else 'Reconnect to allow' if offline else 'Disabled',
                      15, GOLD if issue else SOFT, width=280)
        if link.gadgetbridge:
            self.chip(200, 329, 184, 'Weather', lambda: self.push('phoneweather'), CARD, BLUE, 44, 17)
        else:
            self.chip(200, 329, 184, 'Phone turns' + (' · On' if link.turns.enabled else ''),
                      lambda: self.push('phoneturn'), CARD, BLUE, 44, 17)

