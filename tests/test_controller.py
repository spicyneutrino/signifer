import json
import tempfile
import unittest
from pathlib import Path

from legion_controls.model import Animated, Builtin, HardwareError, lighting_from_dict, lighting_to_dict
from legion_controls.service.controller import Controller
from legion_controls.service.animations import ANIMATIONS
from legion_controls.service.fake import FakePlayer, FakePower, FakeSensors

RED = {"kind": "builtin", "effect": "static", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 2}
AURORA = {"kind": "animated", "id": "aurora", "brightness": 2}


class ControllerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "sub" / "config.json"
        self.player, self.power = FakePlayer(), FakePower()

    def make(self):
        return Controller(FakeSensors(), self.power, self.player, ANIMATIONS, self.path, lambda: None)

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
        self.path.write_text('{"scenes": [1], "pause_on_battery": false}')
        self.make().set_lighting(RED)
        saved = json.loads(self.path.read_text())
        self.assertEqual((saved["scenes"], saved["pause_on_battery"]), ([1], False))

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


if __name__ == "__main__":
    unittest.main()
