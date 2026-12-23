import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from gi.repository import Gio, GLib

from legion_controls.model import HardwareError
from legion_controls.service.power import Power

# No service folders, so the private bus can never start a real desktop service.
BUS_CONFIG = """<busconfig><type>session</type><listen>unix:tmpdir={}</listen>
<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/><allow own="*"/></policy>
</busconfig>"""


def private_bus(test: unittest.TestCase) -> str:
    """Start a message bus for one test and return its address."""
    if not shutil.which("dbus-daemon"):
        test.skipTest("dbus-daemon is not installed")
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    config = Path(folder.name, "bus.conf")
    config.write_text(BUS_CONFIG.format(folder.name))
    daemon = subprocess.Popen(["dbus-daemon", f"--config-file={config}", "--nofork", "--print-address"],
                              stdout=subprocess.PIPE, text=True)
    test.addCleanup(daemon.stdout.close)
    test.addCleanup(daemon.wait)
    test.addCleanup(daemon.terminate)
    return daemon.stdout.readline().strip()


def connect(address: str) -> Gio.DBusConnection:
    flags = Gio.DBusConnectionFlags
    return Gio.DBusConnection.new_for_address_sync(
        address, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)


def own(bus: Gio.DBusConnection, name: str) -> None:
    bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                  GLib.Variant("(su)", (name, 4)), None, Gio.DBusCallFlags.NONE, 1000, None)


def serve(bus: Gio.DBusConnection, path: str, xml: str, properties: dict, method=None) -> None:
    """Export one interface whose properties are the Variants in `properties`."""
    def set_property(_bus, _sender, _path, _interface, name, value):
        properties[name] = value
        return True
    bus.register_object(path, Gio.DBusNodeInfo.new_for_xml(f"<node>{xml}</node>").interfaces[0],
                        lambda *a: method(a[4], a[5].unpack(), a[6]), lambda *a: properties[a[4]], set_property)


PPD_XML = """<interface name="net.hadess.PowerProfiles">
<property name="ActiveProfile" type="s" access="readwrite"/></interface>"""
TUNED_XML = """<interface name="com.redhat.tuned.control">
<method name="active_profile"><arg type="s" direction="out"/></method>
<method name="switch_profile"><arg type="s" direction="in"/><arg type="(bs)" direction="out"/></method></interface>"""
UPOWER_XML = """<interface name="org.freedesktop.UPower">
<method name="EnumerateDevices"><arg type="ao" direction="out"/></method></interface>"""
DEVICE_XML = """<interface name="org.freedesktop.UPower.Device">
<method name="EnableChargeThreshold"><arg type="b" direction="in"/></method>
<property name="Type" type="u" access="read"/><property name="PowerSupply" type="b" access="read"/>
<property name="ChargeThresholdSupported" type="b" access="read"/>
<property name="ChargeThresholdEnabled" type="b" access="read"/></interface>"""


class PowerTest(unittest.TestCase):
    def setUp(self):
        address = private_bus(self)
        self.services = connect(address)
        self.power = Power(connect(address))
        # Power blocks while it waits, so the fake services answer from another thread.
        loop = GLib.MainLoop()
        thread = threading.Thread(target=loop.run)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(GLib.idle_add, loop.quit)

    def add_ppd(self, profile):
        serve(self.services, "/net/hadess/PowerProfiles", PPD_XML, {"ActiveProfile": GLib.Variant("s", profile)})
        own(self.services, "net.hadess.PowerProfiles")

    def add_upower(self, *devices, refuse=False):
        """devices are (type, power_supply, supported, enabled)."""
        paths = [f"/device{n}" for n in range(len(devices))]
        serve(self.services, "/org/freedesktop/UPower", UPOWER_XML, {},
              lambda _name, _args, call: call.return_value(GLib.Variant("(ao)", (paths,))))
        for path, (kind, supply, supported, enabled) in zip(paths, devices):
            properties = {"Type": GLib.Variant("u", kind), "PowerSupply": GLib.Variant("b", supply),
                          "ChargeThresholdSupported": GLib.Variant("b", supported),
                          "ChargeThresholdEnabled": GLib.Variant("b", enabled)}

            def enable(_name, args, call, properties=properties):
                if refuse:
                    return call.return_dbus_error("org.freedesktop.UPower.GeneralError", "no")
                properties["ChargeThresholdEnabled"] = GLib.Variant("b", args[0])
                call.return_value(None)
            serve(self.services, path, DEVICE_XML, properties, enable)
        own(self.services, "org.freedesktop.UPower")

    def test_profile_changes_and_reads_back(self):
        self.add_ppd("balanced")
        self.assertEqual(self.power.profile(), "balanced")
        self.power.set_profile("performance")
        self.assertEqual(self.power.profile(), "performance")

    def test_choosing_the_current_mode_applies_it_again(self):
        applied = []

        def tuned(name, args, call):
            if name == "switch_profile":
                applied.append(args[0])
                return call.return_value(GLib.Variant("((bs))", ((True, "OK"),)))
            call.return_value(GLib.Variant("(s)", ("throughput-performance",)))
        serve(self.services, "/Tuned", TUNED_XML, {}, tuned)
        own(self.services, "com.redhat.tuned")
        self.add_ppd("performance")
        self.power.set_profile("performance")
        self.assertEqual(applied, ["throughput-performance"])

    def test_unknown_profile_is_none(self):
        self.add_ppd("unknown")
        self.assertIsNone(self.power.profile())

    def test_charge_limit_uses_the_laptop_battery(self):
        self.add_upower((1, True, False, False), (2, False, True, True), (2, True, True, False))
        self.assertIs(self.power.charge_limit(), False)
        self.power.set_charge_limit(True)
        self.assertIs(self.power.charge_limit(), True)

    def test_unsupported_or_missing_battery(self):
        self.add_upower((1, True, False, False), (2, True, False, True))
        self.assertIsNone(self.power.charge_limit())
        with self.assertRaises(HardwareError):
            self.power.set_charge_limit(True)

    def test_refused_charge_limit(self):
        self.add_upower((2, True, True, False), refuse=True)
        with self.assertRaises(HardwareError):
            self.power.set_charge_limit(True)

    def test_missing_services(self):
        for action in (self.power.profile, lambda: self.power.set_profile("balanced"),
                       self.power.charge_limit, lambda: self.power.set_charge_limit(True)):
            with self.assertRaises(HardwareError):
                action()

    def test_hung_service_gives_up(self):
        serve(self.services, "/org/freedesktop/UPower", UPOWER_XML, {}, lambda *_: None)
        own(self.services, "org.freedesktop.UPower")
        started = time.monotonic()
        with self.assertRaises(HardwareError):
            self.power.charge_limit()
        self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main()
