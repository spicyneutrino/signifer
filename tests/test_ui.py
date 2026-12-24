"""The window against a simulated service, on a private D-Bus and an invisible display.

Run normally, this file starts itself again inside private sessions."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest import mock

INSIDE = "SIGNIFER_TEST_SESSION"
ROOT = Path(__file__).parent.parent
# No service folders, so nothing from the desktop gets started on the private bus.
BUS_CONFIG = """<busconfig><type>session</type><listen>unix:tmpdir=/tmp</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/><allow own="*"/></policy>
</busconfig>"""


PARTS = min(max(os.process_cpu_count(), 4), 8)  # sessions that share the tests; fewer than 4 take too long


@unittest.skipIf(os.environ.get(INSIDE), "already inside the private session")
class PrivateSession(unittest.TestCase):
    def test_window_in_private_session(self):
        for tool in ("dbus-run-session", "gtk4-broadwayd"):
            if not shutil.which(tool):
                self.skipTest(f"{tool} is not installed, so there is no private display to test on")
        with ThreadPoolExecutor(PARTS) as pool:
            for result in list(pool.map(self.run_part, range(PARTS))):
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def run_part(self, part):
        display = f":{7 + part}"
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "bus.conf"
            config.write_text(BUS_CONFIG)
            env = {k: v for k, v in os.environ.items()
                   if k not in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS")}
            env |= {INSIDE: str(part), "HOME": folder, "XDG_RUNTIME_DIR": folder, "GDK_BACKEND": "broadway",
                    "BROADWAY_DISPLAY": display, "GSK_RENDERER": "cairo", "GSETTINGS_BACKEND": "memory",
                    "ADW_DISABLE_PORTAL": "1"}
            server = subprocess.Popen(["gtk4-broadwayd", "--unixsocket", f"{folder}/http", display], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                return subprocess.run(
                    ["dbus-run-session", f"--config-file={config}", "--",
                     sys.executable, "-m", "unittest", "tests.test_ui"],
                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)
            finally:
                server.terminate()
                server.wait()


def load_tests(_loader, tests, _pattern):
    if part := os.environ.get(INSIDE):
        every = [test for case in tests for test in case]
        return unittest.TestSuite(every[int(part)::PARTS])
    return tests


if os.environ.get(INSIDE):
    from signifer.ui.__main__ import App  # first: it picks the GTK version

    from gi.repository import Adw, Gdk, Gio, GLib, Gtk

    from signifer import __version__, bus, update
    from signifer.model import MAX_FRAMES, HardwareError, Reading
    from signifer.service.controller import Controller
    from signifer.service.animations import ANIMATIONS
    from signifer.service.fake import (FakeAdvanced, FakeDisplay, FakeGames, FakePlayer, FakePower,
                                              FakeSensors)
    from signifer.ui.animations import FrameRow
    from signifer.ui.automation import new_id
    from signifer.ui.chart import History, segments
    from signifer.ui.games import ZONE_KEYS
    from signifer.ui.home import Heat, SceneCard, insights
    from signifer.ui.keyboard import look, rgba
    from signifer.ui.pages import cooling_status, mode_reason, setup_row, sleep_texts, time_left
    from signifer.ui.updates import plain
    from signifer.ui.window import Window

    RED = {"kind": "builtin", "effect": "breath", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 2}
    SPARKS = {"id": "my-sparks", "name": "Sparks", "frames": [
        {"colors": [[255, 0, 0]] * 4, "hold_ms": 300, "fade_ms": 0},
        {"colors": [[0, 0, 255]] * 4, "hold_ms": 300, "fade_ms": 1000}]}
    NO_HISTORY = {"battery": [], "power": [], "temperature": [], "sleeps": [], "recent": None}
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
            self.history, self.history_reads = NO_HISTORY, 0  # None makes it fail
            self.controller = Controller(self.sensors, self.power, FakePlayer(), self.display, self.games,
                                         lambda: self.gpu_users, ANIMATIONS, settings, self.changed, FakeAdvanced())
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
            if method == "GetHistory":
                self.history_reads += 1
                if self.history is None:
                    invocation.return_dbus_error(bus.NAME + ".Error", "no history")
                else:
                    invocation.return_value(GLib.Variant("(s)", (json.dumps(self.history),)))
                return
            if method == "GetColors":
                return invocation.return_value(GLib.Variant("(s)", (json.dumps(self.controller.colors()),)))
            if method == "GetAdvanced":
                return invocation.return_value(GLib.Variant("(s)", (json.dumps(self.controller.advanced()),)))
            value, = parameters.unpack()
            if method in ("SetLighting", "SetScenes", "SetRules", "SetAlerts", "SetAnimations",
                          "SetAdvanced", "ShowGame", "SetBalance"):
                value = json.loads(value)
            self.commands.append((method, value))
            def done(error=None):
                if error:
                    invocation.return_dbus_error(bus.NAME + ".Error", error)
                else:
                    invocation.return_value(None)
            try:
                match method:
                    case "SetAdvanced": self.controller.set_advanced(value, done)
                    case "SetProfile": self.controller.set_profile(value, done)
                    case "SetChargeLimit": self.controller.set_charge_limit(value, done)
                    case "ShowGame": done(self.controller.show_game(value))
                    case "SetLighting": done(self.controller.set_lighting(value))
                    case "SetPauseOnBattery": done(self.controller.set_pause_on_battery(value))
                    case "SetPlaysOnBattery": done(self.controller.set_plays_on_battery(value))
                    case "SetDarkWhenAway": done(self.controller.set_dark_when_away(value))
                    case "SetBalance": done(self.controller.set_balance(value))
                    case "SetRefresh": self.controller.set_refresh(value, done)
                    case "SetCooling": done(self.controller.set_cooling(value))
                    case "SetChargeFullOnce": self.controller.set_charge_full_once(value, done)
                    case "ApplyScene": self.controller.apply_scene(value, done)
                    case "SetScenes": done(self.controller.set_scenes(value))
                    case "SetAnimations": done(self.controller.set_animations(value))
                    case "SetRules": done(self.controller.set_rules(value))
                    case "SetAlerts": done(self.controller.set_alerts(value))
            except (HardwareError, ValueError) as error:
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
            self.addCleanup(lambda: ([d.force_close() for d in self.window.get_dialogs()],
                                     self.window.close(), spin(100)))  # closing sends a pending choice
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
            return any(text in label.get_text().replace("\u00a0", " ") for label in self.widgets(Gtk.Label))

        def open(self, page):
            self.window.views.set_visible_child_name(page)

        def row(self, title):
            return next(r for r in self.widgets(Adw.ActionRow) if r.get_title().replace("_", "") == title)

        def button(self, text, kind=Gtk.Button):
            return next(b for b in self.widgets(kind)
                        if text == b.get_tooltip_text()
                        or any(l.get_text() == text for l in self.widgets(Gtk.Label, b)))

        def mode(self, title):
            return next(self.widgets(Gtk.CheckButton, self.row(title)))

        def test_light_turns_off_while_away_only_if_asked(self):
            self.open("keyboard")
            row = self.row("Turn Off Light While Away")
            self.assertFalse(row.get_active())
            row.set_active(True)
            self.wait_for(lambda: self.service.controller.state()["dark_when_away"])
            self.service.controller.set_dark_when_away(False)
            self.wait_for(lambda: not row.get_active())
            self.assertEqual(self.service.commands, [("SetDarkWhenAway", True)])

        def test_following_the_service_sends_nothing_back(self):
            self.service.power.set_profile("performance", print_error)
            self.service.power.set_charge_limit(False, print_error)
            self.service.controller.set_pause_on_battery(False)
            self.service.controller.set_lighting({**RED, "colors": [[255, 0, 0], [0, 255, 0]] * 2})
            self.open("performance")
            self.wait_for(lambda: self.mode("Performance").get_active())
            self.open("battery")
            self.assertFalse(self.row("Limit Charging").get_active())
            self.open("keyboard")
            self.assertTrue(self.button("Breathing", Gtk.ToggleButton).get_active())
            self.assertFalse(self.row("Use One Color").get_active())
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 1})
            self.wait_for(lambda: self.button("Aurora", Gtk.ToggleButton).get_active())
            self.service.controller.set_lighting({"kind": "off"})
            self.wait_for(lambda: not self.row("Backlight").get_active())
            spin(400)
            self.assertEqual(self.service.commands, [])

        def test_matching_shows_white_while_it_is_adjusted(self):
            white, c = ("ShowGame", [[255, 255, 255]] * 4), self.service.controller
            self.open("keyboard")
            page = self.window._pages["keyboard"][0]
            page._match.set_expanded(True)
            self.wait_for(lambda: self.sees("White Warmth"))
            for value in (2, 3, 4):
                page._balance["warmth"].set_value(value)
            self.wait_for(lambda: c.state()["balance"]["warmth"] == 4)
            # Nothing was lit yet, so it stays so, and only the last value was sent.
            self.assertEqual(self.service.commands, [("SetBalance", {"on": True, "warmth": 4, "tint": 0})])
            c.set_lighting(RED)
            self.wait_for(lambda: self.window.state["lighting"])
            page._balance["warmth"].set_value(5)
            self.wait_for(lambda: white in self.service.commands)
            self.row("Backlight").set_active(False)
            self.wait_for(lambda: ("ShowGame", None) in self.service.commands)
            self.assertFalse(page._showing_white)
            self.wait_for(lambda: c.state()["lighting"] == {"kind": "off"})
            page._balance["tint"].set_value(1)
            self.assertTrue(page._showing_white)
            self.open("home")
            self.wait_for(lambda: not page._showing_white)
            page._match.set_enable_expansion(False)
            self.wait_for(lambda: not self.service.controller.state()["balance"]["on"])

        def test_failed_command_explains_and_restores(self):
            self.service.power.set_charge_limit = lambda _, done: done("The battery refused")
            self.open("battery")
            self.row("Limit Charging").set_active(False)
            self.wait_for(lambda: self.sees("The battery refused"))
            self.assertFalse(self.sees("GDBus"))
            self.wait_for(lambda: self.row("Limit Charging").get_active())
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
            self.assertFalse(self.window.lookup_action("play").get_enabled())
            self.service.start()
            self.wait_for(lambda: self.sees("64%"))
            self.assertTrue(self.window.lookup_action("play").get_enabled())

        def test_hidden_window_stops_asking(self):
            self.window.set_visible(False)
            spin(100)
            before = self.service.reads
            self.service.changed()
            spin(2500)
            self.assertEqual(self.service.reads, before)
            self.window.present()
            self.wait_for(lambda: self.service.reads > before, seconds=1)

        def test_a_look_that_finds_nothing_new_draws_nothing(self):
            reading, frames = FakeSensors().read(), []
            temperatures = iter(range(40, 1000))
            self.service.sensors.read = lambda: replace(reading, cpu_c=next(temperatures))  # not on the keyboard page
            self.window.get_surface().get_frame_clock().connect("after-paint", frames.append)
            for page in ("keyboard", "performance"):
                self.open(page)
                if page == "performance":
                    self.service.sensors.read = lambda: reading
                for _ in range(6):  # opening the page takes some frames
                    frames.clear()
                    self.window.refresh()
                    spin(1200)
                    if not frames:
                        break
                self.assertEqual(len(frames), 0, page)

        def test_setup_command_shows_any_folder_name(self):
            command, found = "sudo '/data/A & B/setup-cooling.sh'", []

            def look(widget):
                if isinstance(widget, Gtk.Label):
                    found.append(widget.get_text())
                child = widget.get_first_child()
                while child:
                    look(child)
                    child = child.get_next_sibling()
            look(setup_row(self.window, command))
            self.assertIn(command, found)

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
            self.assertFalse(self.row("Limit Charging").is_sensitive())
            self.assertEqual(self.service.commands, [])

        def test_nothing_that_cannot_work_is_offered(self):
            """Another laptop on another desktop: power-profiles-daemon with two modes, and little else."""
            self.service.sensors.read = Reading
            self.service.controller._has_keyboard = lambda: False
            self.service.controller._advanced.values["supported"] = False
            self.service.power.profiles = ["power-saver", "balanced"]
            self.service.power.tuned, self.service.power.cooling_available = None, False
            self.service.power.charge_limit = None
            self.service.display.refresh_hz, self.service.display.rates = None, []
            self.service.changed()
            self.wait_for(lambda: not self.sees("NVIDIA graphics"))
            self.assertFalse(self.sees("165 Hz") or self.sees("Aurora") or self.sees("Backlight off"))
            self.open("keyboard")
            self.assertTrue(self.sees("No keyboard lighting"))
            page = self.window._pages["keyboard"][0]
            self.assertEqual(len(list(self.widgets(Gtk.Label, page))), 2)  # that message and its detail
            self.open("performance")
            self.assertTrue(self.sees("Needs TuneD") and self.sees("Needs GNOME"))
            self.assertFalse(self.sees("setup-cooling.sh"))
            for title, works in (("Performance", False), ("Balanced", True), ("Smart Cooling", False),
                                 ("Refresh rate", False)):
                self.assertEqual(self.row(title).is_sensitive(), works, title)
            self.row("Advanced Settings").emit("activated")
            self.wait_for(lambda: self.sees("only work on the Legion 5 16IRX9"))
            self.assertFalse(self.sees("setup-advanced.sh") or self.in_dialog("Max Power").is_sensitive())
            self.window.get_visible_dialog().close()
            self.open("automation")
            self.assertFalse(self.sees("Keyboard Alerts"))
            self.button("New Scene").emit("clicked")
            self.wait_for(self.dialog)
            choices = [row.get_title() for row in self.widgets(Adw.ComboRow, self.window.get_visible_dialog())]
            self.assertEqual(choices, ["_Power mode"])
            self.assertEqual(self.service.commands, [])
            self.window.get_visible_dialog().close()
            self.open("performance")
            self.mode("Power Saver").set_active(True)
            self.wait_for(lambda: self.service.power.profile == "power-saver")

        def test_colors_hold_what_they_are_given(self):
            color = rgba((255, 0, 51), dim=0.5, alpha=0.8)
            self.assertEqual([round(part, 2) for part in (color.red, color.green, color.blue, color.alpha)],
                             [0.5, 0, 0.1, 0.8])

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
            self.wait_for(lambda: any(l.get_label() == "Backlight off" for l in self.widgets(Gtk.Label)))
            self.row("Backlight").set_active(True)
            self.wait_for(lambda: self.service.commands)
            self.assertEqual(self.service.commands[0][1], {"kind": "animated", "id": "aurora", "brightness": 1})

        def test_keyboard_error_offers_another_try(self):
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 2})
            player, play = self.service.controller._player, self.service.controller._player.play
            def refuse(*_): raise HardwareError("The keyboard was unplugged")
            player.play = refuse  # or the service's own next try ends the error first
            self.service.controller.keyboard_failed("The keyboard was unplugged")
            self.wait_for(lambda: self.sees("The keyboard was unplugged"))
            player.play = play
            self.button("Try Again").emit("clicked")
            self.wait_for(lambda: not self.sees("The keyboard was unplugged"))

        def test_animation_is_off_on_battery_and_can_play_once(self):
            self.service.controller.set_condition("battery", True)
            self.service.controller.set_lighting({"kind": "animated", "id": "aurora", "brightness": 2})
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Aurora is off because the laptop is on battery"))
            once = self.row("Play on Battery This Time")
            once.set_active(True)
            self.wait_for(lambda: not self.sees("Aurora is off"))
            self.assertTrue(once.get_mapped())  # to turn it off again
            self.service.controller.set_condition("battery", False)
            self.wait_for(lambda: not once.get_mapped())
            self.service.controller.set_condition("battery", True)
            self.wait_for(lambda: self.sees("Aurora is off because the laptop is on battery"))
            self.assertFalse(once.get_active())
            self.assertEqual(self.service.commands, [("SetPlaysOnBattery", True)])
            older = self.service.controller.state()
            del older["plays_on_battery"]
            self.window.views.get_visible_child().update(older)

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

        # Scenes and rules

        def card(self, name):
            return next(c for c in self.widgets(SceneCard) if any(
                l.get_label() == name for l in self.widgets(Gtk.Label, c)))

        def dialog(self):
            """The open dialog, once its content is on screen."""
            dialog = self.window.get_visible_dialog()
            return dialog if dialog and any(self.widgets(Adw.PreferencesRow, dialog)) else None

        def in_dialog(self, title):
            return next(r for r in self.widgets(Adw.PreferencesRow, self.dialog())
                        if r.get_title().replace("_", "") == title)

        def press(self, text):
            next(b for b in self.widgets(Gtk.Button, self.dialog()) if (b.get_label() or "").strip("_") == text).emit("clicked")

        def edit(self, title):
            self.open("automation")
            self.wait_for(lambda: any(r.get_title().replace("_", "") == title for r in self.widgets(Adw.ActionRow)))
            self.row(title).emit("activated")
            self.wait_for(self.dialog)

        def scenes(self):
            return {scene.id: scene for scene in self.service.controller._settings.scenes}

        def rules(self):
            return {rule.trigger: rule for rule in self.service.controller._settings.rules}

        def set_rules(self, *rules):
            self.service.controller.set_rules(list(rules))
            self.service.controller.tick()

        def test_pressing_a_scene_applies_it_and_marks_it(self):
            self.assertFalse(self.card("Travel").has_css_class("current"))
            self.card("Travel").activate()
            self.wait_for(lambda: self.card("Travel").has_css_class("current"))
            self.assertEqual(self.service.commands, [("ApplyScene", "travel")])
            self.service.display.set_refresh(165, print_error)
            self.wait_for(lambda: not self.card("Travel").has_css_class("current"))

        def test_scene_is_newer_than_a_waiting_lighting_choice(self):
            self.open("keyboard")
            self.button("Aurora", Gtk.ToggleButton).set_active(True)
            self.window.apply_scene("travel")
            spin(500)
            self.assertEqual([method for method, _ in self.service.commands], ["SetLighting", "ApplyScene"])
            self.assertEqual(self.service.controller.state()["lighting"], {"kind": "off"})

        def press_keys(self, name, value=None):
            self.window.activate_action(name, value)

        def test_shortcuts_open_pages_but_not_behind_a_dialog(self):
            for number, page in enumerate(self.window._pages, 1):
                self.assertEqual(app.get_actions_for_accel(f"<Control>{number}"), [f"win.page::{page}"])
            self.press_keys("win.page", GLib.Variant("s", "automation"))
            self.assertEqual(self.window.views.get_visible_child_name(), "automation")
            self.button("New Scene").emit("clicked")
            self.wait_for(self.dialog)
            self.press_keys("win.page", GLib.Variant("s", "home"))
            self.assertEqual(self.window.views.get_visible_child_name(), "automation")

        INSTALL = """printf '__version__ = "%s"\\n' $2 > ../signifer/__init__.py"""

        def updatable(self, check="", install="") -> Path:
            """A copy that can update itself, with shell commands in place of the updater. Returns its folder."""
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            app_folder = Path(folder.name) / "signifer"
            for file in ("signifer/signifer/__init__.py", "systemd/user/signifer.service", "signifer/.updates/log"):
                (Path(folder.name) / file).parent.mkdir(parents=True, exist_ok=True)
                (Path(folder.name) / file).write_text("")
            self.set_version(app_folder, __version__)
            script = f'cd "{app_folder}/.updates"; echo "$@" >> log; case $1 in check) {check or ":"};; install) {install or ":"};; esac'
            for patch in (mock.patch.object(update, "APP", app_folder),
                          mock.patch("signifer.ui.updates.UPDATER", ["sh", "-c", script, "updater"])):
                patch.start()
                self.addCleanup(patch.stop)
            return app_folder

        def set_version(self, app_folder, version):
            (app_folder / "signifer/__init__.py").write_text(f'__version__ = "{version}"\n')

        def button_row(self, title):
            return next((r for r in self.widgets(Adw.ButtonRow) if r.get_title() == title), None)

        def test_update_is_found_read_installed_and_started(self):
            found = json.dumps([{"version": "99.1.0", "notes": "- **Faster** <b>&\u202e", "signed": True},
                                {"version": "99.0.0", "notes": "Older news", "signed": True}])
            folder = self.updatable(check=f"echo '{found}' > found.json", install=self.INSTALL)
            self.addCleanup(setattr, app, "restarting", False)
            log = folder / ".updates/log"
            self.window.show_updates()
            self.wait_for(lambda: self.sees("Not checked for updates yet"))
            self.assertTrue(self.sees("GitHub sees your IP address"))
            self.assertFalse(self.row("Check Automatically").get_active() or self.row("Install Automatically").get_active())
            spin(300)
            self.assertEqual(log.read_text(), "")  # nothing connects before the user asks
            self.button_row("Check for Updates").emit("activated")
            self.wait_for(lambda: self.sees("• Faster <b>&"))
            self.assertTrue(self.sees("New in 99.0.0") and self.sees("Older news"))
            self.wait_for(self.button_row("Update to 99.1.0").get_sensitive)
            self.button_row("Update to 99.1.0").emit("activated")
            self.assertTrue(self.sees("Signifer reopens by itself"))
            self.wait_for(lambda: not self.window.get_mapped())
            self.assertEqual(log.read_text(), "check\ninstall 99.1.0\n")
            self.assertTrue(app.restarting)

        def offer_on_home(self, install):
            folder = self.updatable(install=install)
            self.addCleanup(setattr, app, "restarting", False)
            (folder / ".updates/found.json").write_text(json.dumps([{"version": "99.0.0", "notes": "", "signed": True}]))
            self.window.updates.look()
            self.assertTrue(self.sees("Signifer 99.0.0 is available"))
            return folder

        def test_update_from_home_reopens_the_window(self):
            folder = self.offer_on_home(f"sleep .3; {self.INSTALL}")
            self.button("Update").emit("clicked")
            self.assertFalse(self.button("Update").get_sensitive())
            self.assertFalse(self.row("Signifer 99.0.0 is available").get_activatable())  # a double click opens nothing
            self.wait_for(lambda: not self.window.get_mapped())
            self.assertEqual((folder / ".updates/log").read_text(), "install 99.0.0\n")
            self.assertTrue(app.restarting)

        def test_update_does_not_close_a_dialog_with_unsaved_work(self):
            self.offer_on_home(f"sleep .5; {self.INSTALL}")
            self.button("Update").emit("clicked")
            self.open("automation")
            self.button("New Scene").emit("clicked")
            self.wait_for(lambda: self.window.updates.installed == "99.0.0")
            spin(300)
            self.assertTrue(self.window.get_visible_dialog() and not app.restarting)
            self.window.get_visible_dialog().force_close()
            self.open("home")
            self.wait_for(lambda: self.sees("Signifer 99.0.0 is installed") and not self.window.get_visible_dialog())
            self.button("Restart").emit("clicked")
            self.wait_for(lambda: not self.window.get_mapped())
            self.assertTrue(app.restarting)

        def test_failed_update_from_home_is_explained_there(self):
            self.offer_on_home("echo 'No <network>' >&2; exit 1")
            self.button("Update").emit("clicked")
            self.wait_for(lambda: self.sees("No <network>"))
            self.assertTrue(self.button("Update").get_sensitive() and not app.restarting)

        def test_update_whose_service_did_not_restart_is_explained_on_home(self):
            self.offer_on_home(self.INSTALL + "; echo 'Log out and in again' >&2; exit 1")
            self.button("Update").emit("clicked")
            self.wait_for(lambda: self.sees("Log out and in again") and self.sees("Signifer 99.0.0 is installed"))
            self.assertTrue(self.sees("GitHub sees your IP address, but") and not app.restarting)

        def test_updater_that_prints_garbage_does_not_block_the_next_try(self):
            self.offer_on_home(r"printf 'No \377 luck' >&2; exit 1")
            self.button("Update").emit("clicked")
            self.wait_for(lambda: self.sees("No \ufffd luck"))
            self.assertTrue(self.button("Update").get_sensitive())

        def test_copy_that_cannot_update_itself_offers_nothing_on_home(self):
            folder = self.offer_on_home("")
            (folder.parent / "systemd/user/signifer.service").unlink()
            self.window.updates.look()
            self.assertFalse(self.sees("is available"))

        def test_first_check_that_fails_is_explained_on_home(self):
            self.fake_systemctl(self.updatable(check="echo 'No network' >&2; exit 1"))
            self.window.updates.look()
            self.button("Turn On").emit("clicked")
            self.assertFalse(self.button("No Thanks").get_sensitive())  # it is too late to say no here
            self.wait_for(lambda: self.sees("No network"))
            self.assertTrue(self.window.updates.daily)

        def test_only_one_updater_runs_at_a_time(self):
            folder = self.updatable(check="sleep .3")
            self.window.updates.start("check")
            self.window.updates.start("check")
            self.wait_for(lambda: not self.window.updates.busy)
            spin(400)
            self.assertEqual((folder / ".updates/log").read_text(), "check\n")

        def test_home_asks_once_about_checking(self):
            question = "Check for updates once a day?"
            self.window.updates.look()
            self.assertFalse(self.sees(question))  # this copy cannot update itself
            folder = self.updatable()
            self.fake_systemctl(folder)
            self.window.updates.look()
            self.assertTrue(self.sees(question) and self.sees("GitHub sees your IP address, but"))
            self.button("No Thanks").emit("clicked")
            self.assertFalse(self.sees(question))
            self.assertEqual((folder / ".updates/log").read_text(), "")
            (folder / ".updates/asked").unlink()
            self.window.updates.look()
            self.button("Turn On").emit("clicked")
            self.wait_for(lambda: (folder / ".updates/log").read_text() == "check\n" and not self.window.updates.busy)
            self.assertTrue(self.window.updates.daily and not self.sees(question))
            self.window.updates.set_daily(False)
            self.wait_for(lambda: not self.window.updates.busy)
            self.assertFalse(self.window.updates.daily or self.sees(question))

        def test_home_tells_what_the_timer_found_or_installed(self):
            folder = self.updatable()
            self.assertFalse(self.sees("is available"))
            (folder / ".updates/found.json").write_text(json.dumps([{"version": "99.0.0", "notes": "", "signed": False}]))
            self.window._looked = 0
            self.wait_for(lambda: self.sees("Signifer 99.0.0 is available"))
            self.row("Signifer 99.0.0 is available").emit("activated")
            self.wait_for(lambda: self.sees("has no signed download yet, so Signifer cannot check who made it"))
            self.assertFalse([r for r in self.widgets(Adw.ButtonRow) if r.get_title().startswith("Update to")])
            self.set_version(folder, "99.0.0")
            self.window._looked = 0
            self.wait_for(lambda: self.button_row("Restart Signifer"))

        def test_long_release_notes_do_not_freeze_the_window(self):
            for notes in ("x" * 10_000, "a\n" * 5_000, "漢" * 10_000, "[" * 10_000, "word " * 2_000):
                folder = self.updatable()
                (folder / ".updates/found.json").write_text(json.dumps(
                    [{"version": f"99.{n}.0", "notes": notes, "signed": True} for n in range(60, 0, -1)]))
                last, worst = time.monotonic(), 0

                def beat():
                    nonlocal last, worst
                    now = time.monotonic()
                    last, worst = now, max(worst, now - last)
                    return GLib.SOURCE_CONTINUE
                timer = GLib.timeout_add(10, beat)
                self.window.show_updates()
                self.wait_for(lambda: self.sees("New in 99.60.0"))
                spin(200)
                GLib.source_remove(timer)
                self.window.get_visible_dialog().force_close()
                spin(50)
                self.assertLess(worst, 1, notes[:5])

        def test_failed_update_is_explained(self):
            self.updatable(check="echo 'warning' >&2; echo 'No <network> & no luck' >&2; exit 1")
            self.window.show_updates()
            self.wait_for(lambda: self.button_row("Check for Updates"))
            self.button_row("Check for Updates").emit("activated")
            self.assertFalse(self.button_row("Check for Updates").get_sensitive())
            self.wait_for(lambda: self.sees("No <network> & no luck"))
            self.assertTrue(self.button_row("Check for Updates").get_sensitive())

        def fake_systemctl(self, folder) -> Path:
            wants = Path(GLib.get_user_config_dir()) / "systemd/user/timers.target.wants"
            wants.mkdir(parents=True, exist_ok=True)
            self.addCleanup((wants / update.TIMER).unlink, missing_ok=True)
            fake = folder / "bin/systemctl"
            fake.parent.mkdir()
            fake.write_text(f'#!/bin/sh\ncase $2 in enable) touch "{wants}/$4";; disable) rm "{wants}/$4";; esac\n')
            fake.chmod(0o755)
            path = mock.patch.dict(os.environ, PATH=f"{fake.parent}:{os.environ['PATH']}")
            path.start()
            self.addCleanup(path.stop)
            return fake

        def test_automatic_updates_are_a_choice(self):
            folder = self.updatable()
            fake = self.fake_systemctl(folder)
            self.window.show_updates()
            self.wait_for(lambda: self.sees("Install Automatically"))
            daily, unattended = self.row("Check Automatically"), self.row("Install Automatically")
            self.assertFalse(unattended.get_sensitive())
            daily.set_active(True)
            self.wait_for(unattended.get_sensitive)
            self.assertTrue(daily.get_active() and not unattended.get_active())
            unattended.set_active(True)
            self.wait_for((folder / ".updates/install").exists)
            daily.set_active(False)
            self.wait_for(lambda: daily.get_sensitive() and not self.window.updates.daily)
            self.assertFalse(daily.get_active() or unattended.get_active() or (folder / ".updates/install").exists())
            daily.set_active(True)
            self.wait_for(unattended.get_sensitive)
            unattended.set_active(True)
            self.wait_for((folder / ".updates/install").exists)
            (folder / ".updates").chmod(0o500)
            unattended.set_active(False)
            self.wait_for(lambda: self.sees("Install Automatically could not be changed"))
            self.assertTrue(unattended.get_active())
            daily.set_active(False)  # that still works, and the error is not lost
            self.wait_for(lambda: daily.get_sensitive() and not self.window.updates.daily)
            self.assertTrue(self.sees("Install Automatically could not be changed"))
            (folder / ".updates").chmod(0o700)
            fake.write_text("#!/bin/sh\necho 'No systemd here' >&2\nexit 1\n")
            daily.set_active(True)
            self.wait_for(lambda: self.sees("No systemd here"))
            self.assertFalse(daily.get_active())

        def test_package_does_not_update_itself(self):
            with mock.patch.object(update, "APP", Path("/usr/share/signifer")):
                self.window.show_updates()
                self.wait_for(lambda: self.sees("This copy came from a package. Update it the way you installed it"))
                self.assertIsNone(self.button_row("Check for Updates"))
                self.assertFalse(self.sees("Check Automatically"))

        def test_outdated_helper_shows_its_command(self):
            command = "sudo ~/.local/share/signifer/setup-advanced.sh"
            self.assertFalse(self.sees(command))
            with mock.patch.object(update, "outdated", lambda: [("The advanced settings helper", command)]):
                self.window.updates.look()
            self.assertTrue(self.sees("The advanced settings helper is out of date") and self.sees(command))
            self.window.updates.look()
            self.assertFalse(self.sees(command))

        def test_columns_go_below_each_other_in_a_narrow_window(self):
            self.open("performance")
            page = self.window._pages["performance"][0]

            def places():
                return [part.compute_bounds(page)[1] for part in (page._modes_group, page._history_group)]
            self.wait_for(lambda: places()[0].get_width())  # the frame clock is slow without a viewer
            modes, history = places()
            self.assertGreater(history.get_x(), modes.get_x() + modes.get_width())
            self.window.set_default_size(400, 700)
            self.wait_for(lambda: places()[0].get_x() == places()[1].get_x())
            self.assertGreater(places()[1].get_y(), modes.get_y())

        def test_scene_name_with_markup_is_shown_as_it_is(self):
            self.service.controller.set_scenes([{
                "id": "a", "name": "Work & <Play>", "profile": "performance", "refresh_hz": 60, "charge_limit": False,
                "lighting": {"kind": "off"}}])
            self.set_rules({"trigger": "battery", "scene": "a"})
            for page, places in ("performance", 2), ("battery", 1), ("keyboard", 1):
                self.open(page)
                self.wait_for(lambda: sum("Set by Work & <Play>, because" in label.get_text()
                                          for label in self.widgets(Gtk.Label) if label.get_mapped()) == places)

        def test_older_service_does_not_say_what_it_holds(self):
            state = self.service.controller.state
            self.service.controller.state = lambda: {k: v for k, v in state().items() if k not in ("held", "dark_when_away")}
            self.set_rules({"trigger": "battery", "scene": "travel"})
            self.open("automation")
            self.wait_for(lambda: self.sees("Active now"))
            self.open("performance")
            self.mode("Performance").set_active(True)
            self.wait_for(lambda: self.service.power.profile == "performance")
            self.open("keyboard")
            self.service.controller.set_lighting({"kind": "off"})
            self.wait_for(lambda: self.sees("Backlight off"))  # the page still follows the service

        def test_power_page_names_the_program_that_holds_the_mode(self):
            self.open("performance")
            text = "Set by <Game> & Co for now. The mode you had comes back afterwards"
            self.assertFalse(self.sees(text))
            self.service.power.holder = "<Game> & Co"
            self.service.changed()
            self.wait_for(lambda: self.sees(text))
            self.service.power.holder = None
            self.service.changed()
            self.wait_for(lambda: not self.sees(text))

        def test_mode_in_use_says_why_it_differs(self):
            self.assertEqual(mode_reason(self.window.state), "")
            self.service.controller.set_cooling(True)
            self.service.power.tuned = "signifer-hot"
            self.service.changed()
            self.open("performance")
            self.wait_for(lambda: "Smart Cooling" in self.row("Mode in use").get_subtitle())
            state = self.window.state
            self.assertIn("Advanced Settings", mode_reason({
                "cooling": {"level": None, "problem": None}, "reading": {**state["reading"], "firmware_profile": "max-power"}}))
            self.assertEqual(mode_reason({**state, "cooling": {"level": "hot", "problem": "Not restored"}}), "")
            self.assertEqual(mode_reason({**state, "reading": {"firmware_profile": None}}), "")

        def test_about_has_the_report(self):
            self.press_keys("win.about")
            self.wait_for(self.window.get_visible_dialog)
            about = self.window.get_visible_dialog()
            self.assertIn("Keyboard Signifer can light: found", about.get_debug_info())
            about.force_close()

        def test_main_menu_items_open_their_dialogs(self):
            for action in ("win.about", "win.shortcuts")[:1 + hasattr(Adw, "ShortcutsDialog")]:
                self.press_keys(action)
                self.wait_for(self.window.get_visible_dialog)
                self.press_keys("win.close-top")
                self.wait_for(lambda: not self.window.get_visible_dialog())

        def play(self, name):
            self.window.is_active = lambda: True
            self.window.activate_action("win.play", GLib.Variant("s", name))
            self.wait_for(self.window.get_visible_dialog)
            return self.window.get_visible_dialog()

        def test_light_chase_plays_on_the_keyboard_and_gives_it_back(self):
            self.service.controller.set_lighting(RED)
            shown, dialog = self.service.controller._lights._player.shown, self.play("chase")
            spin(200)
            self.assertEqual(self.service.commands, [])  # nothing changes before the first key
            self.assertTrue(dialog._key_pressed(None, Gdk.KEY_q, 24, 0))
            self.assertFalse(dialog._key_pressed(None, Gdk.KEY_Escape, 9, 0))
            self.wait_for(lambda: self.sees("Score: 0"))
            self.wait_for(lambda: any(any(c) for c in shown[-1].colors) and shown[-1].effect == "static")
            zone = dialog._game._zone
            dialog._key_pressed(None, 0, 8 + ZONE_KEYS[zone][0], 0)
            self.wait_for(lambda: self.sees("Score: 1"))
            dialog._key_pressed(None, 0, 8 + ZONE_KEYS[zone][0], 0)  # a held key repeats
            self.assertEqual(len(dialog._held), 2)
            self.wait_for(lambda: self.sees("Game over. Score: 1"))
            dialog._key_pressed(None, 0, 8 + 57, 0)
            self.assertTrue(dialog._game.over)  # too soon for the next game
            spin(1200)
            dialog._key_pressed(None, 0, 8 + 30, 0)
            self.assertFalse(dialog._game.over)
            dialog.close()
            self.wait_for(lambda: shown[-1].effect == "breath")
            self.assertEqual({method for method, _ in self.service.commands}, {"ShowGame"})
            count = len(self.service.commands)
            spin(200)
            self.assertEqual(len(self.service.commands), count)

        def test_snake_follows_the_arrows_and_waits_for_the_window(self):
            dialog = self.play("snake")
            self.assertFalse(dialog._key_pressed(None, Gdk.KEY_Tab, 23, 0))
            dialog._key_pressed(None, Gdk.KEY_Up, 111, 0)
            self.wait_for(lambda: dialog._game.body[0][0] != 2)
            self.window.is_active = lambda: False
            spin(100)
            body = list(dialog._game.body)
            spin(500)
            self.assertEqual(dialog._game.body, body)
            self.window.is_active = lambda: True
            self.wait_for(lambda: dialog._game.body != body)

        def press_in_dialog(self, keys):
            dialog = self.window.get_visible_dialog()  # the shortcuts of the app do not work in it
            shortcut = next(s for c in dialog.observe_controllers() if isinstance(c, Gtk.ShortcutController) for s in c
                            if s.get_trigger() and s.get_trigger().to_string() == keys)
            shortcut.get_action().activate(Gtk.ShortcutActionFlags(0), dialog, None)

        def test_ctrl_q_quits_from_a_dialog_too(self):
            self.service.controller.set_animations([SPARKS])
            self.edit_sparks()
            self.times(0)[0].set_value(2)
            self.press_in_dialog("<Control>q")
            self.wait_for(lambda: self.sees("Discard Changes?"))
            self.assertTrue(self.window.get_mapped())
            self.answer("Discard")
            self.wait_for(lambda: not self.window.get_visible_dialog())
            self.open_advanced()
            self.press_in_dialog("<Control>q")
            self.wait_for(lambda: not self.window.get_mapped())

        def test_ctrl_w_closes_the_dialog_before_the_window(self):
            self.assertEqual(app.get_actions_for_accel("<Control>w"), ["win.close-top"])
            self.open_advanced()
            self.press_in_dialog("<Control>w")
            self.wait_for(lambda: not self.window.get_visible_dialog())
            self.assertTrue(self.window.get_mapped())
            self.press_keys("win.close-top")
            self.wait_for(lambda: not self.window.get_mapped())

        def test_choosing_my_ripple_keeps_its_tile_in_place(self):
            """Its colors appear below it, and the settings above it change."""
            self.service.controller._animations["ripple-own"] = replace(ANIMATIONS["aurora"], id="ripple-own", name="My Ripple")
            self.open("keyboard")
            page = self.window._pages["keyboard"][0]
            self.wait_for(lambda: "ripple-own" in page._animation_tiles)
            spin(1000)
            tile, scroll = page._animation_tiles["ripple-own"], page.get_child()
            scroll.get_vadjustment().set_value(600)
            self.assertGreater(scroll.get_vadjustment().get_value(), 0)

            def place():
                return tile.compute_bounds(scroll)[1].get_y()

            def drawn():
                """Scrolling moves the tile only at the next frame, which a busy machine can take long to reach."""
                in_page = tile.compute_bounds(scroll.get_child().get_child())[1].get_y()
                return abs(in_page - scroll.get_vadjustment().get_value() - place()) < 1
            self.wait_for(drawn)
            before, value = place(), scroll.get_vadjustment().get_value()
            tile.set_active(True)
            self.wait_for(lambda: scroll.get_vadjustment().get_value() != value)
            self.assertTrue(self.sees("Wave color"))
            spin(1500)  # the frame clock is slow without a viewer
            self.wait_for(drawn)
            self.assertAlmostEqual(place(), before, delta=1)

        def test_refreshing_keeps_focus_and_scroll(self):
            self.window.set_default_size(360, 400)
            self.wait_for(lambda: self.window.get_width() == 360)
            spin(1500)  # the frame clock is slow without a viewer
            card = self.card("Night")
            card.grab_focus()
            spin(1500)
            scroll = next(self.widgets(Gtk.ScrolledWindow)).get_vadjustment()
            scroll.set_value(scroll.get_value() + 20)
            place = scroll.get_value()
            self.assertGreater(place, 0)
            self.service.controller.set_scenes(self.service.controller.state()["scenes"] + [
                {"id": "new", "name": "New", "refresh_hz": 60}])
            self.wait_for(lambda: self.sees("New"))
            spin(2300)
            self.assertIs(self.window.get_focus(), card)
            self.assertEqual(scroll.get_value(), place)

        def test_new_scene_from_current_settings(self):
            self.open("automation")
            self.button("New Scene").emit("clicked")
            self.wait_for(self.dialog)
            save = next(b for b in self.widgets(Gtk.Button, self.dialog()) if (b.get_label() or "").strip("_") == "Save")
            self.in_dialog("Name").set_text("Wörk")
            self.assertFalse(save.get_sensitive())
            self.in_dialog("Use Current Settings").emit("activated")
            self.assertTrue(save.get_sensitive())
            self.in_dialog("Name").set_text("Work")
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            scene = self.scenes()["work-2"]
            self.assertEqual((scene.name, scene.profile, scene.refresh_hz, scene.lighting, scene.charge_limit),
                             ("Work", "balanced", 165, None, True))
            self.assertTrue(self.sees("Balanced, 165 Hz, Charge limit on"))

        def test_renaming_keeps_the_id_and_the_other_settings(self):
            before = self.scenes()["work"]
            self.edit("Work")
            self.in_dialog("Name").set_text("Office")
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            self.assertEqual(self.scenes()["work"], replace(before, name="Office"))
            self.assertEqual(len(self.scenes()), 4)

        def test_scene_with_limits(self):
            limits = {"ppt_pl1_spl": 90, "ppt_pl2_sppt": 119, "gpu_nv_ctgp": 60, "cpu_temp": 97, "gpu_temp": 87}
            advanced = self.service.controller._advanced
            advanced.values["limits"]["ppt_pl1_spl"]["value"] = 90
            self.service.controller.set_condition("battery", False)

            def row():
                return self.in_dialog("Use My CPU and GPU Limits")
            self.edit("Gaming")
            self.wait_for(lambda: row().get_visible())
            self.assertIn("CPU 90 W, CPU bursts 119 W, CPU 97 °C, GPU 60 W, GPU 87 °C", row().get_subtitle())
            row().set_active(True)
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            self.assertEqual(self.scenes()["gaming"].limits, limits)
            self.assertTrue(self.sees("CPU and GPU limits"))

            # Renaming keeps the saved limits, whatever Advanced Settings has now, and even without the helper.
            advanced.values["limits"]["ppt_pl1_spl"]["value"] = 80
            advanced.values["available"] = False
            self.edit("Gaming")
            self.assertTrue(row().get_active())
            self.in_dialog("Name").set_text("Play")
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            self.assertEqual((self.scenes()["gaming"].name, self.scenes()["gaming"].limits), ("Play", limits))
            advanced.values["available"] = True
            self.edit("Play")
            self.wait_for(lambda: "off and on again" in row().get_subtitle())
            row().set_active(False)
            row().set_active(True)
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            self.assertEqual(self.scenes()["gaming"].limits["ppt_pl1_spl"], 80)

            # The window keeps following the service while the password is asked, then shows what went wrong.
            waiting = []
            advanced.change = lambda _data, done: waiting.append(done)
            self.window.apply_scene("gaming")
            self.wait_for(lambda: waiting and self.window.state["profile"] == "performance")
            waiting[0]("The change was not approved")
            self.wait_for(lambda: self.sees("CPU and GPU limits not set. The change was not approved"))

        def test_scene_offers_limits_only_after_setup(self):
            self.service.controller._advanced.values["available"] = False
            self.edit("Gaming")
            spin(300)
            self.assertFalse(any("My CPU and" in r.get_title()
                                 for r in self.widgets(Adw.SwitchRow, self.dialog())))

        def test_refresh_leaves_a_half_finished_edit_alone(self):
            self.edit("Work")
            self.in_dialog("Name").set_text("Off")
            self.in_dialog("Power mode").set_selected(3)
            self.service.controller.set_scenes([])
            self.service.power.set_profile("power-saver", print_error)
            spin(2300)
            self.assertEqual(self.in_dialog("Name").get_text(), "Off")
            self.assertEqual(self.in_dialog("Power mode").get_selected(), 3)

        def test_failed_save_keeps_the_dialog_and_restores_the_list(self):
            def refuse(_):
                raise ValueError("The service refused")
            set_scenes, self.service.controller.set_scenes = self.service.controller.set_scenes, refuse
            self.open("automation")
            self.button("New Scene").emit("clicked")
            self.wait_for(self.dialog)
            self.in_dialog("Name").set_text("Movies")
            self.in_dialog("Refresh rate").set_selected(1)
            self.press("Save")
            self.wait_for(lambda: self.sees("The service refused"))
            self.wait_for(lambda: not any(r.get_title() == "Movies" for r in self.widgets(Adw.ActionRow)))
            self.service.controller.set_scenes = set_scenes
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            self.assertEqual(self.scenes()["movies"].refresh_hz, 60)

        def test_deleting_a_used_scene_says_so_and_removes_the_rule(self):
            self.set_rules({"trigger": "game", "scene": "gaming"}, {"trigger": "ac", "scene": "work"})
            self.edit("Gaming")
            self.in_dialog("Delete Scene…").emit("activated")
            self.wait_for(lambda: self.sees("The rule “A game is running” uses it and will be turned off"))
            self.window.get_visible_dialog().emit("response::delete", "delete")
            self.wait_for(lambda: "gaming" not in self.scenes())
            self.assertEqual(list(self.rules()), ["ac"])
            self.wait_for(lambda: not self.dialog())

        def test_two_quick_list_choices_both_count(self):
            self.open("automation")
            self.wait_for(lambda: self.sees("Keyboard Alerts"))
            self.row("Low Battery").set_active(True)
            self.row("Very Hot").set_active(True)
            spin(300)
            self.assertEqual(self.service.controller.state()["alerts"], ["low_battery", "hot"])
            self.assertEqual(len(self.service.commands), 2)

        def test_rule_dialogs_set_and_clear_rules(self):
            self.edit("Battery is low")
            self.in_dialog("Scene").set_selected(1)
            self.in_dialog("Below this charge (%)").set_text("35")  # typed, not yet confirmed
            self.press("Save")
            self.wait_for(lambda: self.sees("Travel below 35%"))
            self.edit("Time of day")
            self.in_dialog("Scene").set_selected(4)
            self.press("Save")
            self.wait_for(lambda: self.sees("Night from 22:00 to 07:00"))
            spin(300)
            self.edit("Time of day")
            hour = next(self.widgets(Gtk.SpinButton, self.in_dialog("To")))
            hour.set_text("22")
            save = next(b for b in self.widgets(Gtk.Button, self.dialog()) if b.get_label() == "_Save")
            self.assertFalse(save.get_sensitive())
            hour.set_text("23")
            self.assertTrue(save.get_sensitive())  # also before Enter or Tab
            self.press("Save")
            self.wait_for(lambda: self.sees("Night from 22:00 to 23:00"))
            self.assertEqual(self.rules()["battery_below"].percent, 35)
            self.edit("Time of day")
            self.in_dialog("Scene").set_selected(0)
            self.press("Save")
            self.wait_for(lambda: "time" not in self.rules())

        def test_active_rule_is_explained(self):
            self.set_rules({"trigger": "battery", "scene": "travel"})
            self.wait_for(lambda: self.sees("Travel is on because the laptop is on battery"))
            reason = "Set by Travel, because the laptop is on battery"
            self.open("performance")
            self.assertEqual(self.window._pages["performance"][0]._modes_group.get_description(), reason)
            self.assertEqual(self.row("Refresh rate").get_subtitle(), reason)
            self.open("keyboard")
            self.assertEqual(self.row("Backlight").get_subtitle(), reason)
            self.open("battery")  # Travel leaves the charge limit alone
            self.assertIn("Stops at 80%", self.row("Limit Charging").get_subtitle())
            self.open("performance")
            self.mode("Performance").set_active(True)
            self.wait_for(lambda: not self.window._pages["performance"][0]._modes_group.get_description())
            self.assertEqual(self.row("Refresh rate").get_subtitle(), reason)
            self.open("automation")
            self.assertTrue(self.sees("Active now"))
            self.set_rules()
            self.open("home")
            self.wait_for(lambda: not self.sees("Travel is on because"))

        def test_scene_chosen_over_a_rule_ends_what_home_says_about_the_rule(self):
            self.set_rules({"trigger": "battery", "scene": "night"})
            self.wait_for(lambda: self.sees("Night is on because"))
            self.service.controller.apply_scene("gaming", self.assertIsNone)
            self.wait_for(lambda: not self.sees("Night is on because"))

        def test_rule_with_a_deleted_scene_is_explained(self):
            self.set_rules({"trigger": "battery", "scene": "gone"})
            self.open("automation")
            self.wait_for(lambda: self.sees("its scene was deleted"))

        def test_smart_cooling_setup_and_refresh_rate(self):
            self.service.power.cooling_available = False
            self.service.changed()
            self.open("performance")
            self.wait_for(lambda: self.sees("sudo ~/.local/share/signifer/setup-cooling.sh"))
            self.assertFalse(self.row("Smart Cooling").is_sensitive())
            self.service.power.cooling_available = True
            self.service.changed()
            self.wait_for(lambda: self.row("Smart Cooling").is_sensitive())
            self.assertFalse(self.sees("setup-cooling.sh"))
            self.row("Smart Cooling").set_active(True)
            self.wait_for(lambda: self.sees("Watching the temperature"))
            self.row("Refresh rate").set_selected(0)
            self.wait_for(lambda: self.service.display.refresh_hz == 60)
            self.assertEqual(self.service.commands, [("SetCooling", True), ("SetRefresh", 60)])

        def test_charge_to_full_once_needs_the_limit(self):
            self.open("battery")
            self.wait_for(lambda: self.sees("Charge to Full Once"))
            self.row("Charge to Full Once").set_active(True)
            self.wait_for(lambda: self.sees("Comes back after this full charge"))
            self.assertTrue(self.row("Limit Charging").get_active())
            self.assertFalse(self.service.power.charge_limit)
            self.row("Charge to Full Once").set_active(False)
            self.wait_for(lambda: self.service.power.charge_limit)
            self.service.power.set_charge_limit(False, print_error)
            self.wait_for(lambda: not self.sees("Charge to Full Once"))

        def test_home_shows_two_insights_at_most(self):
            self.service.sensors.read = lambda: replace(
                FakeSensors().read(), gpu_awake=True, firmware_profile="performance")
            self.service.gpu_users = ["Steam"]
            self.service.power.set_profile("performance", print_error)
            self.wait_for(lambda: self.sees("This uses extra power. Apps that have the NVIDIA GPU open: Steam."))
            self.assertFalse(self.sees("165 Hz on battery"))
            self.button("Use Balanced").emit("clicked")
            self.wait_for(lambda: self.sees("The selected mode is not active"))

        def test_insights_stay_quiet_when_nothing_helps(self):
            state = self.service.controller.state()
            state["refresh_hz"] = 60
            self.assertEqual(insights(state, hot=False), {})
            self.assertEqual(list(insights(state, hot=True)), ["cooling"])
            for changes in ({"enabled": True}, {"available": False}):
                self.assertEqual(insights({**state, "cooling": {**state["cooling"], **changes}}, hot=True), {})
            hot = {**state["cooling"], "enabled": True, "level": "hot"}
            state["reading"] |= {"on_ac": True}
            self.assertEqual(insights({**state, "profile": "performance", "cooling": hot}, hot=True), {})

        def test_heat_ignores_spikes_and_short_dips(self):
            heat = Heat()
            self.assertEqual([heat.update(c, t) for t, c in (
                (0, 95), (5, 60), (10, 95), (15, 90), (20, 86), (25, 80), (30, 70), (35, 80), (40, 70), (50, 70))],
                [False] * 4 + [True] * 5 + [False])
            self.assertFalse(heat.update(None, 60))

        def test_cooling_status(self):
            state = {"supported": True, "available": True, "enabled": True, "level": None, "paused": False, "problem": None}
            for changes, text in (({}, "Watching"), ({"level": "warm"}, "Warm"), ({"level": "hot"}, "Hot"),
                                  ({"paused": True}, "because you changed"), ({"enabled": False}, "Off"),
                                  ({"supported": False, "available": False}, "Needs TuneD"),
                                  ({"problem": "No sensor", "level": "hot"}, "No sensor")):
                self.assertIn(text, cooling_status({**state, **changes}))

        # Own animations

        def own(self):
            return {a["id"]: a for a in self.service.controller.state()["own_animations"]}

        def edit_sparks(self, *more):
            self.service.controller.set_animations([SPARKS, *more])
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Sparks"))
            self.pencil("Sparks").emit("clicked")
            self.wait_for(self.dialog)

        def answer(self, text):
            found = lambda: [b for b in self.widgets(Gtk.Button, self.window.get_visible_dialog())
                             if (b.get_label() or "").strip("_") == text]
            self.wait_for(found)
            found()[0].emit("clicked")

        def pencil(self, name):
            return next(b for b in self.widgets(Gtk.Button) if b.get_tooltip_text() == f"Edit {name}")

        def frames(self):
            return list(self.widgets(FrameRow, self.dialog()))

        def frame_button(self, index, action):
            row = self.frames()[index]
            row.set_expanded(True)
            self.wait_for(lambda: any(b.get_tooltip_text() == action for b in self.widgets(Gtk.Button, row)))
            return next(b for b in self.widgets(Gtk.Button, row) if b.get_tooltip_text() == action)

        def times(self, index):
            self.frame_button(index, "Delete")
            return list(self.widgets(Adw.SpinRow, self.frames()[index]))

        def test_new_animation_is_saved_then_played(self):
            self.service.controller.set_lighting({**RED, "brightness": 1})
            self.open("keyboard")
            self.wait_for(lambda: self.button("Breathing", Gtk.ToggleButton).get_active())
            self.button("New Animation").emit("clicked")
            self.wait_for(self.dialog)
            save = next(b for b in self.widgets(Gtk.Button, self.dialog()) if (b.get_label() or "").strip("_") == "Save")
            self.assertFalse(save.get_sensitive())
            self.assertEqual(len(self.frames()), 2)
            self.in_dialog("Name").set_text("Lagoon")
            self.press("Save")
            self.wait_for(lambda: len(self.service.commands) == 2)
            self.assertEqual([method for method, _ in self.service.commands], ["SetAnimations", "SetLighting"])
            self.assertEqual(self.service.commands[1][1], {"kind": "animated", "id": "my-lagoon", "brightness": 1})
            self.assertEqual(len(self.own()["my-lagoon"]["frames"]), 2)
            self.wait_for(lambda: not self.dialog() and self.button("Lagoon", Gtk.ToggleButton).get_active())

        def test_editing_the_animation_that_is_playing_is_not_a_new_choice(self):
            self.edit_sparks()
            self.service.controller.set_lighting({"kind": "animated", "id": "my-sparks", "brightness": 2})
            self.wait_for(lambda: (self.window.state["lighting"] or {}).get("id") == "my-sparks")
            self.in_dialog("Name").set_text("Embers")
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            spin(500)
            self.assertEqual([method for method, _ in self.service.commands], ["SetAnimations"])

        def open_advanced(self):
            self.open("performance")
            self.wait_for(lambda: self.sees("Advanced Settings"))
            self.row("Advanced Settings").emit("activated")
            self.wait_for(lambda: self.dialog() and self.in_dialog("Max Power").is_sensitive())

        def test_advanced_changes_are_sent_and_shown(self):
            self.open_advanced()
            self.assertEqual(self.service.commands, [])
            self.assertFalse(self.in_dialog("Fast Charging").is_sensitive())  # the charge limit is on
            lasting = self.in_dialog("CPU power, lasting (watts)")
            lasting.set_value(200)
            self.assertEqual(lasting.get_value(), 115)
            self.in_dialog("CPU power, short bursts (watts)").set_value(100)
            self.assertEqual(self.in_dialog("CPU power, short bursts (watts)").get_value(), 115)
            self.in_dialog("Custom Limits").set_active(True)
            self.wait_for(lambda: self.service.commands and self.in_dialog("Custom Limits").is_sensitive())
            method, change = self.service.commands[0]
            self.assertEqual((method, change["mode"], change["limits"]["ppt_pl1_spl"], change["limits"]["ppt_pl2_sppt"]),
                             ("SetAdvanced", "custom", 115, 115))
            self.assertTrue(self.in_dialog("Custom Limits").get_active())
            self.in_dialog("Custom Limits").set_active(False)
            self.wait_for(lambda: len(self.service.commands) == 2)
            self.assertEqual(self.service.commands[1][0], "SetProfile")  # needs no password

        def test_advanced_follows_other_changes_and_keeps_edited_limits(self):
            self.open_advanced()
            lasting = self.in_dialog("CPU power, lasting (watts)")
            lasting.set_value(100)
            self.in_dialog("Fn Lock").set_active(False)
            self.wait_for(lambda: self.service.commands and self.in_dialog("Fn Lock").is_sensitive())
            self.service.controller._advanced.change = lambda _data, done: done("Nothing changed")
            self.in_dialog("Custom Limits").set_active(True)
            self.wait_for(lambda: self.in_dialog("Custom Limits").is_sensitive())
            self.service.controller._advanced.values |= {"fn_lock": True, "mode": "max-power"}  # not by this window
            self.wait_for(lambda: self.in_dialog("Max Power").get_active() and self.in_dialog("Fn Lock").get_active())
            self.assertEqual((lasting.get_value(), len(self.service.commands)), (100, 2))

        def test_cancelled_password_puts_the_switch_back(self):
            self.service.controller._advanced.change = lambda _data, done: done("Nothing changed")
            self.open_advanced()
            self.in_dialog("Max Power").set_active(True)
            self.wait_for(lambda: not self.in_dialog("Max Power").get_active()
                          and self.in_dialog("Max Power").is_sensitive())
            self.wait_for(lambda: self.sees("Nothing changed"))

        def test_advanced_needs_setup(self):
            self.service.controller._advanced.values["available"] = False
            self.open("performance")
            self.wait_for(lambda: self.sees("Advanced Settings"))
            self.row("Advanced Settings").emit("activated")
            self.wait_for(lambda: self.sees("setup-advanced.sh"))
            self.assertFalse(self.in_dialog("Max Power").is_sensitive())

        def test_failed_animation_save_keeps_the_editor_and_plays_nothing(self):
            def refuse(_):
                raise ValueError("The service refused")
            self.edit_sparks()
            self.service.controller.set_animations = refuse
            self.in_dialog("Name").set_text("Embers")
            self.press("Save")
            self.wait_for(lambda: self.sees("The service refused"))
            spin(500)
            self.assertEqual([method for method, _ in self.service.commands], ["SetAnimations"])
            self.assertEqual(self.in_dialog("Name").get_text(), "Embers")

        def test_frames_can_be_moved_copied_and_deleted(self):
            self.edit_sparks()
            red, blue = (row.frame for row in self.frames())
            shown = lambda: [row.frame for row in self.frames()]
            self.assertFalse(self.frame_button(0, "Move Up").get_sensitive())
            self.frame_button(0, "Move Down").emit("clicked")
            self.assertEqual(shown(), [blue, red])
            self.assertEqual([row.get_title() for row in self.frames()], ["Frame 1", "Frame 2"])
            self.frame_button(1, "Duplicate").emit("clicked")
            self.assertEqual(shown(), [blue, red, red])
            self.frame_button(0, "Delete").emit("clicked")
            self.frame_button(0, "Delete").emit("clicked")
            self.assertEqual(shown(), [red])
            self.assertFalse(self.frame_button(0, "Delete").get_sensitive())
            add = self.button("Add Frame")
            for _ in range(MAX_FRAMES - 1):
                add.emit("clicked")
            self.assertEqual(len(self.frames()), MAX_FRAMES)
            self.assertFalse(add.get_sensitive())
            self.assertFalse(self.frame_button(0, "Duplicate").get_sensitive())

        def test_a_frame_cannot_be_too_short(self):
            self.edit_sparks()
            hold, fade = self.times(0)
            hold.set_value(0)
            self.assertEqual(self.frames()[0].frame["hold_ms"], 200)
            fade.set_value(0.1)
            hold.set_value(0)
            self.assertEqual((self.frames()[0].frame["hold_ms"], self.frames()[0].frame["fade_ms"]), (100, 100))
            hold.set_text("1.5")  # typed, not yet confirmed
            self.press("Save")
            self.wait_for(lambda: not self.dialog())
            self.assertEqual(self.own()["my-sparks"]["frames"][0]["hold_ms"], 1500)

        def test_leaving_the_editor_asks_only_after_a_change(self):
            self.edit_sparks()
            self.press("Cancel")
            self.wait_for(lambda: not self.dialog())
            self.edit_sparks()
            dialog = self.dialog()
            self.times(1)[0].set_value(2)
            for leave in (lambda: self.press("Cancel"), dialog.close, self.window.close):
                leave()
                self.wait_for(lambda: self.sees("Discard Changes?"))
                self.window.get_visible_dialog().close()
                self.wait_for(lambda: self.window.get_visible_dialog() is dialog)
                self.assertEqual(self.frames()[1].frame["hold_ms"], 2000)
            dialog.close()
            self.wait_for(lambda: self.sees("Discard Changes?"))
            self.answer("Discard")
            self.wait_for(lambda: dialog not in list(self.window.get_dialogs()))
            self.assertEqual(self.service.commands, [])

        def test_deleting_a_used_animation_says_so_and_keeps_its_colors(self):
            self.service.controller.set_animations([SPARKS])
            scenes = self.service.controller.state()["scenes"]
            lighting = {"kind": "animated", "id": "my-sparks", "brightness": 2}
            self.service.controller.set_scenes([{**scenes[0], "lighting": lighting}, *scenes[1:]])
            self.service.controller.set_lighting(lighting)
            self.edit_sparks()
            self.in_dialog("Delete Animation…").emit("activated")
            self.wait_for(lambda: self.sees(
                "The scene “Travel” uses it and will show its first colors instead"))
            self.answer("Delete")
            self.wait_for(lambda: not self.own())
            self.wait_for(lambda: not self.window.get_visible_dialog() and not self.sees("Sparks"))
            self.wait_for(lambda: self.button("Static", Gtk.ToggleButton).get_active())
            spin(400)
            self.assertEqual(self.service.commands, [("SetAnimations", [])])

        def test_gallery_follows_changed_frames_and_keeps_focus(self):
            self.service.controller.set_animations([SPARKS])
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Sparks"))
            swatch = self.button("Sparks", Gtk.ToggleButton).swatch
            self.assertEqual(swatch._colors, ((255, 0, 0),) * 2 + ((0, 0, 255),) * 2)
            self.pencil("Sparks").grab_focus()
            self.service.controller.set_animations([{**SPARKS, "name": "Embers", "frames": SPARKS["frames"][:1]}])
            self.wait_for(lambda: self.sees("Embers"))
            self.assertEqual(swatch._colors, ((255, 0, 0),) * 4)
            self.assertIs(self.window.get_focus(), self.pencil("Embers"))
            self.assertEqual(look("my-gone", {}), look("unknown", {}))

        def test_live_animations_say_what_they_follow(self):
            for id, text in (("temperature", "Temperature follows the CPU temperature"),
                             ("music", "Music follows what the laptop plays, not the microphone"),
                             ("ripple-dark", "never which key")):
                self.service.controller._animations[id] = replace(ANIMATIONS["aurora"], id=id, name=id.capitalize())
                self.service.controller.set_lighting({"kind": "animated", "id": id, "brightness": 2})
                self.open("keyboard")
                self.wait_for(lambda: self.sees(text))

        def test_keyboard_picture_moves_with_the_lighting(self):
            c = self.service.controller
            c.set_animations([SPARKS])
            c.set_lighting(RED)
            self.open("keyboard")
            page = self.window._pages["keyboard"][0]
            picture = page._preview
            self.wait_for(lambda: picture.playing)
            timer, first = picture._timer, picture._frame
            self.wait_for(lambda: picture._frame != first)
            self.window.refresh()
            spin(300)
            self.assertEqual(picture._timer, timer)  # reading the same state again does not begin it again
            self.assertEqual(picture._look[0], RED["colors"])
            self.open("home")
            self.wait_for(lambda: not picture.playing)
            self.open("keyboard")
            self.wait_for(lambda: picture.playing)
            for lighting in ({**RED, "effect": "static"}, {"kind": "off"}):
                c.set_lighting(lighting)
                self.wait_for(lambda: not picture.playing)
                c.set_lighting({"kind": "animated", "id": "my-sparks"})
                self.wait_for(lambda: picture.playing)
            c._lights.set_condition("locked", True)
            self.window.refresh()
            self.wait_for(lambda: not picture.playing)
            self.assertIsNone(picture._frame)

        def test_picture_mirrors_lighting_that_follows_typing(self):
            c, shown = self.service.controller, ((9, 8, 7),) * 4
            c._animations["ripple-dark"] = replace(ANIMATIONS["aurora"], id="ripple-dark", name="Dark Ripple",
                                                   render=lambda _seconds: shown)
            c.set_lighting({"kind": "animated", "id": "ripple-dark", "brightness": .1})
            self.open("keyboard")
            page = self.window._pages["keyboard"][0]
            self.wait_for(lambda: page._preview._frame == shown)
            shown = ((200, 0, 0),) + ((0, 0, 0),) * 3
            self.wait_for(lambda: page._preview._frame == shown)
            self.assertEqual(page._brightness.get_selected_item().get_string(), "Minimum")
            page._brightness.set_selected(1)
            self.wait_for(lambda: self.service.commands)
            self.assertEqual(self.service.commands[-1][1]["brightness"], .4)
            c.set_lighting({"kind": "off"})
            self.wait_for(lambda: not page._preview.playing)
            spin(200)
            self.assertIsNone(page._preview._frame)  # not even from a late answer

        def test_tile_plays_while_looked_at_and_chooses_nothing(self):
            self.service.controller.set_animations([SPARKS])
            self.open("keyboard")
            self.wait_for(lambda: self.sees("Sparks"))
            for name in ("Wave Left", "Breathing", "Aurora", "Sparks"):
                for flag in (Gtk.StateFlags.PRELIGHT, Gtk.StateFlags.FOCUS_VISIBLE):
                    with self.subTest(name=name, flag=flag):
                        tile = self.button(name, Gtk.ToggleButton)
                        still = tile.swatch._colors
                        tile.cell.set_state_flags(flag, False)
                        self.assertTrue(tile.swatch.playing)
                        first = tile.swatch._frame
                        self.wait_for(lambda: tile.swatch._frame != first)
                        tile.cell.unset_state_flags(flag)
                        self.assertFalse(tile.swatch.playing)
                        self.assertIsNone(tile.swatch._frame)
                        self.assertEqual(tile.swatch._colors, still)
            tile.cell.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
            self.service.controller.set_animations([])  # the tile goes away while it plays
            self.wait_for(lambda: not self.sees("Sparks"))
            self.assertFalse(tile.swatch.playing)
            spin(300)
            self.assertEqual(self.service.commands, [])

        def test_pictures_stand_still_when_animations_are_off(self):
            settings = Gtk.Settings.get_default()
            self.addCleanup(settings.set_property, "gtk-enable-animations", True)
            self.service.controller.set_lighting(RED)
            self.open("keyboard")
            picture, tile = self.window._pages["keyboard"][0]._preview, self.button("Aurora", Gtk.ToggleButton)
            self.wait_for(lambda: picture.playing)
            settings.set_property("gtk-enable-animations", False)
            self.wait_for(lambda: not picture.playing)
            tile.cell.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
            self.assertFalse(tile.swatch.playing)

        def test_scene_with_auto_ripple_is_marked(self):
            c, id = self.service.controller, "ripple-auto"
            c._animations[id] = replace(ANIMATIONS["aurora"], id=id, name="Auto Ripple")
            c.set_scenes([{"id": "waves", "name": "Waves", "lighting": {"kind": "animated", "id": id}},
                          {"id": "calm", "name": "Calm", "lighting": {"kind": "off"}}])
            self.wait_for(lambda: self.sees("Waves"))
            self.assertFalse(self.card("Waves").has_css_class("current"))
            self.card("Waves").activate()
            self.wait_for(lambda: self.card("Waves").has_css_class("current"))
            self.assertIn("colors", c.state()["lighting"])
            self.assertFalse(self.card("Calm").has_css_class("current"))
            self.card("Calm").activate()
            self.wait_for(lambda: self.card("Calm").has_css_class("current"))
            self.assertFalse(self.card("Waves").has_css_class("current"))

        def test_slow_choices_do_not_jump_back(self):
            waiting, power = [], self.service.power
            for name in ("set_profile", "set_charge_limit"):
                setattr(power, name, lambda value, done, real=getattr(power, name): waiting.append(
                    lambda: real(value, done)))
            self.open("performance")
            self.mode("Performance").set_active(True)
            self.wait_for(lambda: waiting)
            self.service.changed()  # the service still reports the old mode
            spin(400)
            self.assertTrue(self.mode("Performance").get_active())
            self.open("battery")
            self.row("Limit Charging").set_active(False)
            self.wait_for(lambda: len(waiting) == 2)
            waiting.pop(0)()
            self.service.changed()
            spin(400)
            self.assertFalse(self.row("Limit Charging").get_active())
            waiting.pop()()
            self.service.power.set_profile = lambda *_: self.fail("sent twice")
            spin(400)
            self.assertFalse(self.row("Limit Charging").get_active())
            self.service.controller.set_lighting(RED)
            self.service.power.profile = self.service.power.tuned = "power-saver"  # and it follows again
            self.service.changed()
            self.open("performance")
            self.wait_for(lambda: self.mode("Power Saver").get_active())

        def test_service_that_is_away_is_explained_without_bus_text(self):
            self.open("battery")
            self.service.stop()
            self.window.set_charge_limit(False)
            self.wait_for(lambda: self.sees("The background service is not answering"))
            self.assertFalse(self.sees("freedesktop"))

        def test_service_without_a_new_switch_is_called_older(self):
            self.service.connection.unregister_object(self.service.object)
            older = Gio.DBusNodeInfo.new_for_xml(bus.XML.replace("SetDarkWhenAway", "Other")).interfaces[0]
            self.service.object = self.service.connection.register_object(bus.PATH, older, self.service.handle, None, None)
            self.open("keyboard")
            self.row("Turn Off Light While Away").set_active(True)
            self.wait_for(lambda: self.sees("The background service is an older version"))

        def test_lighting_that_follows_something_has_its_own_group(self):
            self.service.controller._animations["paint"] = replace(ANIMATIONS["aurora"], id="paint", name="Paint")
            self.open("keyboard")
            page = self.window._pages["keyboard"][0]
            self.service.changed()
            self.wait_for(lambda: "paint" in page._animation_tiles)
            tiles = page._animation_tiles
            self.assertIs(tiles["paint"].cell.get_parent(), page._live)
            self.assertIs(tiles["aurora"].cell.get_parent(), page._animations)
            self.assertIn("never which key", tiles["paint"].cell.get_tooltip_text())
            del self.service.controller._animations["paint"]
            self.service.changed()
            self.wait_for(lambda: "paint" not in page._animation_tiles)

        def test_own_ripple_colors(self):
            self.service.controller._animations["ripple-own"] = replace(ANIMATIONS["aurora"], id="ripple-own", name="My Ripple")
            self.open("keyboard")
            page = self.window._pages["keyboard"][0]
            self.wait_for(lambda: "ripple-own" in page._animation_tiles)
            self.assertFalse(page._pair_group.get_visible())
            page._animation_tiles["ripple-own"].set_active(True)
            self.wait_for(lambda: self.service.commands)
            self.assertTrue(page._pair_group.get_visible())
            page._pair_buttons[1].set_rgba(rgba((0, 255, 0)))
            self.wait_for(lambda: len(self.service.commands) == 2)
            wanted = {"kind": "animated", "id": "ripple-own", "brightness": 2, "colors": [[0, 0, 90], [0, 255, 0]]}
            self.assertEqual(self.service.commands[1][1], wanted)
            self.assertEqual(page._animation_tiles["ripple-own"].swatch._colors[1], (0, 255, 0))

        # Accessibility

        def tab(self):
            """What Tab reaches, until it comes back or stays where it is."""
            reached = []
            while True:
                self.window.child_focus(Gtk.DirectionType.TAB_FORWARD)
                focus = self.window.get_focus()
                if focus in reached:
                    return reached
                reached.append(focus)

        def test_tab_reaches_what_comes_after_the_readings(self):
            for page, title in ("battery", "Limit Charging"), ("performance", "Advanced Settings"):
                self.open(page)
                self.wait_for(lambda: self.row(title).get_mapped() and not self.window.views.get_transition_running())
                self.window.set_focus(None)
                self.assertIn(self.row(title), self.tab(), page)

        def access_keys(self, parent):
            keys = {(label.get_mnemonic_keyval(), label.get_text()) for label in self.widgets(Gtk.Label, parent)
                    if label.get_mnemonic_keyval() != Gdk.KEY_VoidSymbol}
            self.assertEqual(len({Gdk.keyval_to_lower(key) for key, _ in keys}), len(keys), keys)
            return {text for _, text in keys}

        def test_access_keys_do_not_clash(self):
            c = self.service.controller
            c._animations["ripple-own"] = replace(ANIMATIONS["aurora"], id="ripple-own", name="My Ripple")
            c.set_scenes([{"id": "a", "name": "My_Scene", "profile": "performance"}])
            self.open("keyboard")
            self.window._pages["keyboard"][0]._match.set_expanded(True)
            for lighting, more in ((RED, {"Use One Color", "Speed"}), (
                    {"kind": "animated", "id": "ripple-own", "brightness": 2}, {"Background color", "Wave color"})):
                c.set_lighting(lighting)
                self.wait_for(lambda: more <= self.access_keys(self.window.views.get_visible_child()))
            for page, some in (("home", {"Use 60 Hz"}), ("battery", {"Limit Charging", "Charge to Full Once"}),
                               ("performance", {"Power Saver", "Smart Cooling", "Refresh rate", "Advanced Settings"}),
                               ("automation", {"Low Battery", "Battery is low", "Plugged in"})):
                self.open(page)
                self.assertLessEqual(some, self.access_keys(self.window.views.get_visible_child()))
            self.assertTrue(self.sees("My_Scene"))
            for title in "My_Scene", "Battery is low", "Time of day":
                row = next(r for r in self.widgets(Adw.ActionRow)
                           if title in (r.get_title(), r.get_title().replace("_", "")))
                row.emit("activated")
                self.wait_for(self.dialog)
                if title != "My_Scene":
                    self.in_dialog("Scene").set_selected(1)
                self.assertLessEqual({"Cancel", "Save"}, self.access_keys(self.dialog()))
                self.dialog().force_close()
                self.wait_for(lambda: not self.window.get_visible_dialog())
            self.open_advanced()
            self.assertLessEqual({"Max Power", "Fn Lock", "Apply Limits"}, self.access_keys(self.dialog()))

        def heard(self):
            """What a screen reader is told."""
            said = []
            self.window.announce = lambda text, _priority: said.append(text)
            self.window.is_active = lambda: True
            return said

        def test_changes_are_announced_once(self):
            said, c = self.heard(), self.service.controller
            self.service.power.set_charge_limit = lambda _, done: done("The battery refused")
            self.window.set_charge_limit(False)
            self.wait_for(lambda: said == ["The battery refused"])
            c.set_lighting(RED)
            c.keyboard_failed("The keyboard was unplugged")
            self.wait_for(lambda: said[1:] == ["The keyboard was unplugged"])
            self.set_rules({"trigger": "battery", "scene": "travel"})
            self.wait_for(lambda: said[2:] == ["Travel is on because the laptop is on battery"])
            self.set_rules()
            self.wait_for(lambda: said[3:] == ["Travel is off again"])
            self.window.refresh()
            spin(300)
            self.assertEqual(len(said), 4)

        def test_dialogs_and_games_announce_what_happens(self):
            said = self.heard()
            self.service.controller._advanced.change = lambda _data, done: done("Nothing changed")
            self.open_advanced()
            self.in_dialog("Fn Lock").set_active(False)
            self.wait_for(lambda: said == ["Waiting for your password", "Nothing changed"])
            self.window.get_visible_dialog().force_close()
            self.wait_for(lambda: not self.window.get_visible_dialog())
            game = self.play("snake")
            game._key_pressed(None, Gdk.KEY_Up, 111, 0)
            self.wait_for(lambda: said[2:] == ["Score: 0"])

        def test_focus_stays_in_a_dialog_that_waits(self):
            waiting = []
            self.service.controller._advanced.change = lambda _data, done: waiting.append(done)
            self.open_advanced()
            dialog, row = self.dialog(), self.in_dialog("Fn Lock")
            row.grab_focus()
            row.set_active(False)
            self.wait_for(lambda: waiting)
            self.wait_for(lambda: self.window.get_focus())  # without it, Escape would not close the dialog
            self.assertTrue(self.window.get_focus().is_ancestor(dialog))
            waiting[0](None)
            self.wait_for(lambda: self.window.get_focus() is row)

        def test_focus_stays_near_what_goes_away(self):
            self.button("Use 60 Hz").grab_focus()
            self.button("Use 60 Hz").emit("clicked")
            self.wait_for(lambda: isinstance(self.window.get_focus(), SceneCard))
            set_scenes = self.service.controller.set_scenes
            def refuse(_):
                raise ValueError("The service refused")
            self.service.controller.set_scenes = refuse
            self.edit("Work")
            save = next(b for b in self.widgets(Gtk.Button, self.dialog()) if b.get_label() == "_Save")
            save.grab_focus()
            save.emit("clicked")
            self.wait_for(lambda: self.sees("The service refused") and self.window.get_focus() is save)
            self.service.controller.set_scenes = set_scenes
            self.dialog()._delete()
            self.wait_for(lambda: self.window.get_focus() is self.button("New Scene"))

        def test_twice_the_text_size_fits_in_a_narrow_window(self):
            settings = Gtk.Settings.get_default()
            self.addCleanup(settings.set_property, "gtk-xft-dpi", settings.get_property("gtk-xft-dpi"))
            settings.set_property("gtk-xft-dpi", 2 * 96 * 1024)
            self.wait_for(lambda: self.window._narrow)

            def least(widget):
                return widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            for page, *_ in self.window._pages.values():
                self.assertLessEqual(least(page), 360, page)
            home, updates = self.window._pages["home"][0], self.window.updates
            self.updatable()
            updates.look()
            self.wait_for(lambda: self.sees("Check for updates once a day?"))
            self.assertLessEqual(least(home), 360)
            self.offer_on_home("sleep .3; echo 'Could not reach GitHub. Check your internet connection' >&2; exit 1")
            self.button("Update").emit("clicked")
            self.assertLessEqual(least(home), 360)
            self.wait_for(lambda: self.sees("Could not reach GitHub"))
            self.assertLessEqual(least(home), 360)
            self.window.edit_animation()
            self.wait_for(self.dialog)
            self.frames()[0].set_expanded(True)
            self.assertLessEqual(least(self.dialog().get_child()), 360)
            title = next(l for l in self.widgets(Gtk.Label, self.dialog()) if l.get_text() == "New Animation")
            self.assertGreater(title.get_lines(), 1)

        def test_editor_stands_still_when_animations_are_off(self):
            settings = Gtk.Settings.get_default()
            self.addCleanup(settings.set_property, "gtk-enable-animations", True)
            settings.set_property("gtk-enable-animations", False)
            self.window.edit_animation()
            dialog = self.window.get_visible_dialog()
            for microseconds in 700_000, 1_400_000:
                dialog._play(None, type("Clock", (), {"get_frame_time": lambda _: microseconds})())
                self.assertEqual([list(color) for color in dialog._preview._look[0]], dialog._rows[0].frame["colors"])

        def test_scene_is_in_use_only_with_its_limits(self):
            c, limits = self.service.controller, {"ppt_pl1_spl": 90}
            c.set_condition("battery", False)
            self.service.sensors.read = lambda: replace(FakeSensors().read(), on_ac=True, firmware_profile=(
                c._advanced.values["mode"] or "balanced"))
            c.set_scenes([{"id": "plain", "name": "Plain", "profile": "balanced"},
                          {"id": "fast", "name": "Fast", "profile": "balanced", "limits": limits},
                          {"id": "only", "name": "Only", "limits": limits}])

            def used():
                return [name for name in ("Plain", "Fast", "Only") if self.card(name).has_css_class("current")]
            self.wait_for(lambda: self.sees("Only") and used() == ["Plain"])
            self.card("Fast").activate()
            self.wait_for(lambda: used() == ["Fast", "Only"])
            c.set_advanced({"mode": "custom", "limits": {"ppt_pl1_spl": 80}}, print_error)
            self.wait_for(lambda: used() == [])

        def test_current_settings_include_the_limits_in_use(self):
            c = self.service.controller
            c.set_scenes([{"id": "a", "name": "Fast", "profile": "balanced", "limits": {"ppt_pl1_spl": 100}}])
            for mode, watts in (None, None), ("custom", 80):
                c._advanced.values["mode"] = mode
                c._advanced.values["limits"]["ppt_pl1_spl"]["value"] = 80
                self.edit("Fast")
                row = self.in_dialog("Use My CPU and GPU Limits")
                self.assertTrue(row.get_active())
                self.in_dialog("Use Current Settings").emit("activated")
                self.wait_for(lambda: row.get_active() == bool(mode)
                              and (self.dialog()._limits or {}).get("ppt_pl1_spl") == watts)
                self.dialog().force_close()
                self.wait_for(lambda: not self.window.get_visible_dialog())

        # History

        def chart(self):
            return next(self.widgets(History))

        def test_history_is_fetched_only_when_its_page_is_shown(self):
            spin(300)
            self.assertEqual(self.service.history_reads, 0)
            now = time.time()
            self.service.history = {**NO_HISTORY, "battery": [[now - 7200, 80], [now - 3600, 42], [now - 60, 51]],
                                    "temperature": [[now - 600, 88], [now - 60, 62]]}
            self.open("battery")
            self.wait_for(lambda: self.chart().summary)
            self.assertEqual(self.chart().summary, "Battery level over 24 hours: now 51%, lowest 42%")
            self.assertTrue(self.sees("No sleep on battery recorded yet"))
            self.open("performance")
            self.wait_for(lambda: self.chart().summary ==
                          "CPU temperature since you logged in: now 62 °C, highest 88 °C")
            self.assertTrue(self.sees("Since you logged in"))
            spin(2300)  # past a refresh
            self.assertEqual(self.service.history_reads, 2)
            self.assertTrue(self.window._history_timer)
            self.open("home")
            self.assertFalse(self.window._history_timer)
            self.open("battery")
            self.window.set_visible(False)
            spin(100)
            self.assertFalse(self.window._history_timer)

        def test_missing_history_is_explained(self):
            self.service.history = None
            self.open("battery")
            self.wait_for(lambda: self.sees("The history can’t be read right now"))
            self.assertFalse(self.sees("No sleep on battery"))
            self.assertTrue(self.sees("64%"))
            self.service.history = NO_HISTORY
            self.open("performance")
            self.wait_for(lambda: self.sees("No readings yet"))

        def test_time_left_comes_from_the_recent_average(self):
            self.service.history = {**NO_HISTORY, "recent": {"charging": False, "watts": 15.0, "minutes": 10}}
            self.open("battery")
            self.wait_for(lambda: self.sees("About 3 h 5 min"))  # 46.7 Wh
            self.assertTrue(self.sees("At 15.0 W, the average of the last 10 minutes"))
            values = vars(self.service.sensors.read())
            self.service.sensors.read = lambda: Reading(**values | {"on_ac": True, "charging": False})
            self.service.changed()
            self.wait_for(lambda: not self.sees("Time left"))

        def test_no_time_left_before_there_is_an_average(self):
            self.open("battery")
            self.wait_for(lambda: self.sees("No readings yet"))
            self.assertFalse(self.sees("Time left"))

        def test_time_until_charged(self):
            reading = {"charging": True, "on_ac": True, "battery_wh": 36.0, "battery_pct": 50}
            recent = {"charging": True, "watts": 36.0, "minutes": 5}

            def text(target, **values):
                return time_left({**reading, **values}, recent, target)
            self.assertIsNone(text(None))
            title, detail, value = text(80)
            self.assertEqual((title, value), ("Time until the charge limit", "About 35 min"))
            self.assertNotIn("slows down", detail)
            title, detail, value = text(100)
            self.assertEqual((title, value), ("Time until full", "About 1 h 0 min"))
            self.assertIn("slows down", detail)
            self.assertEqual(text(80, battery_pct=79, battery_wh=57.0)[2], "Less than 5 min")
            for target, values in ((80, {"battery_pct": 80}), (80, {"battery_pct": 93}), (100, {"battery_pct": 100}),
                                   (100, {"battery_pct": 0, "battery_wh": 0.0}), (100, {"battery_pct": None}),
                                   (100, {"battery_wh": None}), (100, {"charging": False}),
                                   (100, {"charging": False, "on_ac": False}), (100, {"charging": None})):
                self.assertIsNone(text(target, **values), values)
            self.assertIsNone(time_left(reading, None, 100))

        def test_sleep_report_shows_the_newest_first(self):
            self.service.history = {**NO_HISTORY, "sleeps": [
                {"start": 1766000000 + day * 86400, "end": 1766028800 + day * 86400, "asleep_s": 28500,
                 "lost_pct": day, "watts": day / 4} for day in range(7)]}
            self.open("battery")
            self.wait_for(lambda: self.sees("6.0% lost"))
            values = [label.get_label() for label in self.widgets(Gtk.Label) if label.get_label().endswith("% lost")]
            self.assertEqual(values, ["6.0% lost", "5.0% lost", "4.0% lost", "3.0% lost", "2.0% lost"])

        def test_only_a_costly_sleep_is_pointed_out(self):
            sleep = {"start": 0, "end": 30000, "asleep_s": 28500, "lost_pct": 4, "watts": 1}
            self.assertEqual(sleep_texts(sleep)[1:], ("7 h 55 min asleep, 1.0 W on average", "4.0% lost"))
            self.assertIn("More than usual for sleep", sleep_texts({**sleep, "watts": 1.2})[1])

        def test_line_breaks_over_long_gaps(self):
            self.assertEqual(segments([[0, 1], [1800, 2], [3601, 3]]), [[[0, 1], [1800, 2]], [[3601, 3]]])
            self.assertEqual(segments([]), [])
            self.assertEqual(len(segments([[0, 80], [36000, 79.5], [72000, 60]], steady=1.5)), 2)

        def test_release_notes_are_plain_text(self):
            self.assertEqual(plain("## New\r\n- **Logo:** see [this](https://example.org) `now`\n  * more\x00\u202e\n"),
                             "New\n• Logo: see this now\n  • more")
            self.assertEqual(plain("x" * 100).split("\u200b"), ["x" * 40, "x" * 40, "x" * 20])  # it can be wrapped

        def test_scene_ids_are_unique_and_valid(self):
            state = {"scenes": [{"id": "night"}, {"id": "night-2"}], "rules": [{"scene": "gone"}]}
            for name, id in (("Night", "night-3"), ("Gone", "gone-2"), ("日本", "scene"), ("  Café & Co ", "cafe-co"),
                             ("a" * 40, "a" * 30)):
                self.assertEqual(new_id(name, state), id)


if __name__ == "__main__":
    unittest.main()
