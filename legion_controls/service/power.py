"""Power modes (PPD, provided by TuneD) and the battery charge limit (UPower).

Nothing here blocks: TuneD can take seconds, or minutes during a system update."""
from collections.abc import Callable

from gi.repository import Gio, GLib

from ..model import PROFILES

PPD = ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles", "net.hadess.PowerProfiles")
TUNED = ("com.redhat.tuned", "/Tuned", "com.redhat.tuned.control")
UPOWER = ("org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower")
DEVICE = "org.freedesktop.UPower.Device"
PROPERTIES = "org.freedesktop.DBus.Properties"
BATTERY = 2  # UPower device type
TIMEOUT_MS = 30_000

Done = Callable[[str | None], None]  # receives an error message, or None on success


class Power:
    """Holds the latest known values. `profile` is None when another TuneD profile is active."""

    def __init__(self, system_bus: Gio.DBusConnection, changed: Callable[[], None]):
        self._bus, self._changed = system_bus, changed
        self._battery: str | None = None  # UPower's path for the laptop battery
        self.profile: str | None = None
        self.charge_limit: bool | None = None
        self.errors: dict[str, str] = {}

    def start(self) -> None:
        for service, path, handler in ((PPD, PPD[1], self._ppd_changed), (UPOWER, None, self._upower_changed)):
            self._bus.signal_subscribe(service[0], PROPERTIES, "PropertiesChanged", path, None,
                                       Gio.DBusSignalFlags.NONE, handler)
        # Read now, and again whenever a service restarts.
        for service, read, lost in ((PPD, self._read_profile, self._ppd_lost),
                                    (UPOWER, self._find_battery, self._upower_lost)):
            Gio.bus_watch_name_on_connection(self._bus, service[0], Gio.BusNameWatcherFlags.AUTO_START,
                                             lambda *_, read=read: read(), lambda *_, lost=lost: lost())

    def set_profile(self, profile: str, done: Done) -> None:
        if profile == self.profile:
            return self._apply_again(done)

        def finish(_reply, error):
            if not error:
                self._read_profile()
            done(error and "The power mode could not be changed")
        self._call(PPD, "Set", GLib.Variant("(ssv)", (PPD[2], "ActiveProfile", GLib.Variant("s", profile))),
                   finish, PROPERTIES)

    def set_charge_limit(self, enabled: bool, done: Done) -> None:
        if self.charge_limit is None:
            return done("This battery does not support a charge limit")

        def finish(_reply, error):
            if not error:
                self._read_battery(self._battery)
            done(error and "The charge limit could not be changed")
        self._call((UPOWER[0], self._battery, DEVICE), "EnableChargeThreshold",
                   GLib.Variant("(b)", (enabled,)), finish)

    def _apply_again(self, done: Done) -> None:
        # PPD ignores a request for the mode it already has, even when the firmware has drifted from it.
        def finish(reply, error):
            done("The power mode could not be applied again" if error or not reply[0][0] else None)

        def switch(reply, error):
            if error:
                return finish(None, error)
            self._call(TUNED, "switch_profile", GLib.Variant("(s)", reply), finish)
        self._call(TUNED, "active_profile", None, switch)

    # Power mode

    def _read_profile(self):
        def finish(reply, error):
            if error:
                self._ppd_lost()
            else:
                self._set_profile(reply[0])
        self._call(PPD, "Get", GLib.Variant("(ss)", (PPD[2], "ActiveProfile")), finish, PROPERTIES)

    def _ppd_changed(self, *args):
        changed = args[5].unpack()[1]
        if "ActiveProfile" in changed:
            self._set_profile(changed["ActiveProfile"])

    def _ppd_lost(self):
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
            for path in reply[0]:
                self._read_battery(path)
        self._call(UPOWER, "EnumerateDevices", None, finish)

    def _read_battery(self, path):
        def finish(reply, error):
            device = {} if error else reply[0]
            # PowerSupply is false for the battery of a mouse or headset.
            if device.get("Type") == BATTERY and device.get("PowerSupply"):
                self._battery = path
                self.charge_limit = device.get("ChargeThresholdEnabled") \
                    if device.get("ChargeThresholdSupported") else None
                self._changed()
        self._call((UPOWER[0], path, PROPERTIES), "GetAll", GLib.Variant("(s)", (DEVICE,)), finish)

    def _upower_changed(self, *args):
        if args[2] == self._battery and "ChargeThresholdEnabled" in args[5].unpack()[1]:
            self._read_battery(self._battery)

    def _upower_lost(self):
        self._battery = self.charge_limit = None
        self.errors["battery"] = "The battery service is not available"
        self._changed()

    def _call(self, service, method, args, done, interface=None):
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
                       Gio.DBusCallFlags.NONE, TIMEOUT_MS, None, finish)
