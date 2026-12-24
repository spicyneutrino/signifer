"""Simulated hardware, so the window and controller run without touching the laptop."""
import math
import time

from ..model import Reading
from .advanced import arguments


class FakeSensors:
    def read(self) -> Reading:
        return Reading(cpu_c=62 + 8 * math.sin(time.monotonic() / 5), fan_rpm=2200, battery_w=18.4,
                       battery_pct=64, battery_wh=46.7, battery_health_pct=91.2, battery_cycles=340,
                       battery_minutes=151, charging=False, on_ac=False, gpu_awake=False,
                       firmware_profile="balanced")


class FakePower:
    def __init__(self, changed=lambda: None):
        self._changed = changed
        self.profile, self.charge_limit, self.errors = "balanced", True, {}
        self.charge_limit_pct = None
        self.profiles = ["power-saver", "balanced", "performance"]
        self.tuned, self.cooling_available = "balanced", True
        self.ready, self.lasting_profile, self.holds, self.holder = True, None, False, None

    def start(self): pass

    def get_history(self, kind, done):
        now = round(time.time())
        done([[now - 600 * n, 64 + n % 30 if kind == "charge" else 18.4] for n in reversed(range(140))])

    def set_profile(self, profile, done):
        self.profile = self.tuned = profile
        self._changed()
        done(None)

    def set_tuned(self, name, done):
        self.tuned, self.profile = name, None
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
        self._render = lambda _seconds: None

    @property
    def colors(self): return self._render(time.monotonic())

    def set_balance(self, balance): self.balance = balance

    def show(self, lighting):
        self.shown.append(lighting)
        self._render = lambda _seconds: lighting.colors if lighting.effect == "static" else None

    def play(self, animation, brightness, paused=False):
        self.shown.append((animation.id, brightness))
        self._render, self.paused = animation.render, paused

    def set_paused(self, paused): self.paused = paused


class FakeSession:
    def __init__(self, on_condition, on_resume, on_suspend):
        self.on_condition, self.on_resume, self.on_suspend, self.started = on_condition, on_resume, on_suspend, False

    def start(self): self.started = True


class FakeDisplay:
    def __init__(self, changed=lambda: None):
        self._changed = changed
        self.refresh_hz, self.rates, self.ready = 165, [60, 165], True

    def start(self): pass

    def set_refresh(self, hz, done):
        self.refresh_hz = hz
        self._changed()
        done(None)


class FakeGames:
    def __init__(self, changed=lambda: None):
        self.changed, self.running, self.enabled = changed, False, False

    def set_enabled(self, enabled): self.enabled = enabled


class FakeAdvanced:
    busy = False

    def __init__(self):
        self.values = {"supported": True, "available": True, "mode": None,
                       "fast_charging": False, "fn_lock": True, "usb_charging": True,
                       "limits": {"ppt_pl1_spl": {"value": 70, "default": 70, "min": 50, "max": 115},
                                  "ppt_pl2_sppt": {"value": 119, "default": 119, "min": 60, "max": 167},
                                  "gpu_nv_ctgp": {"value": 60, "default": 60, "min": 55, "max": 115},
                                  "cpu_temp": {"value": 97, "default": 97, "min": 85, "max": 97},
                                  "gpu_temp": {"value": 87, "default": 87, "min": 75, "max": 87}}}

    def state(self): return self.values

    def change(self, data, done):
        arguments(data)
        data = dict(data)
        limits = data.pop("limits", {})
        if data.pop("reset", False):
            data, limits = {"mode": None}, {name: limit["default"] for name, limit in self.values["limits"].items()}
        self.values = self.values | data | {"limits": {
            name: limit | {"value": limits.get(name, limit["value"])} for name, limit in self.values["limits"].items()}}
        done(None)
