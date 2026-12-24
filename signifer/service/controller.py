"""Connects the user's choices, the automation and the hardware. Knows nothing about D-Bus or /sys."""
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from gi.repository import GLib

from ..model import (AUTO, NOT_TEXT, PROFILES, Animated, Builtin, HardwareError, Off, Scene, balance_from_dict, lighting_from_dict,
                     lighting_to_dict, scene_to_dict)
from . import animations as gallery
from . import config
from .advanced import MODES, arguments
from .alerts import Alerts
from .automation import Automation
from .cooling import FIRMWARE, RETRY_S, Cooling
from .lights import Lights
from .power import NEWER

Done = Callable[[str | None], None]  # receives an error message, or None on success

TICK_S = 5
GPU_USERS_S = 10  # finding them takes about 40 ms, so not at every look
GAME_S = 2  # without a new picture, a game is over
READY_S = 10  # how long giving everything back waits for the hardware to be known
NOT_SAVED = "Nothing was changed, because your own settings could not be saved to give them back later"
NOT_GIVEN_BACK = "Some settings cannot be changed now, so they were not given back"


def _text(message: str) -> str:
    """Without what GTK cannot show. An error can quote the settings file."""
    return NOT_TEXT.sub("\N{REPLACEMENT CHARACTER}", message)


