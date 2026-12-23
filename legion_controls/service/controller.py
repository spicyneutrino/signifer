"""Connects the user's choices, the automation and the hardware. Knows nothing about D-Bus or /sys."""
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from gi.repository import GLib

from ..model import PROFILES, Animated, Off, Scene, lighting_from_dict, lighting_to_dict, scene_to_dict
from . import config
from .alerts import Alerts
from .automation import Automation
from .cooling import Cooling
from .lights import Lights

Done = Callable[[str | None], None]  # receives an error message, or None on success

TICK_S = 5
GPU_USERS_S = 10  # finding them takes about 40 ms, so not at every look


class Controller:
    def __init__(self, sensors, power, player, display, games, gpu_users: Callable[[], list[str]],
                 animations: dict, settings_path: Path, changed: Callable[[], None]):
        self._sensors, self._power, self._display, self._games = sensors, power, display, games
        self._animations, self._find_gpu_users = animations, gpu_users
        self._path, self._changed = settings_path, changed
        self.errors: dict[str, str] = {}
        try:
            settings = config.load(settings_path)
        except ValueError as error:
            settings = config.Settings()
            kept = config.set_aside(settings_path)
            self.errors["config"] = f"Settings were damaged and are now in {kept}: {error}"
        except OSError as error:
            settings = config.Settings()
            self.errors["config"] = f"Settings could not be read: {error}"
        self._settings = settings
        self._lights = Lights(player, animations, settings.lighting, settings.pause_on_battery)
        self._cooling = Cooling(power, sensors, changed, self._remember_base)
        self._alerts = Alerts()
        self._automation = Automation(self._apply_rule, self._current, settings.held)
        self._active_rule: str | None = None
        self._pending: dict[str, object] = {}  # values on their way to the hardware
        self._on_battery: bool | None = None
        self._limit_due = self._restoring_limit = False  # the charge limit has to come back
        self._timer = 0
        self._ready = False
        self._gpu_users, self._gpu_looked = [], float("-inf")

    # Life cycle

    def start(self) -> None:
        """Call after Power has started."""
        self._lights.resend()
        self._cooling.start(self._settings.cooling_base)
        self._cooling.set_enabled(self._settings.cooling)
        self._games.set_enabled(self._wants_games())
        self._run_timer()

    def stop(self, done: Done) -> None:
        self._cooling.release(done)

    def state(self) -> dict:
        settings, reading = self._settings, self._sensors.read()
        errors = {**self.errors, **self._power.errors}
        if self._lights.error:
            errors["keyboard"] = self._lights.error
        return {
            "reading": asdict(reading),
            "profile": self._cooling.base,
            "charge_limit": self._charge_limit(),
            "charge_full_once": settings.charge_full_once,
            "refresh_hz": self._display.refresh_hz,
            "refresh_rates": self._display.rates,
            "lighting": settings.lighting and lighting_to_dict(settings.lighting),
            "last_lit": settings.last_lit and lighting_to_dict(settings.last_lit),
            "paused": self._lights.paused,
            "pause_on_battery": settings.pause_on_battery,
            "animations": [{"id": a.id, "name": a.name} for a in self._animations.values()],
            "cooling": self._cooling.state(),
            "scenes": [scene_to_dict(scene) for scene in settings.scenes],
            "rules": [asdict(rule) for rule in settings.rules],
            "active_rule": self._active_rule,
            "alerts": list(settings.alerts),
            "gpu_users": self._gpu_users_now(reading.gpu_awake),
            "errors": errors,
        }

    # Single choices

    def set_profile(self, profile: str, done: Done) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unknown power mode {profile!r}")
        self._track("profile", profile, self._cooling.choose, done)

    def set_charge_limit(self, enabled: bool, done: Done) -> None:
        def finish(error):
            if not error and self._settings.charge_full_once:
                self._settings.charge_full_once = False
                self._save()
            done(error)
        self._track("charge_limit", enabled, self._power.set_charge_limit, finish)

    def set_refresh(self, hz: int, done: Done) -> None:
        self._track("refresh_hz", hz, self._display.set_refresh, done)

    def set_lighting(self, data: object) -> None:
        lighting = lighting_from_dict(data)
        self._check_animation(lighting)
        self._set_lighting(lighting)
        self._save()

    def set_pause_on_battery(self, enabled: bool) -> None:
        self._settings.pause_on_battery = enabled
        self._lights.set_pause_on_battery(enabled)
        self._save()

    def set_cooling(self, enabled: bool) -> None:
        self._settings.cooling = enabled
        self._save()
        self._cooling.set_enabled(enabled)

    def set_charge_full_once(self, enabled: bool, done: Done) -> None:
        if enabled == self._settings.charge_full_once:
            return done(None)
        if enabled and not self._power.charge_limit:
            raise ValueError("The charge limit is already off")

        def finish(error):
            if error:
                self._limit_due = not enabled  # it has to come back, so the tick tries again
            if bool(error) == enabled:
                self._settings.charge_full_once = False
            self._save()
            self._run_timer()
            done(error)
        self._limit_due = False
        if enabled:  # saved first, so the limit comes back even after a crash
            self._settings.charge_full_once = True
            self._save()
        self._power.set_charge_limit(not enabled, finish)

    # Scenes and rules

    def set_scenes(self, data: object) -> None:
        scenes = config.scenes_from(data)
        for scene in scenes:
            self._check_animation(scene.lighting)
        self._settings.scenes = scenes
        self._save()
        self._evaluate()

    def set_rules(self, data: object) -> None:
        self._settings.rules = config.rules_from(data)
        self._save()
        self._games.set_enabled(self._wants_games())
        self._run_timer()
        self._evaluate()

    def set_alerts(self, data: object) -> None:
        self._settings.alerts = config.alerts_from(data)
        self._save()
        self._run_timer()
        self._evaluate()

    def apply_scene(self, id: str, done: Done) -> None:
        scene = next((s for s in self._settings.scenes if s.id == id), None)
        if scene is None:
            raise ValueError("That scene no longer exists")
        self._apply(scene, done)

    def _apply_rule(self, scene: Scene) -> None:
        self._settings.held = self._automation.held

        def done(error):
            if error:
                self.errors["rules"] = f"{scene.name}: {error}"
            else:
                self.errors.pop("rules", None)
            self._changed()
        self._apply(scene, done)
        self._save()

    def _apply(self, scene: Scene, done: Done) -> None:
        """Set every value the scene names. One failure does not stop the others."""
        now, problems, waiting = self._current(), [], 1

        def finish(error):
            nonlocal waiting
            waiting -= 1
            if error:
                problems.append(error)
            if not waiting:
                done("; ".join(problems) or None)

        for name, change in (("profile", self.set_profile), ("refresh_hz", self.set_refresh),
                             ("charge_limit", self.set_charge_limit)):
            value = getattr(scene, name)
            if value is not None and value != getattr(now, name):
                waiting += 1
                change(value, finish)
        problem = None
        if scene.lighting is not None and scene.lighting != now.lighting:
            try:
                self._set_lighting(scene.lighting)
            except Exception as error:
                problem = str(error)
            self._save()
        finish(problem)

    def _current(self) -> Scene:
        """What the user has now, counting changes that are still on their way."""
        values = {"profile": self._cooling.base, "refresh_hz": self._display.refresh_hz,
                  "charge_limit": self._charge_limit(), "lighting": self._settings.lighting}
        return Scene("now", "Now", **(values | self._pending))

    # Events

    def power_changed(self) -> None:
        self._cooling.power_changed()
        self._changed()

    def games_changed(self) -> None:
        self._evaluate()

    def set_condition(self, name: str, active: bool) -> None:
        """name is "battery", "idle" or "locked"."""
        self._lights.set_condition(name, active)
        if name == "battery":
            if self._on_battery not in (None, active):
                self._cooling.power_source_changed()
            if active and not self._on_battery:
                self._limit_due = self._settings.charge_full_once
            self._on_battery = active
            self._evaluate()
        self._changed()

    def reapply(self) -> None:
        """Send the lighting again, after sleep."""
        self._lights.resend()
        self._changed()

    def keyboard_failed(self, message: str) -> None:
        """The player lost the keyboard in the middle of an animation."""
        self._lights.failed(message)
        self._changed()

    def tick(self) -> bool:
        """Every 5 s, only while a rule, an alert or a full charge needs it."""
        # The first look waits until the user's own values are known, so that a rule can give them back.
        self._ready = self._ready or self._power.tuned is not None or "power" in self._power.errors
        self._evaluate()
        return GLib.SOURCE_CONTINUE

    def _evaluate(self) -> None:
        if not self._ready:
            return
        reading = self._sensors.read()
        # UPower's signal can come before /sys shows the change, or after.
        on_ac = reading.on_ac if self._on_battery is None else not self._on_battery
        before = self._active_rule, self._lights.error
        rule_error = self.errors.pop("rules", None)
        self._active_rule = self._automation.update(self._settings.rules, self._settings.scenes, {
            "on_ac": on_ac, "battery_pct": reading.battery_pct, "game": self._games.running,
            "time": datetime.now().strftime("%H:%M")})
        if rule_error and self._active_rule == before[0]:
            self.errors.setdefault("rules", rule_error)  # still about the active rule
        if self._settings.held != self._automation.held:
            self._settings.held = self._automation.held
            self._save()
            self._run_timer()
        self._lights.set_alert(self._alerts.update(reading, self._settings.alerts))
        full = reading.battery_pct is not None and reading.battery_pct >= 99 and reading.charging is False
        if self._settings.charge_full_once and (self._limit_due or full or reading.battery_pct == 100):
            self._end_full_charge()
        if before != (self._active_rule, self._lights.error):
            self._changed()

    # Helpers

    def _end_full_charge(self):
        """Put the limit back."""
        if not self._restoring_limit:
            def finish(_error):
                self._restoring_limit = False
                self._changed()
            self._restoring_limit = True
            self.set_charge_full_once(False, finish)

    def _charge_limit(self) -> bool | None:
        """The user's setting. Charging to full once does not change it."""
        return True if self._settings.charge_full_once else self._power.charge_limit

    def _track(self, name, value, change, done):
        self._pending[name] = value

        def finish(error):
            if self._pending.get(name) == value:
                del self._pending[name]
            done(error)
        change(value, finish)

    def _check_animation(self, lighting):
        if isinstance(lighting, Animated) and lighting.id not in self._animations:
            raise ValueError(f"unknown animation {lighting.id!r}")

    def _set_lighting(self, lighting):
        self._lights.set(lighting)
        self._settings.lighting = lighting
        if not isinstance(lighting, Off):
            self._settings.last_lit = lighting

    def _gpu_users_now(self, awake):
        if not awake:
            self._gpu_users, self._gpu_looked = [], float("-inf")
        elif time.monotonic() - self._gpu_looked >= GPU_USERS_S:
            self._gpu_users, self._gpu_looked = self._find_gpu_users(), time.monotonic()
        return self._gpu_users

    def _wants_games(self):
        return any(rule.trigger == "game" for rule in self._settings.rules)

    def _run_timer(self):
        settings = self._settings
        # A held scene without rules still has to be undone once.
        needed = bool(settings.rules or settings.alerts or settings.charge_full_once or settings.held)
        if needed and not self._timer:
            self._timer = GLib.timeout_add_seconds(TICK_S, self.tick)
        elif not needed and self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _remember_base(self, base):
        self._settings.cooling_base = base
        self._save()

    def _save(self) -> None:
        try:
            config.save(self._path, self._settings)
            self.errors.pop("config", None)
        except OSError as error:
            self.errors["config"] = f"Settings could not be saved: {error}"
        self._changed()
