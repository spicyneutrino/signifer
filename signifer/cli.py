"""python3 -m signifer.cli, installed as signifer: the app's switches for shortcuts and scripts."""
import argparse
import fcntl
import json
import os
import sys
import time

from gi.repository import Gio, GLib

from .bus import NAME, PASSWORD_MS, PATH, TIMEOUT_MS
from .model import PROFILES
from .report import report as compatibility

# The window's words. Importing them from the window would load GTK for every shortcut.
MODES = {"power-saver": "Power Saver", "balanced": "Balanced", "performance": "Performance",
         "max-power": "Max Power", "custom": "Custom Limits"}
EFFECTS = {"static": "Static", "breath": "Breathing", "smooth": "Color Cycle",
           "wave-left": "Wave Left", "wave-right": "Wave Right"}
RULES = {"game": "A game is running", "battery_below": "Battery is low", "time": "Time of day",
         "battery": "On battery", "ac": "Plugged in"}
FIRST_LIGHT = {"kind": "builtin", "effect": "static", "colors": [[60, 120, 255]] * 4, "speed": 2, "brightness": 2}
SETTINGS = {"profile": "mode", "refresh_hz": "refresh rate", "lighting": "lighting", "charge_limit": "charge limit"}
REPEAT_S = 0.8  # longer than the wait before a held key starts to repeat


class Failure(Exception):
    """The message is shown to the user."""


def call(method: str, signature: str | None = None, *args, timeout=TIMEOUT_MS) -> tuple:
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            NAME, PATH, NAME, method, GLib.Variant(signature, args) if signature else None, None,
            Gio.DBusCallFlags.NO_AUTO_START, timeout, None).unpack()
    except GLib.Error as error:
        remote = Gio.DBusError.get_remote_error(error)
        if remote in ("org.freedesktop.DBus.Error.ServiceUnknown", "org.freedesktop.DBus.Error.NameHasNoOwner"):
            raise Failure("The background service is not running. "
                          "Start it with: systemctl --user start signifer") from error
        message = error.message.removeprefix(f"GDBus.Error:{remote}: ")
        raise Failure(message if remote == NAME + ".Error" else
                      f"The background service did not answer: {message}") from error


def get_state() -> dict:
    return {"held": []} | json.loads(call("GetState")[0])  # a service older than 0.1.2 has no "held"


def status(_args) -> None:
    state = get_state()
    reading, lighting, limit = state["reading"], state["lighting"], state["charge_limit"]
    firmware, rule, cpu = reading["firmware_profile"], state["active_rule"], reading["cpu_c"]
    if "power" in state["errors"]:
        mode = "Unavailable"
    elif firmware in MODES and firmware not in PROFILES:
        mode = MODES[firmware]
    else:
        mode = MODES.get(state["profile"], "Another TuneD profile is active")
    if limit is None:
        charge = "Unavailable"
    elif state["charge_full_once"]:
        charge = "On, after this full charge"
    else:
        charge = "On" if limit else "Off"
    if lighting is None:
        light = "Not set by this app yet"
    elif lighting["kind"] == "off":
        light = "Off"
    elif lighting["kind"] == "builtin":
        light = EFFECTS[lighting["effect"]]
    else:
        light = next((a["name"] for a in state["animations"] if a["id"] == lighting["id"]), "Unknown animation")
    print(f"Mode: {mode}")
    print(f"Charge limit: {charge}")
    print(f"Lighting: {light}" + (" (off on battery)" if "battery" in state.get("paused", ()) else ""))
    print(f"CPU temperature: {'Unavailable' if cpu is None else f'{cpu:.0f} °C'}")
    print(f"Active rule: {RULES[rule] if rule else 'None'}")
    if state["held"]:
        print(f"Set by the rule: {', '.join(SETTINGS[name] for name in state['held'])}")
    if state["cooling"]["level"]:
        print("Smart Cooling: easing the mode until the CPU cools down")
    for problem in state["errors"].values():
        print(f"Problem: {problem}")


def report(_args) -> None:
    try:
        state = get_state()
    except Failure:  # that is worth reporting too
        state = None
    print(compatibility(state))


def scene(args) -> None:
    scenes = get_state()["scenes"]
    if args.name is None:
        width = max((len(s["id"]) for s in scenes), default=0)
        for s in scenes:
            print(f"{s['id']:{width}}  {s['name']}")
        return
    wanted = args.name.casefold()
    found = ([s for s in scenes if s["id"] == wanted]
             or [s for s in scenes if s["name"].casefold() == wanted])
    if not found:
        raise Failure(f"There is no scene called “{args.name}”. To list them: signifer scene")
    if len(found) > 1:
        raise Failure(f"Several scenes are called “{args.name}”. Use one of these ids: "
                      + ", ".join(s["id"] for s in found))
    call("ApplyScene", "(s)", found[0]["id"], timeout=PASSWORD_MS)  # its limits need one


def refuse_repeat(command: str) -> None:
    """GNOME repeats a shortcut while its keys are down. That would make the keyboard flash, and TuneD
    crashes after about 100 mode changes. Every try counts, so holding the keys works once."""
    with open(os.path.join(GLib.get_user_runtime_dir(), f"signifer-{command}"), "a+") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        file.seek(0)
        last, now = float(file.read() or "-inf"), time.monotonic()
        file.truncate(0)
        file.write(str(now))
    if now - last < REPEAT_S:
        raise Failure("Ignored, because the same command ran less than a second ago.")


def mode(args) -> None:
    name = args.name.lower().replace(" ", "-")
    if name not in PROFILES:
        raise Failure(f"There is no mode called “{args.name}”. Use one of these: {', '.join(PROFILES)}")
    refuse_repeat(name)
    call("SetProfile", "(s)", name)


def light(args) -> None:
    if args.to == "toggle":
        refuse_repeat("toggle")
    state = get_state()
    lit = (state["lighting"] or {"kind": "off"})["kind"] != "off"
    if args.to == "off" or args.to == "toggle" and lit:
        call("SetLighting", "(s)", json.dumps({"kind": "off"}))
    elif not lit:
        call("SetLighting", "(s)", json.dumps(state["last_lit"] or FIRST_LIGHT))


def cooling(args) -> None:
    if args.to == "on" and not get_state()["cooling"]["available"]:
        raise Failure("Smart Cooling is not set up yet. The Power page of the app shows how.")
    call("SetCooling", "(b)", args.to == "on")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="signifer", description="Control Signifer from a keyboard shortcut or a script.")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def add(run, help):
        command = commands.add_parser(run.__name__, help=help, description=help)
        command.set_defaults(run=run)
        return command
    add(status, "show the mode, charge limit, lighting, CPU temperature and active rule")
    add(scene, "apply a scene, or list the scenes if you give no name").add_argument(
        "name", nargs="?", metavar="NAME", help="the scene's id or name; put a name with spaces in quotes")
    add(mode, "switch the power mode").add_argument("name", metavar="NAME", help=", ".join(PROFILES))
    add(light, "turn the keyboard light off, or back on as it was").add_argument(
        "to", choices=("off", "on", "toggle"), help="toggle switches between the two")
    add(cooling, "turn Smart Cooling on or off").add_argument("to", choices=("on", "off"))
    add(report, "print what this laptop has and what Signifer found, for you to share")
    args = parser.parse_args()
    try:
        args.run(args)
    except Failure as error:
        print(f"signifer: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
