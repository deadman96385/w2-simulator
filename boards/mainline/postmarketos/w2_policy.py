"""CPUFreq readback and bounded policy changes for the W2 cluster.

Only w2-control calls the mutating functions. State lives under root-owned
/run, survives a display restart and is discarded on reboot.
"""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import time

CPU = Path('/sys/devices/system/cpu/cpufreq/policy0')
THERMAL = Path('/sys/class/thermal')
STATE = Path('/run/w2-policy.json')
SECONDS = 30


def boot_time():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ''


def number(path):
    try:
        return int(text(path))
    except ValueError:
        return None


def state():
    try:
        data = json.loads(text(STATE))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def thermal():
    zone = next((p for p in THERMAL.glob('thermal_zone*') if text(p/'type') == 'cpu-thermal'), None)
    temp = trip = None
    if zone:
        temp = number(zone/'temp')
        for p in zone.glob('trip_point_*_type'):
            if text(p) == 'passive':
                trip = number(p.with_name(p.name[:-4]+'temp'))
                break
    devices = [p for p in THERMAL.glob('cooling_device*') if 'cpufreq' in text(p/'type')]
    states = [number(p/'cur_state') for p in devices]
    active = any(n and n > 0 for n in states)
    if active or (temp is not None and trip is not None and temp >= trip):
        reason = 'Thermal limit'
    elif (temp is None or not -40000 <= temp <= 150000 or not trip or not states
          or any(n is None or n < 0 for n in states)):
        reason = 'Cooling unknown'
    else:
        reason = ''
    return temp, trip, reason


def snapshot():
    saved = state()
    temp, trip, reason = thermal()
    governor = text(CPU/'scaling_governor')
    limit = number(CPU/'scaling_max_freq')
    available = text(CPU/'scaling_available_governors').split()
    rates = sorted(int(v) for v in text(CPU/'scaling_available_frequencies').split() if v.isdigit())
    maximum = max(rates, default=None)
    if not limit or not maximum or not governor:
        reason = 'Policy unavailable'
    elif 'performance' not in available or governor not in available:
        reason = 'Boost unavailable'
    elif not reason and limit < (saved.get('target') or maximum):
        reason = 'CPU limit active'
    return dict(governor=governor, ceiling=limit, rates=rates, maximum=maximum,
                requested=saved.get('target'), mode=saved.get('mode'), due=saved.get('due', 0),
                celsius=temp/1000 if temp is not None else None, trip=trip/1000 if trip else None,
                reason=reason, taken=boot_time())


@contextmanager
def locked():
    with STATE.with_suffix('.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def store(data):
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(data))
    tmp.chmod(0o644)
    os.replace(tmp, STATE)


def governor(name):
    path = CPU/'scaling_governor'
    path.write_text(name)
    if text(path) != name:
        raise ValueError('Governor change refused')


def restore(saved):
    current = text(CPU/'scaling_governor')
    if not current:
        raise ValueError('Governor unavailable')
    if current == 'performance':
        governor(saved['previous'])
    store({k: v for k, v in saved.items() if k not in ('previous', 'due')})


def policy(mode):
    with locked():
        saved = state()
        if saved.get('due'):
            if mode != 'boost-stop' and boot_time() < saved['due']:
                raise ValueError('Stop boost first')
            restore(saved)
            saved = state()
        if mode == 'boost-stop':
            return 'Boost stopped'
        info = snapshot()
        old = info['governor']
        before = info['ceiling']
        if not before or not old or not info['rates'] or mode not in ('eco', 'normal'):
            raise ValueError('Policy unavailable')
        if info['reason'] in ('Thermal limit', 'Cooling unknown'):
            raise ValueError(info['reason'])
        # Only raise a ceiling that Saver itself lowered, and never above
        # the ceiling observed before Saver. Leave other constraints alone.
        owned = saved.get('mode') == 'eco' and saved.get('target') == before
        original = saved['original'] if owned else before
        rates = info['rates']
        target = min(original, rates[len(rates)//2] if mode == 'eco' else rates[-1])
        limit = CPU/'scaling_max_freq'
        try:
            if target != before:
                limit.write_text(str(target))
            governor('schedutil')
            if number(limit) != target:
                raise ValueError('CPU policy was constrained')
            store(dict(mode=mode, target=target, original=original))
        except Exception:
            if target != before and number(limit) == target:
                limit.write_text(str(before))
            if text(CPU/'scaling_governor') != old:
                governor(old)
            raise
        return f'schedutil, limit {target//1000} MHz'


def boost(stopped=lambda: False):
    # Keep the helper alive until it has restored the governor. The UI
    # supervises this command on its own worker, separate from cancellation.
    with locked():
        saved = state()
        if saved.get('due'):
            if boot_time() < saved['due']:
                raise ValueError('Boost already active')
            restore(saved)
            saved = state()
        info = snapshot()
        if info['reason'] or info['governor'] == 'performance':
            raise ValueError(info['reason'] or 'Already at performance')
        due = boot_time() + SECONDS
        active = dict(saved, previous=info['governor'], due=due)
        store(active)
        try:
            governor('performance')
        except BaseException:
            restore(active)
            raise
    try:
        while boot_time() < due:
            time.sleep(min(.5, max(0, due-boot_time())))
            if state().get('due') != due:
                return 'Boost stopped'
            if stopped() or thermal()[2] or text(CPU/'scaling_governor') != 'performance':
                return 'Boost interrupted'
        return 'Boost expired'
    finally:
        with locked():
            if state().get('due') == due:
                restore(active)


def supervised_boost():
    interrupted = False

    def stop(*_):
        nonlocal interrupted
        interrupted = True

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    return boost(lambda: interrupted)
