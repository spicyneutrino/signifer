"""Simulated hardware, so the window and controller run without touching the laptop."""
import math
import time

from ..model import Reading


class FakeSensors:
    def read(self) -> Reading:
        return Reading(cpu_c=62 + 8 * math.sin(time.monotonic() / 5), fan_rpm=2200, battery_w=18.4,
                       battery_pct=64, battery_health_pct=91.2, battery_cycles=340,
                       battery_minutes=151, charging=False, on_ac=False, gpu_awake=False,
                       firmware_profile="balanced")


class FakePower:
    def __init__(self, changed=lambda: None):
        self._changed = changed
        self.profile, self.charge_limit, self.errors = "balanced", True, {}

    def start(self): pass

    def set_profile(self, profile, done):
        self.profile = profile
        self._changed()
        done(None)

    def set_charge_limit(self, enabled, done):
        self.charge_limit = enabled
        self._changed()
        done(None)


class FakePlayer:
    """Records what the keyboard was told to do."""
    def __init__(self, on_error=None):
        self.on_error = on_error
        self.shown, self.paused = [], False

    def show(self, lighting): self.shown.append(lighting)
    def play(self, animation, brightness): self.shown.append((animation.id, brightness))
    def set_paused(self, paused): self.paused = paused


class FakeSession:
    def __init__(self, on_condition, on_resume):
        self.on_condition, self.on_resume, self.started = on_condition, on_resume, False

    def start(self): self.started = True
