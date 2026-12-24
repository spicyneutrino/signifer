import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import Gio, GLib

from signifer.service.power import HOT, STOPPED, WARM, Power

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
<property name="ActiveProfile" type="s" access="readwrite"/>
<property name="ActiveProfileHolds" type="aa{sv}" access="read"/></interface>"""
PROPERTIES_XML = """<interface name="org.freedesktop.DBus.Properties">
<method name="GetAll"><arg type="s" direction="in"/><arg type="a{sv}" direction="out"/></method>
<method name="Set"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/></method>
</interface>"""
TUNED_XML = """<interface name="com.redhat.tuned.control">
<method name="active_profile"><arg type="s" direction="out"/></method>
<method name="is_running"><arg type="b" direction="out"/></method>
<method name="profiles"><arg type="as" direction="out"/></method>
<method name="switch_profile"><arg type="s" direction="in"/><arg type="(bs)" direction="out"/></method></interface>"""
UPOWER_XML = """<interface name="org.freedesktop.UPower">
<method name="EnumerateDevices"><arg type="ao" direction="out"/></method></interface>"""
DEVICE_XML = """<interface name="org.freedesktop.UPower.Device">
<method name="EnableChargeThreshold"><arg type="b" direction="in"/></method>
<method name="GetHistory"><arg type="s" direction="in"/><arg type="u" direction="in"/><arg type="u" direction="in"/>
<arg type="a(udu)" direction="out"/></method>
<property name="Type" type="u" access="read"/><property name="PowerSupply" type="b" access="read"/>
<property name="ChargeThresholdSupported" type="b" access="read"/>
<property name="ChargeThresholdEnabled" type="b" access="read"/>
<property name="ChargeEndThreshold" type="u" access="read"/></interface>"""


def wait_for(test: unittest.TestCase, condition, seconds=3):
    """Run the main loop until condition() is true."""
    deadline = time.monotonic() + seconds
    while not condition():
        test.assertLess(time.monotonic(), deadline, "timed out")
        GLib.MainContext.default().iteration(False)
        time.sleep(.001)


class PowerTest(unittest.TestCase):
    def setUp(self):
        address = private_bus(self)
        self.services = connect(address)
        self.power = Power(connect(address), lambda: None)

    def do(self, action, *args):
        """Run a command and return its answer: an error, or a history."""
        result = []
        action(*args, result.append)
        wait_for(self, lambda: result)
        return result[0]

    def add_ppd(self, profile):
        self.ppd = {"ActiveProfile": GLib.Variant("s", profile), "ActiveProfileHolds": GLib.Variant("aa{sv}", [])}
        serve(self.services, "/net/hadess/PowerProfiles", PPD_XML, self.ppd)
        own(self.services, "net.hadess.PowerProfiles")

    def add_upower(self, *devices, refuse=False, works=True, history=(), end=0):
        """devices are (type, power_supply, supported, enabled)."""
        self.asked = []
        self.paths = paths = [f"/device{n}" for n in range(len(devices))]
        serve(self.services, "/org/freedesktop/UPower", UPOWER_XML, {},
              lambda _name, _args, call: call.return_value(GLib.Variant("(ao)", (paths,))))
        for path, (kind, supply, supported, enabled) in zip(paths, devices):
            properties = {"Type": GLib.Variant("u", kind), "PowerSupply": GLib.Variant("b", supply),
                          "ChargeThresholdSupported": GLib.Variant("b", supported),
                          "ChargeThresholdEnabled": GLib.Variant("b", enabled),
                          "ChargeEndThreshold": GLib.Variant("u", end)}

            def handle(name, args, call, path=path, properties=properties):
                if refuse:
                    return call.return_dbus_error("org.freedesktop.UPower.GeneralError", "no")
                if name == "GetHistory":
                    self.asked.append((path, *args))
                    return call.return_value(GLib.Variant("(a(udu))", (history,)))
                if works:
                    properties["ChargeThresholdEnabled"] = GLib.Variant("b", args[0])
                call.return_value(None)
            serve(self.services, path, DEVICE_XML, properties, handle)
        own(self.services, "org.freedesktop.UPower")

    def add_tuned(self, active, profiles=("balanced", WARM, HOT), works=True):
        """Like TuneD, answers at once and signals when the settings are in place: see tuned_signal."""
        self.active, self.applied, self.running, self.on_switch = active, [], True, lambda _name: None

        def handle(name, args, call):
            match name:
                case "active_profile": call.return_value(GLib.Variant("(s)", (self.active,)))
                case "is_running": call.return_value(GLib.Variant("(b)", (self.running,)))
                case "profiles": call.return_value(GLib.Variant("(as)", (profiles,)))
                case "switch_profile":
                    if works:
                        self.active = args[0]
                        self.applied.append(args[0])
                    call.return_value(GLib.Variant("((bs))", ((works, ""),)))
                    self.on_switch(args[0])
        serve(self.services, "/Tuned", TUNED_XML, {}, handle)
        own(self.services, "com.redhat.tuned")

    def tuned_signal(self, name, worked=True):
        self.services.emit_signal(None, "/Tuned", "com.redhat.tuned.control", "profile_changed",
                                  GLib.Variant("(sbs)", (name, worked, "")))

    def settle(self, seconds=.1):
        end = time.monotonic() + seconds
        wait_for(self, lambda: time.monotonic() > end)

    def test_profile_changes_and_reads_back(self):
        self.add_ppd("balanced")
        self.power.start()
        wait_for(self, lambda: self.power.profile == "balanced")
        self.assertIsNone(self.do(self.power.set_profile, "performance"))
        wait_for(self, lambda: self.power.profile == "performance")

    def test_follows_changes_made_elsewhere(self):
        self.add_ppd("balanced")
        self.power.start()
        wait_for(self, lambda: self.power.profile == "balanced")
        self.services.emit_signal(None, "/net/hadess/PowerProfiles", "org.freedesktop.DBus.Properties",
                                  "PropertiesChanged", GLib.Variant("(sa{sv}as)", (
                                      "net.hadess.PowerProfiles", {"ActiveProfile": GLib.Variant("s", "power-saver")}, [])))
        wait_for(self, lambda: self.power.profile == "power-saver")

    def test_users_mode_is_known_while_another_is_held(self):
        with tempfile.NamedTemporaryFile("w") as base:
            base.write("performance\n")
            base.flush()
            self.power._base = Path(base.name)
            self.add_ppd("balanced")
            self.power.start()
            wait_for(self, lambda: self.power.profile == "balanced")
            self.assertIsNone(self.power.lasting_profile)
            self.assertFalse(self.power.holds)
            hold = {"Profile": GLib.Variant("s", "power-saver")}
            for holds, expected in (([hold], "performance"), ([], None)):
                self.services.emit_signal(
                    None, "/net/hadess/PowerProfiles", "org.freedesktop.DBus.Properties", "PropertiesChanged",
                    GLib.Variant("(sa{sv}as)", ("net.hadess.PowerProfiles",
                                                {"ActiveProfileHolds": GLib.Variant("aa{sv}", holds)}, [])))
                wait_for(self, lambda: self.power.lasting_profile == expected)
                self.assertEqual(self.power.holds, bool(holds))

    def test_program_that_holds_a_mode_is_named(self):
        def hold(profile, program):
            return {"Profile": GLib.Variant("s", profile), "ApplicationId": GLib.Variant("s", program)}
        gnome = hold("power-saver", "org.gnome.SettingsDaemon.Power")
        self.add_ppd("power-saver")
        self.ppd["ActiveProfileHolds"] = GLib.Variant("aa{sv}", [gnome])
        changes = []
        self.power._changed = lambda: changes.append(self.power.holder)
        self.power.start()
        wait_for(self, lambda: self.power.holder == "GNOME")
        for holds, expected in (([], None), ([hold("performance", "a-game"), gnome], "GNOME"),
                                ([hold("performance", "a-game")], "a-game"), ([hold("performance", "")], "another program")):
            self.services.emit_signal(
                None, "/net/hadess/PowerProfiles", "org.freedesktop.DBus.Properties", "PropertiesChanged",
                GLib.Variant("(sa{sv}as)", ("net.hadess.PowerProfiles",
                                            {"ActiveProfileHolds": GLib.Variant("aa{sv}", holds)}, [])))
            wait_for(self, lambda: changes[-1] == expected)  # the window hears about it

    def test_ready_once_every_service_answered_or_is_missing(self):
        self.add_tuned("balanced")
        self.add_ppd("balanced")
        self.assertFalse(self.power.ready)
        self.power.start()
        wait_for(self, lambda: self.power.ready)  # there is no UPower
        self.assertEqual((self.power.profile, self.power.tuned), ("balanced", "balanced"))

    def test_ready_never_comes_before_the_mode(self):
        self.add_tuned("balanced")
        self.ppd = {"ActiveProfile": GLib.Variant("s", "balanced"), "ActiveProfileHolds": GLib.Variant("aa{sv}", []),
                    "Profiles": GLib.Variant("aa{sv}", [{"Profile": GLib.Variant("s", "balanced")}])}
        serve(self.services, "/net/hadess/PowerProfiles", PPD_XML.replace(
            "</interface>", '<property name="Profiles" type="aa{sv}" access="read"/></interface>'), self.ppd)
        self.power.start()
        wait_for(self, lambda: self.power.ready)  # there is no mode service yet
        self.power._known.clear()
        seen = []
        self.power._changed = lambda: "power" in self.power._known and seen.append(self.power.profile)
        own(self.services, "net.hadess.PowerProfiles")
        wait_for(self, lambda: seen)
        self.assertEqual(set(seen), {"balanced"})

    def test_ready_only_after_the_battery_was_read(self):
        self.add_upower((5, False, False, False), (2, True, True, True))
        self.power.start()
        wait_for(self, lambda: self.power.ready)
        self.assertIs(self.power.charge_limit, True)

    def test_tells_when_it_is_ready(self):
        self.add_upower((2, True, True, True), (5, False, False, False))
        for paths in (["/device0"], ["/device1"], []):
            with self.subTest(paths=paths):
                power, told = Power(self.power._bus, lambda: told.append(power.ready)), []
                power._known = {"power", "tuned"}  # UPower answers last
                self.paths[:] = paths
                power._find_battery()
                wait_for(self, lambda: power.ready)
                self.assertTrue(told[-1])

    def test_ready_without_a_battery(self):
        self.add_upower()
        self.power.start()
        wait_for(self, lambda: self.power.ready)
        self.assertIsNone(self.power.charge_limit)
        self.assertNotIn("battery", self.power.errors)

    def test_power_profiles_daemon_without_tuned(self):
        """It ignores a request for the mode it has, and refuses one it does not list."""
        mode, asked = ["balanced"], []

        def handle(name, args, call):
            if name == "GetAll":
                return call.return_value(GLib.Variant("(a{sv})", ({
                    "ActiveProfile": GLib.Variant("s", mode[0]), "Profiles": GLib.Variant("aa{sv}", [
                        {"Profile": GLib.Variant("s", name)} for name in ("power-saver", "balanced")])},)))
            asked.append(args[2])
            if args[2] == "performance":
                return call.return_dbus_error("org.freedesktop.DBus.Error.Failed", "unavailable")
            mode[0] = args[2]
            call.return_value(None)
        serve(self.services, "/net/hadess/PowerProfiles", PROPERTIES_XML, {}, handle)
        own(self.services, "net.hadess.PowerProfiles")
        self.power.start()
        wait_for(self, lambda: self.power.ready)
        self.assertEqual(self.power.profiles, ["power-saver", "balanced"])
        self.assertEqual((self.power.tuned, self.power.cooling_available), (None, False))
        self.assertNotIn("tuned", self.power.errors)
        self.assertIsNone(self.do(self.power.set_profile, "balanced"))
        self.assertEqual(asked, ["power-saver", "balanced"])
        self.assertTrue(self.do(self.power.set_profile, "performance"))
        self.assertIsNone(self.do(self.power.set_profile, "power-saver"))
        self.assertEqual(self.power.profile, "power-saver")

    def test_choosing_the_current_mode_applies_it_again(self):
        self.add_tuned("throughput-performance")
        self.add_ppd("performance")
        self.power.start()
        wait_for(self, lambda: self.power.profile == "performance")
        results = []
        self.power.set_profile("performance", results.append)
        wait_for(self, lambda: self.applied)
        self.settle()
        self.assertEqual(results, [])
        self.tuned_signal("throughput-performance")
        wait_for(self, lambda: results)
        self.assertEqual((results, self.applied), ([None], ["throughput-performance"]))

    def test_tuned_profile_is_followed(self):
        self.add_tuned("balanced")
        self.power.start()
        wait_for(self, lambda: self.power.tuned == "balanced" and self.power.cooling_available)
        self.tuned_signal(WARM, worked=False)
        self.tuned_signal("powersave")
        wait_for(self, lambda: self.power.tuned != "balanced")
        self.assertEqual(self.power.tuned, "powersave")

    def test_cooling_needs_both_profiles(self):
        self.add_tuned("balanced", ("balanced", WARM))
        self.power.start()
        wait_for(self, lambda: self.power.tuned)
        self.settle()
        self.assertFalse(self.power.cooling_available)

    def test_cooling_profile_is_done_only_when_in_place(self):
        self.add_tuned("balanced")
        self.power.start()
        wait_for(self, lambda: self.power.tuned)
        results = []
        self.power.set_tuned(WARM, results.append)
        wait_for(self, lambda: self.applied)
        self.settle()
        self.assertEqual((results, self.power.tuned), ([], "balanced"))
        self.tuned_signal(WARM)
        wait_for(self, lambda: results)
        self.assertEqual((results, self.power.tuned), ([None], WARM))

    def test_refused_cooling_profile(self):
        self.add_tuned("balanced", works=False)
        self.power.start()
        wait_for(self, lambda: self.power.tuned)
        self.assertTrue(self.do(self.power.set_tuned, WARM))
        self.assertEqual(self.power.tuned, "balanced")

    def test_choosing_the_mode_that_is_held_ends_the_hold(self):
        self.add_ppd("power-saver")
        self.ppd["ActiveProfileHolds"] = GLib.Variant("aa{sv}", [{"Profile": GLib.Variant("s", "power-saver")}])
        self.add_tuned("powersave")
        self.power.start()
        wait_for(self, lambda: self.power.holds and self.power.tuned)
        before, self.on_switch = self.ppd["ActiveProfile"], self.tuned_signal
        self.assertIsNone(self.do(self.power.set_profile, "power-saver"))
        self.assertIsNot(self.ppd["ActiveProfile"], before)  # asked for again, which ends the hold
        self.assertEqual(self.applied, ["powersave"])  # and applied again, which ends Max Power

    def test_mode_is_restored_even_if_ppd_still_names_it(self):
        self.add_ppd("performance")
        self.add_tuned(WARM)
        self.power.start()
        wait_for(self, lambda: self.power.tuned == WARM and self.power.profile == "performance")
        self.active = "throughput-performance"  # what PPD would do
        results = []
        self.power.set_profile("performance", results.append)
        self.settle()
        self.assertEqual((results, self.applied), ([], []))
        self.tuned_signal("throughput-performance")
        wait_for(self, lambda: results)
        self.assertEqual(results, [None])

    def test_ppd_giving_up_is_not_a_failure_if_tuned_carries_on(self):
        self.add_tuned(WARM)
        mode, results = ["unknown"], []

        def handle(name, args, call):
            if name == "GetAll":
                return call.return_value(GLib.Variant("(a{sv})", ({"ActiveProfile": GLib.Variant("s", mode[0])},)))
            self.active = "balanced"
            call.return_dbus_error("org.freedesktop.DBus.Error.NoReply", "timed out")
        serve(self.services, "/net/hadess/PowerProfiles", PROPERTIES_XML, {}, handle)
        own(self.services, "net.hadess.PowerProfiles")
        self.power.start()
        wait_for(self, lambda: self.power.tuned == WARM and "power" not in self.power.errors)
        self.power.set_profile("balanced", results.append)
        self.settle()
        self.assertEqual(results, [])
        mode[0] = "balanced"
        self.tuned_signal("balanced")
        wait_for(self, lambda: results)
        self.assertEqual((results, self.power.profile), ([None], "balanced"))

    def test_tuned_stopping_ends_a_wait(self):
        self.add_tuned("balanced")
        self.power.start()
        wait_for(self, lambda: self.power.tuned)
        results = []
        self.power.set_tuned(WARM, results.append)
        wait_for(self, lambda: self.applied)
        self.settle()
        self.services.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ReleaseName",
                                GLib.Variant("(s)", ("com.redhat.tuned",)), None, Gio.DBusCallFlags.NONE, 1000, None)
        wait_for(self, lambda: results)
        self.assertIn("stopped", results[0])
        self.assertIsNone(self.power.tuned)
        self.assertFalse(self.power.cooling_available)

    def test_replaced_or_failed_switch_ends_a_wait_and_a_slow_one_does_not(self):
        self.add_ppd("balanced")
        self.add_tuned("balanced")
        with mock.patch("signifer.service.power.CHECK_S", 1):
            self.power.start()
            wait_for(self, lambda: self.power.tuned and self.power.profile)
            results = []
            self.power.set_tuned(WARM, results.append)
            wait_for(self, lambda: self.applied)
            self.tuned_signal("powersave")  # asked for earlier, by another program
            self.settle(2.5)
            self.assertEqual(results, [])
            self.active = "balanced"  # another program was the last to ask
            wait_for(self, lambda: results)
            self.assertIn("meanwhile", results.pop())

            self.active = "throughput-performance"
            self.power.set_profile("performance", results.append)
            self.settle()
            self.tuned_signal("balanced")
            self.settle()
            self.ppd["ActiveProfile"] = GLib.Variant("s", "balanced")
            self.active = "balanced"
            wait_for(self, lambda: results)
            self.assertIn("meanwhile", results.pop())

            self.power.set_tuned(HOT, results.append)
            wait_for(self, lambda: self.active == HOT)
            self.settle()
            self.tuned_signal(HOT, worked=False)
            wait_for(self, lambda: results)
            self.assertIn("could not be changed", results[0])

    def test_crashed_tuned_is_reported_and_not_waited_for(self):
        self.add_ppd("balanced")
        self.add_tuned("balanced")
        self.power.start()
        wait_for(self, lambda: self.power.ready or self.power.cooling_available and self.power.profile)
        self.assertNotIn("tuned", self.power.errors)
        self.running = False  # TuneD still answers, and names the new profile, but never applies it
        result = []
        self.power.set_tuned(HOT, result.append)
        wait_for(self, lambda: result, seconds=6)
        self.assertEqual(result, [STOPPED])
        self.assertEqual(self.power.errors["tuned"], STOPPED)
        self.assertEqual(self.power.tuned, "balanced")

        self.active, result = "balanced", []
        self.power.set_profile("performance", result.append)
        wait_for(self, lambda: result, seconds=6)
        self.assertEqual(result, [STOPPED])

        self.tuned_signal("balanced")
        wait_for(self, lambda: "tuned" not in self.power.errors)

    def test_crash_after_a_change_made_elsewhere_is_reported(self):
        self.add_tuned("balanced")
        with mock.patch("signifer.service.power.WATCH_S", 1):
            self.power.start()
        wait_for(self, lambda: self.power.cooling_available)
        self.settle()
        self.assertNotIn("tuned", self.power.errors)
        self.running = False
        wait_for(self, lambda: self.power.errors.get("tuned") == STOPPED)

    def test_tuned_that_crashed_earlier_is_reported_at_start(self):
        self.add_tuned("balanced")
        self.running = False
        self.power.start()
        wait_for(self, lambda: self.power.errors.get("tuned") == STOPPED)

    def test_another_tuned_profile_is_not_an_error(self):
        self.add_ppd("unknown")
        self.power.start()
        wait_for(self, lambda: "power" not in self.power.errors)
        self.assertIsNone(self.power.profile)

    def test_charge_limit_uses_the_laptop_battery(self):
        self.add_upower((1, True, False, False), (2, False, True, True), (2, True, True, False))
        self.power.start()
        wait_for(self, lambda: self.power.charge_limit is False)
        self.assertIsNone(self.do(self.power.set_charge_limit, True))
        wait_for(self, lambda: self.power.charge_limit is True)

    def test_where_the_charge_limit_is(self):
        for end, known in ((60, 60), (0, None), (100, None), (2**32 - 1, None)):
            with self.subTest(end):
                self.setUp()
                self.add_upower((2, True, True, True), end=end)
                self.power.start()
                wait_for(self, lambda: self.power.charge_limit)
                self.assertEqual(self.power.charge_limit_pct, known)

    def test_switch_that_fails_or_is_replaced_at_once_is_noticed(self):
        self.add_tuned("balanced")
        with mock.patch("signifer.service.power.CHECK_S", 1):
            self.power.start()
            wait_for(self, lambda: self.power.tuned)
            self.on_switch = lambda name: self.tuned_signal(name, worked=False)
            self.assertIn("could not be changed", self.do(self.power.set_tuned, WARM))

            def replaced(_name):
                self.active = "balanced"
                self.tuned_signal("balanced")
            self.on_switch = replaced
            self.assertIn("meanwhile", self.do(self.power.set_tuned, WARM))

    def test_mode_that_fails_or_is_replaced_at_once_is_noticed(self):
        self.add_tuned("balanced")
        mode, worked = ["balanced"], False

        def handle(name, args, call):
            if name == "GetAll":
                return call.return_value(GLib.Variant("(a{sv})", ({"ActiveProfile": GLib.Variant("s", mode[0])},)))
            self.active = "powersave" if worked else "throughput-performance"
            mode[0] = "power-saver" if worked else "performance"
            call.return_value(None)
            self.tuned_signal(self.active, worked)
        serve(self.services, "/net/hadess/PowerProfiles", PROPERTIES_XML, {}, handle)
        own(self.services, "net.hadess.PowerProfiles")
        self.power.start()
        wait_for(self, lambda: self.power.tuned and self.power.profile)
        self.assertIn("could not be changed", self.do(self.power.set_profile, "performance"))
        mode[0], worked = "balanced", True
        self.power.profile = "balanced"
        self.assertIn("meanwhile", self.do(self.power.set_profile, "performance"))

    def test_unplugging_during_a_switch_is_not_another_choice(self):
        """tuned-ppd then uses balanced-battery for Balanced, by itself."""
        self.add_ppd("performance")
        self.add_tuned("throughput-performance")
        with mock.patch("signifer.service.power.CHECK_S", 1):
            self.power.start()
            wait_for(self, lambda: self.power.tuned and self.power.profile)
            for again in (False, True):
                with self.subTest(again=again):
                    results = []
                    self.active = "balanced"
                    self.power.set_profile("balanced", results.append)
                    self.settle()
                    self.active = "balanced-battery"
                    self.settle(1.5)
                    self.assertEqual(results, [])
                    self.tuned_signal("balanced-battery")
                    wait_for(self, lambda: results)
                    self.assertEqual((results, self.power.profile), ([None], "balanced"))

    def upower_signal(self, name, path):
        self.services.emit_signal(None, "/org/freedesktop/UPower", "org.freedesktop.UPower", name,
                                  GLib.Variant("(o)", (path,)))

    def test_battery_that_comes_late_and_goes(self):
        self.add_upower((2, True, True, True))
        found, self.paths[:] = list(self.paths), []
        self.power.start()
        wait_for(self, lambda: self.power.ready)
        self.assertIsNone(self.power.charge_limit)
        self.paths[:] = found
        self.upower_signal("DeviceAdded", found[0])
        wait_for(self, lambda: self.power.charge_limit)
        self.assertIsNone(self.do(self.power.set_charge_limit, False))
        self.assertIs(self.power.charge_limit, False)  # already read back
        self.paths.clear()
        self.upower_signal("DeviceRemoved", found[0])
        wait_for(self, lambda: self.power.charge_limit is None)
        self.assertTrue(self.do(self.power.set_charge_limit, True))

    def test_removed_battery_does_not_come_back_with_a_late_answer(self):
        self.add_upower((2, True, True, True))
        self.power.start()
        wait_for(self, lambda: self.power.charge_limit)
        path = self.paths.pop()
        self.power._read_battery(path, lambda: None)  # answered after the signal
        self.upower_signal("DeviceRemoved", path)
        self.settle()
        self.assertIsNone(self.power.charge_limit)

    def test_charge_limit_that_did_not_change_is_an_error(self):
        self.add_upower((2, True, True, False), works=False)
        self.power.start()
        wait_for(self, lambda: self.power.charge_limit is False)
        self.assertIn("could not be changed", self.do(self.power.set_charge_limit, True))

    def test_unsupported_battery(self):
        self.add_upower((1, True, False, False), (2, True, False, True))
        self.power.start()
        self.assertTrue(self.do(self.power.set_charge_limit, True))
        self.assertIsNone(self.power.charge_limit)

    def test_refused_charge_limit(self):
        self.add_upower((2, True, True, False), refuse=True)
        self.power.start()
        wait_for(self, lambda: self.power.charge_limit is False)
        self.assertTrue(self.do(self.power.set_charge_limit, True))
        self.assertIs(self.power.charge_limit, False)

    def test_history_is_oldest_first_without_unknown_points(self):
        self.add_upower((2, False, False, False), (2, True, True, True),
                        history=[(1798006931, 51.0, 1), (1798006800, 0.0, 0), (1798006700, 0.0, 2),
                                 (1798006600, 49.5, 2)])
        self.power.start()
        wait_for(self, lambda: self.power.charge_limit)
        self.assertEqual(self.do(self.power.get_history, "rate"),
                         [[1798006600, 49.5], [1798006700, 0.0], [1798006931, 51.0]])
        self.assertEqual(self.asked, [("/device1", "rate", 86400, 300)])

    def test_history_is_empty_when_not_available(self):
        self.assertEqual(self.do(self.power.get_history, "charge"), [])
        self.add_upower((2, True, True, True), refuse=True)
        self.power.start()
        wait_for(self, lambda: self.power.charge_limit)
        self.assertEqual(self.do(self.power.get_history, "charge"), [])

    def test_missing_services_are_reported(self):
        self.power.start()
        wait_for(self, lambda: set(self.power.errors) == {"power", "battery"})
        self.assertTrue(self.do(self.power.set_profile, "balanced"))

    def test_slow_service_does_not_block(self):
        serve(self.services, "/net/hadess/PowerProfiles", PPD_XML, {"ActiveProfile": GLib.Variant("s", "balanced")})
        serve(self.services, "/Tuned", TUNED_XML, {}, lambda *_: None)  # never answers
        own(self.services, "com.redhat.tuned")
        own(self.services, "net.hadess.PowerProfiles")
        self.power.start()
        wait_for(self, lambda: self.power.profile == "balanced")
        started = time.monotonic()
        self.power.set_profile("balanced", lambda _: None)
        self.assertLess(time.monotonic() - started, .1)


if __name__ == "__main__":
    unittest.main()
