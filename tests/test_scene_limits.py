"""Scenes with the user's own CPU and GPU limits, which need a password."""
import json
import unittest

from signifer.model import scene_from_dict, scene_to_dict
from signifer.service import config
from tests.test_controller import ControllerCase
from tests.test_overlap import Slow

LIMITS = {"ppt_pl1_spl": 90, "gpu_nv_ctgp": 100}
CUSTOM = {"mode": "custom", "limits": LIMITS}
PLAY = {"id": "play", "name": "Play", "profile": "performance", "refresh_hz": 60, "limits": LIMITS}
QUIET = {"id": "quiet", "name": "Quiet", "profile": "power-saver"}


class SavedLimitsTest(unittest.TestCase):
    def test_round_trip_and_old_scenes(self):
        self.assertEqual(scene_to_dict(scene_from_dict(PLAY))["limits"], LIMITS)
        self.assertIsNone(scene_from_dict(QUIET).limits)

    def test_bad_limits_are_rejected(self):
        for bad in ({}, [], "x", 5, {"x": 1}, {"cpu_temp": "90"}, {"cpu_temp": True}, {"cpu_temp": 90.0},
                    {"cpu_temp": None}, {"cpu_temp": 0}, {"cpu_temp": -90}):
            with self.subTest(bad), self.assertRaises(ValueError):
                config.scenes_from([PLAY | {"limits": bad}])


