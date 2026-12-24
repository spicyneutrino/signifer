"""Lighting that follows where you type."""
import colorsys
import logging
import math
import socket
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from functools import partial

from gi.repository import GLib, GLibUnix

from ..model import AUTO, MY_COLORS, SCRIPTS, Colors, HardwareError
from .animations import Animation, colors, mix, ripple

DARK = ((0, 0, 0),) * 4
READER = "/run/signifer-typing.sock"

# Flash safety: a new wave starts at most this often, however fast you type.
WAVE_S = .55  # a little less than the gap between the reader's reports, so none is lost to jitter
PAUSE_S = 1.2  # without typing, before the heat falls
REST_S = 15  # without typing, until every effect that comes to rest has settled
BOUNCE_S = 2.2  # without typing, until the light that bounces is gone
ZONES_PER_S = 4.5
ASLEEP = 14, 3, 34
LIT = 96  # from this level of 255 a color counts as bright


class Keys:
    """Hears where you type from a separate program, packaging/typing. The app never gets the keys."""

    def __init__(self, reader: str = READER):
        self._reader = reader
        self._socket: socket.socket | None = None
        self._watch = 0
        self._press: Callable[[int, int], None] = lambda zone, speed: None
        self._failed: Callable[[], None] = lambda: None
        self.failure: str | None = None  # until the next stop

    def start(self, press: Callable[[int, int], None], failed: Callable[[], None] = lambda: None) -> None:
        """press(zone, speed) follows typing; speed is 0 to 3. failed() follows when the reader ends."""
        self._press, self._failed = press, failed
        self._socket = socket.socket(socket.AF_UNIX)
        self._socket.setblocking(False)
        try:
            self._socket.connect(self._reader)
        except OSError as error:
            logging.warning("cannot follow typing: %s", error.strerror)
            self._end()
            self.failure = f"This needs one more step. Read the README, then run: sudo {SCRIPTS}/setup-typing.sh"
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
            self._failed()
            return GLib.SOURCE_REMOVE
        for byte in data:
            self._press(byte & 3, byte >> 2 & 3)
        return GLib.SOURCE_CONTINUE


class Waves:
    """Waves that spread from the zones where keys were pressed."""

    def __init__(self, clock, rise_s=.08):
        self._clock, self._rise_s = clock, rise_s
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
        return [(ripple(now - start, abs(zone - origin), self._rise_s), number) for start, origin, number in self._waves]


def _hue(number: int) -> tuple:
    """A different strong color for each number. Neighbors are far apart."""
    return tuple(255 * c for c in colorsys.hsv_to_rgb(number * .382 % 1, 1, 1))


# Each of these takes a change for the colors it mixes, as in Animation.mixed.

def _light(grounds, change):
    """Waves of light, each in its own color, over dark zones."""
    grounds = tuple(map(change, grounds))

    def zone(waves, z):
        lit = [[level * c for c in change(_hue(number))] for level, number in waves.levels(z)]
        return [max(channel) for channel in zip(*lit, grounds[z])]
    return lambda waves, _now: colors(zone(waves, z) for z in range(4))


def _on(grounds, wave, change):
    """Waves of one color over the zones."""
    grounds, wave = tuple(map(change, grounds)), change(wave)
    return lambda waves, _now: colors(
        mix(grounds[z], wave, max((v for v, _ in waves.levels(z)), default=0)) for z in range(4))


def _on_opposite(change):
    # The background drifts through every color in two minutes, and waves have the opposite one.
    def draw(waves, now):
        ground, wave = (tuple(255 * c for c in colorsys.hsv_to_rgb((now / 120 + shift) % 1, 1, 1))
                        for shift in (0, .5))
        return _on((ground,) * 4, wave, change)(waves, now)
    return draw


class Paint:
    """Each wave leaves its color behind."""

    def __init__(self, clock, waves, change=tuple):
        self._clock, self._waves, self._change = clock, waves, change
        self._colors = [[c * .5 for c in change(_hue(0))]] * 4
        self._drawn_at = clock()

    def render(self, _seconds=0) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        for z in range(4):
            arrived = [number for level, number in self._waves.levels(z) if level]
            if arrived:
                self._colors[z] = mix(self._colors[z], self._change(_hue(max(arrived))), 1 - math.exp(-passed / .15))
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


