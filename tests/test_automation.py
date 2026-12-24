import unittest
from dataclasses import replace
from unittest.mock import patch

from signifer.model import Builtin, Off, Rule, Scene, scene_from_dict, scene_to_dict
from signifer.service.automation import Automation

BLUE = Builtin("static", ((0, 0, 255),) * 4)
GAMING = Scene("gaming", "Gaming", "performance", 165, BLUE)
TRAVEL = Scene("travel", "Travel", "power-saver", 60, Off())
QUIET = Scene("quiet", "Quiet", "power-saver")
SCENES = [GAMING, TRAVEL, QUIET]
GAME, BATTERY, AC = Rule("game", "gaming"), Rule("battery", "travel"), Rule("ac", "gaming")
LOW = Rule("battery_below", "quiet", percent=20)
NIGHT = Rule("time", "travel", start="22:00", end="07:00")
MINE = {"profile": "balanced", "refresh_hz": 120, "lighting": Builtin("static", ((9, 9, 9),) * 4),
        "charge_limit": True}


class Laptop:
    """Holds the settings that scenes change."""
    def __init__(self, **values):
        self.values, self.applied, self.error = {**MINE, **values}, [], None

    def current(self):
        return Scene("now", "Now", **self.values)

    def apply(self, scene, done):
        self.applied.append(scene)
        if self.error:
            return done(self.error)
        self.values |= {name: getattr(scene, name) for name in MINE if getattr(scene, name) is not None}
        done(None)


