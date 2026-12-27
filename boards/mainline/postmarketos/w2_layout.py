"""Panel geometry shared by shell drawing, touch registration and host review."""
from enum import Enum
import math

LOGICAL = 400
CENTER = LOGICAL // 2
SAFE = CENTER - 8


class Panel(Enum):
    CIRCLE = 'circle'
    SQUARE = 'square'

    @property
    def square(self):
        return self is Panel.SQUARE

    def half_span(self, top, bottom, radius=SAFE):
        """Narrowest centered half-width over this entire horizontal band."""
        edge = max(abs(top - CENTER), abs(bottom - CENTER))
        if edge > radius:
            return -1
        return radius if self.square else math.isqrt(radius**2 - edge**2)

    def contains(self, rect, radius=SAFE):
        left, top, right, bottom = rect
        span = self.half_span(top, bottom, radius)
        return CENTER - span <= left <= right <= CENTER + span and top <= bottom

    def row_inset(self, circle):
        return 16 if self.square else circle

    @property
    def action_x(self):
        return 356 if self.square else 292

    @property
    def back_x(self):
        return 400 - self.action_x

    @property
    def map_rect(self):
        # Exclusive right and bottom, shared by projection, painting and input.
        return (16, 92, 384, 265) if self.square else (56, 104, 344, 246)

    @property
    def client_size(self):
        return (368, 248) if self.square else (304, 248)

    def columns(self, index, count):
        """Center and width for equal square-panel controls with 8px gutters."""
        left = 16 + 376 * index // count
        right = 8 + 376 * (index+1) // count
        return (left + right)//2, right-left

    @property
    def banner(self):
        return (16, 52, 384, 132) if self.square else (60, 62, 340, 136)

    def tick(self, minute, length):
        angle = math.tau * minute / 60
        dx, dy = math.sin(angle), -math.cos(angle)
        # Project the hand's ray onto the rim so analog marks still tell time.
        outer = 190 / max(abs(dx), abs(dy)) if self.square else 184
        return [(CENTER + dx * r, CENTER + dy * r) for r in (outer - length, outer)]

    def app_cell(self, index, count):
        """Rows of up to three, centering incomplete rows."""
        step = 124 if self.square else 102
        row, col = divmod(index, 3)
        columns = min(3, count - row * 3)
        x = CENTER + (2 * col - columns + 1) * step // 2
        y = 180 if count <= 3 else 143 + 111 * row
        half = step // 2 - 4
        return x, y, (x - half, y - 39, x + half, y + 65)
