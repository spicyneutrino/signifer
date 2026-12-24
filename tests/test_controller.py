import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

from signifer.model import Animated, Balance, Builtin, HardwareError, lighting_from_dict, lighting_to_dict
from signifer.service.controller import Controller
from signifer.service.animations import ANIMATIONS
from signifer.service.fake import FakeAdvanced, FakeDisplay, FakeGames, FakePlayer, FakePower, FakeSensors
from signifer.service.keys import Keys, typing

RED = {"kind": "builtin", "effect": "static", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 2}
AURORA = {"kind": "animated", "id": "aurora", "brightness": 2}

MINE = {"id": "my-pulse", "name": "Pulse", "frames": [
    {"colors": [[1, 2, 3]] * 4, "hold_ms": 500, "fade_ms": 500},
    {"colors": [[101, 102, 103]] * 4, "hold_ms": 0, "fade_ms": 200}]}


class ControllerCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sub" / "config.json"
        self.player, self.power, self.display, self.games = FakePlayer(), FakePower(), FakeDisplay(), FakeGames()
        self.sensors, self.advanced = FakeSensors(), FakeAdvanced()

    def make(self):
        controller = Controller(self.sensors, self.power, self.player, self.display, self.games, lambda: [],
                                ANIMATIONS, self.path, lambda: None, self.advanced)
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
        reading = replace(FakeSensors().read(), **{"on_ac": True} | values)
        self.sensors.read = lambda: reading

    def with_typing(self):
        keys = Keys("/nonexistent")
        self.enterContext(patch.dict(ANIMATIONS, {a.id: a for a in typing(keys)}))
        return keys

    def game(self, running):
        self.games.running = running
        self.games.changed()


