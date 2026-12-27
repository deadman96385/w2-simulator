"""Payload lifetimes shared by watch and desktop clients."""
from enum import Enum


class Lifetime(Enum):
    SNAPSHOT = ('Offline copy', 'Keep the applied revision.', 'Review each new version.', 'Export its receipt.')
    ALERT = ('Notification', 'Keep the inbox entry.', 'Mark phone actions offline.', 'Wait for a fresh update.')
    LIVE = ('Live command', 'End the current session.', 'Never resend automatically.', 'Check an unknown result.')
    FILE = ('Incoming file', 'Keep accepted progress.', 'Resume with the same peer', 'and matching transfer.')
    EXPORT = ('Outgoing file', 'End the transfer.', 'Review again to send.', 'Keep the original file.')
    STREAM = ('Live updates', 'Stop live updates.', 'Reconnect the phone.', 'Request new updates.')
    OFFER = ('One-time offer', 'Close pending offers.', 'Keep saved changes.', 'Allow a new offer.')
