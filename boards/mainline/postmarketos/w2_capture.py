"""One private PCM memo across multiple ALSA capture processes."""
import os
import signal
import struct
import subprocess

RATE = 16000
MAX_FRAMES = RATE * 300
HEADER = struct.Struct('<4sI4s4sIHHIIHH4sI')


class MemoCapture:
    """A pause closes the hardware input. Only captured samples advance time."""

    def __init__(self, path):
        self.path = path
        self.paused = self.pausing = self.stopping = False
        self.returncode = None
        self.saved = False
        self.frames = 0
        self.child = None
        self.fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        try:
            self.checkpoint()
            self.start()
        except OSError:
            if self.current():
                path.unlink(missing_ok=True)
            os.close(self.fd)
            raise

    def start(self):
        remaining = MAX_FRAMES - self.frames
        if remaining <= 0 or not self.current() or os.fstat(self.fd).st_size != HEADER.size + self.frames*2:
            raise OSError('Recording changed')
        os.lseek(self.fd, 0, os.SEEK_END)
        self.child = subprocess.Popen(
            ['arecord', '-q', '-D', 'hw:0,1', '-c', '1', '-r', str(RATE), '-f', 'S16_LE',
             '-t', 'raw', '-s', str(remaining)],
            stdin=subprocess.DEVNULL, stdout=self.fd, umask=0o077)
        self.paused = False

    def current(self):
        try:
            return (not self.path.is_symlink() and not self.path.parent.is_symlink()
                    and os.path.samestat(self.path.stat(), os.fstat(self.fd)))
        except OSError:
            return False

    def count(self):
        return min(MAX_FRAMES, max(0, (os.fstat(self.fd).st_size - HEADER.size)//2))

    @property
    def seconds(self):
        return (self.count() if self.child else self.frames)/RATE

    def checkpoint(self):
        self.frames = self.count()
        size = self.frames*2
        os.ftruncate(self.fd, HEADER.size + size)
        header = HEADER.pack(b'RIFF', size+36, b'WAVE', b'fmt ', 16, 1, 1, RATE, 2*RATE, 2, 16, b'data', size)
        if os.pwrite(self.fd, header, 0) != HEADER.size:
            raise OSError('Incomplete WAV header')

    def pause(self):
        if self.child and not (self.pausing or self.stopping):
            self.pausing = True
            self.child.send_signal(signal.SIGINT)

    def send_signal(self, sig):
        self.stopping = True
        if self.child and not self.pausing:
            self.child.send_signal(sig)

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        code = 0
        if self.child:
            code = self.child.poll()
            if code is None:
                return None
            self.child = None
            try:
                self.checkpoint()
            except OSError:
                code = 1
                self.frames = 0
                self.pausing = False
            if self.pausing and not self.stopping and self.frames < MAX_FRAMES and self.current():
                self.pausing = False
                self.paused = True
                return None
        elif not self.stopping:
            return None
        valid = self.current() and self.frames > 0
        if not valid and self.current() and os.fstat(self.fd).st_size <= HEADER.size:
            try:
                self.path.unlink()
            except OSError:
                pass
        self.saved = valid
        os.close(self.fd)
        self.fd = -1
        self.returncode = code if valid else 1
        return self.returncode
