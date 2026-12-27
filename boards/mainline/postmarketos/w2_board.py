"""Trusted board definitions and transformation between panel and shell space."""
from dataclasses import dataclass, replace
from pathlib import Path

from w2_layout import LOGICAL, Panel
from w2_registry import CAPABILITIES, Registry


@dataclass(frozen=True)
class Board:
    name: str
    diameter: int
    touch: str
    buttons: tuple
    motion_driver: str
    backlight: str
    capabilities: frozenset
    channels: tuple = ('accel', 'anglvel', 'magn')
    wake: int = 143
    back: int = 158
    power: int = 116
    panel: Panel = Panel.CIRCLE

    def gesture(self, points, reverse=False):
        def coordinate(n):
            n = min(self.diameter - 1, max(0, n))
            if reverse:
                n = self.diameter - 1 - n
            return round(n * (LOGICAL - 1) / (self.diameter - 1))
        return tuple(map(coordinate, points))

    def image(self, frame, reverse=False):
        if frame.size != (self.diameter, self.diameter):
            frame = frame.resize((self.diameter, self.diameter))
        return frame.rotate(180) if reverse else frame

    def brightness(self, percent, maximum):
        return min(maximum, max(1, percent * maximum // 100))


W2 = Board('AllCall W2', 400, 'ITE IT7260 Touchscreen', ('mtk-pmic-keys', 'mt6779-keypad'),
           'bha250', '*/brightness', CAPABILITIES)
# Geometry and capability regression fixture only. Never selected at boot.
SMALL = Board('Round test', 320, 'test-touch', ('test-key',), '', 'test/brightness',
              CAPABILITIES - {'x11', 'iio', 'fm', 'bluetooth', 'gnss'}, ())
VARIANTS = {'developer': frozenset(), 'daily': frozenset({'x11', 'fm'}),
            'outdoors': frozenset({'x11'})}
X_PACKAGES = ('xvfb', 'xauth', 'xterm', 'xcalc', 'xclock', 'dillo', 'nano', 'htop',
              'feh', 'nsxiv', 'conky', 'wavemon', 'mupdf-x11', 'matchbox-keyboard')


def display_board(path=Path('/etc/w2/shape')):
    """Images without a shape setting keep the physical W2 aperture."""
    return replace(W2, panel=Panel(path.read_text().strip())) if path.is_file() else W2


def configured(board=W2, variant=None):
    if variant is None:
        path = Path('/etc/w2/variant')
        variant = path.read_text().strip() if path.is_file() else 'developer'
    return Registry(board.capabilities - VARIANTS[variant], variant=variant)


if __name__ == '__main__':
    import sys
    selection = configured(variant=sys.argv[1])
    if 'x11' in selection.capabilities:
        print(*X_PACKAGES)
