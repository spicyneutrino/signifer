"""The D-Bus contract between the window and the service, and the window's client."""
import json
from collections.abc import Callable

from gi.repository import Gio, GLib

APP_ID = "io.github.spicyneutrino.Signifer"
NAME = "io.github.spicyneutrino.Signifer.Service"
PATH = "/io/github/spicyneutrino/Signifer/Service"

# State JSON: {"reading": {Reading fields}, "profile": str|null, "charge_limit": bool|null,
#   "lighting": {lighting}|null, "last_lit": {lighting}|null, "paused": [reasons], "pause_on_battery": bool,
#   "animations": [{"id": str, "name": str}], "errors": {"keyboard"|"power"|"battery"|"config"|"rules"|"full_charge": str}}
#   "profiles": [the modes the laptop offers], "keyboard": bool (there is a keyboard we can light)
# "profile" is null with no "power" error when a TuneD profile outside our three is active.
# "dark_when_away" turns the light off while the user is away or the screen is locked. "lighting" stays the same then.
#   An alert still shows. Missing from 0.1.2 and older.
# "balance" makes the keyboard's colors look like the screen's: {"on": bool, "warmth": -10 to 10, "tint": -10 to 10}.
# Automation and cooling:
#   "refresh_hz": int|null, "refresh_rates": [int],
#   "cooling": {"supported": bool (TuneD is running), "available": bool, "enabled": bool,
#     "level": "warm"|"hot"|null, "paused": bool, "problem": str|null},
#   "scenes": [{scene}], "rules": [{rule}], "active_rule": trigger|null,
#   "held": ["profile"|"refresh_hz"|"lighting"|"charge_limit"; what the active rule set, and gives back when it ends],
#     without a value that anyone has changed since, even if it is set back; missing from a service older than 0.1.2,
#   "mode_holder": str|null, the program that holds "profile" for a while through power-profiles-daemon;
#     missing from 0.2.0 and older,
#   "charge_limit_pct": int|null, where charging stops with the limit on; null also from a service older than 0.2.0,
#   "limited_scenes": [ids of the scenes whose own CPU and GPU limits are in use],
#     missing from a service older than 0.2.0,
#   "alerts": [enabled alert names],
#   "busy": bool (a change is on its way or waits for a password, so install.sh does not restart the service yet),
#   "charge_full_once": bool, "gpu_users": [process names; only filled while the GPU is awake]
# Own animations, live lighting and history:
#   "own_animations": [{"id", "name", "frames": [{"colors", "hold_ms", "fade_ms"}]}]; they are also in "animations".
#   "temperature", "battery" and "music" in "animations" follow the laptop. "ripple-auto", "ripple-light",
#   "ripple-dark", "ripple-color", "ripple-own", "paint", "heat", "bounce" and "wake" follow typing.
#   {lighting} of kind "animated" may have "colors": [background, wave] for "ripple-own", and the four
#   background colors for "ripple-auto". Without them, "ripple-auto" takes the colors now on the keyboard.
# History JSON, over the last 24 hours, times in Unix seconds:
#   {"battery": [[time, percent]], "power": [[time, watts]], "temperature": [[time, °C]],
#    "sleeps": [{"start", "end", "asleep_s", "lost_pct", "watts"}],   newest last; temperature starts at login
#    "recent": {"charging": bool, "watts": average, "minutes": how many it covers}|null}
# "recent" is null for about 3 minutes after plugging in, unplugging or waking, and while plugged in without charging.
# Advanced JSON: {"supported": bool (the helper accepts this laptop), "available": bool (the helper is installed),
#   "mode": "max-power"|"custom"|null,
#   "limits": {name: {"value", "default", "min", "max"}}, "fast_charging"|"fn_lock"|"usb_charging": bool|null}
# SetAdvanced takes {"reset": true}, {"mode": "max-power"}, {"mode": "custom", "limits": {name: int}} or {switch: bool}.
# {scene} may have "limits": {name: int}, as in Advanced JSON. ApplyScene sets them last, and then waits for the
# password. A rule leaves them out.
# "profile" stays the user's own choice while cooling is active.
# "paused" reasons are "battery", "idle", "locked" and "unsure", when an animation that listens waits to hear whether
#   the screen is locked. It is empty unless an animation is paused. On battery the keyboard is dark instead.
# SetPlaysOnBattery lets animations play until the charger is connected. It does nothing while it is.
# GetColors gives the four colors now on the keyboard, or null when it runs an effect by itself.
# ShowGame takes four colors to show for up to 2 seconds in place of the lighting, or null to end that at once.
# Restore gives back what a rule, a full charge or cooling changed, and fails if something could not be given back.
# uninstall.sh calls it; the window does not.
XML = f"""
<node><interface name="{NAME}">
  <method name="GetState"><arg name="state" type="s" direction="out"/></method>
  <method name="SetProfile"><arg name="profile" type="s" direction="in"/></method>
  <method name="SetChargeLimit"><arg name="enabled" type="b" direction="in"/></method>
  <method name="SetLighting"><arg name="lighting" type="s" direction="in"/></method>
  <method name="GetColors"><arg name="colors" type="s" direction="out"/></method>
  <method name="ShowGame"><arg name="colors" type="s" direction="in"/></method>
  <method name="SetPauseOnBattery"><arg name="enabled" type="b" direction="in"/></method>
  <method name="SetPlaysOnBattery"><arg name="enabled" type="b" direction="in"/></method>
  <method name="SetDarkWhenAway"><arg name="enabled" type="b" direction="in"/></method>
  <method name="SetBalance"><arg name="balance" type="s" direction="in"/></method>
  <method name="SetRefresh"><arg name="hz" type="i" direction="in"/></method>
  <method name="SetCooling"><arg name="enabled" type="b" direction="in"/></method>
  <method name="ApplyScene"><arg name="id" type="s" direction="in"/></method>
  <method name="SetScenes"><arg name="scenes" type="s" direction="in"/></method>
  <method name="SetAnimations"><arg name="animations" type="s" direction="in"/></method>
  <method name="GetHistory"><arg name="history" type="s" direction="out"/></method>
  <method name="SetRules"><arg name="rules" type="s" direction="in"/></method>
  <method name="SetAlerts"><arg name="alerts" type="s" direction="in"/></method>
  <method name="SetChargeFullOnce"><arg name="enabled" type="b" direction="in"/></method>
  <method name="GetAdvanced"><arg name="advanced" type="s" direction="out"/></method>
  <method name="SetAdvanced"><arg name="change" type="s" direction="in"/></method>
  <method name="Restore"/>
  <signal name="Changed"/>
</interface></node>
"""

