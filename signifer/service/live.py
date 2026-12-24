"""Lighting that follows the laptop: its temperature, its battery, or the sound it plays."""
import colorsys
import logging
import math
import os
import subprocess
import time
from array import array

from gi.repository import GLib, GLibUnix

from ..model import Colors, HardwareError
from .animations import Animation, colors

READ_S, BATTERY_S = 2, 10  # between readings
SETTLE_S = 1.5  # how slowly the color follows a new reading
COLD_C, HOT_C = 45, 90

# Records what the laptop plays, never the microphone. Sends nothing in silence.
RECORD = ("pw-record", "--raw", "-P", "{ stream.capture.sink=true stream.monitor=true node.passive=true }",
          "--rate", "8000", "--channels", "1", "--format", "s16", "--latency", "30ms", "-")
RATE = 8000
# For each zone: the middle of its band in Hz, a boost because music has less treble, and the color.
ZONES = ((90, 1, (255, 30, 0)), (300, 1.3, (255, 150, 0)), (900, 2, (0, 220, 140)), (2500, 3, (40, 80, 255)))
FADE_S = .1  # how fast a sound is forgotten
FORGET_S = 10  # how fast the loudest sound, which sets full brightness, is forgotten
QUIET = 100  # of 32768; anything quieter never gets full brightness
# Flash safety: zones brighten only together, for RISE_S at most every BEAT_S, so there are always
# fewer than three flashes in any second. Needs 2 * BEAT_S - .8 * RISE_S >= 1 and FALL_S >= 1.
RISE_S, BEAT_S, FALL_S = .1, .54, 1


def temperature(sensors, clock=time.monotonic) -> Animation:
    shown = target = None
    read_at = drawn_at = -math.inf

    def render(_seconds: float) -> Colors:
        nonlocal shown, target, read_at, drawn_at
        now = clock()
        if now - read_at >= READ_S:
            read_at = now
            if (reading := sensors.read().cpu_c) is not None:
                target = min(max(reading, COLD_C), HOT_C)
        if shown is None:
            shown = target
        else:
            shown += (target - shown) * (1 - math.exp((drawn_at - now) / SETTLE_S))
        drawn_at = now
        heat = 0 if shown is None else (shown - COLD_C) / (HOT_C - COLD_C)
        return (tuple(round(255 * c) for c in colorsys.hsv_to_rgb((1 - heat) * 2 / 3, 1, 1)),) * 4

    return Animation("temperature", "Temperature", 10, render)


def battery(sensors, clock=time.monotonic) -> Animation:
    """A gauge: the lit part is the charge. The next part glows on and off while charging."""
    reading, read_at = None, -math.inf

    def render(_seconds: float) -> Colors:
        nonlocal reading, read_at
        now = clock()
        if now - read_at >= BATTERY_S:
            reading, read_at = sensors.read(), now
        if reading.battery_pct is None:
            return ((0, 0, 0),) * 4
        full = reading.battery_pct / 25
        color = [255 * c for c in colorsys.hsv_to_rgb(min(full, 3) / 9, 1, 1)]  # red when empty, green from 75%
        glow = .15 + .15 * math.sin(now * 2) if reading.charging else 0
        return colors([c * max(min(full - z, 1), glow if z <= full < z + 1 else 0) for c in color] for z in range(4))
    return Animation("battery", "Battery Gauge", 10, render)


def music(clock=time.monotonic, command=RECORD) -> Animation:
    levels = Levels(clock)
    wake = lambda: None

    def hear(samples: array) -> None:
        levels.hear(samples)
        if not levels.quiet:
            wake()
    recorder = Recorder(command, hear, lambda: wake())

    def rest(then) -> bool:
        nonlocal wake
        wake = then
        return levels.quiet and not recorder.failure

    def render(seconds: float) -> Colors:
        if recorder.failure:
            raise HardwareError(recorder.failure)
        return levels.render(seconds)
    return Animation("music", "Music", 30, render, recorder.start, recorder.stop, live=True, listens=True, rest=rest,
                     still=tuple(color for _, _, color in ZONES))


