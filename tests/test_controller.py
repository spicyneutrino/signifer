import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from gi.repository import GLib

from legion_controls.model import Animated, Builtin, HardwareError, lighting_from_dict, lighting_to_dict
from legion_controls.service.controller import Controller
from legion_controls.service.animations import ANIMATIONS
from legion_controls.service.fake import FakeDisplay, FakeGames, FakePlayer, FakePower, FakeSensors

RED = {"kind": "builtin", "effect": "static", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 2}
AURORA = {"kind": "animated", "id": "aurora", "brightness": 2}


class ControllerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sub" / "config.json"
        self.player, self.power, self.display, self.games = FakePlayer(), FakePower(), FakeDisplay(), FakeGames()
        self.sensors = FakeSensors()

    def make(self):
        controller = Controller(self.sensors, self.power, self.player, self.display, self.games, lambda: [],
                                ANIMATIONS, self.path, lambda: None)
        self.power._changed, self.games.changed = controller.power_changed, controller.games_changed
        return controller

    def started(self):
        controller = self.make()
        controller.start()
        controller.set_condition("battery", False)
        controller.tick()
        self.addCleanup(lambda: controller._timer and GLib.source_remove(controller._timer))
        return controller

    def read(self, **values):
        reading = replace(FakeSensors().read(), on_ac=True, **values)
        self.sensors.read = lambda: reading

    def test_first_start_leaves_keyboard_alone(self):
        self.make().reapply()
        self.assertEqual(self.player.shown, [])

    def test_lighting_survives_restart(self):
        self.make().set_lighting(RED)
        self.player.shown.clear()
        self.make().reapply()
        self.assertEqual(self.player.shown, [Builtin("static", ((255, 0, 0),) * 4)])

    def test_animation_pauses_on_battery_unless_turned_off(self):
        c = self.make()
        c.set_condition("battery", True)
        c.set_lighting(AURORA)
        self.assertTrue(self.player.paused)
        self.assertEqual(c.state()["paused"], ["battery"])
        c.set_pause_on_battery(False)
        self.assertFalse(self.player.paused)

    def test_builtin_effect_never_reports_paused(self):
        c = self.make()
        c.set_condition("battery", True)
        c.set_lighting(RED)
        self.assertEqual(c.state()["paused"], [])

    def test_bad_input_is_rejected_and_not_saved(self):
        c = self.make()
        for bad in (None, [], {}, {"kind": "x"}, {**RED, "colors": [[256, 0, 0]] * 4},
                    {**RED, "colors": 5}, {**RED, "speed": 0}, {**RED, "speed": True},
                    {**AURORA, "id": "nope"}, {**AURORA, "id": []}):
            with self.subTest(bad), self.assertRaises(ValueError):
                c.set_lighting(bad)
        with self.assertRaises(ValueError):
            c.set_profile("turbo", self.fail)
        self.assertFalse(self.path.exists())

    def test_damaged_settings_do_not_stop_the_service(self):
        self.path.parent.mkdir()
        for text in ("{", "[]", '{"lighting": {"kind": "x"}}', '{"pause_on_battery": 3}'):
            with self.subTest(text):
                self.path.write_text(text)
                controller = self.make()
                self.assertIn("config", controller.state()["errors"])
                controller.set_lighting(RED)
                self.assertEqual(self.path.with_name("config.json.bad").read_text(), text)

    def test_settings_from_a_newer_version_survive(self):
        self.path.parent.mkdir()
        self.path.write_text('{"future": [1], "pause_on_battery": false}')
        self.make().set_lighting(RED)
        saved = json.loads(self.path.read_text())
        self.assertEqual((saved["future"], saved["pause_on_battery"]), ([1], False))

    def test_off_is_dark_and_remembers_what_was_on(self):
        self.make().set_lighting(AURORA)
        self.make().set_lighting({"kind": "off"})
        self.assertEqual(self.player.shown[-1], Builtin("static", ((0, 0, 0),) * 4))
        self.assertEqual(self.make().state()["last_lit"], AURORA)

    def test_condition_pauses_a_running_animation(self):
        c = self.make()
        c.set_lighting(AURORA)
        c.set_condition("locked", True)
        self.assertTrue(self.player.paused)
        c.set_condition("locked", False)
        self.assertFalse(self.player.paused)

    def test_keyboard_error_shows_until_lighting_works_again(self):
        c = self.make()
        c.set_lighting(AURORA)
        c.keyboard_failed("unplugged")
        self.assertEqual(c.state()["errors"], {"keyboard": "unplugged"})
        c.reapply()
        self.assertEqual(c.state()["errors"], {})

    def test_failed_keyboard_keeps_previous_setting(self):
        c = self.make()
        c.set_lighting(RED)
        def fail(*_):
            raise HardwareError("unplugged")
        self.player.play = fail
        with self.assertRaises(HardwareError):
            c.set_lighting(AURORA)
        self.assertEqual(c.state()["lighting"]["kind"], "builtin")
        self.assertEqual(c.state()["errors"], {})  # the caller was told, and the old lighting still works

    def test_lighting_round_trip(self):
        for value in (Animated("aurora", 1), Builtin("breath", ((1, 2, 3),) * 4, 3, 1)):
            self.assertEqual(lighting_from_dict(json.loads(json.dumps(lighting_to_dict(value)))), value)

    def test_scene_applies_everything_it_names(self):
        c = self.started()
        c.apply_scene("travel", self.assertIsNone)
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("power-saver", 60))
        self.assertEqual(c.state()["lighting"], {"kind": "off"})
        self.assertTrue(self.power.charge_limit)  # Travel does not name it

    def test_scene_that_partly_fails_applies_the_rest(self):
        c = self.started()
        self.display.set_refresh = lambda _hz, done: done("The screen is off")
        problems = []
        c.apply_scene("travel", problems.append)
        self.assertEqual(problems, ["The screen is off"])
        self.assertEqual((self.power.profile, c.state()["lighting"]), ("power-saver", {"kind": "off"}))

    def test_game_scene_starts_and_ends_with_the_game(self):
        c = self.started()
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.assertTrue(self.games.enabled)
        self.games.running = True
        self.games.changed()
        self.assertEqual((self.power.profile, c.state()["active_rule"]), ("performance", "game"))
        self.games.running = False
        self.games.changed()
        self.assertEqual((self.power.profile, c.state()["active_rule"]), ("balanced", None))

    def test_rule_problem_is_shown_until_the_rule_ends(self):
        c = self.started()
        working, self.display.set_refresh = self.display.set_refresh, lambda _hz, done: done("The screen is off")
        c.set_rules([{"trigger": "battery", "scene": "travel"}])
        c.set_condition("battery", True)
        c.tick()
        self.assertEqual(c.state()["errors"], {"rules": "Travel: The screen is off"})
        self.display.set_refresh = working
        c.set_condition("battery", False)
        self.assertEqual(c.state()["errors"], {})

    def test_unplugging_and_plugging_in_follow_the_rules(self):
        c = self.started()
        c.set_rules([{"trigger": "battery", "scene": "travel"}])
        c.set_condition("battery", True)
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("power-saver", 60))
        c.set_condition("battery", False)
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("balanced", 165))

    def test_rule_is_undone_after_a_restart(self):
        c = self.started()
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.games.running = True
        self.games.changed()
        self.games.running = False
        self.started()  # the service restarted, and the game ended meanwhile
        self.assertEqual(self.power.profile, "balanced")

    def test_rule_for_a_deleted_scene_does_nothing(self):
        c = self.started()
        c.set_rules([{"trigger": "ac", "scene": "gaming"}])
        self.assertEqual(self.power.profile, "performance")
        c.set_scenes([])
        self.assertEqual((self.power.profile, c.state()["active_rule"]), ("balanced", None))

    def test_bad_scenes_and_rules_are_rejected(self):
        c = self.started()
        scene = {"id": "a", "name": "A"}
        for bad in (None, {}, [1], [{}], [scene, scene], [{**scene, "profile": "turbo"}], [{**scene, "id": "A b"}],
                    [{**scene, "lighting": {"kind": "animated", "id": "nope"}}], [{**scene, "extra": 1}]):
            with self.subTest(bad), self.assertRaises(ValueError):
                c.set_scenes(bad)
        for bad in (None, [{"trigger": "moon", "scene": "a"}], [{"trigger": "battery_below", "scene": "a"}],
                    [{"trigger": "time", "scene": "a", "start": "25:00", "end": "07:00"}],
                    [{"trigger": "ac", "scene": "a"}] * 2):
            with self.subTest(bad), self.assertRaises(ValueError):
                c.set_rules(bad)
        with self.assertRaises(ValueError):
            c.set_alerts(["boredom"])

    def test_full_charge_ends_when_full(self):
        c = self.started()
        c.set_charge_full_once(True, self.assertIsNone)
        self.assertFalse(self.power.charge_limit)
        self.assertTrue(c.state()["charge_limit"])  # the user's setting has not changed
        self.read(battery_pct=90, charging=True)
        c.tick()
        self.assertFalse(self.power.charge_limit)
        self.read(battery_pct=100, charging=False)
        c.tick()
        self.assertTrue(self.power.charge_limit)
        self.assertFalse(c.state()["charge_full_once"])

    def test_full_charge_ends_when_unplugged_even_if_the_first_try_fails(self):
        c = self.started()
        c.set_charge_full_once(True, self.assertIsNone)
        working, self.power.set_charge_limit = self.power.set_charge_limit, lambda _, done: done("busy")
        c.set_condition("battery", True)
        self.assertFalse(self.power.charge_limit)
        self.power.set_charge_limit = working
        c.tick()
        self.assertTrue(self.power.charge_limit)

    def test_full_charge_survives_a_restart(self):
        self.started().set_charge_full_once(True, self.assertIsNone)
        c = self.started()
        self.assertTrue(c.state()["charge_full_once"])
        c.set_condition("battery", True)
        self.assertTrue(self.power.charge_limit)

    def test_full_charge_ends_if_unplugged_while_the_service_was_off(self):
        self.started().set_charge_full_once(True, self.assertIsNone)
        c = self.make()
        c.start()
        c.set_condition("battery", True)
        c.tick()
        self.assertTrue(self.power.charge_limit)

    def test_cooling_reports_the_users_mode_and_is_undone_on_exit(self):
        self.power.profile = self.power.tuned = "performance"
        c = self.started()
        c.set_cooling(True)
        self.read(cpu_c=90, firmware_profile="performance")
        now = [0.0]
        c._cooling._clock = lambda: now[0]
        for now[0] in range(0, 40, 5):
            c._cooling.tick()
        self.assertEqual((self.power.tuned, c.state()["profile"], c.state()["cooling"]["level"]),
                         ("legion-warm", "performance", "warm"))
        self.assertEqual(json.loads(self.path.read_text())["cooling_base"], "performance")
        c.stop(self.assertIsNone)
        self.assertEqual(self.power.tuned, "performance")
        c.set_cooling(False)

    def test_low_battery_alert_returns_to_the_users_lighting(self):
        c = self.started()
        c.set_lighting(RED)
        c.set_alerts(["low_battery"])
        self.sensors.read = lambda: replace(FakeSensors().read(), on_ac=False, battery_pct=10)
        c.tick()
        self.assertEqual(self.player.shown[-1].effect, "breath")
        self.assertEqual(c.state()["lighting"]["effect"], "static")
        self.read(battery_pct=10)
        c.tick()
        self.assertEqual(self.player.shown[-1].effect, "static")

    def test_nothing_runs_in_the_background_unless_needed(self):
        c = self.started()
        self.assertFalse(c._timer or c._cooling._timer or self.games.enabled)
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.assertTrue(c._timer)
        c.set_rules([])
        self.assertFalse(c._timer or self.games.enabled)


if __name__ == "__main__":
    unittest.main()
