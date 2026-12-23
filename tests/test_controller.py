import json
import tempfile
import unittest
from pathlib import Path

from legion_controls.model import Animated, Builtin, HardwareError, lighting_from_dict, lighting_to_dict
from legion_controls.service.controller import Controller
from legion_controls.service.fake import FAKE_ANIMATIONS, FakePlayer, FakePower, FakeSensors

RED = {"kind": "builtin", "effect": "static", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 2}
AURORA = {"kind": "animated", "id": "aurora", "brightness": 2}


class ControllerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sub" / "config.json"
        self.player, self.power = FakePlayer(), FakePower()

    def make(self):
        return Controller(FakeSensors(), self.power, self.player, FAKE_ANIMATIONS, self.path, lambda: None)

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
            c.set_profile("turbo")
        self.assertFalse(self.path.exists())

    def test_damaged_settings_do_not_stop_the_service(self):
        self.path.parent.mkdir()
        for text in ("{", "[]", '{"lighting": {"kind": "x"}}', '{"pause_on_battery": 3}'):
            with self.subTest(text):
                self.path.write_text(text)
                self.assertIn("config", self.make().state()["errors"])

    def test_missing_power_service_is_reported_not_fatal(self):
        def fail():
            raise HardwareError("TuneD is not running")
        self.power.profile = fail
        state = self.make().state()
        self.assertIsNone(state["profile"])
        self.assertEqual(state["errors"], {"power": "TuneD is not running"})
        json.dumps(state)

    def test_failed_keyboard_keeps_previous_setting(self):
        c = self.make()
        c.set_lighting(RED)
        def fail(*_):
            raise HardwareError("unplugged")
        self.player.play = fail
        with self.assertRaises(HardwareError):
            c.set_lighting(AURORA)
        self.assertEqual(c.state()["lighting"]["kind"], "builtin")
        self.assertEqual(c.state()["errors"]["keyboard"], "unplugged")

    def test_lighting_round_trip(self):
        for value in (Animated("aurora", 1), Builtin("breath", ((1, 2, 3),) * 4, 3, 1)):
            self.assertEqual(lighting_from_dict(json.loads(json.dumps(lighting_to_dict(value)))), value)


if __name__ == "__main__":
    unittest.main()