class ControllerTest(ControllerCase):
    def test_where_charging_stops_is_known_only_from_upower_or_on_one_model(self):
        self.assertEqual(self.make().state()["charge_limit_pct"], 80)
        self.power.charge_limit_pct = 60
        self.assertEqual(self.make().state()["charge_limit_pct"], 60)
        self.power.charge_limit_pct = None
        self.advanced.values["supported"] = False
        self.assertIsNone(self.make().state()["charge_limit_pct"])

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
        self.assertEqual((c.state()["paused"], c.colors()), (["battery"], ((0, 0, 0),) * 4))
        c.set_plays_on_battery(True)
        self.assertEqual((c.state()["paused"], c.state()["plays_on_battery"]), ([], True))
        c = self.make()  # not remembered
        c.set_condition("battery", True)
        self.assertEqual((c.state()["paused"], c.state()["plays_on_battery"]), (["battery"], False))
        c.set_pause_on_battery(False)
        self.assertEqual((c.state()["paused"], self.player.paused), ([], False))

    def test_dark_when_away_covers_the_choice_and_survives_restart(self):
        dark, red = Builtin("static", ((0, 0, 0),) * 4), Builtin("static", ((255, 0, 0),) * 4)
        c = self.make()
        self.assertFalse(c.state()["dark_when_away"])
        c.set_lighting(RED)
        c.set_dark_when_away(True)
        c.set_condition("locked", True)
        self.assertEqual((self.player.shown[-1], lighting_from_dict(c.state()["lighting"])), (dark, red))
        c = self.make()  # after a crash
        self.assertTrue(c.state()["dark_when_away"])
        c.start()
        self.assertEqual(self.player.shown[-1], red)

    def test_stopping_while_dark_leaves_the_lighting_on(self):
        c = self.make()
        c.set_lighting(RED)
        c.set_dark_when_away(True)
        c.set_condition("idle", True)
        c.stop(self.assertIsNone)
        self.assertEqual(self.player.shown[-1], Builtin("static", ((255, 0, 0),) * 4))
        self.assertTrue(self.make().state()["dark_when_away"])

    def test_stopping_on_battery_leaves_the_lighting_on(self):
        c = self.make()
        c.set_lighting(AURORA)
        c.set_condition("battery", True)
        c.stop(self.assertIsNone)
        self.assertEqual(self.player.shown[-1], ("aurora", 2))
        self.assertTrue(self.make().state()["pause_on_battery"])

    def test_balance_survives_restart(self):
        self.assertEqual(self.make().state()["balance"], {"on": True, "warmth": 0, "tint": 0})
        self.make().set_balance({"on": True, "warmth": 3, "tint": -2})
        self.assertEqual(self.make().state()["balance"], {"on": True, "warmth": 3, "tint": -2})
        self.assertEqual(self.player.balance, Balance(True, 3, -2))

    def test_refused_balance_offers_another_try(self):
        c = self.make()
        with patch.object(self.player, "set_balance", side_effect=HardwareError("gone")), \
                self.assertRaises(HardwareError):
            c.set_balance({"warmth": 1})
        self.assertEqual(c.state()["errors"], {"keyboard": "gone"})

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
        for number, text in enumerate(("{", "[]", '{"lighting": {"kind": "x"}}', '{"pause_on_battery": 3}'), 1):
            with self.subTest(text):
                self.path.write_text(text)
                controller = self.make()
                kept = self.path.with_name(f"config.json.bad{number if number > 1 else ''}")
                self.assertIn(str(kept), controller.state()["errors"]["config"])
                controller.set_lighting(RED)
                self.assertIn(str(kept), controller.state()["errors"]["config"])  # nobody may have seen it yet
                self.assertEqual(kept.read_text(), text)
        self.assertEqual(self.path.with_name("config.json.bad").read_text(), "{")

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
        for value in (Animated("aurora", 1), Animated("ripple-own", 2, ((1, 2, 3), (4, 5, 6))), Builtin("breath", ((1, 2, 3),) * 4, 3, 1)):
            self.assertEqual(lighting_from_dict(json.loads(json.dumps(lighting_to_dict(value)))), value)

    def auto(self, c):
        c.set_lighting({"kind": "animated", "id": "ripple-auto"})
        return c.state()["lighting"]["colors"]

    def test_auto_ripple_takes_the_colors_that_are_on(self):
        keys, black, red = self.with_typing(), ((0, 0, 0),) * 4, ((255, 0, 0),) * 4
        c = self.make()
        self.assertEqual(self.auto(c), black)
        for before, expected in ((RED, red), ({"kind": "off"}, black), ({**RED, "effect": "smooth"}, ((255,) * 3,) * 4),
                                 (AURORA, ANIMATIONS["aurora"].render(0)),
                                 ({"kind": "animated", "id": "ripple-own", "colors": [[1, 2, 3], [4, 5, 6]]}, ((1, 2, 3),) * 4)):
            with self.subTest(before):
                c.set_lighting(before)
                self.assertEqual(self.auto(c), expected)
                self.assertEqual(self.auto(c), expected)  # choosing it again changes nothing
        keys.failure = "no reader"
        c.set_lighting({"kind": "animated", "id": "paint"})
        self.assertEqual(self.auto(c), black)

    def test_auto_ripple_keeps_its_colors_after_a_restart_and_off(self):
        self.with_typing()
        c = self.make()
        c.set_lighting(RED)
        colors = self.auto(c)
        c.set_lighting({"kind": "off"})
        c = self.make()
        self.assertEqual(c.state()["last_lit"]["colors"], colors)
        c.set_lighting(json.loads(json.dumps(c.state()["last_lit"])))
        self.assertEqual(self.make().state()["lighting"]["colors"], colors)

    def test_rule_with_auto_ripple_is_undone_even_after_a_restart(self):
        self.with_typing()
        for restart in (False, True):
            with self.subTest(restart=restart):
                c = self.started()
                c.set_scenes([{"id": "play", "name": "Play", "lighting": {"kind": "animated", "id": "ripple-auto"}}])
                c.set_rules([{"trigger": "game", "scene": "play"}])
                c.set_lighting(RED)
                before = c.state()["lighting"]
                self.games.running = True
                self.games.changed()
                self.assertEqual(c.state()["lighting"]["colors"], ((255, 0, 0),) * 4)
                self.assertNotIn("colors", c.state()["scenes"][0]["lighting"])  # the next time may differ
                if restart:
                    c = self.started()
                    self.assertEqual(c.state()["lighting"]["id"], "ripple-auto")
                self.games.running = False
                self.games.changed()
                self.assertEqual(c.state()["lighting"], before)

    def test_auto_ripple_chosen_by_hand_stays_when_a_rule_ends(self):
        self.with_typing()
        c = self.started()
        c.set_scenes([{"id": "play", "name": "Play", "lighting": RED}])
        c.set_rules([{"trigger": "game", "scene": "play"}])
        self.games.running = True
        self.games.changed()
        colors = self.auto(c)
        self.games.running = False
        self.games.changed()
        self.assertEqual(c.state()["lighting"]["colors"], colors)

    def test_scene_applies_everything_it_names(self):
        c = self.started()
        c.apply_scene("travel", self.assertIsNone)
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("power-saver", 60))
        self.assertEqual(c.state()["lighting"], {"kind": "off"})
        self.assertTrue(self.power.charge_limit)  # Travel does not name it

    def test_scene_uses_the_closest_rate_of_another_screen(self):
        self.display.refresh_hz, self.display.rates = 144, [60, 144]
        c = self.started()
        work = next(scene for scene in c.state()["scenes"] if scene["id"] == "work")
        self.assertEqual(work["refresh_hz"], 144)
        c.set_rules([{"trigger": "game", "scene": "travel"}])
        self.games.running = True
        c.games_changed()
        self.assertEqual(self.display.refresh_hz, 60)
        self.games.running = False
        c.games_changed()
        self.assertEqual(self.display.refresh_hz, 144)
        errors = []
        c.apply_scene("work", errors.append)
        self.assertEqual((errors, self.display.refresh_hz), ([None], 144))
        self.assertIn('"refresh_hz": 165', self.path.read_text())  # the saved scene stays as it was

    def test_scene_skips_what_the_laptop_does_not_have(self):
        self.display.ready, self.display.refresh_hz, self.display.rates = False, None, []
        self.display.set_refresh = lambda *_: self.fail("there is no screen to change")
        self.power.charge_limit, self.power.tuned, self.power.cooling_available = None, None, False
        self.power.profiles = ["power-saver", "balanced"]
        c = self.started()
        c._has_keyboard = lambda: False
        errors = []
        with self.assertNoLogs():
            for scene in ("travel", "work", "gaming"):
                c.apply_scene(scene, errors.append)
        self.assertEqual((errors, self.power.profile, self.player.shown), ([None] * 3, "balanced", []))
        self.assertEqual(c.state()["scenes"][0]["refresh_hz"], 60)  # still saved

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
        self.assertIn("profile", c.state()["held"])
        c.set_profile("performance", lambda _error: None)
        self.assertNotIn("profile", c.state()["held"])
        c.set_profile("balanced", lambda _error: None)
        self.games.running = False
        self.games.changed()
        self.assertEqual((self.power.profile, c.state()["active_rule"]), ("balanced", None))
        self.assertEqual(c.state()["held"], [])

    def test_a_change_on_its_way_is_not_held_yet(self):
        c, waiting = self.started(), []
        self.display.set_refresh = lambda _hz, done: waiting.append(done)
        c.set_rules([{"trigger": "game", "scene": "travel"}])
        self.games.running = True
        self.games.changed()
        self.assertEqual(len(waiting), 1)
        self.assertNotIn("refresh_hz", c.state()["held"])
        self.assertIn("profile", c.state()["held"])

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

    def test_no_green_after_unplugging_whichever_reading_is_late(self):
        for on_ac, on_battery in ((True, True), (False, False)):
            with self.subTest(on_ac=on_ac, on_battery=on_battery):
                c = self.started()
                c.set_alerts(["charged"])
                self.read(battery_pct=44, charging=True)
                c.tick()
                self.player.shown.clear()
                self.read(battery_pct=44, charging=False, on_ac=on_ac)
                c.set_condition("battery", on_battery)
                c.tick()
                self.assertEqual(self.player.shown, [])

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
                         ("signifer-warm", "performance", "warm"))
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

    def play(self, c, running=True):
        self.games.running = running
        self.games.changed()

    def with_game_rule(self):
        c = self.started()
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.play(c)
        self.assertEqual(self.power.profile, "performance")
        return c

    def test_what_the_user_chooses_during_a_rule_stays(self):
        for choose in (lambda c: c.set_profile("performance", self.assertIsNone),
                       lambda c: c.apply_scene("gaming", self.assertIsNone)):
            self.power.profile = self.power.tuned = "balanced"
            c = self.with_game_rule()
            choose(c)
            self.play(c, False)
            self.assertEqual(self.power.profile, "performance")

    def test_failed_undo_is_tried_again_and_then_the_error_goes(self):
        c = self.with_game_rule()
        working, self.power.set_profile = self.power.set_profile, lambda _, done: done("busy")
        self.play(c, False)
        self.assertIn("rules", c.state()["errors"])
        self.power.set_profile = working
        with patch("time.monotonic", lambda: 1e9):
            c.tick()
        self.assertEqual((self.power.profile, c.state()["errors"]), ("balanced", {}))
        self.assertIsNone(json.loads(self.path.read_text())["held"])

    def test_scene_named_like_the_users_settings_survives_a_restart(self):
        c = self.started()
        c.set_scenes([{"id": "your-settings", "name": "Your settings", "profile": "performance"}])
        c.set_rules([{"trigger": "game", "scene": "your-settings"}])
        self.play(c)
        state = self.started().state()
        self.assertEqual((len(state["scenes"]), state["errors"]), (1, {}))

    def test_rules_wait_until_the_users_values_are_known(self):
        self.make().set_rules([{"trigger": "ac", "scene": "travel"}])
        self.read()
        self.power.ready = self.display.ready = False
        self.display.refresh_hz, self.display.rates = None, []
        c = self.started()
        self.assertEqual(self.power.profile, "balanced")
        self.power.ready = True
        c.tick()
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("power-saver", None))
        self.display.ready, self.display.refresh_hz, self.display.rates = True, 165, [60, 165]
        c.tick()
        self.assertEqual(self.display.refresh_hz, 60)
        c.set_rules([])
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("balanced", 165))

    def test_a_missing_screen_does_not_delay_the_charge_limit_or_alerts(self):
        self.started().set_charge_full_once(True, self.assertIsNone)
        self.display.ready, self.display.refresh_hz, self.display.rates = False, None, []
        c = self.make()
        c.start()
        self.addCleanup(lambda: c._timer and GLib.source_remove(c._timer))
        c.set_alerts(["low_battery"])
        self.read(on_ac=False, battery_pct=10)
        c.set_condition("battery", True)
        self.assertTrue(self.power.charge_limit)
        self.assertEqual(self.player.shown[-1].effect, "breath")

    def test_saved_rules_start_without_another_event(self):
        self.started().set_rules([{"trigger": "game", "scene": "gaming"}])
        c = self.make()
        c.start()
        self.addCleanup(GLib.source_remove, c._timer)
        self.play(c)
        self.assertEqual((self.power.profile, c.state()["active_rule"]), ("performance", "game"))

    def test_mode_held_by_another_program_is_not_taken_for_the_users(self):
        c = self.started()
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.power.lasting_profile = "balanced"
        self.power.profile = self.power.tuned = "power-saver"
        c.power_changed()
        self.play(c)
        self.power.lasting_profile = None  # choosing a mode ends the hold
        self.play(c, False)
        self.assertEqual(self.power.profile, "balanced")

    def test_scene_sets_the_mode_again_after_a_missed_key_press(self):
        c, asked = self.started(), []
        self.power.profile = self.power.tuned = "power-saver"
        c.power_changed()
        self.power.set_profile = lambda profile, done: (asked.append(profile), done(None))
        self.read(firmware_profile="low-power")
        c.apply_scene("travel", self.assertIsNone)
        self.assertEqual(asked, [])
        self.read(firmware_profile="performance")
        c.apply_scene("travel", self.assertIsNone)
        self.assertEqual(asked, ["power-saver"])

    def test_values_on_their_way_count_as_the_users(self):
        c, waiting = self.started(), []
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.display.set_refresh = lambda hz, done: waiting.append((hz, done))
        c.set_refresh(60, lambda _error: None)
        self.play(c)
        self.assertEqual(c._automation.held[1].refresh_hz, 60)

    def test_full_charge_that_cannot_end_says_so_without_writing_again(self):
        c = self.started()
        c.set_charge_full_once(True, self.assertIsNone)
        working, self.power.set_charge_limit = self.power.set_charge_limit, lambda _, done: done("busy")
        self.read(battery_pct=100, charging=False)
        c.tick()
        written = self.path.stat().st_ino  # every save makes a new file
        c.tick()
        self.assertEqual(self.path.stat().st_ino, written)
        self.assertIn("busy", c.state()["errors"]["full_charge"])
        self.power.set_charge_limit = working
        c.tick()
        self.assertEqual(c.state()["errors"], {})

    def test_full_charge_is_saved_before_the_limit_goes_off(self):
        saved = []
        self.power.set_charge_limit = lambda _, done: (
            saved.append(json.loads(self.path.read_text())["charge_full_once"]), done(None))
        self.started().set_charge_full_once(True, self.assertIsNone)
        self.assertEqual(saved, [True])

    def test_changing_the_limit_ends_a_full_charge_and_its_timer(self):
        c = self.started()
        c.set_charge_full_once(True, self.assertIsNone)
        c.set_charge_limit(False, self.assertIsNone)
        self.assertEqual((c.state()["charge_full_once"], c.state()["charge_limit"], c._timer), (False, False, 0))

    def test_restore_gives_everything_back_and_keeps_the_rules(self):
        c = self.with_game_rule()
        c.set_charge_full_once(True, self.assertIsNone)
        results = []
        c.restore(results.append)
        c.tick()
        self.assertEqual((results, self.power.profile, self.display.refresh_hz, self.power.charge_limit),
                         ([None], "balanced", 165, True))
        saved = json.loads(self.path.read_text())
        self.assertEqual((len(saved["rules"]), saved["held"], saved["charge_full_once"]), (1, None, False))

    def test_crash_while_cooling_is_undone_and_unplugging_ends_cooling(self):
        self.path.parent.mkdir()
        self.path.write_text('{"cooling_base": "performance"}')
        self.power.profile, self.power.tuned = None, "signifer-hot"
        c = self.started()
        self.assertEqual(self.power.tuned, "performance")
        c._cooling._level = "signifer-warm"
        c._cooling._next()
        self.assertEqual(self.power.tuned, "signifer-warm")
        c.set_condition("battery", True)
        self.assertEqual(self.power.tuned, "performance")

    def test_own_animation_plays_again_after_a_restart(self):
        c = self.started()
        c.set_animations([MINE])
        c.set_lighting({"kind": "animated", "id": "my-pulse", "brightness": 1})
        self.player.shown.clear()
        state = self.started().state()
        self.assertEqual(self.player.shown, [("my-pulse", 1)])
        self.assertEqual(json.loads(json.dumps(state["own_animations"])), [MINE])
        self.assertIn({"id": "my-pulse", "name": "Pulse"}, state["animations"])

    def test_editing_the_animation_that_is_playing_shows_it(self):
        c = self.started()
        c.set_animations([MINE])
        c.set_lighting({"kind": "animated", "id": "my-pulse", "brightness": 2})
        c.set_animations([MINE])
        self.assertEqual(len(self.player.shown), 1)
        c.set_animations([{**MINE, "name": "New"}])
        self.assertEqual(len(self.player.shown), 2)

    def test_deleted_animation_leaves_its_first_colors_everywhere(self):
        c = self.started()
        c.set_animations([MINE])
        playing = {"kind": "animated", "id": "my-pulse", "brightness": 1}
        c.set_lighting(playing)
        c.set_scenes([{"id": "gaming", "name": "Gaming", "lighting": AURORA},
                      {"id": "mine", "name": "Mine", "lighting": playing}])
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.play(c)
        c.set_animations([])
        self.play(c, False)
        still = {"kind": "builtin", "effect": "static", "colors": [[1, 2, 3]] * 4, "speed": 1, "brightness": 1}
        state = json.loads(json.dumps(c.state()))
        self.assertEqual((state["lighting"], state["scenes"][1]["lighting"]), (still, still))
        c.set_scenes(state["scenes"])  # still accepted

    def test_deleted_animation_that_starts_dark_leaves_a_lit_keyboard(self):
        c, (first, second) = self.started(), MINE["frames"]
        c.set_animations([{**MINE, "frames": [{**first, "colors": [[0, 0, 0]] * 4}, second]}])
        c.set_lighting({"kind": "animated", "id": "my-pulse", "brightness": 1})
        c.set_animations([])
        self.assertEqual(c.state()["lighting"]["colors"], ((101, 102, 103),) * 4)

    def test_bad_animations_are_rejected(self):
        c, frame = self.started(), MINE["frames"][0]
        for bad in (None, [1], [{}], [MINE, MINE], [{**MINE, "id": "aurora"}], [{**MINE, "frames": []}],
                    [{**MINE, "frames": [frame] * 25}], [{**MINE, "frames": [{**frame, "hold_ms": 0, "fade_ms": 199}]}],
                    [{**MINE, "frames": [{**frame, "fade_ms": -1}]}], [{**MINE, "frames": [{**frame, "colors": [[0]]}]}],
                    [{**MINE, "frames": [{**frame, "hold_ms": 1e3}]}], [{**MINE, "frames": 5}], [{**MINE, "name": " "}]):
            with self.subTest(bad), self.assertRaises(ValueError):
                c.set_animations(bad)

    def watch_modes(self, firmware):
        """The modes asked for from now on, while the firmware is in this one."""
        asked, self.power.set_profile = [], lambda profile, done: (asked.append(profile), done(None))
        self.read(firmware_profile=firmware)
        return asked

    def test_reset_and_unplugging_return_to_the_users_mode(self):
        c = self.started()
        asked = self.watch_modes("max-power")
        c.set_advanced({"reset": True}, self.assertIsNone)
        self.assertEqual(asked, ["balanced"])
        c.set_condition("battery", True)
        self.assertEqual(asked, ["balanced"] * 2)

    def test_scene_ends_max_power(self):
        c = self.started()
        asked = self.watch_modes("max-power")
        c.apply_scene("work", self.assertIsNone)
        self.assertEqual(asked, ["balanced"])

    def test_max_power_ends_on_battery_even_if_the_users_mode_is_known_later(self):
        c = self.started()
        self.power.profile, c._cooling._want = None, None
        asked = self.watch_modes("max-power")
        c.set_condition("battery", True)
        self.assertEqual(asked, [])
        self.power.profile = "balanced"
        c.power_changed()
        c.power_changed()
        self.assertEqual(asked, ["balanced"])

    def test_max_power_that_stays_is_ended_less_and_less_often(self):
        c = self.started()
        asked = self.watch_modes("max-power")
        begin = time.monotonic()
        with patch("signifer.service.controller.time.monotonic", lambda: begin + now):
            for now in range(0, 24 * 3600, 5):
                c.set_condition("battery", True)
        self.assertEqual(asked, ["balanced"] * 11)  # after 0, 1, 3, 7 and so on minutes

    def test_game_rule_keeps_max_power(self):
        self.power.profile = self.power.tuned = "performance"
        c = self.started()
        asked = self.watch_modes("max-power")
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.play(c)
        self.play(c, False)
        self.assertEqual(asked, [])

    def test_cooling_waits_while_a_password_is_asked(self):
        self.power.profile = self.power.tuned = "performance"
        c, waiting = self.started(), []
        c.set_cooling(True)
        self.addCleanup(c.set_cooling, False)
        self.read(cpu_c=90, firmware_profile="performance")
        c._cooling._clock = lambda: now
        self.advanced.change = lambda _data, done: waiting.append(done)
        c.set_advanced({"mode": "max-power"}, lambda _error: None)
        for now in range(0, 60, 5):
            c._cooling.tick()
        self.assertEqual(self.power.tuned, "performance")
        waiting[0]("cancelled")
        for now in range(60, 120, 5):
            c._cooling.tick()
        self.assertEqual(self.power.tuned, "signifer-warm")

    def test_cooling_is_undone_before_max_power(self):
        c, order = self.started(), []
        self.power.tuned, c._cooling._level, c._cooling._want = "signifer-warm", "signifer-warm", "performance"
        self.advanced.change = lambda data, done: (order.append(self.power.tuned), done(None))
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.assertEqual(order, ["performance"])

    def test_nothing_runs_in_the_background_unless_needed(self):
        c = self.started()
        self.assertFalse(c._timer or c._cooling._timer or self.games.enabled)
        c.set_rules([{"trigger": "game", "scene": "gaming"}])
        self.assertTrue(c._timer)
        c.set_rules([])
        self.assertFalse(c._timer or self.games.enabled)


if __name__ == "__main__":
    unittest.main()