class AutomationTest(unittest.TestCase):
    def setUp(self):
        self.laptop = Laptop()
        self.automation = Automation(self.laptop.apply, self.laptop.current)

    def see(self, *rules, scenes=SCENES, **facts):
        facts = {"on_ac": True, "battery_pct": 80, "game": False, "time": "12:00", **facts}
        return self.automation.update(rules, scenes, facts)

    def has(self, **values):
        self.assertEqual(self.laptop.values, {**MINE, **values})

    def test_nothing_happens_without_a_rule_that_holds(self):
        self.assertIsNone(self.see())
        self.assertIsNone(self.see(GAME, BATTERY))
        self.assertEqual(self.laptop.applied, [])

    def test_rule_applies_its_scene_once_and_then_everything_returns(self):
        for _ in range(3):
            self.assertEqual(self.see(GAME, game=True), "game")
        self.assertEqual(self.laptop.applied, [GAMING])
        self.assertIsNone(self.see(GAME))
        self.has()

    def test_rule_that_already_holds_applies_on_the_first_update(self):
        self.assertEqual(self.see(AC), "ac")
        self.has(profile="performance", refresh_hz=165, lighting=BLUE)

    def test_strongest_rule_wins_in_any_order(self):
        self.assertEqual(self.see(BATTERY, NIGHT, LOW, GAME, on_ac=False, battery_pct=5, game=True, time="23:00"),
                         "game")
        self.assertEqual(self.see(BATTERY, NIGHT, LOW, on_ac=False, battery_pct=5, time="23:00"), "battery_below")
        self.assertEqual(self.see(BATTERY, NIGHT, on_ac=False, time="23:00"), "time")

    def test_game_ending_on_battery_falls_to_the_battery_rule_then_to_the_users_values(self):
        self.see(GAME, BATTERY, game=True)
        self.assertEqual(self.see(GAME, BATTERY, on_ac=False), "battery")
        self.has(profile="power-saver", refresh_hz=60, lighting=Off())
        self.see(GAME, BATTERY)
        self.has()

    def test_next_rule_does_not_keep_values_only_the_first_one_set(self):
        self.see(GAME, LOW, game=True, battery_pct=10)
        self.see(GAME, LOW, battery_pct=10)
        self.has(profile="power-saver")

    def test_value_the_user_changes_during_a_rule_stays(self):
        self.see(GAME, game=True)
        self.laptop.values["refresh_hz"] = 60
        self.see(GAME, game=True)
        self.has(profile="performance", refresh_hz=60, lighting=BLUE)
        self.see(GAME)
        self.has(refresh_hz=60)

    def test_value_the_user_changes_is_theirs_after_the_next_rule_too(self):
        self.see(GAME, BATTERY, game=True, on_ac=False)
        self.laptop.values["refresh_hz"] = 90
        self.see(GAME, BATTERY, on_ac=False)
        self.assertEqual(self.laptop.values["refresh_hz"], 60)
        self.see(GAME, BATTERY)
        self.has(refresh_hz=90)

    def test_two_rules_with_the_same_scene_do_not_undo_the_users_change(self):
        self.see(BATTERY, NIGHT, on_ac=False)
        self.laptop.values["profile"] = "balanced"
        self.assertEqual(self.see(BATTERY, NIGHT, on_ac=False, time="23:00"), "time")
        self.assertEqual(len(self.laptop.applied), 1)

    def test_values_that_could_not_be_read_are_left_as_the_scene_set_them(self):
        self.laptop.values["lighting"] = None
        self.see(GAME, game=True)
        self.see(GAME)
        self.has(lighting=BLUE)

    def test_power_mode_outside_our_three_is_the_users_choice(self):
        self.see(GAME, game=True)
        self.laptop.values["profile"] = None
        self.see(GAME)
        self.has(profile=None)

    def test_rule_for_a_deleted_scene_is_skipped(self):
        self.assertEqual(self.see(GAME, BATTERY, scenes=[TRAVEL], game=True, on_ac=False), "battery")
        self.assertIsNone(self.see(GAME, scenes=[], game=True))
        self.has()

    def test_holds_what_the_rule_set_until_the_user_changes_it(self):
        self.assertEqual(self.automation.holds(self.laptop.current()), [])
        self.see(LOW, battery_pct=10)
        self.assertEqual(self.automation.holds(self.laptop.current()), ["profile"])  # Quiet names nothing else
        self.see(GAME, LOW, battery_pct=10, game=True)
        self.assertEqual(self.automation.holds(self.laptop.current()), ["profile", "refresh_hz", "lighting"])
        self.automation.claim(profile="performance")  # the same value, but now the user's own
        self.laptop.values["refresh_hz"] = 60  # changed in GNOME's settings
        self.assertEqual(self.automation.holds(self.laptop.current()), ["lighting"])
        self.see(GAME, LOW)
        self.assertEqual(self.automation.holds(self.laptop.current()), [])

    def test_holds_only_what_the_active_scene_names(self):
        def holds():
            return self.automation.holds(self.laptop.current())
        self.see(GAME, LOW, battery_pct=10, game=True)
        self.laptop.error = "The screen is off"
        self.see(GAME, LOW, battery_pct=10)  # Quiet names a mode only, and giving back the rest fails
        self.assertNotIn("refresh_hz", holds())
        self.assertNotIn("lighting", holds())

        self.laptop.error = None
        self.see(GAME, game=True)
        self.assertIn("lighting", holds())
        edited = [Scene("gaming", "Gaming", charge_limit=False)]
        self.see(GAME, scenes=edited, game=True)
        self.assertEqual(holds(), [])

    def test_deleting_the_active_scene_returns_the_users_values(self):
        self.see(GAME, game=True)
        self.assertIsNone(self.see(GAME, scenes=[TRAVEL], game=True))
        self.has()

    def test_edited_scene_waits_for_the_next_time_and_still_returns_everything(self):
        self.see(GAME, game=True)
        edited = [replace(GAMING, refresh_hz=None, lighting=Off())]
        self.see(GAME, scenes=edited, game=True)
        self.assertEqual(self.laptop.applied, [GAMING])
        self.see(GAME, scenes=edited)
        self.has()
        self.see(GAME, scenes=edited, game=True)
        self.has(profile="performance", lighting=Off())

    def test_pointing_the_active_rule_at_another_scene_applies_it(self):
        self.see(GAME, game=True)
        self.see(Rule("game", "travel"), game=True)
        self.has(profile="power-saver", refresh_hz=60, lighting=Off())

    def test_removing_the_active_rule_returns_the_users_values(self):
        self.see(GAME, game=True)
        self.assertIsNone(self.see(game=True))
        self.has()

    def test_time_range(self):
        day = Rule("time", "travel", start="09:00", end="17:00")
        for rule, time, active in ((day, "08:59", False), (day, "09:00", True), (day, "16:59", True),
                                   (day, "17:00", False), (NIGHT, "21:59", False), (NIGHT, "22:00", True),
                                   (NIGHT, "00:00", True), (NIGHT, "06:59", True), (NIGHT, "07:00", False)):
            with self.subTest(rule=rule.start, time=time):
                self.assertEqual(self.see(rule, time=time), "time" if active else None)

    def test_battery_level_needs_three_percent_more_to_end(self):
        for percent, active in ((20, False), (19, True), (22, True), (23, False), (20, False)):
            with self.subTest(percent):
                self.assertEqual(self.see(LOW, battery_pct=percent), "battery_below" if active else None)

    def test_the_highest_battery_levels_end_when_full(self):
        for percent in (98, 99):
            with self.subTest(percent):
                rule = Rule("battery_below", "quiet", percent=percent)
                self.assertEqual(self.see(rule, battery_pct=percent - 1), "battery_below")
                self.assertEqual(self.see(rule, battery_pct=99), "battery_below")
                self.assertIsNone(self.see(rule, battery_pct=100))

    def test_missing_facts_neither_start_nor_end_a_rule(self):
        unknown = {"on_ac": None, "battery_pct": None, "game": None, "time": None}
        for rule, facts in ((GAME, {"game": True}), (LOW, {"battery_pct": 5}), (NIGHT, {"time": "23:00"}),
                            (BATTERY, {"on_ac": False}), (AC, {})):
            with self.subTest(rule.trigger):
                self.assertIsNone(self.see(rule, **unknown))
                self.see(rule, **facts)
                self.assertEqual(self.see(rule, **unknown), rule.trigger)
                self.see()

    def test_users_values_survive_a_restart_during_a_rule(self):
        for still_playing in (True, False):
            with self.subTest(still_playing=still_playing):
                self.laptop = Laptop()
                self.automation = Automation(self.laptop.apply, self.laptop.current)
                self.see(GAME, game=True)
                saved = tuple(scene_from_dict(scene_to_dict(scene)) for scene in self.automation.held)
                self.automation = Automation(self.laptop.apply, self.laptop.current, saved)
                self.see(GAME, game=still_playing)
                self.see(GAME)
                self.has()
                self.assertIsNone(self.automation.held)

    def test_failed_undo_is_tried_again(self):
        self.see(GAME, game=True)
        self.laptop.error = "busy"
        self.see(GAME)
        self.assertIsNotNone(self.automation.held)
        asked = len(self.laptop.applied)
        for _ in range(5):
            self.see(GAME)
        self.assertEqual(len(self.laptop.applied), asked)  # TuneD does not survive many switches
        self.laptop.error = None
        with patch("time.monotonic", lambda: 1e9):
            self.see(GAME)
        self.has()
        self.assertIsNone(self.automation.held)

    def test_claimed_value_stays_even_if_the_rule_set_the_same(self):
        self.see(GAME, game=True)
        self.automation.claim(profile="performance")
        self.see(GAME)
        self.has(profile="performance")

    def test_restart_keeps_a_change_made_during_the_rule(self):
        self.see(GAME, game=True)
        self.laptop.values |= {"profile": "power-saver", "refresh_hz": 120}  # logging out resets the rate
        self.automation = Automation(self.laptop.apply, self.laptop.current, self.automation.held)
        self.see(GAME, game=True)
        self.has(profile="power-saver", refresh_hz=165, lighting=BLUE)


if __name__ == "__main__":
    unittest.main()
