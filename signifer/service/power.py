"""Power modes (PPD, provided by TuneD) and the battery charge limit and history (UPower).

Nothing here blocks: TuneD can take seconds, or minutes during a system update."""
from collections.abc import Callable
from pathlib import Path

from gi.repository import Gio, GLib

from ..model import PROFILES
from .gpu import app_name

PPD = ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles", "net.hadess.PowerProfiles")
TUNED = ("com.redhat.tuned", "/Tuned", "com.redhat.tuned.control")
UPOWER = ("org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower")
DEVICE = "org.freedesktop.UPower.Device"
PROPERTIES = "org.freedesktop.DBus.Properties"
BATTERY = 2  # UPower device type
TIMEOUT_MS = 30_000
HISTORY_TIMEOUT_MS = 5_000  # the window waits for two of these
HISTORY_S, HISTORY_POINTS = 24 * 60 * 60, 300
NO_TIMEOUT = GLib.MAXINT32  # giving up on a switch would not stop it
WARM, HOT = COOLING = ("signifer-warm", "signifer-hot")  # our TuneD profiles
TUNED_PROFILES = "/etc/tuned/profiles"
PPD_BASE = Path("/etc/tuned/ppd_base_profile")
CHECK_S, WATCH_S = 2, 60  # while waiting for a switch, and always
STOPPED = "The system’s power mode service has crashed, so power modes no longer change. Restart the laptop to fix it"
NEWER = "Another power mode was chosen meanwhile"
REFUSED = "The power mode could not be changed"
LOST = "The power mode service stopped before the change was done"

Done = Callable[[str | None], None]  # receives an error message, or None on success


