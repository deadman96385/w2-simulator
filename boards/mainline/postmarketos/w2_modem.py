"""ModemManager client. Nothing is sent until an explicit on-watch confirmation."""

import asyncio
import re
from typing import NamedTuple
from dbus_next import BusType, Message, MessageType, Variant
from dbus_next.aio import MessageBus

MM = 'org.freedesktop.ModemManager1'
ROOT = '/org/freedesktop/ModemManager1'
VOICE = MM + '.Modem.Voice'
MESSAGING = MM + '.Modem.Messaging'
CALL = MM + '.Call'
SMS = MM + '.Sms'


class SmsSource(NamedTuple):
    owner: str
    path: str
    sim: str

    @property
    def label(self):
        label = 'Modem ' + self.path.rsplit('/', 1)[-1]
        if self.sim and self.sim != '/':
            label += ' · SIM ' + self.sim.rsplit('/', 1)[-1]
        return label


class Inventory(dict):
    """Keep the service instance that actually supplied this snapshot."""
    def __init__(self, objects, owner):
        super().__init__(objects)
        self.owner = owner


class Messages(list):
    def __init__(self, rows, sources, selected):
        super().__init__(rows)
        self.sources = sources
        self.selected = selected


def sources(objects, interface=MESSAGING):
    result = []
    for path, interfaces in sorted(objects.items()):
        if interface in interfaces:
            sim = interfaces.get(MM+'.Modem', {}).get('Sim')
            result.append(SmsSource(getattr(objects, 'owner', ''), path, sim.value if sim else ''))
    return result


async def request(bus, path, interface, method, signature='', body=None, *, destination=MM):
    reply = await bus.call(
        Message(
            destination=destination,
            path=path,
            interface=interface,
            member=method,
            signature=signature,
            body=body or [],
        )
    )
    if reply.message_type == MessageType.ERROR:
        raise OSError(reply.error_name)
    if method == 'GetManagedObjects':
        return Inventory(reply.body[0], reply.sender)
    return reply.body[0] if reply.body else None


class Calls(list):
    """The call list and the exact modem instance from which it was read."""
    def __init__(self, sources, selected, emergency=False):
        super().__init__()
        self.sources = sources
        self.selected = selected
        self.emergency = emergency


class CallTarget(NamedTuple):
    source: SmsSource
    path: str
    calls: tuple


def choose_source(options, requested):
    return requested if requested in options else options[0] if not requested and len(options) == 1 else None


async def children(bus, objects, parent, interface, prop, child):
    listed = objects[parent][interface].get(prop) if parent else None
    if listed is None:
        return None
    paths = listed.value if interface == VOICE else listed.value[-20:]
    for path in paths:
        if child not in objects.get(path, {}):
            try:
                props = await request(bus, path, 'org.freedesktop.DBus.Properties', 'GetAll', 's', [child],
                                      destination=getattr(objects, 'owner', MM))
            except OSError:
                continue
            objects[path] = {child: props}
    return set(listed.value)


async def voice_snapshot(bus, objects, requested):
    choices = sources(objects, VOICE)
    selected = choose_source(choices, requested)
    if not selected:
        return Calls(choices, None)
    emergency = objects[selected.path][VOICE].get('EmergencyOnly')
    calls = Calls(choices, selected, bool(emergency and emergency.value))
    active = await children(bus, objects, selected.path, VOICE, 'Calls', CALL)
    for path, interfaces in objects.items():
        if CALL not in interfaces or not (path in active if active is not None else len(choices) == 1):
            continue
        obj = interfaces[CALL]
        state = obj.get('State')
        if state and state.value in (1, 2, 3, 4, 5, 6):
            number = obj.get('Number')
            calls.append((path, number.value if number else '', state.value))
    return calls


