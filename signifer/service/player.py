"""Shows one lighting at a time and runs animations on the GLib main loop."""
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace

from gi.repository import GLib

from ..model import Balance, Builtin, Colors, HardwareError
from .animations import Animation
from .keyboard import AS_IS, encode, matched


MOST_CHANGES = 6  # in a second; a flash is a change up and one down
CHANGE = 25.5  # of 255
RETRY_MS = 50


class Flashes:
    """Refuses a picture that would add a fourth flash to the last second, whoever asks for it.

    The animations and games keep to that by themselves. This is for what comes one after the other,
    and for other programs."""

    def __init__(self):
        # Red, green, blue and all three together, of each zone and of the whole keyboard: direction, low, high, when
        self._channels = [(0, None, None, deque(maxlen=MOST_CHANGES)) for _ in range(20)]

    def show(self, message: bytes, now: float, send: Callable[[bytes], None]) -> bool:
        """Sends it, unless it would flash too often. What the keyboard refuses with an error does not count."""
        channels = []
        # The waves and Color Cycle have no colors in the message. They count as white.
        colors = message[5:17] if message[2] in (1, 3) else b"\xff" * 12
        zones = [*zip(*[iter(colors)] * 3), [sum(colors[n::3]) / 4 for n in range(3)]]
        values = (value for zone in zones for value in (*zone, sum(zone) / 3))
        for (direction, low, high, changes), value in zip(self._channels, values):
            value *= message[4] / 2  # the brightness of the keyboard itself
            low, high = (value, value) if low is None else (min(low, value), max(high, value))
            turned = 0
            if direction != 1 and value - low >= CHANGE:
                turned = 1
            elif direction != -1 and high - value >= CHANGE:
                turned = -1
            if turned:
                if len(changes) == MOST_CHANGES and now - changes[0] < 1:
                    return False
                direction, low, high = turned, value, value
            channels.append((direction, low, high, turned))
        send(message)
        for n, (direction, low, high, turned) in enumerate(channels):
            changes = self._channels[n][3]
            if turned or self._channels[n][1] is None:  # the first one replaces a picture that is not known
                changes.append(now)
            self._channels[n] = direction, low, high, changes
        return True


class Player:
    def __init__(self, send: Callable[[bytes], None], on_error: Callable[[str], None]):
        self._send, self._on_error = send, on_error
        self._animation: Animation | None = None
        self._brightness = 2
        self._elapsed = 0.0  # animation time when the timer last started
        self._started = 0.0  # clock time when the timer last started
        self._running = False  # also while the animation rests, without a timer
        self._timer: int | None = None
        self._paused = False
        self._last = b""
        self._balance = AS_IS
        self._shown: Builtin | None = None  # what the keyboard last accepted, before the balance
        self._mixed: Callable[[float], Colors] | None = None  # the animation, mixed from balanced colors
        self._flashes = Flashes()
        self._late = 0  # the timer of a picture that waits, because it would flash too often now
        self.colors: Colors | None = None  # now on the keyboard; None when it runs an effect by itself

    def show(self, lighting: Builtin) -> None:
        # Send before stopping, so a refused change leaves the current animation running.
        message = encode(lighting, self._balance)
        self._put(message)
        self._last, self._shown = message, lighting
        self.colors = lighting.colors if lighting.effect == "static" else None
        self._stop()
        self._animation = None

    def set_balance(self, balance: Balance) -> None:
        """The lighting goes on. Raises HardwareError."""
        self._balance = balance
        self._mix()
        if self._shown and self._timer is None:  # otherwise the next picture has it
            message = encode(self._shown, balance)
            if message != self._last:
                self._put(message)
                self._last = message

    def _put(self, message: bytes) -> None:
        """Send it now, or once it no longer flashes too often. The newest picture wins."""
        sent = self._flashes.show(message, time.monotonic(), self._send)
        if self._late:
            GLib.source_remove(self._late)
        self._late = 0 if sent else GLib.timeout_add(RETRY_MS, self._retry, message)

    def _retry(self, message: bytes) -> bool:
        try:
            if not self._flashes.show(message, time.monotonic(), self._send):
                return GLib.SOURCE_CONTINUE
            self._late = 0
        except HardwareError as error:
            self._late = 0
            self._on_error(str(error))
        return GLib.SOURCE_REMOVE

    def _mix(self) -> None:
        # Balancing the finished picture could add flashes, because a mix changes hue faster than its colors do.
        self._mixed = self._animation and self._animation.mixed and self._animation.mixed(
            lambda color: matched(color, self._balance))

    def play(self, animation: Animation, brightness: float, paused=False) -> None:
        colors = animation.still if paused and animation.still else animation.render(0)
        self.show(Builtin("static", colors, brightness=brightness))
        self._animation, self._brightness, self._elapsed = animation, brightness, 0.0
        self._paused = paused
        self._mix()
        if not paused:
            self._start()

    def set_paused(self, paused: bool) -> None:
        if paused == self._paused:
            return
        self._paused = paused
        if self._animation is None:
            return
        if paused:
            self._elapsed = self._now()
            self._stop()
            if self._animation.still:
                self._draw(lambda: self._animation.still)
        else:
            self._start()

    def _now(self) -> float:
        return self._elapsed + time.monotonic() - self._started

    def _start(self) -> None:
        self._started, self._running = time.monotonic(), True
        self._wake()
        self._animation.start()

    def _wake(self) -> None:
        if self._running and self._timer is None:
            self._timer = GLib.timeout_add(1000 // self._animation.fps, self._tick)

    def _stop(self) -> None:
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        if self._running:
            self._running = False
            self._animation.stop()

    def _tick(self) -> bool:
        now = self._now()
        if self._draw(lambda: self._animation.render(now), self._mixed and (lambda: self._mixed(now))) \
                and not self._animation.rest(self._wake):
            return GLib.SOURCE_CONTINUE
        self._timer = None
        return GLib.SOURCE_REMOVE

    def _draw(self, colors: Callable[[], Colors], balanced: Callable[[], Colors] | None = None) -> bool:
        try:
            frame = Builtin("static", colors(), brightness=self._brightness)
            message = encode(replace(frame, colors=balanced())) if balanced else encode(frame, self._balance)
            if message != self._last:
                self._put(message)
        except HardwareError as error:
            self._stop()
            self._animation = None
            self._on_error(str(error))
            return GLib.SOURCE_REMOVE
        self._last, self._shown, self.colors = message, frame, frame.colors
        return GLib.SOURCE_CONTINUE
