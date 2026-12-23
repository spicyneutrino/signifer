"""Lighting that follows where you type."""
import colorsys
import logging
import math
import socket
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace

from gi.repository import GLib, GLibUnix

from ..model import AUTO, MY_COLORS, Colors, HardwareError
from .animations import Animation, colors, mix, ripple

DARK = ((0, 0, 0),) * 4
READER = "/run/legion-controls-typing.sock"

# Flash safety: a new wave starts at most this often, however fast you type.
WAVE_S = .55  # a little less than the gap between the reader's reports, so none is lost to jitter
PAUSE_S = 1.2  # without typing, before the heat falls
LIT = 96  # from this level of 255 a color counts as bright


class Keys:
    """Hears where you type from a separate program, packaging/typing. The app never gets the keys."""

    def __init__(self, reader: str = READER):
        self._reader = reader
        self._socket: socket.socket | None = None
        self._watch = 0
        self._press: Callable[[int, int], None] = lambda zone, speed: None
        self.failure: str | None = None  # until the next stop

    def start(self, press: Callable[[int, int], None]) -> None:
        """press(zone, speed) follows typing; speed is 0 to 3."""
        self._press = press
        self._socket = socket.socket(socket.AF_UNIX)
        self._socket.setblocking(False)
        try:
            self._socket.connect(self._reader)
        except OSError as error:
            logging.warning("cannot follow typing: %s", error.strerror)
            self._end()
            self.failure = "This lighting needs one more step. Run setup-typing.sh, as the README explains"
            return
        self._watch = GLibUnix.fd_add_full(GLib.PRIORITY_DEFAULT, self._socket.fileno(),
                                           GLib.IOCondition.IN | GLib.IOCondition.HUP, self._read)

    def stop(self) -> None:
        self.failure = None
        if self._socket:
            GLib.source_remove(self._watch)
            self._end()

    def _end(self) -> None:
        self._socket.close()
        self._socket = None

    def _read(self, _fd: int, _condition) -> bool:
        try:
            data = self._socket.recv(64)
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        except OSError:
            data = b""
        if not data:
            self._end()
            self.failure = "The lighting can no longer follow your typing. Choose it again"
            return GLib.SOURCE_REMOVE
        for byte in data:
            self._press(byte & 3, byte >> 2 & 3)
        return GLib.SOURCE_CONTINUE


class Waves:
    """Waves that spread from the zones where keys were pressed."""

    def __init__(self, clock):
        self._clock = clock
        self._waves = deque(maxlen=6)  # (when it started, zone, its number)
        self._count = 0

    def press(self, zone: int, _speed: int) -> None:
        now = self._clock()
        if not self._waves or now - self._waves[-1][0] >= WAVE_S:
            self._count += 1
            self._waves.append((now, zone, self._count))

    def levels(self, zone: int):
        """How strongly each wave shows in a zone, 0 to 1, with its number."""
        now = self._clock()
        return [(ripple(now - start, abs(zone - origin)), number) for start, origin, number in self._waves]


def _hue(number: int) -> tuple:
    """A different strong color for each number. Neighbors are far apart."""
    return tuple(255 * c for c in colorsys.hsv_to_rgb(number * .382 % 1, 1, 1))


def _light(grounds):
    """Waves of light, each in its own color, over dark zones."""
    def zone(waves, z):
        lit = [[level * c for c in _hue(number)] for level, number in waves.levels(z)]
        return [max(channel) for channel in zip(*lit, grounds[z])]
    return lambda waves, _now: colors(zone(waves, z) for z in range(4))


def _on(grounds, wave):
    """Waves of one color over the zones."""
    return lambda waves, _now: colors(
        mix(grounds[z], wave, max((v for v, _ in waves.levels(z)), default=0)) for z in range(4))


def _on_opposite(waves, now):
    # The background drifts through every color in two minutes, and waves have the opposite one.
    ground, wave = ([255 * c for c in colorsys.hsv_to_rgb((now / 120 + shift) % 1, 1, 1)] for shift in (0, .5))
    return _on((ground,) * 4, wave)(waves, now)


class Paint:
    """Each wave leaves its color behind."""

    def __init__(self, clock):
        self._clock, self._waves = clock, Waves(clock)
        self._colors = [[c * .5 for c in _hue(0)]] * 4
        self._drawn_at = clock()
        self.press = self._waves.press

    def render(self) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        for z in range(4):
            arrived = [number for level, number in self._waves.levels(z) if level]
            if arrived:
                self._colors[z] = mix(self._colors[z], _hue(max(arrived)), 1 - math.exp(-passed / .15))
        return colors(self._colors)


class Heat:
    """Blue at rest, red when typing fast."""

    def __init__(self, clock):
        self._clock, self._speed = clock, 0
        self._pressed_at = -math.inf
        self._heat, self._drawn_at = 0.0, clock()

    def press(self, _zone: int, speed: int) -> None:
        self._speed, self._pressed_at = speed, self._clock()

    def render(self) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        target = (self._speed + 1) / 4 if now - self._pressed_at < PAUSE_S else 0
        self._heat += (target - self._heat) * (1 - math.exp(-passed / 1.5))
        return colors([[255 * c for c in colorsys.hsv_to_rgb((1 - self._heat) * 2 / 3, 1, .35 + .65 * self._heat)]] * 4)


def typing(keys: Keys, clock=time.monotonic) -> tuple[Animation, ...]:
    def animation(id, name, press, draw, still=None):
        def render(_seconds: float) -> Colors:
            if keys.failure:
                raise HardwareError(keys.failure)
            return draw()
        return Animation(id, name, 30, render, lambda: keys.start(press), keys.stop, still=still)

    def waves(id, name, draw, recolor=None):
        found = Waves(clock)
        calm = draw(found, clock())  # so that a pause never holds half a wave
        return replace(animation(id, name, found.press, lambda: draw(found, clock()), calm), recolor=recolor)

    def mine(pair=MY_COLORS):
        return waves("ripple-own", "My Ripple", _on((pair[0],) * 4, pair[1]), mine)

    def auto(grounds=DARK):
        # One choice for all zones: light and dark waves together could flash too often.
        bright = max(map(max, grounds)) >= LIT
        return waves(AUTO, "Auto Ripple", _on(grounds, (0, 0, 0)) if bright else _light(grounds), auto)
    paint, heat = Paint(clock), Heat(clock)
    return (auto(), waves("ripple-light", "Light Ripple", _light(DARK)),
            waves("ripple-dark", "Dark Ripple", _on(((255, 235, 210),) * 4, (0, 0, 0))),
            waves("ripple-color", "Color Ripple", _on_opposite), mine(),
            animation("paint", "Paint", paint.press, paint.render),
            animation("heat", "Typing Heat", heat.press, heat.render))