class Power:
    """Holds the latest known values. `profile` is None when another TuneD profile is active."""

    def __init__(self, system_bus: Gio.DBusConnection, changed: Callable[[], None], base: Path = PPD_BASE):
        self._bus, self._changed = system_bus, changed
        self._battery: str | None = None  # UPower's path for the laptop battery
        self.profile: str | None = None
        self.profiles = list(PROFILES)  # what the service offers
        self.tuned: str | None = None  # the TuneD profile whose settings are in place
        self.cooling_available = False
        self._applied: str | None = None  # as tuned, but None while the same profile is applied again
        self._failed: str | None = None  # the last TuneD profile that did not work
        self._settling: list[tuple[str, Done]] = []
        self._checking = False
        self.charge_limit: bool | None = None
        self.charge_limit_pct: int | None = None  # None when UPower does not say where the limit is
        self.errors: dict[str, str] = {}
        self._base = base
        self.holds = False  # another program, such as GNOME's low battery saver, holds a mode for a while
        self.holder: str | None = None  # its name
        self._known: set[str] = set()  # services that have answered, or are not there

    @property
    def ready(self) -> bool:
        return self._known == {"power", "tuned", "battery"}

    @property
    def lasting_profile(self) -> str | None:
        """The user's mode while another one is held, else None. Also None when it is not known."""
        if self.holds:
            try:
                saved = self._base.read_text().strip()
            except OSError:
                return None
            return saved if saved in PROFILES else None
        return None

    def start(self) -> None:
        for service, path, handler in ((PPD, PPD[1], self._ppd_changed), (UPOWER, None, self._upower_changed)):
            self._bus.signal_subscribe(service[0], PROPERTIES, "PropertiesChanged", path, None,
                                       Gio.DBusSignalFlags.NONE, handler)
        self._bus.signal_subscribe(TUNED[0], TUNED[2], "profile_changed", TUNED[1], None,
                                   Gio.DBusSignalFlags.NONE, self._tuned_changed)
        # Read now, and again whenever a service restarts.
        for signal, handler in (("DeviceAdded", lambda path: self._read_battery(path)), ("DeviceRemoved", self._battery_removed)):
            self._bus.signal_subscribe(UPOWER[0], UPOWER[2], signal, UPOWER[1], None, Gio.DBusSignalFlags.NONE,
                                       lambda *args, handler=handler: handler(*args[5].unpack()))
        for service, read, lost in ((PPD, self._read_profile, self._ppd_lost),
                                    (TUNED, self._read_tuned, self._tuned_lost),
                                    (UPOWER, self._find_battery, self._upower_lost)):
            Gio.bus_watch_name_on_connection(self._bus, service[0], Gio.BusNameWatcherFlags.AUTO_START,
                                             lambda *_, read=read: read(), lambda *_, lost=lost: lost())
        # A mode picked elsewhere can crash TuneD too, and nothing announces that.
        GLib.timeout_add_seconds(WATCH_S, lambda: self._check_running() or True)
        # Notice the cooling profiles being installed. The delay lets the files arrive.
        self._monitor = Gio.File.new_for_path(TUNED_PROFILES).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        self._monitor.connect("changed", lambda *_: GLib.timeout_add_seconds(1, self._read_available))

    def set_profile(self, profile: str, done: Done) -> None:
        """done is called when the mode is in place, which can take minutes."""
        # PPD can still name the old mode just after a cooling profile replaced it.
        if profile == self.profile and self.tuned not in COOLING:
            if self.holds:  # asking ends the hold, so that this mode stays afterwards
                return self._ask(profile, lambda _reply, error: done(REFUSED) if error else self._apply_again(done))
            return self._apply_again(done)

        def finish(_reply, error):
            # PPD gives up after 25 s even though TuneD carries on, so look at the outcome.
            self._settle(lambda stopped: self._confirm(profile, stopped, lambda problem: done(
                REFUSED if error and problem == NEWER else problem)))
        self._ask(profile, finish)

    def _confirm(self, profile, error, done):
        """tuned-ppd itself replaces the TuneD profile of a mode when the charger comes or goes. That is no new choice."""
        def read():
            if error == NEWER and self.profile == profile:
                self._settle(lambda error: self._confirm(profile, error, done))
            else:
                done(error or (NEWER if self.profile != profile else None))
        self._read_profile(read)

    def _ask(self, profile, finish):
        self._failed = None
        self._call(PPD, "Set", GLib.Variant("(ssv)", (PPD[2], "ActiveProfile", GLib.Variant("s", profile))),
                   finish, PROPERTIES, NO_TIMEOUT)

    def set_tuned(self, name: str, done: Done) -> None:
        """done is called when the profile is in place, which can take minutes."""
        def finish(reply, error):
            if item in self._settling and (error or not reply[0][0]):
                self._applied = self.tuned  # TuneD goes back to it
                self._answer([item], REFUSED)
        self._applied = self._failed = None
        item = name, done
        self._wait_for(item)  # from now, because the signal can come before the answer
        self._call(TUNED, "switch_profile", GLib.Variant("(s)", (name,)), finish, timeout=NO_TIMEOUT)

    def set_charge_limit(self, enabled: bool, done: Done) -> None:
        if self.charge_limit is None:
            return done("This battery does not support a charge limit")

        def finish(_reply, _error):
            self.charge_limit = None  # unknown until it is read, whatever UPower answered
            if not self._battery:
                return done("The battery is no longer available")
            self._read_battery(self._battery, lambda: done(
                None if self.charge_limit == enabled else "The charge limit could not be changed"))
        self._call((UPOWER[0], self._battery, DEVICE), "EnableChargeThreshold",
                   GLib.Variant("(b)", (enabled,)), finish)

    def get_history(self, kind: str, done: Callable[[list[list]], None]) -> None:
        """kind is "charge" (percent) or "rate" (watts). done gets [[Unix time, value]], oldest first."""
        if not self._battery:
            return done([])

        def finish(reply, error):
            # State 0 is unknown; UPower gives it the value 0.
            done([] if error else sorted([when, value] for when, value, state in reply[0] if state))
        self._call((UPOWER[0], self._battery, DEVICE), "GetHistory",
                   GLib.Variant("(suu)", (kind, HISTORY_S, HISTORY_POINTS)), finish, timeout=HISTORY_TIMEOUT_MS)

    def _apply_again(self, done: Done) -> None:
        # PPD ignores a request for the mode it already has, even when the firmware has drifted from it.
        profile = self.profile
        if self.tuned is None and "tuned" in self._known:  # power-profiles-daemon: go through another mode
            def finish(_reply, error):
                done(error and "The power mode could not be applied again")
            return self._ask("power-saver" if profile == "balanced" else "balanced",
                             lambda _reply, error: finish(None, error) if error else self._ask(profile, finish))

        def switch(reply, error):
            if error:
                return done("The power mode could not be applied again")

            def answer(error):
                done(error if error in (None, STOPPED, NEWER, LOST) else "The power mode could not be applied again")
            self.set_tuned(reply[0], lambda error: self._confirm(profile, error, answer) if error == NEWER else answer(error))
        self._call(TUNED, "active_profile", None, switch, timeout=NO_TIMEOUT)

    # TuneD

    def _settle(self, then: Done) -> None:
        """TuneD answers before the new settings are in place, and signals when they are."""
        used = self.tuned is not None

        def finish(reply, error):
            if error:
                then(LOST if used else None)  # without TuneD, there is nothing to wait for
            elif reply[0] == self._failed:
                then(REFUSED)
            elif reply[0] == self._applied:
                then(None)
            else:
                self._wait_for((reply[0], then))
        self._call(TUNED, "active_profile", None, finish, timeout=NO_TIMEOUT)

    def _wait_for(self, item):
        self._settling.append(item)
        if not self._checking:
            self._checking = True
            GLib.timeout_add_seconds(CHECK_S, self._check_waiting)

    def _check_waiting(self) -> bool:
        self._checking = bool(self._settling)
        if self._checking:
            self._check_running()
            self._check_replaced()
        return self._checking

    def _check_replaced(self):
        # TuneD names the profile it was asked for last, however long that takes, and only signals that one.
        asked = list(self._settling)

        def finish(reply, error):
            if not error:
                self._answer([item for item in asked if item[0] != reply[0]], NEWER)
        self._call(TUNED, "active_profile", None, finish)

    def _answer(self, items, why):
        items = [item for item in items if item in self._settling]
        self._settling = [item for item in self._settling if item not in items]
        for _name, then in items:
            then(why)

    def _check_running(self):
        # TuneD 2.29 leaks udev filters, and its worker crashes after 85 to 100 switches. TuneD then
        # accepts every profile without applying it. Only an administrator can start it again.
        def finish(reply, error):
            if error or reply[0]:
                return
            self._applied = None
            self.errors["tuned"] = STOPPED
            self._changed()
            self._answer(self._settling, STOPPED)
        self._call(TUNED, "is_running", None, finish)

    def _tuned_changed(self, *args):
        name, worked, _message = args[5].unpack()
        if worked:
            return self._set_tuned(name)
        self._failed = name
        if failed := [item for item in self._settling if item[0] == name]:
            self._applied = self.tuned
            self._answer(failed, REFUSED)

    def _set_tuned(self, name):
        self.tuned = self._applied = name
        self._failed = None
        self.errors.pop("tuned", None)
        self._changed()
        self._answer([item for item in self._settling if item[0] == name], None)

    def _read_tuned(self):
        def finish(reply, error):
            self._known.add("tuned")
            if not error:
                self._set_tuned(reply[0])
                self._check_running()
        self._call(TUNED, "active_profile", None, finish)
        self._read_available()

    def _read_available(self):
        def finish(reply, error):
            self.cooling_available = not error and set(COOLING) <= set(reply[0])
            self._changed()
        self._call(TUNED, "profiles", None, finish)

    def _tuned_lost(self):
        self._known.add("tuned")
        self.cooling_available = False
        waiting = self._settling
        self._set_tuned(None)
        self._answer(waiting, LOST)

    # Power mode

    def _read_profile(self, then: Callable[[], None] = lambda: None):
        def finish(reply, error):
            if error:
                self._ppd_lost()
            else:
                self._set_holds(reply[0].get("ActiveProfileHolds"))
                self._set_profiles(reply[0])
                self._known.add("power")  # not before, because that calls _changed while the mode is still missing
                self._set_profile(reply[0]["ActiveProfile"])
            then()
        self._call(PPD, "GetAll", GLib.Variant("(s)", (PPD[2],)), finish, PROPERTIES)

    def _ppd_changed(self, *args):
        changed = args[5].unpack()[1]
        if "ActiveProfileHolds" in changed:
            self._set_holds(changed["ActiveProfileHolds"])
            self._changed()
        self._set_profiles(changed)
        if "ActiveProfile" in changed:
            self._set_profile(changed["ActiveProfile"])

    def _set_holds(self, holds):
        self.holds, self.holder = bool(holds), None
        if holds:
            # With several, Power Saver is the one in use.
            app_id = min(holds, key=lambda hold: hold.get("Profile") != "power-saver").get("ApplicationId", "")
            self.holder = ("GNOME" if app_id.startswith("org.gnome.SettingsDaemon.")
                           else app_name(app_id) or app_id or "another program")

    def _set_profiles(self, properties):
        if "Profiles" in properties:
            offered = {option.get("Profile") for option in properties["Profiles"]}
            self.profiles = [profile for profile in PROFILES if profile in offered]
            self._changed()

    def _ppd_lost(self):
        self._known.add("power")
        self._set_holds(None)
        self.profile = None
        self.errors["power"] = "The power mode service is not available"
        self._changed()

    def _set_profile(self, profile):
        self.profile = profile if profile in PROFILES else None
        self.errors.pop("power", None)
        self._changed()

    # Charge limit

    def _find_battery(self):
        def finish(reply, error):
            if error:
                return self._upower_lost()
            self.errors.pop("battery", None)
            if self._battery not in reply[0]:
                self._battery = self.charge_limit = None
            waiting = len(reply[0])
            if not waiting:
                self._known.add("battery")
            self._changed()

            def read():
                nonlocal waiting
                waiting -= 1
                if not waiting:
                    self._known.add("battery")
                    self._changed()
            for path in reply[0]:
                self._read_battery(path, read)
        self._call(UPOWER, "EnumerateDevices", None, finish)

    def _read_battery(self, path, then=lambda: None):
        def finish(reply, error):
            device = {} if error else reply[0]
            # PowerSupply is false for the battery of a mouse or headset.
            if device.get("Type") == BATTERY and device.get("PowerSupply"):
                self._battery = path
                self.charge_limit = device.get("ChargeThresholdEnabled") \
                    if device.get("ChargeThresholdSupported") else None
                end = device.get("ChargeEndThreshold", 0)
                self.charge_limit_pct = end if 1 <= end <= 99 else None
                self._changed()
            then()
        self._call((UPOWER[0], path, PROPERTIES), "GetAll", GLib.Variant("(s)", (DEVICE,)), finish)

    def _battery_removed(self, path):
        if path == self._battery:
            self._battery = self.charge_limit = None
            self._changed()
        self._find_battery()  # there may be another one, and a late answer can bring this one back

    def _upower_changed(self, *args):
        if args[2] == self._battery and {"ChargeThresholdEnabled", "ChargeEndThreshold"} & args[5].unpack()[1].keys():
            self._read_battery(self._battery)

    def _upower_lost(self):
        self._known.add("battery")
        self._battery = self.charge_limit = None
        self.errors["battery"] = "The battery service is not available"
        self._changed()

    def _call(self, service, method, args, done, interface=None, timeout=TIMEOUT_MS):
        """done(reply, error); exactly one of them is None."""
        name, path, own_interface = service

        def finish(bus, result):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error as error:
                done(None, error.message)
            else:
                done(reply, None)
        self._bus.call(name, path, interface or own_interface, method, args, None,
                       Gio.DBusCallFlags.NONE, timeout, None, finish)
