"""Power modes (PPD, provided by TuneD) and the battery charge limit (UPower)."""
from gi.repository import Gio, GLib

from ..model import PROFILES, HardwareError

PPD = ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles")
TUNED = ("com.redhat.tuned", "/Tuned", "com.redhat.tuned.control")
UPOWER = "org.freedesktop.UPower"
DEVICE = UPOWER + ".Device"
PROPERTIES = "org.freedesktop.DBus.Properties"
BATTERY = 2  # UPower device type
TIMEOUT_MS = 3000


class Power:
    def __init__(self, system_bus: Gio.DBusConnection):
        self._bus = system_bus

    def profile(self) -> str | None:
        profile, = self._call("The power mode could not be read", *PPD, PROPERTIES, "Get",
                              GLib.Variant("(ss)", (PPD[0], "ActiveProfile")))
        return profile if profile in PROFILES else None

    def set_profile(self, profile: str) -> None:
        if profile == self.profile():
            return self._apply_again()
        self._call("The power mode could not be changed", *PPD, PROPERTIES, "Set",
                   GLib.Variant("(ssv)", (PPD[0], "ActiveProfile", GLib.Variant("s", profile))))

    def _apply_again(self) -> None:
        # PPD ignores a request for the mode it already has, even when the firmware has drifted from it.
        error = "The power mode could not be applied again"
        active, = self._call(error, *TUNED, "active_profile", None)
        (done, _message), = self._call(error, *TUNED, "switch_profile", GLib.Variant("(s)", (active,)))
        if not done:
            raise HardwareError(error)

    def charge_limit(self) -> bool | None:
        _, battery = self._battery()
        return battery.get("ChargeThresholdEnabled") if battery.get("ChargeThresholdSupported") else None

    def set_charge_limit(self, enabled: bool) -> None:
        path, battery = self._battery()
        if not battery.get("ChargeThresholdSupported"):
            raise HardwareError("This battery does not support a charge limit")
        self._call("The charge limit could not be changed", UPOWER, path, DEVICE,
                   "EnableChargeThreshold", GLib.Variant("(b)", (enabled,)))

    def _battery(self) -> tuple[str, dict]:
        """The laptop battery's path and properties, or ("", {}) without one."""
        error = "The battery service could not be reached"
        paths, = self._call(error, UPOWER, "/org/freedesktop/UPower", UPOWER, "EnumerateDevices", None)
        for path in paths:
            device, = self._call(error, UPOWER, path, PROPERTIES, "GetAll", GLib.Variant("(s)", (DEVICE,)))
            # PowerSupply is false for the battery of a mouse or headset.
            if device.get("Type") == BATTERY and device.get("PowerSupply"):
                return path, device
        return "", {}

    def _call(self, error_message, name, path, interface, method, args) -> tuple:
        try:
            return self._bus.call_sync(name, path, interface, method, args, None,
                                       Gio.DBusCallFlags.NONE, TIMEOUT_MS, None).unpack()
        except GLib.Error as error:
            raise HardwareError(error_message) from error
