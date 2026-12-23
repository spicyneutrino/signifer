import unittest

from gi.repository import GLib

from legion_controls.service.display import Display

from .test_power import connect, own, private_bus, serve, wait_for

MUTTER, PATH = "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig"
STATE = "(ua((ssss)a(siiddada{sv})a{sv})a(iiduba(ssss)a{sv})a{sv})"
XML = f"""<interface name="{MUTTER}">
<method name="GetCurrentState"><arg type="u" direction="out"/>
<arg type="a((ssss)a(siiddada{{sv}})a{{sv}})" direction="out"/>
<arg type="a(iiduba(ssss)a{{sv}})" direction="out"/><arg type="a{{sv}}" direction="out"/></method>
<method name="ApplyMonitorsConfig"><arg type="u" direction="in"/><arg type="u" direction="in"/>
<arg type="a(iiduba(ssa{{sv}}))" direction="in"/><arg type="a{{sv}}" direction="in"/></method></interface>"""
LAPTOP, TV = ("eDP-1", "CSO", "0x161d", "1"), ("HDMI-1", "TV", "Big", "2")
LAPTOP_MODES = [(f"{width}x1600@{rate:.3f}{vrr}", width, 1600, rate, vrr) for width in (2560, 1920)
                for rate in (165.019, 60.008, 59.987, 59.972) for vrr in ("", "+vrr")]
FAST, SLOW = "2560x1600@165.019", "2560x1600@60.008"


class Mutter:
    """Behaves like the real one: refuses an old serial and resets properties that are left out."""

    def __init__(self, bus, current=FAST):
        self.bus, self.serial, self.refuse = bus, 7, False
        self.current = {"eDP-1": current, "HDMI-1": "tv60"}
        self.layout = [(0, 0, 1.25, 0, True, [LAPTOP], {})]
        self.kept = {"eDP-1": {"color-mode": GLib.Variant("u", 1), "rgb-range": GLib.Variant("u", 2)}, "HDMI-1": {}}
        self.leased = False
        self.applied = []
        self.before_apply = lambda: None
        serve(bus, PATH, XML, {}, self.call)
        own(bus, MUTTER)

    def monitor(self, spec, modes, builtin):
        def properties(mode):
            found = {"is-current": GLib.Variant("b", True)} if self.current[spec[0]] == mode[0] else {}
            return found | ({"refresh-rate-mode": GLib.Variant("s", "variable")} if mode[4] else {})
        return (spec, [(*mode[:4], 1.0, [1.0, 1.25], properties(mode)) for mode in modes],
                {"is-builtin": GLib.Variant("b", builtin), **self.kept[spec[0]]})

    def call(self, name, args, call):
        if name == "GetCurrentState":
            tv = self.monitor(TV, [("tv60", 3840, 2160, 60.0, ""), ("tv30", 3840, 2160, 30.0, "")], False)
            if self.leased:
                tv[2]["is-for-lease"] = GLib.Variant("b", True)
            return call.return_value(GLib.Variant(STATE, (
                self.serial, [tv, self.monitor(LAPTOP, LAPTOP_MODES, True)], self.layout,
                {"layout-mode": GLib.Variant("u", 1), "supports-changing-layout-mode": GLib.Variant("b", True)})))
        self.before_apply()
        self.applied.append(args)
        if self.refuse or args[0] != self.serial:
            return call.return_dbus_error("org.freedesktop.DBus.Error.AccessDenied", "no")
        for *_, screens in args[2]:
            for connector, mode, _ in screens:
                self.current[connector] = mode
        self.changed()
        call.return_value(None)

    def changed(self):
        self.serial += 1
        self.bus.emit_signal(None, PATH, MUTTER, "MonitorsChanged", None)


