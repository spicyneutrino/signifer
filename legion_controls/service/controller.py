"""Decides what the hardware should do. Knows nothing about D-Bus or /sys."""
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from ..model import (PROFILES, Animated, Builtin, HardwareError, Lighting, Off,
                     lighting_from_dict, lighting_to_dict)
from . import config

BLACK = ((0, 0, 0),) * 4


class Controller:
    def __init__(self, sensors, power, player, animations: dict, settings_path: Path,
                 changed: Callable[[], None]):
        self._sensors, self._power, self._player = sensors, power, player
        self._animations = animations
        self._path = settings_path
        self._changed = changed
        self._conditions: set[str] = set()
        self.errors: dict[str, str] = {}
        try:
            self._settings = config.load(settings_path)
        except ValueError as error:
            self._settings = config.Settings()
            kept = config.set_aside(settings_path)
            self.errors["config"] = f"Settings were damaged and are now in {kept}: {error}"
        except OSError as error:
            self._settings = config.Settings()
            self.errors["config"] = f"Settings could not be read: {error}"

    def state(self) -> dict:
        lighting, last_lit = self._settings.lighting, self._settings.last_lit
        return {
            "reading": asdict(self._sensors.read()),
            "profile": self._power.profile,
            "charge_limit": self._power.charge_limit,
            "lighting": lighting and lighting_to_dict(lighting),
            "last_lit": last_lit and lighting_to_dict(last_lit),
            "paused": self._pause_reasons(),
            "pause_on_battery": self._settings.pause_on_battery,
            "animations": [{"id": a.id, "name": a.name} for a in self._animations.values()],
            "errors": {**self.errors, **self._power.errors},
        }

    def set_profile(self, profile: str, done: Callable[[str | None], None]) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unknown power mode {profile!r}")
        self._power.set_profile(profile, done)

    def set_charge_limit(self, enabled: bool, done: Callable[[str | None], None]) -> None:
        self._power.set_charge_limit(enabled, done)

    def set_lighting(self, data: object) -> None:
        lighting = lighting_from_dict(data)
        if isinstance(lighting, Animated) and lighting.id not in self._animations:
            raise ValueError(f"unknown animation {lighting.id!r}")
        self._show(lighting)
        self._settings.lighting = lighting
        if not isinstance(lighting, Off):
            self._settings.last_lit = lighting
        self._save()

    def set_pause_on_battery(self, enabled: bool) -> None:
        self._settings.pause_on_battery = enabled
        self._player.set_paused(bool(self._pause_reasons()))
        self._save()

    def set_condition(self, name: str, active: bool) -> None:
        """name is "battery", "idle" or "locked"."""
        (self._conditions.add if active else self._conditions.discard)(name)
        self._player.set_paused(bool(self._pause_reasons()))
        self._changed()

    def reapply(self) -> None:
        """Send the saved lighting again, at startup and after sleep."""
        if self._settings.lighting is None:
            return
        try:
            self._show(self._settings.lighting)
        except HardwareError as error:
            self.errors["keyboard"] = str(error)
        self._changed()

    def keyboard_failed(self, message: str) -> None:
        """The player lost the keyboard in the middle of an animation."""
        self.errors["keyboard"] = message
        self._changed()

    def _show(self, lighting: Lighting) -> None:
        match lighting:
            case Off():
                self._player.show(Builtin("static", BLACK))
            case Builtin():
                self._player.show(lighting)
            case Animated(id, brightness):
                if id not in self._animations:
                    raise HardwareError(f"The saved animation {id!r} no longer exists")
                self._player.play(self._animations[id], brightness)
        self.errors.pop("keyboard", None)
        self._player.set_paused(bool(self._pause_reasons(lighting)))

    def _pause_reasons(self, lighting: Lighting | None = None) -> list[str]:
        if not isinstance(lighting or self._settings.lighting, Animated):
            return []
        return sorted(c for c in self._conditions
                      if c != "battery" or self._settings.pause_on_battery)

    def _save(self) -> None:
        try:
            config.save(self._path, self._settings)
            self.errors.pop("config", None)
        except OSError as error:
            self.errors["config"] = f"Settings could not be saved: {error}"
        self._changed()