class Controller:
    def __init__(self, sensors, power, player, display, games, gpu_users: Callable[[], list[str]],
                 animations: dict, settings_path: Path, changed: Callable[[], None], advanced=None,
                 has_keyboard: Callable[[], bool] = lambda: True):
        self._sensors, self._power, self._display, self._games = sensors, power, display, games
        self._find_gpu_users, self._advanced = gpu_users, advanced
        self._has_keyboard = has_keyboard
        self._path, self._changed = settings_path, changed
        self.errors: dict[str, str] = {}
        problem = None
        try:
            settings = config.load(settings_path)
        except (OSError, ValueError) as error:
            settings, problem = getattr(error, "settings", config.Settings()), error
        self._settings = settings
        self._saved: str | None = None  # what the file holds
        self._unsaved = False  # the last try to save failed
        self._unreadable = isinstance(problem, OSError)  # the file stays as it is, and nothing is saved
        # What UPower cannot say. On this one model it is known from use.
        self._usual_limit_pct = 80 if self._advanced.state()["supported"] else None
        self._damaged = problem is not None  # the file must be kept under another name before a save replaces it
        self._kept: Path | None = None
        self._damage = ""  # what was wrong with the file; shown until the service stops, or nobody would notice
        if self._unreadable:
            self.errors["config"] = f"Settings could not be read, so changes are not saved: {problem}"
        elif problem:
            # Saved now, because they may hold what still has to be given back.
            self._damage = f"Settings were damaged: {problem}. "
            if not self._write():
                self.errors["config"] = self._damage + self.errors["config"]
        if problem:
            self.errors["config"] = _text(self.errors["config"])
            logging.warning(self.errors["config"])
        self._animations = animations | {a.id: gallery.own(a) for a in settings.animations}  # shared with Lights
        self._player = player
        player.set_balance(settings.balance)
        self._lights = Lights(player, self._animations, settings.lighting, settings.pause_on_battery,
                              settings.dark_when_away, changed)
        self._cooling = Cooling(power, sensors, changed, self._remember_base)
        self._alerts = Alerts()
        self._game_timer = 0
        self._automation = Automation(self._apply_rule, self._current, settings.held, self._keep_rule)
        self._active_rule: str | None = None
        self._pending: dict[str, object] = {}  # values on their way to the hardware
        self._on_battery: bool | None = None
        self._limit_due = self._restoring_limit = False  # the charge limit has to come back
        self._limits_moving = 0  # requests for a full charge or its end that have no answer yet
        self._timer = 0
        self._chosen: object = None  # the mode and limits the user picked last; an older pick must not replace them
        self._mode_due = False  # an advanced mode may have to end, because the charger is gone
        self._mode_retry_at, self._mode_pause = 0.0, RETRY_S
        self._was_advanced = False  # Max Power or Custom was on at the last look
        self._started = self._removing = False
        self._gpu_users, self._gpu_looked = [], float("-inf")

    # Life cycle

    def start(self) -> None:
        """Call after Power has started."""
        self._started = True
        self._lights.resend()
        self._cooling.start(self._settings.cooling_base)
        self._cooling.set_enabled(self._settings.cooling)
        self._games.set_enabled(self._wants_games())
        self._run_timer()

    def stop(self, done: Done) -> None:
        self._removing = True  # or the next look would show an alert again
        self._lights.set_dark_when_away(False)  # nothing could end these later
        self._lights.set_pause_on_battery(False)
        self._lights.set_game(None)
        self._lights.set_alert(None)
        self._cooling.release(done)

    def restore(self, done: Done) -> None:
        """Give back everything a rule, a full charge or cooling changed, before the app is removed.

        Rules then stay inactive until the service starts again."""
        self._removing = True
        give_up_at = time.monotonic() + READY_S

        def wait():  # the call itself may have started the service
            rate = self._automation.held and self._automation.held[0].refresh_hz
            if time.monotonic() < give_up_at and not (self._power.ready and (self._display.ready or not rate)):
                return GLib.SOURCE_CONTINUE
            self._give_back(done)
            return GLib.SOURCE_REMOVE
        if wait():
            GLib.timeout_add(200, wait)

    def _give_back(self, done):
        problems, waiting = [], 1

        def finish(error):
            nonlocal waiting
            waiting -= 1
            if error:
                problems.append(error)
            if not waiting:
                self._keep_held()
                if self._unreadable:
                    problems.append(self.errors["config"])
                elif self._automation.held and not problems:
                    problems.append(NOT_GIVEN_BACK)
                self._cooling.release(lambda error: done("; ".join(problems + [error] * bool(error)) or None))
        if self._settings.charge_full_once:
            waiting += 1
            self.set_charge_full_once(False, finish)
        self._automation.undo(finish)

    def state(self) -> dict:
        settings, reading = self._settings, self._sensors.read()
        last_lit = self._lit(settings.lighting) or settings.last_lit
        errors = {**self.errors, **self._power.errors}
        if self._lights.error:
            errors["keyboard"] = self._lights.error
        return {
            "reading": asdict(reading),
            "profile": self._cooling.base,
            "profiles": self._power.profiles,
            "mode_holder": self._power.holder,
            "charge_limit": self._charge_limit(),
            "charge_limit_pct": self._power.charge_limit_pct or self._usual_limit_pct,
            "charge_full_once": settings.charge_full_once,
            "refresh_hz": self._display.refresh_hz,
            "refresh_rates": self._display.rates,
            "keyboard": self._has_keyboard(),
            "lighting": settings.lighting and lighting_to_dict(settings.lighting),
            "last_lit": last_lit and lighting_to_dict(last_lit),
            "paused": self._lights.paused,
            "pause_on_battery": settings.pause_on_battery,
            "plays_on_battery": self._lights.plays_on_battery,
            "dark_when_away": settings.dark_when_away,
            "balance": asdict(settings.balance),
            "animations": [{"id": a.id, "name": a.name} for a in self._animations.values()],
            "own_animations": [asdict(a) for a in settings.animations],
            "cooling": self._cooling.state(),
            "scenes": [scene_to_dict(self._with_rate(scene)) for scene in settings.scenes],
            "rules": [asdict(rule) for rule in settings.rules],
            "active_rule": self._active_rule,
            "held": self._automation.holds(self._observed()),
            "limited_scenes": [scene.id for scene in settings.scenes if scene.limits
                               and reading.firmware_profile == "custom" and self._has_limits(scene.limits)],
            "alerts": list(settings.alerts),
            "gpu_users": self._gpu_users_now(reading.gpu_awake),
            "errors": errors,
            "busy": bool(self._pending or self._limits_moving or self._cooling.coming or self._cooling.held_off or self._advanced.busy),
        }

    # Single choices

    def set_profile(self, profile: str, done: Done) -> None:
        if profile not in PROFILES:
            raise ValueError(f"unknown power mode {profile!r}")
        self._chosen = profile, None
        self._change("profile", profile, self._claiming("profile", profile, done))

    def set_charge_limit(self, enabled: bool, done: Done) -> None:
        self._change("charge_limit", enabled, self._claiming("charge_limit", enabled, done))

    def set_refresh(self, hz: int, done: Done) -> None:
        if not 1 <= hz <= 1000:
            raise ValueError("refresh rate must be a whole number from 1 to 1000")
        self._change("refresh_hz", hz, self._claiming("refresh_hz", hz, done))

    def set_lighting(self, data: object) -> None:
        lighting = lighting_from_dict(data)
        self._check_animation(lighting)
        lighting = self._with_colors(lighting)
        self._set_lighting(lighting, by_user=True)
        self._claim(lighting=lighting)
        self._save()

    def colors(self):
        """What the keyboard shows now, before the brightness. None when it runs an effect by itself."""
        return self._player.colors

    def show_game(self, data: object) -> None:
        """Four colors to show for now, or None to go back to the user's lighting. Nothing is saved."""
        game = None if data is None else lighting_from_dict({"kind": "builtin", "effect": "static", "colors": data})
        if self._game_timer:
            GLib.source_remove(self._game_timer)
        self._game_timer = GLib.timeout_add(GAME_S * 1000, self._end_game) if game else 0
        self._lights.set_game(game)
        if self._lights.error:
            raise HardwareError(self._lights.error)

    def _end_game(self) -> bool:
        self._game_timer = 0
        self._lights.set_game(None)
        return GLib.SOURCE_REMOVE

    def set_animations(self, data: object) -> None:
        """Replace the user's own animations. Whatever used a deleted one keeps its first colors."""
        old, new = ({a.id: a for a in found} for found in (self._settings.animations, config.animations_from(data)))
        deleted = {id: next((f.colors for f in a.frames if any(map(any, f.colors))), a.frames[0].colors)
                   for id, a in old.items() if id not in new}  # not black, if it can be helped

        def kept(lighting):
            if isinstance(lighting, Animated) and lighting.id in deleted:
                return Builtin("static", deleted[lighting.id], brightness=lighting.brightness)
            return lighting

        def kept_in(scenes):
            return tuple(replace(scene, lighting=kept(scene.lighting)) for scene in scenes)
        settings, shown = self._settings, self._settings.lighting
        settings.animations = tuple(new.values())
        settings.lighting, settings.last_lit = kept(shown), kept(settings.last_lit)
        settings.scenes = kept_in(settings.scenes)
        if self._automation.held:
            self._automation.held = settings.held = kept_in(self._automation.held)
        for id in old:
            del self._animations[id]
        self._animations.update((id, gallery.own(a)) for id, a in new.items())
        if isinstance(shown, Animated) and shown.id in old and old[shown.id] != new.get(shown.id):
            self._lights.lighting = settings.lighting
            self._lights.resend()
        self._save()

    def set_pause_on_battery(self, enabled: bool) -> None:
        self._settings.pause_on_battery = enabled
        self._lights.set_pause_on_battery(enabled)
        self._save()

    def set_plays_on_battery(self, enabled: bool) -> None:
        self._lights.set_plays_on_battery(enabled)
        self._changed()

    def set_dark_when_away(self, enabled: bool) -> None:
        self._settings.dark_when_away = enabled
        self._lights.set_dark_when_away(enabled)
        self._save()

    def set_balance(self, data: object) -> None:
        self._settings.balance = balance_from_dict(data)
        self._save()
        try:
            self._player.set_balance(self._settings.balance)
        except HardwareError as error:
            self.keyboard_failed(str(error))  # so that the window offers another try
            raise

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
            self._limits_moving -= 1
            if error or not enabled:  # unplugging while it was turned off may have made it due
                self._limit_due = bool(error)  # it has to come back, so the tick tries again
            if not error:
                self.errors.pop("full_charge", None)
            if self._power.charge_limit:  # only once it is really back
                self._settings.charge_full_once = False
            self._save()
            self._run_timer()
            done(error)
        self._limit_due = False
        if enabled:  # saved first, so the limit comes back even after a crash
            self._settings.charge_full_once = True
            if not self._save():
                problem = self._not_saved()
                self._settings.charge_full_once = False
                self._save()
                return done(problem)
        self._limits_moving += 1
        self._power.set_charge_limit(not enabled, finish)

    # Settings that need a password

    def advanced(self) -> dict:
        return self._advanced.state()

    def set_advanced(self, data: object, done: Done) -> None:
        """Never part of a rule, because each change asks for a password."""
        arguments(data)  # raises ValueError before anything changes
        if "mode" in data and not self._cooling.held_off:
            self._chosen = data
        self._change_advanced(data, self._chosen, done)

    def _change_advanced(self, data, chosen, done):
        """chosen is what the user had picked when asking for this."""
        if self._cooling.held_off:
            return done("Another change is still waiting for a password")
        limits = self._advanced.state()["limits"]
        if any(name not in limits or not limits[name]["min"] <= value <= limits[name]["max"]
               for name, value in data.get("limits", {}).items()):
            return done("This laptop does not offer those CPU and GPU limits")
        was_advanced = self._sensors.read().firmware_profile in MODES

        def finish(error):
            if "mode" in data and self._sensors.read().firmware_profile in MODES:
                self._was_advanced = True  # Fn+Q may end it before the next look
            self._cooling.held_off = False
            self._look_at_mode()  # the charger may have gone while the password was asked
            self._run_timer()
            if not error and "mode" in data and self._chosen != chosen and (newer := self._own_mode()):
                return self._change("profile", newer, lambda error: done(error or NEWER))
            if not error and "mode" in data:
                self.errors.pop("rules", None)  # a mode that could not be given back now waits for the end of this one
            self._end_unplugged_mode()
            if not error and data == {"reset": True} and self._cooling.base:
                # The helper leaves Balanced behind. The mode from before, also that of a rule, needs no password.
                before = self._own_mode() if was_advanced else self._current().profile or self._cooling.base
                return self._change("profile", before, done)
            self._changed()
            done(error)

        def change(error=None):
            if error or self._chosen != chosen:
                return finish(error or NEWER)
            self._advanced.change(data, finish)
        if "mode" in data:
            self._cooling.held_off = True
            self._cooling.release(change)  # it cannot watch over a mode that is not one of ours
        else:
            change()

    @property
    def sleeps(self) -> tuple[dict, ...]:
        return self._settings.sleeps

    def remember_sleeps(self, sleeps: tuple[dict, ...]) -> None:
        self._settings.sleeps = sleeps
        self._save()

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
        if scene.profile or scene.limits:
            self._chosen = scene.profile, scene.limits
        if not scene.limits or self._has_limits(scene.limits):
            return self._apply(scene, done, by_user=True)
        chosen = self._chosen

        def set_limits(error):
            def finish(problem):
                done("; ".join(filter(None, (error, problem and f"CPU and GPU limits not set. {problem}"))) or None)
            if self._chosen != chosen:
                finish(None)
            elif problem := self._no_limits():
                finish(problem)
            else:
                self._change_advanced({"mode": "custom", "limits": scene.limits}, chosen, finish)
        self._apply(scene, set_limits, by_user=True)

    def _no_limits(self) -> str | None:
        """Why the user's own limits cannot be used now."""
        advanced = self._advanced.state()
        if not advanced["supported"]:
            return "They only work on the Legion 5 16IRX9 (83DG)"
        if not advanced["available"]:
            return "Advanced Settings shows how to set them up"
        return "Plug in the charger first" if self._on_ac(self._sensors.read()) is False else None

    def _has_limits(self, limits: dict) -> bool:
        """Whether Custom is in use with exactly these. The helper gives the ones not named their defaults."""
        if self._pending.get("profile") or self._cooling.coming or self._no_limits():
            return False
        advanced = self._advanced.state()
        now, normal = ({name: limit[kind] for name, limit in advanced["limits"].items()}
                       for kind in ("value", "default"))
        return advanced["mode"] == "custom" and now == normal | limits

    def _apply_rule(self, scene: Scene, done: Done) -> None:
        self._keep_held()  # saved first, so that a restart can undo it

        def finish(error):
            if error and self._automation.held:  # not when all is given back already
                self.errors["rules"] = f"{scene.name}: {error}"
            else:
                self.errors.pop("rules", None)
            done(error)
            self._keep_held()
            self._changed()
        self._apply(scene, finish)

    def _apply(self, scene: Scene, done: Done, by_user=False) -> None:
        """Set every value the scene names. One failure does not stop the others."""
        def wrap(name, value, done):
            return self._claiming(name, value, done) if by_user else done
        scene = self._possible(replace(self._with_rate(scene), lighting=self._with_colors(scene.lighting)))
        now, problems, waiting = self._current(), [], 1
        settled = self._settled()  # for the user, because what is on its way for a rule can still fail

        def finish(error):
            nonlocal waiting
            waiting -= 1
            if error:
                problems.append(error)
            self._automation.see(self._settled())
            if not waiting:
                done("; ".join(problems) or None)

        for name in ("profile", "refresh_hz", "charge_limit"):
            value = getattr(scene, name)
            if value is None:
                continue
            waiting += 1
            in_place = (self._has_mode(value) or by_user and scene.limits and self._has_limits(scene.limits)
                        ) if name == "profile" else value == getattr(settled if by_user else now, name)
            if in_place:
                wrap(name, value, finish)(None)
            else:
                self._change(name, value, wrap(name, value, finish))
        problem = None
        if scene.lighting is not None:
            try:
                if scene.lighting != now.lighting:
                    self._set_lighting(scene.lighting, by_user)
                elif by_user:
                    self._remember_lit(scene.lighting)
            except Exception as error:
                problem = str(error)
            wrap("lighting", scene.lighting, lambda _error: None)(problem)
            self._save()
        finish(problem)

    def _has_mode(self, profile: str) -> bool:
        if coming := self._pending.get("profile") or self._cooling.coming:
            return coming == profile
        # A missed Fn+Q leaves the firmware in another mode. Cooling does so on purpose.
        firmware = self._sensors.read().firmware_profile
        return self._cooling.base == profile and not self._power.holds and (
            firmware is None or FIRMWARE.get(firmware) == profile or bool(self._cooling.state()["level"]))

    def _claiming(self, name: str, value: object, done: Done) -> Done:
        """done, for a value the user chose: it stays when a rule ends, unless it could not be set."""
        before, due = self._automation.held, self._automation.due
        self._claim(**{name: value})  # now, because a rule can start or end before it is in place

        def finish(error):
            held = self._automation.held
            if error and before and held and getattr(held[1], name) == value:  # not after a newer choice
                self._automation.held = tuple(replace(scene, **{name: getattr(old, name)})
                                              for scene, old in zip(held, before))
                self._automation.due |= due & {name}
                self._keep_held()
            done(error)
        return finish

    def _claim(self, **values) -> None:
        self._automation.claim(**values)
        self.errors.pop("rules", None)  # comes back if undoing the rule still fails
        self._keep_held()

    def _keep_held(self) -> bool:
        """Whether it is saved."""
        if self._settings.held != self._automation.held:
            self._settings.held = self._automation.held
            self._save()
        elif self._unsaved and self._write():
            self._changed()
        self._run_timer()
        return not self._unsaved

    def _keep_rule(self) -> bool:
        if not self._keep_held():
            self.errors["rules"] = self._not_saved()
        return not self._unsaved

    def _not_saved(self) -> str:
        return f"{NOT_SAVED}. {self.errors['config']}"

    def _current(self) -> Scene:
        """What the user has now, counting changes that are still on their way."""
        profile = self._cooling.coming
        # Max Power and Custom stay when a rule ends. What it changed below them is given back once they are over.
        if not profile and self._sensors.read().firmware_profile not in MODES:
            # power-profiles-daemon does not say which mode returns after a hold, so the user's is unknown until then.
            profile = self._power.lasting_profile or (None if self._power.holds else self._cooling.base)
        return replace(self._observed(), **({"profile": profile} | self._pending))

    def _settled(self) -> Scene:
        """What is set, without values that are still changing or that another program holds for a while."""
        hidden = set(self._pending)
        if self._power.holds or self._cooling.coming:
            hidden.add("profile")
        return replace(self._observed(), **dict.fromkeys(hidden))

    def _observed(self) -> Scene:
        """What is really set at this moment."""
        return Scene("now", "Now", self._cooling.base, self._display.refresh_hz, self._settings.lighting,
                     self._charge_limit())

    # Events

    def power_changed(self) -> None:
        self._cooling.power_changed()
        self._look_for_fn_q()
        self._end_unplugged_mode()
        self._run_timer()
        self._changed()

    def games_changed(self) -> None:
        self._evaluate()

    def set_condition(self, name: str, active: bool) -> None:
        """name is "battery", "idle", "locked" or "unsure"."""
        self._lights.set_condition(name, active)
        if name == "battery":
            if self._on_battery not in (None, active):
                self._cooling.power_source_changed()
            if active and not self._on_battery:
                self._limit_due = self._settings.charge_full_once
                self._look_at_mode()
            self._on_battery = active
            self._end_unplugged_mode()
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
        """Every 5 s, only while something in _run_timer needs it."""
        if self._charger_unwatched and (on_ac := self._sensors.read().on_ac) is not None \
                and self._on_battery in (None, on_ac):
            self.set_condition("battery", not on_ac)
        self._end_unplugged_mode()
        self._automation.notice(self._settled())
        self._evaluate()
        return GLib.SOURCE_CONTINUE

    def _evaluate(self) -> None:
        # The first look waits until the user's own values are known, so that a rule can give them back.
        # Automation itself waits for the refresh rate, because the screen can be off.
        if not self._started or self._removing or not self._power.ready:
            return
        self._look_for_fn_q()
        reading = self._sensors.read()
        before = self._active_rule, self._lights.error
        # Automation compares these with what is set, so they need the same colors and rate.
        # A rule takes the colors from the user's own lighting, not from what another rule shows.
        # It leaves out the limits, because they need a password, and the mode while Max Power or Custom is on,
        # because only a password brings those back.
        own = self._automation.held and self._automation.held[1].lighting
        without = {"limits": None}
        if (reading.firmware_profile in MODES and self._on_ac(reading) is not False
                and not (self._pending.get("profile") or self._cooling.coming)):
            without["profile"] = None
        scenes = [replace(self._with_rate(scene), lighting=self._with_colors(scene.lighting, own), **without)
                  for scene in self._settings.scenes]
        if not self._cooling.held_off:  # a rule that ends must not replace the mode that waits for a password
            self._active_rule = self._automation.update(self._settings.rules, scenes, {
                "on_ac": self._on_ac(reading), "battery_pct": reading.battery_pct, "game": self._games.running,
                "time": datetime.now().strftime("%H:%M")})
        if not self._active_rule and not self._automation.held:
            self.errors.pop("rules", None)
        self._keep_held()
        self._lights.set_alert(self._alerts.update(
            reading if reading.on_ac is False else replace(reading, on_ac=self._on_ac(reading)), self._settings.alerts))
        full = reading.battery_pct is not None and reading.battery_pct >= 99 and reading.charging is False
        if (self._settings.charge_full_once and (self._limit_due or full or reading.battery_pct == 100)
                and "charge_limit" not in self._pending):  # a rule's limit replaces the user's
            self._end_full_charge()
        if before != (self._active_rule, self._lights.error):
            self._changed()

    # Helpers

    def _on_ac(self, reading) -> bool | None:
        # UPower's signal can come before /sys shows the change, or after.
        return reading.on_ac if self._on_battery is None or self._charger_unwatched else not self._on_battery

    @property
    def _charger_unwatched(self) -> bool:
        """UPower is gone, so nothing tells us when the charger comes or goes."""
        return "battery" in self._power.errors

    def _look_for_fn_q(self):
        """Fn+Q can end Max Power or Custom in the very mode a rule had set, so nothing else shows that it was chosen."""
        reading = self._sensors.read()
        firmware = reading.firmware_profile
        ended, self._was_advanced = self._was_advanced and firmware not in MODES, firmware in MODES
        unplugged = self._on_battery or reading.on_ac is False  # /sys can show it before UPower tells
        if ended and firmware in FIRMWARE and not (unplugged or self._power.holds or self._cooling.held_off
                                                   or self._pending.get("profile") or self._cooling.coming):
            self._claim(profile=FIRMWARE[firmware])

    def _own_mode(self) -> str | None:
        """What follows Max Power or Custom: the mode on its way, or the user's below a rule or a hold."""
        base, held = self._cooling.base, self._automation.held
        rule = held and held[0].profile == base and held[1].profile  # a rule had replaced it before
        return self._pending.get("profile") or self._cooling.coming or rule or self._power.lasting_profile or base

    def _look_at_mode(self):
        self._mode_due, self._mode_retry_at, self._mode_pause = True, 0.0, RETRY_S

    def _end_unplugged_mode(self):
        """Max Power and Custom are only for the charger. Waits until the user's own mode is known."""
        if self._mode_due and self._on_battery and self._cooling.base:
            firmware = self._sensors.read().firmware_profile
            if firmware not in MODES:
                # Other laptops may never name a mode, and have none of these.
                self._mode_due = firmware is None and self._advanced.state()["supported"]
            elif not self._cooling.coming and time.monotonic() >= self._mode_retry_at:
                self._mode_retry_at = time.monotonic() + self._mode_pause
                self._mode_pause *= 2  # TuneD crashes after about 85 switches
                self._change("profile", self._own_mode(), lambda _error: None)

    def _end_full_charge(self):
        """Put the limit back."""
        if not self._restoring_limit:
            def finish(error):
                self._restoring_limit = False
                if error:
                    self.errors["full_charge"] = f"The charge limit is still off. {error}"
                self._changed()
            self._restoring_limit = True
            self.set_charge_full_once(False, finish)

    def _charge_limit(self) -> bool | None:
        """The user's setting. Charging to full once does not change it."""
        return True if self._settings.charge_full_once else self._power.charge_limit

    def _change(self, name, value, done):
        """Ask the hardware for a new power mode, refresh rate or charge limit."""
        def finish(error):
            if self._pending.get(name) == value:
                del self._pending[name]
            if name == "charge_limit" and not error and self._settings.charge_full_once:
                self._settings.charge_full_once = False
                self.errors.pop("full_charge", None)
                self._save()
                self._run_timer()
            done(error)
        self._pending[name] = value
        {"profile": self._cooling.choose, "refresh_hz": self._display.set_refresh,
         "charge_limit": self._power.set_charge_limit}[name](value, finish)

    def _check_animation(self, lighting):
        if isinstance(lighting, Animated) and lighting.id not in self._animations:
            raise ValueError(f"unknown animation {lighting.id!r}")

    def _with_colors(self, lighting, ground=None):
        """Auto Ripple gets the colors that are on the keyboard when it is chosen, and keeps them."""
        if isinstance(lighting, Animated) and lighting.id == AUTO and not lighting.colors:
            return replace(lighting, colors=self._lights.colors(ground or self._settings.lighting))
        return lighting

    def _with_rate(self, scene):
        """The starting scenes name the rates of one laptop. Another one gets its closest."""
        rates = self._display.rates
        if scene.refresh_hz is None or not rates:
            return scene
        return replace(scene, refresh_hz=min(rates, key=lambda hz: abs(hz - scene.refresh_hz)))

    def _possible(self, scene):
        """The scene without what this laptop or desktop does not have."""
        missing = {"profile": scene.profile not in self._power.profiles, "refresh_hz": not self._display.ready,
                   "charge_limit": self._power.charge_limit is None, "lighting": not self._has_keyboard()}
        return replace(scene, **{name: None for name, gone in missing.items() if gone})

    @staticmethod
    def _lit(lighting):
        return None if isinstance(lighting, Off) else lighting

    def _set_lighting(self, lighting, by_user):
        if by_user:  # a rule must not replace what turning the light on brings back
            self._lights.set(lighting)
            self._remember_lit(lighting)
        else:  # a keyboard that refuses it, as after sleep, gets it later
            self._lights.lighting = lighting
            self._lights.resend()
        self._settings.lighting = lighting

    def _remember_lit(self, lighting):
        self._settings.last_lit = self._lit(lighting) or self._lit(self._settings.lighting) or self._settings.last_lit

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
        needed = bool(settings.rules or settings.alerts or settings.charge_full_once or settings.held
                      or self._on_battery and self._mode_due and self._cooling.base or self._charger_unwatched)
        if needed and not self._timer:
            self._timer = GLib.timeout_add_seconds(TICK_S, self.tick)
        elif not needed and self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _remember_base(self, base) -> bool:
        self._settings.cooling_base = base
        return self._save()

    def _save(self) -> bool:
        """Whether the settings are on disk. Give nothing a temporary value without that."""
        self._write()
        self._changed()
        return not self._unsaved

    def _saving_works(self):
        if self._kept:
            self.errors["config"] = _text(f"{self._damage}The old ones are now in {self._kept}")
        else:
            self.errors.pop("config", None)

    def _write(self) -> bool:
        if self._unreadable:
            self._unsaved = True
            return False
        text = config.dump(self._settings)
        before, self._unsaved = self._unsaved, False
        if text == self._saved:
            if before:  # what could not be saved was taken back
                self._saving_works()
        else:
            try:
                if self._damaged and self._path.exists():
                    self._kept = config.set_aside(self._path)
                    self._damaged = False
                config.save(self._path, text)
                self._saved = text
                self._saving_works()
            except OSError as error:
                self._unsaved = True
                self.errors["config"] = f"Settings could not be saved: {error}"
        return not self._unsaved
