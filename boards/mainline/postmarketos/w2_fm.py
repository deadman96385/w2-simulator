"""Band-limited V4L2 tuner commands and interruptible hardware searches."""
import errno
import fcntl
import os
import struct
import subprocess as sp
import sys
from threading import Event
import time


# Local frequencies use 10 kHz units. V4L2_TUNER_CAP_LOW uses 62.5 Hz.
LOW, HIGH, STEP = 8750, 10800, 5
CHANNELS = (HIGH-LOW)//STEP+1


def valid(freq):
    return type(freq) is int and LOW <= freq <= HIGH and not freq % STEP


def read_channel(fd):
    raw = fcntl.ioctl(fd, 0xC02C5638, struct.pack('=11I', 0, 1, *([0]*9)))
    freq, remainder = divmod(struct.unpack_from('=I', raw, 8)[0], 160)
    if remainder or not valid(freq):
        raise OSError('Invalid tuner readback')
    return freq


def tune_channel(fd, freq):
    if not valid(freq):
        raise ValueError('Invalid FM channel')
    fcntl.ioctl(fd, 0x402C5639, struct.pack('=11I', 0, 1, freq*160, *([0]*8)))
    if read_channel(fd) != freq:
        raise OSError('Tuner did not accept frequency')


def search_channels(fd, start, direction):
    # Starting at the top and wrapping includes both band edges. The driver
    # chooses the strongest point in each group of adjacent valid channels.
    tune_channel(fd, start if direction else HIGH)
    request = struct.pack('=12I', 0, 1, int(direction >= 0), 1, STEP*10000, LOW*160, HIGH*160, *([0]*5))
    last = None
    for _ in range(CHANNELS):
        try:
            fcntl.ioctl(fd, 0x40305652, request)
        except OSError as exc:
            if exc.errno == errno.ENODATA:
                return
            raise
        freq = read_channel(fd)
        if direction and freq == start:
            return
        if last is not None and freq <= last:
            return
        yield freq
        if direction or freq == HIGH:
            return
        last = freq


class Search:
    """The blocking seek lives in a child so Cancel can interrupt the kernel probe."""
    def __init__(self, direction=0):
        self.direction = direction
        self.cancel = Event()
        self.count = 0

    def run(self, station):
        if self.cancel.is_set():
            return ()
        end = time.monotonic()+120
        args = [sys.executable, '-B', __file__, str(station), str(self.direction)]
        with sp.Popen(args, stdout=sp.PIPE, stdin=sp.DEVNULL, stderr=sp.DEVNULL) as child:
            while not self.cancel.is_set() and time.monotonic() < end:
                try:
                    data, _ = child.communicate(timeout=.08)
                except sp.TimeoutExpired as partial:
                    self.count = (partial.output or b'').count(b'\n')
                    continue
                if child.returncode:
                    raise OSError('FM search failed')
                rows = tuple(map(int, data.splitlines()))
                if (len(rows) > (1 if self.direction else CHANNELS) or not all(map(valid, rows))
                        or tuple(sorted(set(rows))) != rows):
                    raise ValueError('Invalid scan output')
                return rows
            child.terminate()
            try:
                child.communicate(timeout=1)
            except sp.TimeoutExpired:
                child.kill()
                child.communicate()
            if not self.cancel.is_set():
                raise TimeoutError('FM search timed out')
            return ()


if __name__ == '__main__':
    # Leave the playback descriptor nonblocking for RDS. This one is private
    # to the search and closes even on a signal during VIDIOC_S_HW_FREQ_SEEK.
    fd = os.open('/dev/radio0', os.O_RDWR)
    try:
        for channel in search_channels(fd, int(sys.argv[1]), int(sys.argv[2])):
            print(channel, flush=True)
    finally:
        os.close(fd)
