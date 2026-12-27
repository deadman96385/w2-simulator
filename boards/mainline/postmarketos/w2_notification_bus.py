"""Bind desktop notifications to the unique D-Bus connection that posted them."""
from dbus_next import Message, MessageType

SERVICE = 'org.freedesktop.Notifications'
PATH = '/org/freedesktop/Notifications'
DAEMON = 'org.freedesktop.DBus'
BUS_PATH = '/org/freedesktop/DBus'


async def serve_notifications(bus, inbox, wake):
    # The high-level service methods lack the message sender. Intercept these
    # two methods here, leaving introspection, signals and capabilities intact.
    monitor = False

    def incoming(msg):
        if (msg.message_type == MessageType.SIGNAL and msg.sender == DAEMON
                and msg.path == BUS_PATH and msg.interface == DAEMON
                and msg.member == 'NameOwnerChanged' and msg.signature == 'sss'):
            name, old, new = msg.body
            if not new and name == old and name.startswith(':') and inbox.retire_sender(name):
                wake()
            return
        if (msg.message_type != MessageType.METHOD_CALL or msg.path != PATH
                or msg.interface not in (None, SERVICE) or not msg.sender):
            return
        source = ('desktop', msg.sender)
        if msg.member == 'Notify' and msg.signature == 'susssasa{sv}i':
            app, replaces, _, title, text, actions, _, timeout = msg.body
            ident = inbox.post(app, title, text, replaces, timeout, actions=actions, source=source)
            if not monitor:
                inbox.retire_sender(msg.sender)
            response = Message.new_method_return(msg, 'u', [ident])
        elif msg.member == 'CloseNotification' and msg.signature == 'u':
            inbox.close(msg.body[0], 3, source)
            response = Message.new_method_return(msg)
        else:
            return
        wake()
        return response

    rule = ("type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
            "member='NameOwnerChanged',arg2=''")
    res = await bus.call(Message(destination=DAEMON, interface=DAEMON, path=BUS_PATH,
                                 member='AddMatch', signature='s', body=[rule]))
    # A restricted bus may disallow monitoring. Still display the message
    # and leave the watch usable, with no untracked sender actions.
    monitor = res.message_type == MessageType.METHOD_RETURN
    bus.add_message_handler(incoming)
    bus.export(PATH, inbox)
    await bus.request_name(SERVICE)