async def voice_action(bus, objects, action, number, target):
    expected = target if isinstance(target, CallTarget) else None
    calls = await voice_snapshot(bus, objects, expected.source if expected else None)
    source = calls.selected
    if not source or (expected and tuple(sorted(calls)) != expected.calls):
        raise OSError('Voice source or calls changed')
    owner = source.owner or MM
    if action == 'dial':
        if (expected and calls) or calls.emergency or not re.fullmatch(r'\+?[0-9]{1,20}', number):
            raise ValueError('Check number and modem')
        path = await request(bus, source.path, VOICE, 'CreateCall', 'a{sv}',
                             [{'number': Variant('s', number)}], destination=owner)
        if source.owner:
            latest = await request(bus, ROOT, 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
            if source not in sources(latest, VOICE):
                raise OSError('Voice source changed')
            voice = latest[source.path][VOICE]
            active = voice.get('Calls')
            emergency = voice.get('EmergencyOnly')
            if (active and path not in active.value) or (emergency and emergency.value):
                raise OSError('Call changed')
        await request(bus, path, CALL, 'Start', destination=owner)
        return path
    path = expected.path if expected else target
    state = next((state for current, _, state in calls if path == current), None)
    if not state:
        raise OSError('Call ended')
    if action == 'Hangup' or (action == 'Accept' and state == 3):
        return await request(bus, path, CALL, action, destination=owner)
    if (action, state) in (('Accept', 6), ('Swap', 5)):
        # HoldAndAccept is modem-wide. It cannot address an arbitrary waiting/held path.
        candidates = [p for p, _, s in calls if s == 6] or [p for p, _, s in calls if s == 5]
        if candidates == [path] and not any(s in (1, 2, 3) for _, _, s in calls):
            return await request(bus, source.path, VOICE, 'HoldAndAccept', destination=owner)
    raise OSError('Call changed')


async def operation(bus, action, number='', text='', target='', voice_choice=None):
    objects = await request(bus, ROOT, 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
    if action in ('dial', 'Accept', 'Hangup', 'Swap'):
        return await voice_action(bus, objects, action, number, target)
    options = sources(objects)
    selected = choose_source(options, target)
    messaging = selected.path if selected else None
    if action == 'status':
        calls = await voice_snapshot(bus, objects, voice_choice)
        allowed = await children(bus, objects, messaging, MESSAGING, 'Messages', SMS)
        messages = []
        for path, interfaces in objects.items():
            if (messaging and SMS in interfaces and
                    (path in allowed if allowed is not None else len(options) == 1)):
                obj = interfaces[SMS]
                if obj['State'].value == 3 and 'Text' in obj:
                    stamp = obj.get('Timestamp')
                    messages.append(
                        (stamp.value if stamp else '', obj['Number'].value, obj['Text'].value)
                    )
        return bool(calls.selected), bool(messaging), calls, Messages(sorted(messages, reverse=True)[:20], options, selected)
    if action == 'send' and messaging:
        if not text.strip() or len(text) > 480 or not re.fullmatch(r'\+?[0-9]{1,20}', number):
            raise ValueError('Check recipient and message')
        owner = selected.owner or MM
        path = await request(
            bus,
            messaging,
            MESSAGING,
            'Create',
            'a{sv}',
            [{'number': Variant('s', number), 'text': Variant('s', text)}],
            destination=owner,
        )
        if selected.owner:
            latest = await request(bus, ROOT, 'org.freedesktop.DBus.ObjectManager', 'GetManagedObjects')
            if selected not in sources(latest):
                raise OSError('Message source changed')
        return await request(bus, path, SMS, 'Send', destination=owner)
    raise OSError('Modem unavailable')


async def disconnect(bus):
    bus.disconnect()
    try:
        await bus.wait_for_disconnect()
    except OSError:
        pass
    finally:
        # dbus-next 0.2 shuts the socket down but leaves the file descriptors
        # for GC. The modem poll opens a new short-lived bus on every refresh.
        for attr in ('_stream', '_sock'):
            handle = getattr(bus, attr, None)
            if handle is not None:
                handle.close()


def modem(action, *args):
    async def run():
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        try:
            return await operation(bus, action, *args)
        finally:
            await disconnect(bus)

    return asyncio.run(asyncio.wait_for(run(), 4 if action == 'status' else 35))
