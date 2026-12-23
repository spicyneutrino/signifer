"""Lighting that follows typing. Only the zone of a pressed key gets past Keys: never which key it was."""
import colorsys
import logging
import math
import os
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from gi.repository import GLib, GLibUnix

from ..model import Colors, HardwareError
from .animations import Animation, colors, mix, ripple

PLACES = ("0000048D:0000C992", "0000048D:0000C994")  # the built-in keyboard shows up as both
KEYBOARD = bytes.fromhex("05010906a101")  # starts the description of a device that sends keys
REPORT, BITMAP = 1, 28  # a report: this number, modifiers, 0, a list of keys, then a bitmap of keys
# Which zone each key is in, by USB key code.
ZONE_KEYS = (
    (41, 58, 59, 60, 61, 53, 30, 31, 32, 33, 43, 20, 26, 8, 57, 4, 22, 7, 29, 27, 224, 225, 226, 227),
    (62, 63, 64, 65, 66, 67, 34, 35, 36, 37, 38, 21, 23, 28, 24, 12, 9, 10, 11, 13, 14, 6, 25, 5, 17, 16, 54, 44, 230),
    (68, 69, 70, 73, 76, 39, 45, 46, 42, 18, 19, 47, 48, 40, 15, 51, 52, 49, 50, 55, 56, 79, 80, 81, 82, 101, 228, 229, 231),
    (74, 75, 77, 78, *range(83, 100)))
ZONE = {key: zone for zone, keys in enumerate(ZONE_KEYS) for key in keys}

# Flash safety: a new wave starts at most this often, however fast you type.
WAVE_S = .6
COOL_S = 3  # how much typing the heat remembers
FAST = 8  # keys a second for full heat


class Keys:
    """Calls press(zone) for each key pressed on the built-in keyboard, from the GLib main loop."""

    def __init__(self, root: Path = Path("/")):
        self._root = root
        self._open: dict[int, tuple[int, set[int]]] = {}  # file: (its watch, the keys held down)
        self._press: Callable[[int], None] = lambda zone: None
        self.failure: str | None = None  # until the next stop

    def start(self, press: Callable[[int], None]) -> None:
        self._press = press
        for node in self._nodes():
            try:
                fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as error:
                logging.warning("cannot follow typing on %s: %s", node, error.strerror)
                continue
            watch = GLibUnix.fd_add_full(GLib.PRIORITY_DEFAULT, fd, GLib.IOCondition.IN | GLib.IOCondition.HUP,
                                         self._read)
            self._open[fd] = watch, set()
        if not self._open:
            self.failure = "This lighting follows your typing, but the app has no permission to notice key presses"

    def stop(self) -> None:
        self.failure = None
        for fd, (watch, _) in self._open.items():
            GLib.source_remove(watch)
            os.close(fd)
        self._open.clear()

    def _nodes(self):
        for device in sorted((self._root / "sys/class/hidraw").glob("hidraw*/device")):
            try:
                if any(place in (device / "uevent").read_text() for place in PLACES) and \
                        KEYBOARD in (device / "report_descriptor").read_bytes():
                    yield self._root / "dev" / device.parent.name
            except OSError:
                continue  # it has just gone

    def _read(self, fd: int, _condition) -> bool:
        try:
            report = os.read(fd, 64)
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        except OSError:
            report = b""
        if not report:  # the keyboard left, for example during sleep
            os.close(fd)
            del self._open[fd]
            if not self._open:
                self.failure = "The keyboard was disconnected"
            return GLib.SOURCE_REMOVE
        if report[0] == REPORT and len(report) > 3 + BITMAP:
            watch, before = self._open[fd]
            held = _held(report)
            self._open[fd] = watch, held
            for zone in {ZONE[key] for key in held - before if key in ZONE}:
                self._press(zone)
        return GLib.SOURCE_CONTINUE


def _held(report: bytes) -> set[int]:
    modifiers, listed, bitmap = report[1], report[3:-BITMAP], report[-BITMAP:]
    return {224 + bit for bit in range(8) if modifiers >> bit & 1} | set(listed) | {
        8 * n + bit for n, byte in enumerate(bitmap) if byte for bit in range(8) if byte >> bit & 1}


class Waves:
    """Waves that spread from the zones where keys were pressed."""

    def __init__(self, clock):
        self._clock = clock
        self._waves = deque(maxlen=6)  # (when it started, zone, its number)
        self._count = 0

    def press(self, zone: int) -> None:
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


def _on_dark(waves, _now):
    def zone(z):
        lit = [[level * c for c in _hue(number)] for level, number in waves.levels(z)]
        return [max(channel) for channel in zip(*lit, (0, 0, 0))]
    return colors(zone(z) for z in range(4))


def _on_light(waves, _now):
    return colors(mix((255, 235, 210), (0, 0, 0), max((v for v, _ in waves.levels(z)), default=0)) for z in range(4))


def _on_color(waves, now):
    # The background drifts through every color in two minutes, and waves have the opposite one.
    ground, wave = ([255 * c for c in colorsys.hsv_to_rgb((now / 120 + shift) % 1, 1, 1)] for shift in (0, .5))
    return colors(mix(ground, wave, max((v for v, _ in waves.levels(z)), default=0)) for z in range(4))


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
        self._clock, self._presses = clock, deque(maxlen=COOL_S * FAST)
        self._heat, self._drawn_at = 0.0, clock()

    def press(self, _zone: int) -> None:
        self._presses.append(self._clock())

    def render(self) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        target = sum(now - pressed < COOL_S for pressed in self._presses) / (COOL_S * FAST)
        self._heat += (target - self._heat) * (1 - math.exp(-passed))
        return colors([[255 * c for c in colorsys.hsv_to_rgb((1 - self._heat) * 2 / 3, 1, .35 + .65 * self._heat)]] * 4)


def typing(keys: Keys, clock=time.monotonic) -> tuple[Animation, ...]:
    def animation(id, name, press, draw, still=None):
        def render(_seconds: float) -> Colors:
            if keys.failure:
                raise HardwareError(keys.failure)
            return draw()
        return Animation(id, name, 30, render, lambda: keys.start(press), keys.stop, still=still)

    def waves(id, name, draw):
        found = Waves(clock)
        calm = draw(found, clock())  # so that a pause never holds half a wave
        return animation(id, name, found.press, lambda: draw(found, clock()), calm)
    paint, heat = Paint(clock), Heat(clock)
    return (waves("ripple-light", "Light Ripple", _on_dark), waves("ripple-dark", "Dark Ripple", _on_light),
            waves("ripple-color", "Color Ripple", _on_color), animation("paint", "Paint", paint.press, paint.render),
            animation("heat", "Typing Heat", heat.press, heat.render))
