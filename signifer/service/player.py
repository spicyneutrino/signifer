"""Shows one lighting at a time and runs animations on the GLib main loop."""
import time
from collections.abc import Callable

from gi.repository import GLib

from ..model import Builtin, Colors, HardwareError
from .animations import Animation
from .keyboard import encode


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
        self.colors: Colors | None = None  # now on the keyboard; None when it runs an effect by itself

    def show(self, lighting: Builtin) -> None:
        # Send before stopping, so a refused change leaves the current animation running.
        message = encode(lighting)
        self._send(message)
        self._last = message
        self.colors = lighting.colors if lighting.effect == "static" else None
        self._stop()
        self._animation = None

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
        return self._draw(lambda: self._animation.render(self._now()))

    def _draw(self, colors: Callable[[], Colors]) -> bool:
        try:
            frame = Builtin("static", colors(), brightness=self._brightness)
            message = encode(frame)
            if message != self._last:
                self._send(message)
        except HardwareError as error:
            self._stop()
            self._animation = None
            self._on_error(str(error))
            return GLib.SOURCE_REMOVE
        self._last, self.colors = message, frame.colors
        return GLib.SOURCE_CONTINUE
