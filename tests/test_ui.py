"""The window against a simulated service, on a private D-Bus and an invisible display.

Run normally, this file starts itself again inside that private session."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

INSIDE = "LEGION_CONTROLS_TEST_SESSION"
ROOT = Path(__file__).parent.parent
# No service folders, so nothing from the desktop gets started on the private bus.
BUS_CONFIG = """<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/><allow own="*"/></policy>
</busconfig>"""


@unittest.skipIf(os.environ.get(INSIDE), "already inside the private session")
class PrivateSession(unittest.TestCase):
    def test_window_in_private_session(self):
        for tool in ("dbus-run-session", "gtk4-broadwayd"):
            if not shutil.which(tool):
                self.skipTest(f"{tool} is not installed, so there is no private display to test on")
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "bus.conf"
            config.write_text(BUS_CONFIG)
            env = {k: v for k, v in os.environ.items()
                   if k not in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS")}
            env |= {INSIDE: "1", "HOME": folder, "XDG_RUNTIME_DIR": folder, "GDK_BACKEND": "broadway",
                    "BROADWAY_DISPLAY": ":7", "GSK_RENDERER": "cairo", "GSETTINGS_BACKEND": "memory",
                    "GTK_A11Y": "none", "ADW_DISABLE_PORTAL": "1"}
            display = subprocess.Popen(["gtk4-broadwayd", "--unixsocket", f"{folder}/http", ":7"], env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                result = subprocess.run(
                    ["dbus-run-session", f"--config-file={config}", "--",
                     sys.executable, "-m", "unittest", "tests.test_ui"],
                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
            finally:
                display.terminate()
                display.wait()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if os.environ.get(INSIDE):
    from legion_controls.ui.__main__ import App  # first: it picks the GTK version

    from gi.repository import Adw, Gio, GLib, Gtk

    from legion_controls import bus
    from legion_controls.model import HardwareError, Reading
    from legion_controls.service.controller import Controller
    from legion_controls.service.animations import ANIMATIONS
    from legion_controls.service.fake import FakeDisplay, FakeGames, FakePlayer, FakePower, FakeSensors
    from legion_controls.ui.window import Window

    RED = {"kind": "builtin", "effect": "breath", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 2}
    app = App()
    app.register(None)

    def print_error(error):
        if error:
            print(error)

    def spin(milliseconds):
        loop = GLib.MainLoop()
        GLib.timeout_add(milliseconds, loop.quit)
        loop.run()

    class Service:
        """The real controller on D-Bus, with answers the test can hold back."""
        def __init__(self, settings: Path):
            self.connection = Gio.bus_get_sync(Gio.BusType.SESSION)
            self.power, self.sensors = FakePower(lambda: self.controller.power_changed()), FakeSensors()
            self.display, self.games = FakeDisplay(self.changed), FakeGames(lambda: self.controller.games_changed())
            self.gpu_users = []
            self.controller = Controller(self.sensors, self.power, FakePlayer(), self.display, self.games,
                                         lambda: self.gpu_users, ANIMATIONS, settings, self.changed)
            self.controller.start()
            self.commands, self.reads = [], 0
            self.hold, self.held = False, []
            interface = Gio.DBusNodeInfo.new_for_xml(bus.XML).interfaces[0]
            self.object = self.connection.register_object(bus.PATH, interface, self.handle, None, None)
            self.start()

        def start(self):
            self.name = Gio.bus_own_name_on_connection(self.connection, bus.NAME, 0, None, None)

        def stop(self):
            Gio.bus_unown_name(self.name)

        def changed(self):
            self.connection.emit_signal(None, bus.PATH, bus.NAME, "Changed", None)

        def handle(self, _bus, _sender, _path, _interface, method, parameters, invocation):
            if method == "GetState":
                self.reads += 1
                reply = GLib.Variant("(s)", (json.dumps(self.controller.state()),))
                if self.hold:
                    self.held.append((invocation, reply))
                else:
                    invocation.return_value(reply)
                return
            value, = parameters.unpack()
            if method == "SetLighting":
                value = json.loads(value)
            self.commands.append((method, value))
            def done(error=None):
                if error:
                    invocation.return_dbus_error(bus.NAME + ".Error", error)
                else:
                    invocation.return_value(None)
            try:
                match method:
                    case "SetProfile": self.controller.set_profile(value, done)
                    case "SetChargeLimit": self.controller.set_charge_limit(value, done)
                    case "SetLighting": done(self.controller.set_lighting(value))
                    case "SetPauseOnBattery": done(self.controller.set_pause_on_battery(value))
            except HardwareError as error:
                done(str(error))

        def release(self):
            self.hold = False
            for invocation, reply in self.held:
                invocation.return_value(reply)
            self.held.clear()

    class WindowTest(unittest.TestCase):
        def setUp(self):
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            self.service = Service(Path(folder.name) / "config.json")
            self.addCleanup(lambda: self.service.connection.unregister_object(self.service.object))
            self.addCleanup(self.service.stop)
            self.window = Window(app)
            self.addCleanup(lambda: (self.window.close(), spin(100)))  # closing sends a pending choice
            self.window.present()
            self.wait_for(lambda: self.sees("64%"))

        def wait_for(self, condition, seconds=6):
            deadline = GLib.get_monotonic_time() + seconds * 1_000_000
            while not condition():
                self.assertLess(GLib.get_monotonic_time(), deadline, "timed out")
                spin(20)

        def widgets(self, kind, parent=None):
            child = (parent or self.window).get_first_child()
            while child:
                if child.get_visible() and child.get_child_visible():
                    if isinstance(child, kind):
                        yield child
                    yield from self.widgets(kind, child)
                child = child.get_next_sibling()

        def sees(self, text):
            return any(text in label.get_label() for label in self.widgets(Gtk.Label))

        def open(self, page):
            self.window.views.set_visible_child_name(page)

        def row(self, title):
            return next(r for r in self.widgets(Adw.ActionRow) if r.get_title() == title)

        def button(self, text, kind=Gtk.Button):
            return next(b for b in self.widgets(kind)
                        if any(l.get_label() == text for l in self.widgets(Gtk.Label, b)))

        def mode(self, title):
            return next(self.widgets(Gtk.CheckButton, self.row(title)))

        def test_following_the_service_sends_nothing_back(self):
            self.service.power.set_profile("performance", print_error)
            self.service.power.set_charge_limit(False, print_error)
            self.service.controller.set_pause_on_battery(False)
            self.service.controller.set_lighting({**RED, "colors": [[255, 0, 0], [0, 255, 0]] * 2})
            self.open("performance")
            self.wait_for(lambda: self.mode("Performance").get_active())
            self.open("battery")
            self.assertFalse(self.row("Limit charging").get_active())
            self.open("keyboard")
            self.assertTrue(self.button("Breathing", Gtk.ToggleButton).get_active())
            self.assertFalse(self.row("Use one color").get_active())
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 1})
            self.wait_for(lambda: self.button("Aurora", Gtk.ToggleButton).get_active())
            self.service.controller.set_lighting({"kind": "off"})
            self.wait_for(lambda: not self.row("Backlight").get_active())
            spin(400)
            self.assertEqual(self.service.commands, [])

        def test_failed_command_explains_and_restores(self):
            self.service.power.set_charge_limit = lambda _, done: done("The battery refused")
            self.open("battery")
            self.row("Limit charging").set_active(False)
            self.wait_for(lambda: self.sees("The battery refused"))
            self.wait_for(lambda: self.row("Limit charging").get_active())
            self.assertEqual(self.service.commands, [("SetChargeLimit", False)])

        def test_failed_lighting_restores_previous_choice(self):
            self.service.controller.set_lighting(RED)
            self.open("keyboard")
            self.wait_for(lambda: self.button("Breathing", Gtk.ToggleButton).get_active())
            def refuse(*_):
                raise HardwareError("The keyboard refused")
            self.service.controller._lights._player.play = refuse
            self.button("Aurora", Gtk.ToggleButton).set_active(True)
            self.wait_for(lambda: self.sees("The keyboard refused"))
            self.wait_for(lambda: self.button("Breathing", Gtk.ToggleButton).get_active())

        def test_old_answer_does_not_undo_newer_choice(self):
            self.open("performance")
            self.service.hold = True
            self.window.refresh()
            self.wait_for(lambda: self.service.held)
            self.mode("Performance").set_active(True)
            self.wait_for(lambda: self.service.commands)
            seen = []
            self.mode("Performance").connect("toggled", lambda c: seen.append(c.get_active()))
            self.service.release()
            spin(300)
            self.assertEqual(seen, [])
            self.assertTrue(self.mode("Performance").get_active())

        def test_answer_while_dragging_does_not_move_the_slider(self):
            self.service.controller.set_lighting(RED)
            self.open("keyboard")
            self.wait_for(lambda: self.button("Breathing", Gtk.ToggleButton).get_active())
            slider = next(self.widgets(Gtk.Scale))
            slider.set_value(4)
            self.window.refresh()  # asked after the choice, answered before it is sent
            spin(100)
            self.assertEqual(self.service.commands, [])
            self.assertEqual(slider.get_value(), 4)

        def test_dragging_sends_only_the_settled_value(self):
            self.service.controller.set_lighting(RED)
            self.open("keyboard")
            self.wait_for(lambda: self.button("Breathing", Gtk.ToggleButton).get_active())
            slider = next(self.widgets(Gtk.Scale))
            for value in (2, 3, 4, 3, 4):
                slider.set_value(value)
                spin(30)
            spin(500)
            self.assertEqual(self.service.commands, [("SetLighting", {**RED, "speed": 4})])

        def test_choice_made_just_before_closing_is_sent(self):
            self.open("keyboard")
            self.button("Aurora", Gtk.ToggleButton).set_active(True)
            self.window.close()
            self.wait_for(lambda: self.service.commands)
            self.assertEqual(self.service.commands[0][1]["id"], "aurora")

        def test_service_stops_and_returns(self):
            self.service.stop()
            self.wait_for(lambda: self.sees("Background Service Not Running"))
            self.service.start()
            self.wait_for(lambda: self.sees("64%"))

        def test_hidden_window_stops_asking(self):
            self.window.set_visible(False)
            spin(100)
            before = self.service.reads
            self.service.changed()
            spin(2500)
            self.assertEqual(self.service.reads, before)
            self.window.present()
            self.wait_for(lambda: self.service.reads > before, seconds=1)

        def test_missing_values_say_unavailable(self):
            self.service.sensors.read = Reading
            self.service.power.profile = self.service.power.charge_limit = None
            self.service.power.errors = {"power": "TuneD is not running"}
            self.service.changed()
            self.wait_for(lambda: self.sees("TuneD is not running"))
            for page in ("home", "battery", "performance"):
                self.open(page)
                self.assertTrue(self.sees("Unavailable"), page)
            self.open("battery")
            self.assertFalse(self.row("Limit charging").is_sensitive())
            self.assertEqual(self.service.commands, [])

        def test_another_tuned_profile_still_allows_choosing(self):
            self.service.power.profile = None
            self.service.changed()
            self.open("performance")
            self.wait_for(lambda: self.sees("Another TuneD profile is active"))
            self.mode("Balanced").set_active(True)
            self.wait_for(lambda: self.service.power.profile == "balanced")

        def test_backlight_returns_to_the_last_choice(self):
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 1})
            self.service.controller.set_lighting({"kind": "off"})
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Backlight off"))
            self.row("Backlight").set_active(True)
            self.wait_for(lambda: self.service.commands)
            self.assertEqual(self.service.commands[0][1], {"kind": "animated", "id": "aurora", "brightness": 1})

        def test_keyboard_error_offers_another_try(self):
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 2})
            self.service.controller.keyboard_failed("The keyboard was unplugged")
            self.wait_for(lambda: self.sees("The keyboard was unplugged"))
            self.button("Try Again").emit("clicked")
            self.wait_for(lambda: not self.sees("The keyboard was unplugged"))

        def test_paused_animation_is_explained(self):
            self.service.controller.set_condition("battery", True)
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 2})
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Aurora is paused because the laptop is on battery"))

        def test_unknown_animation_can_be_chosen(self):
            new = replace(ANIMATIONS["aurora"], id="plasma", name="Plasma")
            self.service.controller._animations = {**ANIMATIONS, "plasma": new}
            self.service.changed()
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Plasma"))
            self.button("Plasma", Gtk.ToggleButton).set_active(True)
            self.wait_for(lambda: self.service.commands)
            self.assertEqual(self.service.commands[0][1]["id"], "plasma")

        def test_home_suggests_leaving_performance_on_battery(self):
            self.service.power.set_profile("performance", print_error)
            self.wait_for(lambda: self.sees("Performance is on while on battery"))
            self.button("Use Balanced").emit("clicked")
            self.wait_for(lambda: not self.sees("Performance is on while on battery"))
            self.assertEqual(self.service.power.profile, "balanced")


if __name__ == "__main__":
    unittest.main()