class Levels:
    """Turns sound into zone colors, bass to treble."""

    def __init__(self, clock):
        self._clock = clock
        self._filters = [_band(hz) for hz, _, _ in ZONES]
        self._loud = [0.0] * 4  # each band when last heard
        self._peak = 0.0  # the loudest band when last heard
        self._heard_at = self._drawn_at = clock()
        self._beat_at = -math.inf
        self._levels = [0.0] * 4  # shown, 0 to 1

    def hear(self, samples: array) -> None:
        loud, peak = self._now()
        self._loud = [max(old, boost * band(samples))
                      for old, band, (_, boost, _) in zip(loud, self._filters, ZONES)]
        self._peak = max(peak, *self._loud)
        self._heard_at = self._clock()

    def _now(self) -> tuple[list[float], float]:
        age = self._clock() - self._heard_at
        return [v * math.exp(-age / FADE_S) for v in self._loud], self._peak * math.exp(-age / FORGET_S)

    def render(self, _seconds: float) -> Colors:
        now = self._clock()
        passed, self._drawn_at = now - self._drawn_at, now
        targets = self._targets()
        if now - self._beat_at >= BEAT_S and self._rises(targets):
            self._beat_at = now
        # Never at once, even if the last picture was long ago.
        rise = min(passed / RISE_S, .5) if now - self._beat_at < RISE_S else 0
        self._levels = [min(max(t, v - passed / FALL_S), v + rise) for t, v in zip(targets, self._levels)]
        return tuple(tuple(round(c * v) for c in color) for v, (_, _, color) in zip(self._levels, ZONES))

    def _targets(self) -> list[float]:
        loud, peak = self._now()
        return [(v / max(peak, QUIET)) ** 1.5 for v in loud]

    def _rises(self, targets: list[float]) -> bool:
        return any(t > v + .1 for t, v in zip(targets, self._levels))

    @property
    def quiet(self) -> bool:
        """Dark, and too little sound to change that."""
        return max(self._levels) * 255 < .5 and not self._rises(self._targets())


def _band(hz: float):
    """A band-pass filter that returns the loudness (RMS) of each piece of sound it is given."""
    w = 2 * math.pi * hz / RATE
    alpha = math.sin(w) / 2
    gain, k1, k2 = alpha / (1 + alpha), 2 * math.cos(w) / (1 + alpha), (1 - alpha) / (1 + alpha)
    x1 = x2 = y1 = y2 = 0.0

    def loudness(samples: array) -> float:
        nonlocal x1, x2, y1, y2
        a, b, c, d, total = x1, x2, y1, y2, 0.0
        for x in samples:
            y = gain * (x - b) + k1 * c - k2 * d
            a, b, c, d = x, a, y, c
            total += y * y
        x1, x2, y1, y2 = a, b, c, d
        return math.sqrt(total / len(samples))
    return loudness


class Recorder:
    """Runs a command that writes 16-bit samples, and passes them on from the GLib main loop."""

    def __init__(self, command, hear, failed=lambda: None):
        self._command, self._hear, self._failed = command, hear, failed
        self._process: subprocess.Popen | None = None
        self._watch = 0
        self.failure: str | None = None  # until the next stop
        self._rest = b""  # half a sample

    def start(self) -> None:
        try:
            self._process = subprocess.Popen(self._command, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.PIPE, bufsize=0)
        except OSError as error:
            logging.warning("cannot listen to the music: %s", error)
            self.failure = "Music lighting cannot hear what the laptop plays"
            return
        self._rest = b""
        fd = self._process.stdout.fileno()
        os.set_blocking(fd, False)
        self._watch = GLibUnix.fd_add_full(GLib.PRIORITY_DEFAULT, fd,
                                           GLib.IOCondition.IN | GLib.IOCondition.HUP, self._read)

    def stop(self) -> None:
        self.failure = None
        if self._process is None:
            return
        GLib.source_remove(self._watch)
        self._end()

    def _end(self) -> None:
        process, self._process = self._process, None
        process.kill()
        process.stdout.close()
        process.wait()

    def _read(self, fd: int, _condition) -> bool:
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            return GLib.SOURCE_CONTINUE
        if not data:
            self._end()
            logging.warning("the music recorder stopped by itself")
            self.failure = "Music lighting stopped, because the sound system closed the connection"
            self._failed()
            return GLib.SOURCE_REMOVE
        data = self._rest + data
        whole = len(data) // 2 * 2
        self._rest = data[whole:]
        if whole:
            self._hear(array("h", data[:whole]))
        return GLib.SOURCE_CONTINUE
