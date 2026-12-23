"""Simulated hardware, so the window and controller run without touching the laptop."""
import math
import time
from types import SimpleNamespace

from ..model import Reading


class FakeSensors:
    def read(self) -> Reading:
        return Reading(cpu_c=62 + 8 * math.sin(time.monotonic() / 5), fan_rpm=2200, battery_w=18.4,
                       battery_pct=64, battery_health_pct=91.2, battery_cycles=340,
                       battery_minutes=151, charging=False, on_ac=False, gpu_awake=False,
                       firmware_profile="balanced")


class FakePower:
    def __init__(self):
        self._profile, self._limit = "balanced", True

    def profile(self): return self._profile
    def set_profile(self, profile): self._profile = profile
    def charge_limit(self): return self._limit
    def set_charge_limit(self, enabled): self._limit = enabled


class FakePlayer:
    """Records what the keyboard was told to do."""
    def __init__(self):
        self.shown, self.paused = [], False

    def show(self, lighting): self.shown.append(lighting)
    def play(self, animation, brightness): self.shown.append((animation.id, brightness))
    def set_paused(self, paused): self.paused = paused


FAKE_ANIMATIONS = {i: SimpleNamespace(id=i, name=n) for i, n in
                   {"aurora": "Aurora", "candle": "Candle", "police": "Police", "sweep": "Sweep"}.items()}