TIMEOUT_MS = 35_000  # longer than the service waits for TuneD
PASSWORD_MS = 10 * 60_000

Done = Callable[[object, str | None], None]  # (result, error message)


class Client:
    """Async calls to the service. Callbacks run on the GTK main loop."""

    def __init__(self, on_changed: Callable[[], None]):
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self._subscription = self._bus.signal_subscribe(
            NAME, NAME, "Changed", PATH, None, Gio.DBusSignalFlags.NONE, lambda *_: on_changed())

    def get_state(self, done: Done) -> None:
        # What an older service does not say.
        older = {"held": [], "limited_scenes": [], "charge_limit_pct": None, "dark_when_away": False}
        self._call("GetState", None, lambda r, e: done(older | json.loads(r[0]) if r else None, e))

    def set_profile(self, profile: str, done: Done) -> None:
        self._call("SetProfile", GLib.Variant("(s)", (profile,)), done)

    def set_charge_limit(self, enabled: bool, done: Done) -> None:
        self._call("SetChargeLimit", GLib.Variant("(b)", (enabled,)), done)

    def set_lighting(self, lighting: dict, done: Done) -> None:
        self._call("SetLighting", GLib.Variant("(s)", (json.dumps(lighting),)), done)

    def get_colors(self, done: Done) -> None:
        self._call("GetColors", None, lambda r, e: done(json.loads(r[0]) if r else None, e))

    def show_game(self, colors, done: Done) -> None:
        self._call("ShowGame", GLib.Variant("(s)", (json.dumps(colors),)), done)

    def set_pause_on_battery(self, enabled: bool, done: Done) -> None:
        self._call("SetPauseOnBattery", GLib.Variant("(b)", (enabled,)), done)

    def set_plays_on_battery(self, enabled: bool, done: Done) -> None:
        self._call("SetPlaysOnBattery", GLib.Variant("(b)", (enabled,)), done)

    def set_dark_when_away(self, enabled: bool, done: Done) -> None:
        self._call("SetDarkWhenAway", GLib.Variant("(b)", (enabled,)), done)

    def set_balance(self, balance: dict, done: Done) -> None:
        self._call("SetBalance", GLib.Variant("(s)", (json.dumps(balance),)), done)

    def set_refresh(self, hz: int, done: Done) -> None:
        self._call("SetRefresh", GLib.Variant("(i)", (hz,)), done)

    def set_cooling(self, enabled: bool, done: Done) -> None:
        self._call("SetCooling", GLib.Variant("(b)", (enabled,)), done)

    def apply_scene(self, id: str, done: Done) -> None:
        self._call("ApplyScene", GLib.Variant("(s)", (id,)), done, PASSWORD_MS)

    def set_scenes(self, scenes: list[dict], done: Done) -> None:
        self._call("SetScenes", GLib.Variant("(s)", (json.dumps(scenes),)), done)

    def set_animations(self, animations: list[dict], done: Done) -> None:
        self._call("SetAnimations", GLib.Variant("(s)", (json.dumps(animations),)), done)

    def get_history(self, done: Done) -> None:
        self._call("GetHistory", None, lambda r, e: done(json.loads(r[0]) if r else None, e))

    def get_advanced(self, done: Done) -> None:
        self._call("GetAdvanced", None, lambda r, e: done(json.loads(r[0]) if r else None, e))

    def set_advanced(self, change: dict, done: Done) -> None:
        self._call("SetAdvanced", GLib.Variant("(s)", (json.dumps(change),)), done, PASSWORD_MS)

    def set_rules(self, rules: list[dict], done: Done) -> None:
        self._call("SetRules", GLib.Variant("(s)", (json.dumps(rules),)), done)

    def set_alerts(self, alerts: list[str], done: Done) -> None:
        self._call("SetAlerts", GLib.Variant("(s)", (json.dumps(alerts),)), done)

    def set_charge_full_once(self, enabled: bool, done: Done) -> None:
        self._call("SetChargeFullOnce", GLib.Variant("(b)", (enabled,)), done)

    def _call(self, method, args, done, timeout=TIMEOUT_MS):
        def finish(bus, result):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error as error:
                remote = Gio.DBusError.get_remote_error(error)
                done(None, error.message.removeprefix(f"GDBus.Error:{remote}: ") if remote == NAME + ".Error"
                     else "The background service is an older version. Log out and in again to start the new one"
                     if remote == "org.freedesktop.DBus.Error.UnknownMethod"
                     else "The background service is not answering")
            else:
                done(reply, None)
        self._bus.call(NAME, PATH, NAME, method, args, None, Gio.DBusCallFlags.NONE, timeout, None, finish)
