"""Shows one lighting at a time and runs animations on the GLib main loop."""
import math
import time
from collections.abc import Callable

from gi.repository import GLib

from ..model import Balance, Builtin, Colors, HardwareError
from .animations import Animation, mix
from .keyboard import AS_IS, encode, shares

HUE_S = .3  # how slowly the balance follows moving colors: at once, it would add flashes where two of them mix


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
        self._balance = Balance(on=False)
        self._shares, self._balanced_at = [AS_IS] * 4, 0.0  # for the last colors, and when
        self._shown: Builtin | None = None
        self.colors: Colors | None = None  # now on the keyboard; None when it runs an effect by itself

    def show(self, lighting: Builtin, moving=False) -> None:
        """moving means that it goes on from the last one, as in a game."""
        # Send before stopping, so a refused change leaves the current animation running.
        message = self._encode(lighting, moving)
        self._send(message)
        self._last = message
        self.colors = lighting.colors if lighting.effect == "static" else None
        self._stop()
        self._animation = None

    def set_balance(self, balance: Balance) -> None:
        """The lighting goes on. Raises HardwareError."""
        self._balance = balance
        if self._shown and self._timer is None:  # otherwise the next picture has it
            message = self._encode(self._shown)
            if message != self._last:
                self._send(message)
                self._last = message

    def _encode(self, lighting: Builtin, moving=False) -> bytes:
        now = time.monotonic()
        follow = 1 - math.exp((self._balanced_at - now) / HUE_S) if moving else 1
        for z, color in enumerate(lighting.colors):
            if any(color):  # a dark zone keeps its balance for the light that comes next
                self._shares[z] = mix(self._shares[z], shares(color, self._balance), follow)
        self._balanced_at, self._shown = now, lighting
        return encode(lighting, self._shares)

    def play(self, animation: Animation, brightness: float) -> None:
        colors = animation.still if self._paused and animation.still else animation.render(0)
        self.show(Builtin("static", colors, brightness=brightness))
        self._animation, self._brightness, self._elapsed = animation, brightness, 0.0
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
                self._draw(lambda: self._animation.still, moving=False)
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
        return self._draw(lambda: self._animation.render(self._now()))

    def _draw(self, colors: Callable[[], Colors], moving=True) -> bool:
        try:
            frame = Builtin("static", colors(), brightness=self._brightness)
            message = self._encode(frame, moving)
            if message != self._last:
                self._send(message)
        except HardwareError as error:
            self._stop()
            self._animation = None
            self._on_error(str(error))
            return GLib.SOURCE_REMOVE
        self._last, self.colors = message, frame.colors
        return GLib.SOURCE_CONTINUE
