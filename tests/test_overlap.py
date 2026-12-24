"""Values that must come back, or stay, when changes overlap, fail or are interrupted."""
import json
import os
import time
import unittest
from unittest.mock import patch

from gi.repository import GLib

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

    def test_max_power_ends_if_unplugged_while_the_password_is_asked(self):
        c, waiting, asked = self.started(), [], []
        self.advanced.change = lambda _data, done: waiting.append(done)
        self.power.set_profile = lambda profile, done: (asked.append(profile), done(None))
        c.set_advanced({"mode": "max-power"}, self.assertIsNone)
        c.set_condition("battery", True)
        self.read(on_ac=False, firmware_profile="max-power")
        waiting[0](None)
        self.assertEqual(asked, ["balanced"])

    def test_ending_max_power_is_tried_again(self):
        c, asked, answers = self.started(), [], ["busy", None]
        self.read(on_ac=False, firmware_profile="max-power")
        self.power.set_profile = lambda profile, done: (asked.append(profile), done(answers.pop(0)))
        c.set_condition("battery", True)
        c.power_changed()
        c.power_changed()
        self.assertEqual(asked, ["balanced", "balanced"])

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
        self.assertNotIn("config", c.state()["errors"])

    def full_disk(self):
        return patch("signifer.service.config.save", side_effect=OSError(28, "No space left on device"))

    def test_full_charge_does_not_start_without_a_record(self):
        c, answers = self.started(), []
        with self.full_disk():
            c.set_charge_full_once(True, answers.append)
        self.assertIn("could not be saved", answers[0])
        self.assertEqual((self.power.charge_limit, c.state()["charge_full_once"]), (True, False))
        c.set_charge_full_once(True, self.assertIsNone)
        self.assertFalse(self.power.charge_limit)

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

    @unittest.skipIf(os.geteuid() == 0, "root can read everything")
    def test_settings_that_cannot_be_read_are_kept(self):
        self.path.parent.mkdir()
        self.path.write_text('{"future": 1}')
        self.path.chmod(0)
        c = self.make()
        self.assertIn("config", c.state()["errors"])
        c.set_lighting(RED)
        kept = self.path.with_name("config.json.bad")
        kept.chmod(0o600)
        self.assertEqual(kept.read_text(), '{"future": 1}')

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