class DisplayTest(unittest.TestCase):
    def setUp(self):
        self.address = private_bus(self)
        self.changes = []
        self.display = Display(connect(self.address), lambda: self.changes.append(self.display.refresh_hz))

    def start(self, **options):
        self.mutter = Mutter(connect(self.address), **options)
        self.display.start()
        wait_for(self, lambda: self.changes)

    def set(self, hz):
        result = []
        self.display.set_refresh(hz, result.append)
        wait_for(self, lambda: result)
        return result[0]

    def test_changes_the_rate_and_nothing_else(self):
        self.start()
        self.assertEqual((self.display.refresh_hz, self.display.rates), (165, [60, 165]))
        self.assertIsNone(self.set(60))
        self.assertEqual(self.mutter.applied, [(7, 1, [
            (0, 0, 1.25, 0, True, [("eDP-1", SLOW, {"color-mode": 1, "rgb-range": 2})])], {"layout-mode": 1})])
        self.assertEqual(self.display.refresh_hz, 60)
        self.assertEqual(self.changes, [165, 60])

    def test_keeps_variable_refresh(self):
        self.start(current=FAST + "+vrr")
        self.assertIsNone(self.set(60))
        self.assertEqual(self.mutter.current["eDP-1"], SLOW + "+vrr")

    def test_leaves_a_rotated_second_screen_alone(self):
        self.start()
        self.mutter.layout = [(0, 0, 2.0, 1, True, [TV], {}), (1080, 40, 1.25, 0, False, [LAPTOP], {})]
        self.mutter.kept["HDMI-1"] = {"is-underscanning": GLib.Variant("b", True)}
        self.assertIsNone(self.set(60))
        self.assertEqual(self.mutter.applied[0][2], [
            (0, 0, 2.0, 1, True, [("HDMI-1", "tv60", {"underscanning": True})]),
            (1080, 40, 1.25, 0, False, [("eDP-1", SLOW, {"color-mode": 1, "rgb-range": 2})])])

    def test_keeps_mirroring(self):
        self.start()
        self.mutter.layout = [(0, 0, 1.0, 0, True, [LAPTOP, TV], {})]
        self.assertIsNone(self.set(60))
        self.assertEqual([[screen[:2] for screen in place[5]] for place in self.mutter.applied[0][2]],
                         [[("eDP-1", SLOW), ("HDMI-1", "tv60")]])

    def test_keeps_a_headset_on_lease(self):
        self.start()
        self.mutter.leased, self.mutter.current["HDMI-1"] = True, None
        self.assertIsNone(self.set(60))
        self.assertEqual(self.mutter.applied[0][3], {"layout-mode": 1, "monitors-for-lease": [TV]})

    def test_tries_again_once_when_the_screens_changed_meanwhile(self):
        self.start()

        def change_once():
            self.mutter.before_apply = lambda: None
            self.mutter.changed()
        self.mutter.before_apply = change_once
        self.assertIsNone(self.set(60))
        self.assertEqual([args[0] for args in self.mutter.applied], [7, 8])
        self.mutter.applied.clear()
        self.mutter.before_apply = self.mutter.changed
        self.assertEqual(self.set(165), "The refresh rate could not be changed")
        self.assertEqual(len(self.mutter.applied), 2)

    def test_refused(self):
        self.start()
        self.mutter.refuse = True
        self.assertEqual(self.set(60), "The refresh rate could not be changed")
        self.assertEqual((len(self.mutter.applied), self.display.refresh_hz), (1, 165))

    def test_the_latest_of_quick_requests_wins(self):
        self.start()
        results = []
        for hz in (60, 165):
            self.display.set_refresh(hz, lambda error, hz=hz: results.append((hz, error)))
        wait_for(self, lambda: len(results) == 2)
        self.assertEqual(results, [(60, None), (165, None)])
        self.assertEqual((self.mutter.current["eDP-1"], self.display.refresh_hz), (FAST, 165))

    def test_a_rate_the_screen_lacks_or_already_has_changes_nothing(self):
        self.start()
        self.assertEqual(self.set(120), "The built-in screen does not offer 120 Hz")
        self.assertIsNone(self.set(165))
        self.assertEqual(self.mutter.applied, [])

    def test_lid_closed_and_opened(self):
        self.start()
        self.mutter.current["eDP-1"], self.mutter.layout = None, [(0, 0, 1.0, 0, True, [TV], {})]
        self.mutter.changed()
        wait_for(self, lambda: self.display.refresh_hz is None)
        self.assertEqual(self.display.rates, [])
        self.assertEqual(self.set(60), "The built-in screen is off")
        self.mutter.current["eDP-1"] = SLOW
        self.mutter.changed()
        wait_for(self, lambda: self.display.refresh_hz == 60)

    def test_without_mutter_nothing_is_offered_or_logged(self):
        with self.assertNoLogs():
            self.display.start()
            end = GLib.get_monotonic_time() + 200_000
            wait_for(self, lambda: GLib.get_monotonic_time() > end)
        self.assertEqual((self.display.refresh_hz, self.display.rates, self.changes), (None, [], []))

    def test_mutter_starts_late_and_restarts(self):
        self.display.start()
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.set(60), "The screen settings are not available")
        self.assertIsNone(self.display.refresh_hz)
        services = connect(self.address)
        Mutter(services)
        wait_for(self, lambda: self.display.refresh_hz == 165)
        services.close_sync()
        wait_for(self, lambda: self.display.refresh_hz is None)
        Mutter(connect(self.address), current=SLOW)
        wait_for(self, lambda: self.display.refresh_hz == 60)


if __name__ == "__main__":
    unittest.main()