class Bounce:
    """One light that runs from where you type and turns back at both ends, in a new color each time."""

    def __init__(self, clock):
        self._clock = clock
        self._start, self._began_at, self._pressed_at = 0, -math.inf, -math.inf
        self._colors, self._drawn_at = DARK, clock()

    def press(self, zone: int, _speed: int) -> None:
        now = self._clock()
        if now - self._pressed_at >= BOUNCE_S:
            # Toward the farther end. On the way back from the right, the distance runs from 3 to 6.
            self._start, self._began_at = zone if zone < 2 else 6 - zone, now
        self._pressed_at = now

    def render(self) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        fading = [[c * math.exp(-passed / .3) for c in zone] for zone in self._colors]
        strength = min(1, (BOUNCE_S - (now - self._pressed_at)) / 1.2)
        if strength > 0:
            distance = self._start + ZONES_PER_S * (now - self._began_at)
            at, color = 3 - abs(distance % 6 - 3), [strength * c for c in _hue(int(distance / 3))]
            follow = 1 - math.exp(-passed / .05)
            fading = [mix(zone, color, follow * max(0, 1 - abs(z - at))) for z, zone in enumerate(fading)]
        self._colors = fading
        return colors(fading)


class Wake:
    """Dim at rest. Each part glows while you type there, then slowly falls asleep."""

    def __init__(self, clock):
        self._clock = clock
        self._pressed_at = [-math.inf] * 4
        self._glow, self._drawn_at = [0.0] * 4, clock()

    def press(self, zone: int, _speed: int) -> None:
        self._pressed_at[zone] = self._clock()

    def render(self) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        awake = [z for z in range(4) if now - self._pressed_at[z] < PAUSE_S]
        for z, glow in enumerate(self._glow):
            target = max((.5 ** abs(z - at) for at in awake), default=0)
            self._glow[z] += (target - glow) * (1 - math.exp(-passed / (.25 if target > glow else 1.8)))
        return colors(mix(ASLEEP, (255, 70, 20), g * 2) if g < .5 else mix((255, 70, 20), (255, 200, 90), g * 2 - 1)
                      for g in self._glow)


def typing(keys: Keys, clock=time.monotonic) -> tuple[Animation, ...]:
    def animation(id, name, press, draw, still=None, rests=True):
        heard_at, wake = 0.0, lambda: None

        def start():
            nonlocal heard_at
            heard_at = clock()
            keys.start(pressed, lambda: wake())

        def pressed(zone, speed):
            nonlocal heard_at
            draw()  # so that the time at rest does not count as passed in the next picture
            press(zone, speed)
            heard_at = clock()
            wake()

        def rest(then) -> bool:
            nonlocal wake
            wake = then
            return rests and not keys.failure and clock() - heard_at >= REST_S

        def render(_seconds: float) -> Colors:
            if keys.failure:
                raise HardwareError(keys.failure)
            return draw()
        return Animation(id, name, 30, render, start, keys.stop, listens=True, rest=rest, still=still)

    def waves(id, name, make, recolor=None, rests=True, **rise):
        found = Waves(clock, **rise)

        def mixed(change):
            draw = make(change)
            return lambda _seconds: draw(found, clock())
        render = mixed(tuple)
        calm = render(0)  # so that a pause never holds half a wave
        return replace(animation(id, name, found.press, lambda: render(0), calm, rests), recolor=recolor, mixed=mixed)

    def mine(pair=MY_COLORS):
        return waves("ripple-own", "My Ripple", partial(_on, (pair[0],) * 4, pair[1]), mine)

    def auto(grounds=DARK):
        # One choice for all zones: light and dark waves together could flash too often.
        bright = max(map(max, grounds)) >= LIT
        if bright:  # over four colors, a quicker rise could flash more often
            return waves(AUTO, "Auto Ripple", partial(_on, grounds, (0, 0, 0)), auto, rise_s=.16)
        return waves(AUTO, "Auto Ripple", partial(_light, grounds), auto)
    painted = Waves(clock)
    paint, heat, bounce, wake = Paint(clock, painted), Heat(clock), Bounce(clock), Wake(clock)
    return (auto(), waves("ripple-light", "Light Ripple", partial(_light, DARK)),
            waves("ripple-dark", "Dark Ripple", partial(_on, ((255, 235, 210),) * 4, (0, 0, 0))),
            waves("ripple-color", "Color Ripple", _on_opposite, rests=False), mine(),
            replace(animation("paint", "Paint", painted.press, paint.render, rests=False),
                    mixed=lambda change: Paint(clock, painted, change).render),
            animation("heat", "Typing Heat", heat.press, heat.render),
            animation("bounce", "Bounce", bounce.press, bounce.render, DARK),
            animation("wake", "Wake Up", wake.press, wake.render, (ASLEEP,) * 4))
