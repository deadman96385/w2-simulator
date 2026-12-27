"""One-finger gestures decoded at evdev SYN_REPORT boundaries."""
import struct

EVENT = struct.Struct('<IIHHi')  # ARM EABI with 32-bit time fields


class Touch:
    def __init__(self):
        self.x = self.y = None
        self.start = None
        self.held = 0
        self.moved = False
        self.slot = 0
        self.down = False
        self.dropped = False

    def reports(self, data, contact=None):
        for sec, usec, kind, code, value in EVENT.iter_unpack(data):
            if kind == 0 and code == 3:  # SYN_DROPPED
                if contact:
                    contact(None)
                self.__init__()
                self.dropped = True
            elif kind == 0 and code == 0:
                if self.dropped:
                    self.dropped = False
                elif self.down and self.start is None and None not in (self.x, self.y):
                    self.start = (self.x, self.y)
                    self.started = sec + usec / 1_000_000
                    self.moved = False
                    if contact:
                        contact(self.start)
                elif self.down and self.start and not self.moved:
                    if max(abs(self.x-self.start[0]), abs(self.y-self.start[1])) >= 26:
                        self.moved = True
                        if contact:
                            contact(None)
                elif not self.down and self.start is not None:
                    self.held = max(0, sec + usec / 1_000_000 - self.started)
                    yield (*self.start, self.x, self.y)
                    self.start = None
            elif not self.dropped and kind == 3:
                if code == 47:
                    self.slot = value
                elif self.slot == 0:
                    if code == 57:
                        self.down = value >= 0
                    elif code == 53:
                        self.x = value
                    elif code == 54:
                        self.y = value
