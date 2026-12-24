"""Values that must come back, or stay, when changes overlap, fail or are interrupted."""
import json
import os
import time
import unittest
from unittest.mock import patch

from gi.repository import GLib

from signifer.model import HardwareError, lighting_from_dict
from signifer.service import cooling
from tests.test_controller import AURORA, RED, ControllerCase

GAMING = {"trigger": "game", "scene": "gaming"}  # performance
AUTO = {"kind": "animated", "id": "ripple-auto"}


class Slow:
    """Holds hardware calls back until finish() is called."""

    def __init__(self, target, name):
        self._real, self.calls = getattr(target, name), []
        setattr(target, name, lambda *args: self.calls.append(args))

    def finish(self):
        while self.calls:
            *args, done = self.calls.pop(0)
            self._real(*args, done)


def run_loop(seconds):
    late = time.monotonic() + seconds
    while time.monotonic() < late:
        GLib.MainContext.default().iteration(False)
        time.sleep(.005)


class OverlapTest(ControllerCase):
    def setUp(self):
        super().setUp()
        self.read(firmware_profile=None)

    def refuse(self, target, name):
        """The returned function makes it work again."""
        working = getattr(target, name)
        setattr(target, name, lambda _value, done: done("busy"))
        return lambda: setattr(target, name, working)

    def test_mode_on_its_way_when_a_game_starts_comes_back(self):
        c = self.started()
        c.set_profile("power-saver", self.assertIsNone)
        c.set_rules([GAMING])
        slow = Slow(self.power, "set_profile")
        c.set_profile("balanced", self.assertIsNone)
        self.game(True)
        slow.finish()
        self.assertEqual(self.power.profile, "performance")
        self.game(False)
        slow.finish()
        self.assertEqual(self.power.profile, "balanced")

    def test_light_comes_back_in_the_users_colors_after_a_rule_lit_it(self):
        c = self.started()
        c.set_lighting(RED)
        c.set_lighting({"kind": "off"})
        c.set_rules([GAMING])
        self.game(True)
        self.assertEqual(c.state()["last_lit"], AURORA)  # what the window changes the brightness of
        self.game(False)
        self.assertEqual(c.state()["lighting"], {"kind": "off"})
        self.assertEqual(lighting_from_dict(c.state()["last_lit"]), lighting_from_dict(RED))

    def test_light_turned_off_during_a_rule_comes_back_as_it_was(self):
        c = self.started()
        c.set_lighting(RED)
        c.set_rules([GAMING])
        self.game(True)
        c.set_lighting({"kind": "off"})
        self.assertEqual(c.state()["last_lit"], AURORA)

    def test_stopping_during_an_alert_leaves_the_users_lighting(self):
        c = self.started()
        c.set_lighting(RED)
        c.set_dark_when_away(True)
        c.set_condition("locked", True)
        c.set_alerts(["low_battery"])
        self.read(on_ac=False, battery_pct=10)
        c.set_condition("battery", True)
        self.assertEqual(self.player.shown[-1].effect, "breath")
        c.stop(self.assertIsNone)
        c.tick()  # while the power mode is given back
        self.assertEqual(self.player.shown[-1], lighting_from_dict(RED))

    def test_refresh_rate_on_its_way_when_a_game_starts_comes_back(self):
        c = self.started()
        c.set_rules([GAMING])
        slow = Slow(self.display, "set_refresh")
        c.set_refresh(60, self.assertIsNone)
        self.game(True)
        slow.finish()
        self.game(False)
        slow.finish()
        self.assertEqual(self.display.refresh_hz, 60)

    def test_mode_on_its_way_when_the_rule_ends_stays(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        slow, answers = Slow(self.power, "set_profile"), []
        self.read(firmware_profile="balanced")
        c.set_profile("performance", answers.append)
        self.game(False)
        slow.finish()
        self.assertEqual((answers, self.power.profile), ([None], "performance"))

    def test_choice_that_fails_during_a_rule_does_not_stay(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        works = self.refuse(self.power, "set_profile")
        c.set_profile("power-saver", lambda error: self.assertEqual(error, "busy"))
        works()
        self.game(False)
        self.assertEqual(self.power.profile, "balanced")

    def test_values_come_back_after_one_failure_between_rules(self):
        for call, field, value, users in (("set_charge_limit", "charge_limit", False, True),
                                          ("set_profile", "profile", "performance", "balanced")):
            with self.subTest(field):
                self.setUp()
                c = self.started()
                c.set_scenes([{"id": "a", "name": "A", field: value}, {"id": "b", "name": "B", "lighting": RED}])
                c.set_rules([{"trigger": "ac", "scene": "a"}, {"trigger": "game", "scene": "b"}])
                works = self.refuse(self.power, call)
                self.game(True)
                works()
                c.set_rules([])
                self.game(False)
                c.tick()
                self.assertEqual((getattr(self.power, field), c.state()["errors"]), (users, {}))

    def test_mode_comes_back_when_the_next_rule_could_not_set_its_own(self):
        c = self.started()
        c.set_rules([{"trigger": "ac", "scene": "travel"}, GAMING])
        works = self.refuse(self.power, "set_profile")
        self.game(True)
        works()
        c.set_rules([])
        self.game(False)
        c.tick()
        self.assertEqual((self.power.profile, c.state()["errors"]), ("balanced", {}))

    def test_mode_that_lands_after_its_rule_ended_is_undone(self):
        c = self.started()
        c.set_rules([GAMING])
        slow = Slow(self.power, "set_profile")
        with patch.object(cooling, "SLOW_S", 0):
            self.game(True)
            run_loop(1.2)
        self.assertIn("rules", c.state()["errors"])
        self.game(False)
        for _ in range(3):
            slow.finish()
            c.tick()
        slow.finish()
        self.assertEqual(self.power.profile, "balanced")

    def test_second_advanced_change_cannot_start_cooling_under_max_power(self):
        self.power.profile = self.power.tuned = "performance"
        c, now, waiting, answers = self.started(), [0.0], [], []
        c._cooling._clock = lambda: now[0]
        c.set_cooling(True)
        self.advanced.change = lambda _data, done: waiting.append(done)
        c.set_advanced({"mode": "max-power"}, answers.append)
        c.set_advanced({"fn_lock": True}, answers.append)
        self.read(cpu_c=95, firmware_profile="performance")
        for now[0] in range(0, 40, 5):
            c._cooling.tick()
        self.assertEqual((len(waiting), answers), (1, ["Another change is still waiting for a password"]))
        self.assertIsNone(c.state()["cooling"]["level"])

    def test_max_power_chosen_during_a_rule_outlives_it(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(firmware_profile="max-power")
        self.power.set_profile = lambda profile, done: self.fail(f"{profile} would end Max Power")
        self.game(False)
        self.assertEqual(self.advanced.values["mode"], "max-power")

    def with_max_power(self, rules=(GAMING,)):
        """Max Power over the user's own Balanced. Another mode ends it, as on the laptop."""
        c = self.started()
        c.set_rules(list(rules))
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(firmware_profile="max-power")
        self.asked, real = [], self.power.set_profile

        def set_profile(profile, done):
            self.asked.append(profile)
            self.read(on_ac=self.sensors.read().on_ac, firmware_profile={"power-saver": "low-power"}.get(profile, profile))
            real(profile, done)
        self.power.set_profile = set_profile
        return c

    def unplug(self, c, on_battery=True):
        self.read(on_ac=not on_battery, firmware_profile=self.sensors.read().firmware_profile)
        c.set_condition("battery", on_battery)

    def test_rule_leaves_max_power_and_sets_the_rest(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.setUp()
                c = self.with_max_power()
                c.set_lighting(RED)
                self.game(True)
                self.assertEqual(c.state()["lighting"], AURORA)
                self.assertNotIn("profile", c.state()["held"])
                if restart:
                    c = self.started()
                    self.assertEqual(c.state()["active_rule"], "game")
                self.game(False)
                c.tick()
                self.assertEqual(lighting_from_dict(c.state()["lighting"]), lighting_from_dict(RED))
                self.assertEqual((self.asked, json.loads(self.path.read_text())["held"]), ([], None))
                self.unplug(c)
                self.assertEqual(self.asked, ["balanced"])

    def test_unplugging_during_a_game_ends_max_power(self):
        c = self.with_max_power()
        self.game(True)
        self.unplug(c)
        c.tick()
        self.game(False)
        c.tick()
        self.assertEqual(self.asked, ["balanced"])

    def test_battery_rule_replaces_max_power(self):
        c = self.with_max_power([{"trigger": "battery", "scene": "travel"}])
        self.unplug(c)
        self.assertEqual((self.power.profile, "profile" in c.state()["held"]), ("power-saver", True))
        self.unplug(c, False)
        self.assertEqual(self.power.profile, "balanced")

    def test_mode_picked_after_max_power_lets_the_rule_set_its_own(self):
        c = self.with_max_power()
        slow = Slow(self.power, "set_profile")
        c.set_profile("power-saver", self.assertIsNone)
        self.game(True)
        slow.finish()
        self.assertEqual(self.power.profile, "performance")
        self.game(False)
        slow.finish()
        self.assertEqual(self.power.profile, "power-saver")

    def test_users_mode_is_remembered_when_a_rule_leaves_max_power(self):
        c = self.started()
        c.set_rules([{"trigger": "ac", "scene": "gaming"}, {"trigger": "game", "scene": "travel"}])
        self.assertEqual(self.power.profile, "performance")
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(firmware_profile="max-power")
        self.game(True)
        c.set_advanced({"mode": "custom", "limits": {}}, self.assertIsNone)
        self.read(firmware_profile="custom")
        self.unplug(c)
        self.assertEqual(self.power.profile, "balanced")

    def test_scene_picked_by_hand_ends_max_power_during_a_rule(self):
        c = self.with_max_power()
        self.game(True)
        c.apply_scene("gaming", self.assertIsNone)
        self.assertEqual(self.asked, ["performance"])

    def test_restore_during_a_rule_leaves_max_power(self):
        c = self.with_max_power()
        c.set_lighting(RED)
        self.game(True)
        c.restore(self.assertIsNone)
        self.assertEqual((self.asked, lighting_from_dict(c.state()["lighting"])), ([], lighting_from_dict(RED)))

    def test_users_own_mode_returns_when_max_power_from_a_rule_ends(self):
        for ends in ("before", "after", "with the charger"):
            with self.subTest(ends):
                self.setUp()
                c, waiting = self.started(), []
                c.set_rules([GAMING])
                self.game(True)
                self.advanced.change = lambda _data, done: waiting.append(done)
                c.set_advanced({"mode": "max-power"}, self.assertIsNone)
                if ends != "after":
                    self.game(False)
                if ends == "with the charger":
                    self.read(on_ac=False, firmware_profile=None)
                    c.set_condition("battery", True)
                self.read(on_ac=ends != "with the charger", firmware_profile="max-power")
                waiting[0](None)
                self.game(False)
                c.tick()
                if ends != "with the charger":
                    self.assertEqual(self.power.profile, "performance")  # Max Power goes on
                self.read(on_ac=False, firmware_profile="max-power")
                c.set_condition("battery", True)
                self.assertEqual(self.power.profile, "balanced")

    def test_users_own_mode_returns_after_max_power_from_a_rule_and_a_restart(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(firmware_profile="max-power")
        c = self.started()
        self.game(False)
        c.tick()
        self.assertEqual(self.power.profile, "performance")  # Max Power goes on
        self.read(on_ac=False, firmware_profile="max-power")
        c.set_condition("battery", True)
        self.assertEqual(self.power.profile, "balanced")

    def test_fn_q_from_max_power_to_the_mode_of_a_rule_is_the_users_choice(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        self.read(firmware_profile="max-power")
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.game(False)
        self.read(firmware_profile="performance")
        c.tick()
        self.assertEqual(self.power.profile, "performance")

    def test_fn_q_right_after_max_power_during_a_rule_is_the_users_choice(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)

        def change(_data, done):
            self.read(firmware_profile="max-power")
            done(None)
        self.advanced.change = change
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(firmware_profile="performance")  # before the service looked again
        c.tick()
        self.game(False)
        self.assertEqual(self.power.profile, "performance")

    def test_max_power_that_ends_with_the_charger_is_not_the_users_choice(self):
        c = self.started()
        c.set_profile("power-saver", self.assertIsNone)
        c.set_rules([GAMING])
        self.game(True)
        self.read(firmware_profile="max-power")
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(on_ac=False, firmware_profile="balanced")  # UPower tells it a moment later
        c.tick()
        c.set_condition("battery", True)
        self.game(False)
        self.assertEqual(self.power.profile, "power-saver")

    def test_reset_keeps_the_mode_of_a_rule_unless_max_power_replaced_it(self):
        for firmware, after in (("performance", "performance"), ("max-power", "balanced"), ("custom", "balanced")):
            with self.subTest(firmware=firmware):
                c = self.started()
                c.set_rules([GAMING])
                self.game(True)
                self.read(firmware_profile=firmware)

                def change(_data, done):
                    self.read(firmware_profile="balanced")  # what the helper leaves behind
                    done(None)
                self.advanced.change = change
                c.set_advanced({"reset": True}, self.assertIsNone)
                self.assertEqual(self.power.profile, after)
                self.game(False)
                self.assertEqual(self.power.profile, "balanced")

    def test_max_power_replaces_the_error_of_a_mode_that_was_not_given_back(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        self.refuse(self.power, "set_profile")
        self.game(False)
        self.assertIn("rules", c.state()["errors"])
        self.read(firmware_profile="max-power")
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.assertEqual(c.state()["errors"], {})

    def test_scene_picked_while_a_rule_sets_the_same_rate_does_not_depend_on_the_rule(self):
        c, waiting = self.started(), []
        c.set_rules([{"trigger": "game", "scene": "travel"}])
        working = self.display.set_refresh
        self.display.set_refresh = lambda _hz, done: waiting.append(done)
        self.game(True)
        self.display.set_refresh = working
        c.apply_scene("travel", self.assertIsNone)
        waiting[0]("busy")
        self.assertEqual(self.display.refresh_hz, 60)

    def test_mode_picked_during_the_password_prompt_of_max_power_wins(self):
        c, waiting, answers = self.started(), [], []
        self.advanced.change = lambda _data, done: waiting.append(done)
        c.set_advanced({"mode": "max-power"}, answers.append)
        c.set_profile("power-saver", self.assertIsNone)
        asked, self.power.set_profile = [], lambda profile, done: (asked.append(profile), done(None))
        self.read(firmware_profile="max-power")
        waiting[0](None)
        self.assertEqual((asked, answers), (["power-saver"], ["Another power mode was chosen meanwhile"]))

    def test_mode_picked_while_another_is_on_its_way_survives_a_hold(self):
        c = self.started()
        slow = Slow(self.power, "set_profile")
        c.set_profile("power-saver", self.assertIsNone)
        c.set_profile("performance", self.assertIsNone)
        self.power.holds, self.power.lasting_profile = True, "balanced"  # a program holds a third mode
        self.power.profile = "balanced"
        c.power_changed()
        self.power.profile = "power-saver"
        c.power_changed()
        self.power.holds, self.power.lasting_profile = False, None
        slow.finish()
        self.assertEqual(self.power.profile, "performance")

    def test_mode_picked_during_the_password_prompt_of_a_reset_stays(self):
        c, waiting = self.started(), []
        self.advanced.change = lambda _data, done: waiting.append(done)
        c.set_advanced({"reset": True}, self.assertIsNone)
        slow = Slow(self.power, "set_profile")
        c.set_profile("power-saver", self.assertIsNone)
        waiting[0](None)
        slow.finish()
        self.assertEqual(self.power.profile, "power-saver")

    def test_scene_picked_while_its_mode_is_held_makes_that_mode_the_users(self):
        c, asked = self.started(), []
        self.power.holds, self.power.lasting_profile = True, "balanced"  # GNOME's low battery saver
        self.power.profile = self.power.tuned = "power-saver"
        c.power_changed()
        self.power.set_profile = lambda profile, done: (asked.append(profile), done(None))
        c.apply_scene("travel", self.assertIsNone)
        self.assertEqual(asked, ["power-saver"])

    def test_cooling_leaves_a_mode_that_a_program_holds(self):
        self.power.profile = self.power.tuned = "performance"
        c, asked = self.started(), []
        c._cooling._level, c._cooling._want = "signifer-warm", "performance"
        c._cooling._next()
        real = self.power.set_profile
        self.power.set_profile = lambda profile, done: (asked.append(profile), real(profile, done))
        self.power.holds, self.power.lasting_profile = True, "performance"
        self.power.profile = "power-saver"
        c.power_changed()
        self.power.tuned = "power-saver"
        c.power_changed()
        self.power.holds, self.power.lasting_profile = False, None
        c.power_changed()
        self.power.profile = self.power.tuned = "performance"
        c.power_changed()
        self.assertEqual((asked, c.state()["profile"]), ([], "performance"))

    def test_cooling_that_ends_a_held_mode_gives_back_the_users(self):
        c, now = self.started(), [0.0]
        c.set_cooling(True)
        self.addCleanup(c.set_cooling, False)
        c._cooling._clock = lambda: now[0]
        self.power.holds, self.power.lasting_profile = True, "balanced"
        self.power.profile = self.power.tuned = "performance"
        c.power_changed()
        self.read(cpu_c=90, firmware_profile="performance")
        for now[0] in range(0, 700, 5):
            c._cooling.tick()
        self.assertEqual(self.power.tuned, "signifer-warm")
        self.power.holds, self.power.lasting_profile = False, None  # tuned-ppd ends it when TuneD's profile changes
        c.set_cooling(False)
        self.assertEqual(self.power.profile, "balanced")

    def test_answer_that_comes_after_a_rule_was_undone_leaves_no_error(self):
        c = self.started()
        c.set_scenes([{"id": "a", "name": "A", "charge_limit": False}])
        c.set_rules([{"trigger": "game", "scene": "a"}])
        slow = Slow(self.power, "set_charge_limit")
        self.game(True)
        self.game(False)
        (_, first), (_, second) = slow.calls
        second(None)
        first("The charge limit could not be changed")
        self.assertEqual(c.state()["errors"], {})

    def test_charge_limit_comes_back_if_upower_was_away_when_the_rule_began(self):
        c = self.started()
        c.set_scenes([{"id": "a", "name": "A", "charge_limit": True}, {"id": "b", "name": "B", "charge_limit": False}])
        self.power.charge_limit = None
        self.game(True)
        c.set_rules([{"trigger": "game", "scene": "a"}, {"trigger": "ac", "scene": "b"}])
        self.power.charge_limit = True
        self.game(False)
        self.assertFalse(self.power.charge_limit)
        c.set_rules([])
        self.assertTrue(self.power.charge_limit)

    def test_charge_limit_comes_back_if_it_was_unknown_when_the_next_rule_began(self):
        c, waiting = self.started(), []
        c.set_scenes([{"id": "a", "name": "A", "charge_limit": False}, {"id": "b", "name": "B", "refresh_hz": 60}])
        working = self.power.set_charge_limit

        def set_charge_limit(_enabled, done):
            self.power.charge_limit = None  # until UPower is read again
            waiting.append(done)
        self.power.set_charge_limit = set_charge_limit
        c.set_rules([{"trigger": "ac", "scene": "a"}, {"trigger": "game", "scene": "b"}])
        self.game(True)
        self.power.charge_limit, self.power.set_charge_limit = False, working
        waiting[0](None)
        c.set_rules([])
        c.tick()
        self.assertTrue(self.power.charge_limit)

    def test_light_of_a_rule_appears_once_the_keyboard_accepts_it(self):
        c = self.started()
        c.set_lighting(RED)
        c.set_scenes([{"id": "a", "name": "A", "lighting": {"kind": "off"}}])
        c.set_rules([{"trigger": "game", "scene": "a"}])
        with patch.object(self.player, "show", side_effect=HardwareError("not back from sleep yet")):
            self.game(True)
        c.reapply()
        self.assertEqual((c.state()["lighting"], self.player.shown[-1].colors), ({"kind": "off"}, ((0, 0, 0),) * 4))
        self.game(False)
        self.assertEqual((self.player.shown[-1], c.state()["errors"]), (lighting_from_dict(RED), {}))

    def test_fn_q_after_max_power_from_a_rule_is_the_users_choice(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        self.read(firmware_profile="max-power")
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.game(False)
        self.read(firmware_profile="low-power")
        self.power.set_profile("power-saver", self.assertIsNone)
        self.read(firmware_profile="max-power")
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        self.read(on_ac=False, firmware_profile="max-power")
        c.set_condition("battery", True)
        self.assertEqual(self.power.profile, "power-saver")

    def test_max_power_that_failed_leaves_the_rule_to_give_back_the_mode(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        self.advanced.change = lambda _data, done: done("no password")
        c.set_advanced({"mode": "max-power"}, lambda _error: None)
        self.game(False)
        self.assertEqual(self.power.profile, "balanced")

    def test_rule_that_turns_the_limit_off_wins_over_the_end_of_a_full_charge(self):
        c = self.started()
        scenes = c.state()["scenes"]
        c.set_scenes([scene | {"charge_limit": False} if scene["id"] == "travel" else scene for scene in scenes])
        c.set_rules([{"trigger": "battery", "scene": "travel"}])
        c.set_charge_full_once(True, self.assertIsNone)
        slow = Slow(self.power, "set_charge_limit")
        self.read(on_ac=False)
        c.set_condition("battery", True)
        slow.finish()
        c.tick()
        slow.finish()
        self.assertEqual((self.power.charge_limit, c.state()["charge_full_once"]), (False, False))
        self.read(on_ac=True)
        c.set_condition("battery", False)
        slow.finish()
        self.assertTrue(self.power.charge_limit)  # the user's own setting

    def test_limit_comes_back_if_the_laptop_was_unplugged_while_it_was_turned_off(self):
        c = self.started()
        c.set_scenes([scene | {"charge_limit": False} if scene["id"] == "travel" else scene
                      for scene in c.state()["scenes"]])
        c.set_rules([{"trigger": "battery", "scene": "travel"}])
        slow = Slow(self.power, "set_charge_limit")
        c.set_charge_full_once(True, self.assertIsNone)
        self.assertTrue(c.state()["busy"])
        self.read(on_ac=False)
        c.set_condition("battery", True)
        (first, first_done), (second, second_done) = slow.calls
        slow.calls.clear()
        slow._real(first, first_done)
        second_done("UPower is gone")
        self.assertFalse(c.state()["busy"])
        self.read(on_ac=True)
        c.set_condition("battery", False)
        c.tick()
        slow.finish()
        self.assertEqual((self.power.charge_limit, c.state()["charge_full_once"]), (True, False))

    def test_rule_that_ends_during_a_password_prompt_leaves_the_mode_that_was_asked_for(self):
        for refused in (None, "no password"):
            with self.subTest(refused):
                self.setUp()
                c, waiting = self.started(), []
                c.set_rules([GAMING])
                self.game(True)
                self.advanced.change = lambda _data, done: waiting.append(done)
                c.set_advanced({"mode": "max-power"}, lambda _error: None)
                slow = Slow(self.power, "set_profile")
                self.game(False)
                self.read(firmware_profile=None if refused else "max-power")
                waiting[0](refused)
                c.tick()
                slow.finish()
                self.assertEqual(self.power.profile, "balanced" if refused else "performance")

    def test_choosing_the_scene_a_rule_shows_makes_its_light_the_users(self):
        c = self.started()
        c.set_lighting(RED)
        c.set_scenes([scene | {"lighting": {"kind": "off"}} if scene["id"] == "travel" else scene
                      for scene in c.state()["scenes"]])
        c.set_rules([GAMING, {"trigger": "battery", "scene": "travel"}])
        self.game(True)
        c.apply_scene("gaming", self.assertIsNone)
        self.game(False)
        self.read(on_ac=False)
        c.set_condition("battery", True)
        self.assertEqual((c.state()["lighting"], c.state()["last_lit"]), ({"kind": "off"}, AURORA))

    def test_max_power_ends_if_unplugged_while_the_password_is_asked(self):
        c, waiting, asked = self.started(), [], []
        self.advanced.change = lambda _data, done: waiting.append(done)
        self.power.set_profile = lambda profile, done: (asked.append(profile), done(None))
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        c.set_condition("battery", True)
        self.read(on_ac=False, firmware_profile="max-power")
        waiting[0](None)
        self.assertEqual(asked, ["balanced"])

    def test_ending_max_power_is_tried_once_a_minute_until_the_firmware_did_it(self):
        for answer in ("busy", None):
            with self.subTest(answer):
                self.setUp()
                c, asked, now = self.started(), [], [1e9]
                self.read(on_ac=False, firmware_profile="custom")
                self.power.set_profile = lambda profile, done: (asked.append(profile), done(answer))
                with patch("time.monotonic", lambda: now[0]):
                    c.set_condition("battery", True)
                    for _ in range(10):
                        c.power_changed()
                    self.assertEqual(asked, ["balanced"])
                    now[0] += 61
                    c.power_changed()
                    self.assertEqual(asked, ["balanced"] * 2)
                    self.read(on_ac=False, firmware_profile="balanced")
                    c.tick()
                    self.assertFalse(c._timer)

    def test_no_timer_on_battery_without_a_known_mode(self):
        self.power.profile = self.power.tuned = None
        self.advanced.values["supported"] = False
        c = self.started()
        self.read(on_ac=False, firmware_profile=None)
        c.set_condition("battery", True)
        c.power_changed()
        self.assertFalse(c._timer)

    def test_ending_max_power_waits_for_the_firmware_and_is_tried_again_by_itself(self):
        c, asked = self.started(), []
        self.read(on_ac=False, firmware_profile=None)
        self.power.set_profile = lambda profile, done: (asked.append(profile), done("busy"))
        c.set_condition("battery", True)
        self.assertTrue(c._timer)
        self.read(on_ac=False, firmware_profile="custom")
        c.tick()
        c.tick()  # not again so soon
        self.assertEqual(asked, ["balanced"])
        with patch("signifer.service.controller.time.monotonic", lambda: time.time() + 1e9):
            c.tick()
            self.read(on_ac=False, firmware_profile="balanced")
            c.tick()
        self.assertEqual((asked, c._timer), (["balanced"] * 2, 0))

    def test_ending_max_power_stops_when_the_charger_is_back(self):
        c, asked = self.started(), []
        self.read(on_ac=False, firmware_profile="max-power")
        self.power.set_profile = lambda profile, done: (asked.append(profile), done("busy"))
        c.set_condition("battery", True)
        c.set_condition("battery", False)
        with patch("signifer.service.controller.time.monotonic", lambda: time.time() + 1e9):
            c.tick()
        self.assertEqual((asked, c._timer), (["balanced"], 0))

    def test_charger_is_followed_without_upower(self):
        c = self.started()
        c.set_rules([{"trigger": "ac", "scene": "gaming"}])
        c.set_charge_full_once(True, self.assertIsNone)
        self.read(on_ac=True, battery_pct=70, charging=True)
        self.power.errors["battery"] = "gone"
        c.power_changed()
        c.tick()
        self.assertEqual(c.state()["active_rule"], "ac")
        self.read(on_ac=False, battery_pct=70)
        c.tick()
        self.assertEqual((c.state()["active_rule"], self.power.charge_limit), (None, True))
        self.read(on_ac=None)
        c.tick()
        self.read(on_ac=True)
        c.tick()
        self.assertEqual(c.state()["active_rule"], "ac")
        c.set_rules([])
        self.assertTrue(c._timer)  # animations and Max Power depend on it too
        del self.power.errors["battery"]
        c.power_changed()
        self.assertFalse(c._timer)

    def test_restore_waits_for_an_undo_that_then_fails(self):
        c, answers = self.started(), []
        c.set_rules([{"trigger": "game", "scene": "travel"}])
        self.game(True)
        waiting, self.display.set_refresh = [], lambda _hz, done: waiting.append(done)
        self.game(False)
        c.restore(answers.append)
        self.assertEqual(answers, [])
        waiting.pop()("busy")
        self.assertEqual(answers, ["busy"])
        self.assertIsNotNone(json.loads(self.path.read_text())["held"])

    def test_restore_reports_what_it_cannot_reach(self):
        c, answers = self.started(), []
        c.set_rules([GAMING])
        self.game(True)
        self.power.profile = self.power.tuned = None
        c.restore(answers.append)
        self.assertIn("not given back", answers[0])
        self.assertIsNotNone(json.loads(self.path.read_text())["held"])

    def test_restore_that_starts_the_service_waits_for_the_hardware(self):
        c = self.started()
        c.set_rules([{"trigger": "ac", "scene": "gaming"}])
        self.assertEqual(self.power.profile, "performance")
        self.power.ready = False
        c, answers = self.make(), []
        c.restore(answers.append)
        c.start()
        self.addCleanup(lambda: c._timer and GLib.source_remove(c._timer))
        run_loop(.3)
        self.assertEqual(answers, [])
        self.power.ready = True
        c.tick()
        run_loop(.3)
        self.assertEqual((answers, self.power.profile), ([None], "balanced"))

    def test_invalid_advanced_change_leaves_cooling_alone(self):
        self.power.profile = self.power.tuned = "performance"
        c = self.started()
        c._cooling._level, c._cooling._want = "signifer-warm", "performance"
        c._cooling._next()
        for bad in ({"mode": "turbo"}, {"mode": "custom", "limits": {"x": 1}}, {"mode": []}, [], None):
            with self.subTest(bad), self.assertRaises(ValueError):
                c.set_advanced(bad, self.fail)
            self.assertEqual(self.power.tuned, "signifer-warm")
            with self.assertRaises(ValueError):
                self.advanced.change(bad, self.fail)

    def test_names_that_cannot_be_shown_are_refused_and_old_ones_repaired(self):
        c = self.started()
        for name in ("a\ud800", "a\0"):
            with self.subTest(name), self.assertRaises(ValueError):
                c.set_scenes([{"id": "a", "name": name}])
            self.path.parent.mkdir(exist_ok=True)
            self.path.write_text(json.dumps({"scenes": [{"id": "a", "name": name}], "charge_full_once": True}))
            state = self.make().state()
            self.assertEqual((state["scenes"][0]["name"], state["errors"]), ("a\ufffd", {}))
        c.set_scenes([{"id": "a", "name": "👨‍👩‍👧 é"}])

    def test_impossible_sleep_reports_are_dropped(self):
        good = {"start": 1798000000, "end": 1798020000, "asleep_s": 20000, "lost_pct": 1.5, "watts": 0.4}
        bad = [good | change for change in ({"start": float("nan")}, {"end": float("inf")}, {"end": 1e18}, {"start": -1},
                                            {"watts": -1}, {"lost_pct": 101}, {"watts": True})]
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({"sleeps": [*bad, 5, *({**good, "asleep_s": n} for n in range(20))]}))
        c = self.make()
        self.assertEqual(([sleep["asleep_s"] for sleep in c.sleeps], c.state()["errors"]), (list(range(6, 20)), {}))

    def test_one_damaged_setting_does_not_leave_the_charge_limit_off(self):
        self.started().set_charge_full_once(True, self.assertIsNone)
        self.path.write_text(json.dumps(json.loads(self.path.read_text()) | {"alerts": ["nonsense"]}))
        c = self.started()
        self.assertIn("config", c.state()["errors"])
        c.set_condition("battery", True)
        self.assertTrue(self.power.charge_limit)

    def test_recovered_settings_are_saved_at_once(self):
        self.started().set_charge_full_once(True, self.assertIsNone)
        self.path.write_text(json.dumps(json.loads(self.path.read_text()) | {"alerts": ["nonsense"]}))
        self.make()
        c = self.started()  # stopped before anything else was saved
        c.set_condition("battery", True)
        self.assertTrue(self.power.charge_limit)

    def test_damaged_settings_stay_until_a_copy_is_safe(self):
        self.path.parent.mkdir()
        text = '{"charge_full_once": true, "alerts": 1}'
        self.path.write_text(text)
        with patch("pathlib.Path.hardlink_to", side_effect=PermissionError(13, "no")):
            c = self.started()
            self.assertTrue(c.state()["charge_full_once"])
            c.set_lighting(RED)
            self.assertEqual(self.path.read_text(), text)
            self.assertIn("config", c.state()["errors"])
        c.set_lighting(AURORA)
        self.assertEqual(self.path.with_name("config.json.bad").read_text(), text)
        self.assertTrue(json.loads(self.path.read_text())["charge_full_once"])
        self.assertIn("config.json.bad", c.state()["errors"]["config"])

    def full_disk(self):
        return patch("signifer.service.config.save", side_effect=OSError(28, "No space left on device"))

    def test_full_charge_does_not_start_without_a_record(self):
        c, answers = self.started(), []
        c.set_lighting(RED)
        with self.full_disk():
            c.set_charge_full_once(True, answers.append)
        self.assertIn("could not be saved", answers[0])
        self.assertEqual((self.power.charge_limit, c.state()["charge_full_once"]), (True, False))
        self.assertNotIn("config", c.state()["errors"])  # nothing is left to save
        c.set_charge_full_once(True, self.assertIsNone)
        self.assertFalse(self.power.charge_limit)

    def test_rule_that_ends_while_a_mode_is_held_still_gives_back_the_users(self):
        c = self.with_travel_rule()
        self.power.holds = True  # by GNOME, with power-profiles-daemon, which cannot name the lasting mode
        self.elsewhere(profile="power-saver")
        self.game(False)
        self.assertEqual(self.power.profile, "power-saver")
        self.power.holds = False
        self.elsewhere(profile="balanced")
        self.assertEqual((self.power.profile, json.loads(self.path.read_text())["held"]), ("performance", None))

    def test_full_charge_is_remembered_until_the_limit_is_seen_again(self):
        c = self.started()

        def vanish(_enabled, done):
            self.power.charge_limit = None
            done("The battery is no longer available")
        with patch.object(self.power, "set_charge_limit", vanish):
            c.set_charge_full_once(True, lambda error: self.assertIn("no longer", error))
        self.assertTrue(json.loads(self.path.read_text())["charge_full_once"])
        self.power.charge_limit = False
        c.tick()
        self.assertTrue(self.power.charge_limit)
        self.assertFalse(json.loads(self.path.read_text())["charge_full_once"])

    def test_value_changed_back_before_the_first_look_stays(self):
        self.power.profile = self.power.tuned = "performance"
        c = self.controller = self.started()
        c.set_scenes([{"id": "a", "name": "A", "profile": "balanced", "refresh_hz": 60, "charge_limit": False}])
        c.set_rules([{"trigger": "game", "scene": "a"}])
        self.game(True)
        self.elsewhere(profile="performance", refresh_hz=165, charge_limit=True)
        self.elsewhere(profile="balanced", refresh_hz=60, charge_limit=False)
        self.game(False)
        self.assertEqual((self.power.profile, self.display.refresh_hz, self.power.charge_limit), ("balanced", 60, False))

    def test_rule_that_starts_while_a_mode_is_held_waits_for_the_users(self):
        c = self.controller = self.started()
        c.set_rules([GAMING])
        self.power.holds, self.power.profile = True, "power-saver"
        self.power.tuned = None
        self.game(True)
        self.assertEqual(self.power.profile, "power-saver")
        self.power.holds = False
        self.elsewhere(profile="balanced")
        self.assertEqual(self.power.profile, "performance")
        self.game(False)
        self.assertEqual(self.power.profile, "balanced")

    def test_refused_rate_does_not_cancel_the_one_that_waits(self):
        c = self.started()
        c.set_rules([{"trigger": "game", "scene": "travel"}])
        self.display.refresh_hz = None
        self.game(True)
        works = self.refuse(self.display, "set_refresh")
        c.set_refresh(165, lambda error: self.assertEqual(error, "busy"))
        works()
        self.display.refresh_hz = 165
        c.tick()
        self.assertEqual(self.display.refresh_hz, 60)

    def test_limits_that_are_not_offered_leave_cooling_alone(self):
        self.power.profile = self.power.tuned = "performance"
        c, answers = self.started(), []
        c._cooling._level, c._cooling._want = "signifer-warm", "performance"
        c._cooling._next()
        c.set_advanced({"mode": "custom", "limits": {"ppt_pl1_spl": 999}}, answers.append)
        self.assertIn("does not offer", answers[0])
        self.assertEqual(self.power.tuned, "signifer-warm")

    def test_rule_that_ended_is_undone_even_if_the_next_cannot_be_saved(self):
        c = self.started()
        c.set_scenes([{"id": "a", "name": "A", "profile": "power-saver"}, {"id": "b", "name": "B", "refresh_hz": 60}])
        c.set_rules([{"trigger": "ac", "scene": "a"}, {"trigger": "game", "scene": "b"}])
        self.assertEqual(self.power.profile, "power-saver")
        with self.full_disk():
            self.game(True)
            self.assertEqual((self.power.profile, self.display.refresh_hz), ("balanced", 165))
        c.tick()
        self.assertEqual((self.display.refresh_hz, c.state()["errors"]), (60, {}))

    def test_rule_waits_for_a_record_and_ends_without_one(self):
        c = self.started()
        c.set_rules([GAMING])
        with self.full_disk():
            self.game(True)
            c.tick()
            self.assertEqual((self.power.profile, self.display.refresh_hz, self.player.shown), ("balanced", 165, []))
            self.assertIn("could not be saved", c.state()["errors"]["rules"])
        c.tick()
        self.assertEqual((self.power.profile, c.state()["errors"]), ("performance", {}))
        with self.full_disk():
            self.game(False)
            self.assertEqual(self.power.profile, "balanced")
        c.tick()
        self.assertEqual((json.loads(self.path.read_text())["held"], c.state()["errors"]), (None, {}))

    def test_cooling_waits_for_a_record(self):
        self.power.profile = self.power.tuned = "performance"
        c, now = self.started(), [0.0]
        c.set_cooling(True)
        self.addCleanup(c.set_cooling, False)
        c._cooling._clock = lambda: now[0]
        self.read(cpu_c=90, firmware_profile="performance")
        with self.full_disk():
            for now[0] in range(0, 60, 5):
                c._cooling.tick()
            self.assertEqual(self.power.tuned, "performance")
            self.assertIn("could not be saved", c.state()["cooling"]["problem"])
        for now[0] in range(60, 180, 5):
            c._cooling.tick()
        self.assertEqual(self.power.tuned, "signifer-warm")
        self.assertIsNone(c.state()["cooling"]["problem"])

    def elsewhere(self, **values):
        """Another program changes these, and we look twice."""
        for name, value in values.items():
            setattr(self.display if name == "refresh_hz" else self.power, name, value)
        self.power.tuned = self.power.profile
        self.controller.power_changed()
        self.controller.tick()
        self.controller.tick()

    def with_travel_rule(self):
        self.power.profile = self.power.tuned = "performance"
        c = self.controller = self.started()
        c.set_scenes([{"id": "a", "name": "A", "profile": "balanced", "refresh_hz": 60, "charge_limit": False}])
        c.set_rules([{"trigger": "game", "scene": "a"}])
        self.game(True)
        c.tick()
        self.assertEqual(c.state()["held"], ["profile", "refresh_hz", "charge_limit"])
        return c

    def test_value_changed_elsewhere_and_back_stays_even_after_a_restart(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                self.setUp()
                c = self.with_travel_rule()
                self.elsewhere(profile="performance", refresh_hz=165, charge_limit=True)
                if restart:
                    c = self.controller = self.started()
                self.elsewhere(profile="balanced", refresh_hz=60, charge_limit=False)
                self.assertEqual(c.state()["held"], [])
                self.game(False)
                self.assertEqual((self.power.profile, self.display.refresh_hz, self.power.charge_limit),
                                 ("balanced", 60, False))

    def test_values_that_only_seem_changed_come_back(self):
        c = self.with_travel_rule()
        self.elsewhere(profile=None, refresh_hz=None, charge_limit=None)  # services restart, and the lid is closed
        self.power.holds = True  # power-profiles-daemon cannot name the lasting mode
        self.elsewhere(profile="power-saver", refresh_hz=165, charge_limit=False)
        self.power.holds = False
        self.elsewhere(profile="balanced")
        self.assertEqual((c.state()["held"], self.display.refresh_hz), (["profile", "refresh_hz", "charge_limit"], 60))
        self.game(False)
        self.assertEqual((self.power.profile, self.display.refresh_hz, self.power.charge_limit), ("performance", 165, True))

    def test_mode_that_takes_long_to_arrive_is_not_a_change(self):
        c = self.started()
        c.set_rules([GAMING])
        slow = Slow(self.power, "set_profile")
        self.game(True)
        for _ in range(4):
            c.tick()
        slow.finish()
        self.assertIn("profile", c.state()["held"])
        self.game(False)
        for _ in range(4):
            c.tick()
        slow.finish()
        self.assertEqual((self.power.profile, c.state()["held"]), ("balanced", []))

    def test_cooling_during_a_rule_is_not_a_change(self):
        c = self.started()
        c.set_rules([GAMING])
        self.game(True)
        c._cooling._level = "signifer-warm"
        c._cooling._next()
        for _ in range(3):
            c.tick()
        self.assertEqual((self.power.tuned, self.power.profile), ("signifer-warm", None))
        self.assertIn("profile", c.state()["held"])
        c._cooling.release()

    def test_rate_waits_for_the_lid_and_comes_back(self):
        for chosen in (None, 165):
            with self.subTest(chosen=chosen):
                self.setUp()
                self.display.refresh_hz, self.display.rates = None, []
                c = self.started()
                c.set_rules([{"trigger": "game", "scene": "travel"}])
                self.game(True)
                self.assertEqual((self.power.profile, c.state()["errors"]), ("power-saver", {}))
                self.display.refresh_hz, self.display.rates = 165, [60, 165]
                if chosen:
                    c.set_refresh(chosen, self.assertIsNone)
                c.tick()
                self.assertEqual((self.display.refresh_hz, c.state()["errors"]), (chosen or 60, {}))
                self.game(False)
                self.assertEqual(self.display.refresh_hz, 165)

    def test_next_rule_sets_its_rate_after_the_lid_opens(self):
        self.display.rates = [60, 90, 165]
        c = self.started()
        c.set_scenes([{"id": "a", "name": "A", "refresh_hz": 60}, {"id": "b", "name": "B", "refresh_hz": 90}])
        c.set_rules([{"trigger": "ac", "scene": "a"}, {"trigger": "game", "scene": "b"}])
        self.display.refresh_hz = None
        self.game(True)
        self.display.refresh_hz = 60  # what the first rule had set
        c.tick()
        self.assertEqual(self.display.refresh_hz, 90)
        c.set_rules([])
        self.assertEqual(self.display.refresh_hz, 165)

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_settings_that_cannot_be_read_are_kept(self):
        self.path.parent.mkdir()
        self.path.write_text('{"future": 1}')
        self.path.chmod(0)
        c, answers = self.started(), []
        c.set_lighting(RED)
        self.assertIn("could not be read", c.state()["errors"]["config"])
        c.restore(answers.append)
        self.assertIn("could not be read", answers[0])
        self.path.chmod(0o600)
        self.assertEqual((self.path.read_text(), len(list(self.path.parent.iterdir()))), ('{"future": 1}', 1))

    def test_impossible_refresh_rate_is_rejected(self):
        c = self.started()
        for hz in (-5, 0, 1001):
            with self.subTest(hz), self.assertRaises(ValueError):
                c.set_refresh(hz, self.fail)

    def test_auto_ripple_finds_the_colors_of_an_animation_that_starts_dark(self):
        self.with_typing()
        c = self.started()
        c.set_lighting({"kind": "animated", "id": "comet"})
        c.set_lighting(AUTO)
        self.assertTrue(any(map(any, c.state()["lighting"]["colors"])))

    def test_auto_ripple_of_a_rule_looks_the_same_after_a_game(self):
        self.with_typing()
        c = self.started()
        c.set_lighting(RED)
        c.set_scenes([{"id": "a", "name": "A", "lighting": AUTO}, {"id": "g", "name": "G", "lighting": AURORA}])
        c.set_rules([{"trigger": "ac", "scene": "a"}, {"trigger": "game", "scene": "g"}])
        before = c.state()["lighting"]
        self.game(True)
        self.assertEqual(c.state()["lighting"], AURORA)
        self.game(False)
        self.assertEqual(c.state()["lighting"], before)
