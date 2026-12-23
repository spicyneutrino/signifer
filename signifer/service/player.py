"""Shows one lighting at a time and runs animations on the GLib main loop."""
import time
from collections.abc import Callable
from dataclasses import replace

from gi.repository import GLib

from ..model import Balance, Builtin, Colors, HardwareError
from .animations import Animation
from .keyboard import AS_IS, encode, matched


class Player:
    def __init__(self, send: Callable[[bytes], None], on_error: Callable[[str], None]):
        self._send, self._on_error = send, on_error
        self._animation: Animation | None = None
        self._brightness = 2
        self._elapsed = 0.0  # animation time when the timer last started
        self._started = 0.0  # clock time when the timer last started
        self._timer: int | None = None
        self._paused = False
        self._last = b""
        self._balance = AS_IS
        self._shown: Builtin | None = None  # what the keyboard last accepted, before the balance
        self._mixed: Callable[[float], Colors] | None = None  # the animation, mixed from balanced colors
        self.colors: Colors | None = None  # now on the keyboard; None when it runs an effect by itself

    def show(self, lighting: Builtin) -> None:
        # Send before stopping, so a refused change leaves the current animation running.
        message = encode(lighting, self._balance)
        self._send(message)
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
                self._send(message)
                self._last = message

    def _mix(self) -> None:
        # Balancing the finished picture could add flashes, because a mix changes hue faster than its colors do.
        self._mixed = self._animation and self._animation.mixed and self._animation.mixed(
            lambda color: matched(color, self._balance))

    def play(self, animation: Animation, brightness: float) -> None:
        colors = animation.still if self._paused and animation.still else animation.render(0)
        self.show(Builtin("static", colors, brightness=brightness))
        self._animation, self._brightness, self._elapsed = animation, brightness, 0.0
        self._mix()
        if not self._paused:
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
        self._started = time.monotonic()
        self._timer = GLib.timeout_add(1000 // self._animation.fps, self._tick)
        self._animation.start()

    def _stop(self) -> None:
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
            self._animation.stop()

    def _tick(self) -> bool:
        now = self._now()
        return self._draw(lambda: self._animation.render(now), self._mixed and (lambda: self._mixed(now)))

    def _draw(self, colors: Callable[[], Colors], balanced: Callable[[], Colors] | None = None) -> bool:
        try:
            frame = Builtin("static", colors(), brightness=self._brightness)
            message = encode(replace(frame, colors=balanced())) if balanced else encode(frame, self._balance)
            if message != self._last:
                self._send(message)
        except HardwareError as error:
            self._stop()
            self._animation = None
            self._on_error(str(error))
            return GLib.SOURCE_REMOVE
        self._last, self._shown, self.colors = message, frame, frame.colors
        return GLib.SOURCE_CONTINUE