class SceneLimitsTest(ControllerCase):
    def setUp(self):
        super().setUp()
        self.read(firmware_profile=None)
        self.modes, self.sent, self.waiting, self.answers = [], [], [], []
        set_profile, self.change = self.power.set_profile, self.advanced.change
        self.power.set_profile = lambda mode, done: (self.modes.append(mode), set_profile(mode, done))
        self.advanced.change = lambda data, done: (
            self.sent.append((data, self.power.profile, self.display.refresh_hz)), self.waiting.append(done))

    def started(self):
        c = super().started()
        c.set_scenes([PLAY, QUIET, PLAY | {"id": "other", "limits": {"cpu_temp": 90}}])
        return c

    def approve(self):
        self.change(self.sent[-1][0], lambda _error: None)
        self.read(firmware_profile="custom")
        self.waiting.pop()(None)

    def test_limits_come_last_and_survive_a_restart(self):
        self.started()
        c = super().started()
        self.assertFalse(c.state()["busy"])
        c.apply_scene("play", self.answers.append)
        self.assertEqual((self.sent, self.answers), ([(CUSTOM, "performance", 60)], []))
        self.assertTrue(c.state()["busy"])
        self.approve()
        self.assertFalse(c.state()["busy"])
        self.assertEqual((self.answers, self.modes), ([None], ["performance"]))

    def test_a_slow_screen_or_a_password_counts_as_busy(self):
        c, slow = self.started(), Slow(self.display, "set_refresh")
        self.advanced.busy = True
        self.assertTrue(c.state()["busy"])
        self.advanced.busy = False
        c.set_refresh(60, self.answers.append)
        self.assertTrue(c.state()["busy"])
        slow.finish()
        self.assertFalse(c.state()["busy"])

    def test_limits_wait_until_the_power_mode_is_in_place(self):
        c, slow = self.started(), Slow(self.power, "set_profile")
        c.apply_scene("play", self.answers.append)
        self.assertEqual(self.sent, [])
        self.assertTrue(c.state()["busy"])
        slow.finish()
        self.assertEqual(len(self.sent), 1)

    def test_rule_uses_the_scene_without_its_limits(self):
        c = self.started()
        c.set_rules([{"trigger": "game", "scene": "play"}])
        self.game(True)
        self.assertEqual((self.power.profile, self.sent), ("performance", []))
        self.assertEqual([scene["limits"] for scene in json.loads(self.path.read_text())["held"]], [None, None])
        c.apply_scene("play", self.answers.append)  # by hand, while the rule is active
        self.approve()
        self.game(False)
        self.assertEqual((self.answers, self.modes), ([None], ["performance"]))

    def test_rest_of_the_scene_stays_when_limits_are_impossible(self):
        c = self.started()
        for name, value, message in (("available", False, "set them up"), ("supported", False, "Legion")):
            with self.subTest(name):
                self.power.profile, self.display.refresh_hz, self.answers = "balanced", 165, []
                self.advanced.values[name] = value
                c.apply_scene("play", self.answers.append)
                self.assertEqual((self.power.profile, self.display.refresh_hz), ("performance", 60))
                self.assertRegex(self.answers[0], f"^CPU and GPU limits not set. .*{message}")
        self.advanced.values |= {"available": True, "supported": True}
        c.set_condition("battery", True)
        c.apply_scene("play", self.answers.append)
        self.assertEqual((self.answers[-1], self.sent), ("CPU and GPU limits not set. Plug in the charger first", []))

    def test_cancelling_keeps_the_rest_and_can_be_tried_again(self):
        c = self.started()
        c.apply_scene("play", self.answers.append)
        self.waiting.pop()("The change was not approved")
        self.assertEqual(self.answers, ["CPU and GPU limits not set. The change was not approved"])
        self.assertEqual((self.power.profile, self.display.refresh_hz), ("performance", 60))
        c.apply_scene("play", self.answers.append)
        self.approve()
        self.assertEqual((self.answers[-1], self.modes), (None, ["performance"]))

    def test_limits_already_in_use_change_nothing(self):
        c = self.started()
        c.apply_scene("play", self.answers.append)
        self.approve()
        self.modes.clear()
        c.apply_scene("play", self.answers.append)
        self.assertEqual((self.answers, self.modes, len(self.sent)), ([None, None], [], 1))
        self.advanced.values["limits"]["cpu_temp"]["value"] = 90  # the scene leaves this one normal
        c.apply_scene("play", self.answers.append)
        self.assertEqual(len(self.sent), 2)

    def test_custom_that_is_ending_does_not_count_as_in_use(self):
        c = self.started()
        c.apply_scene("play", self.answers.append)
        self.approve()
        slow = Slow(self.power, "set_profile")
        c.set_profile("performance", self.assertIsNone)
        c.apply_scene("play", self.answers.append)
        slow.finish()
        self.assertEqual(len(self.sent), 2)

    def test_smart_cooling_is_released_and_waits(self):
        self.power.profile = self.power.tuned = "performance"
        c, now = self.started(), [0]
        c._cooling._clock = lambda: now[0]
        c.set_cooling(True)
        self.addCleanup(c.set_cooling, False)
        self.read(cpu_c=90, firmware_profile="performance")

        def heat():
            for now[0] in range(now[0], now[0] + 60, 5):
                c._cooling.tick()
        heat()
        self.assertEqual(self.power.tuned, "signifer-warm")
        c.apply_scene("play", self.answers.append)
        self.assertEqual((self.power.tuned, len(self.sent)), ("performance", 1))
        heat()
        self.assertEqual(self.power.tuned, "performance")
        self.waiting.pop()("The change was not approved")
        heat()
        self.assertEqual(self.power.tuned, "signifer-warm")

    def test_same_scene_twice_asks_once(self):
        c = self.started()
        c.apply_scene("play", self.answers.append)
        c.apply_scene("play", self.answers.append)
        self.assertEqual((len(self.sent), self.answers),
                         (1, ["CPU and GPU limits not set. Another change is still waiting for a password"]))
        self.approve()
        self.assertEqual((self.answers[-1], self.modes), (None, ["performance"]))

    def test_newer_scene_wins_over_an_approved_older_one(self):
        c = self.started()
        for newer in ("quiet", "other"):
            with self.subTest(newer):
                self.read(firmware_profile=None)
                self.advanced.values["mode"] = None
                self.answers, self.modes[:] = [], []
                c.apply_scene("play", self.answers.append)
                c.apply_scene(newer, lambda _error: None)
                self.approve()
                self.assertEqual(self.modes[-1], "power-saver" if newer == "quiet" else "performance")
                self.assertGreater(len(self.modes), 1)
                self.assertIn("chosen meanwhile", self.answers[0])
                self.assertFalse(self.waiting)

    def test_newer_choice_while_the_mode_changes_prevents_the_question(self):
        c, slow = self.started(), Slow(self.power, "set_profile")
        c.apply_scene("play", self.answers.append)
        c.set_profile("balanced", self.assertIsNone)
        slow.finish()
        self.assertEqual((self.sent, self.answers, self.power.profile), ([], [None], "balanced"))
        c.apply_scene("play", self.answers.append)
        c.apply_scene("other", self.answers.append)
        slow.finish()
        self.assertEqual([data["limits"] for data, *_ in self.sent], [{"cpu_temp": 90}])

    def test_other_advanced_change_while_waiting_is_refused(self):
        c = self.started()
        c.apply_scene("play", self.answers.append)
        c.set_advanced({"mode": "max-power"}, self.answers.append)
        self.approve()
        self.assertEqual(self.answers, ["Another change is still waiting for a password", None])
        self.assertEqual(self.modes, ["performance"])

    def test_scene_while_advanced_settings_wait(self):
        c = self.started()
        c.set_advanced({"mode": "max-power"}, self.answers.append)
        c.apply_scene("play", self.answers.append)
        self.assertEqual((self.power.profile, len(self.sent)), ("performance", 1))
        self.assertIn("still waiting", self.answers[0])
        self.approve()
        self.assertEqual((self.answers[1], self.modes),
                         ("Another power mode was chosen meanwhile", ["performance"] * 2))


if __name__ == "__main__":
    unittest.main()
