import unittest

from signifer.model import Animated, Builtin, HardwareError, Off
from signifer.service.animations import ANIMATIONS
from signifer.service.fake import FakePlayer
from signifer.service.lights import Lights

BLUE = Builtin("static", ((0, 0, 255),) * 4)
GREEN = Builtin("static", ((0, 255, 0),) * 4)
ALERT = Builtin("breath", ((255, 0, 0),) * 4)
HOT = Builtin("static", ((255, 90, 0),) * 4)
AURORA = Animated("aurora")


class Keyboard(FakePlayer):
    """A keyboard that can be unplugged."""
    broken = False

    def show(self, lighting):
        if self.broken:
            raise HardwareError("unplugged")
        super().show(lighting)

    def play(self, animation, brightness, paused=False):
        if self.broken:
            raise HardwareError("unplugged")
        super().play(animation, brightness, paused)


class LightsTest(unittest.TestCase):
    def setUp(self):
        self.keyboard = Keyboard()
        self.lights = Lights(self.keyboard, ANIMATIONS)

    def shown(self):
        """What was sent since the last look."""
        sent = self.keyboard.shown[:]
        self.keyboard.shown.clear()
        return sent

    def test_keyboard_is_left_alone_until_the_user_chooses(self):
        self.lights.resend()
        self.lights.set_alert(None)
        self.lights.set_condition("battery", True)
        self.assertEqual(self.shown(), [])

    def test_saved_lighting_returns_at_startup_even_if_the_keyboard_is_late(self):
        lights = Lights(self.keyboard, ANIMATIONS, BLUE)
        self.keyboard.broken = True
        lights.resend()
        self.assertEqual((lights.error, lights.lighting), ("unplugged", BLUE))
        self.keyboard.broken = False
        lights.resend()
        self.assertEqual((self.shown(), lights.error), ([BLUE], None))

    def test_game_covers_the_choice_until_it_ends(self):
        self.lights.set(AURORA)
        self.lights.set_game(HOT)
        self.lights.set_game(HOT)
        self.lights.set(BLUE)  # a rule can choose during a game
        self.assertEqual(self.shown(), [("aurora", 2), HOT])
        self.lights.set_game(None)
        self.assertEqual((self.shown(), self.lights.lighting), ([BLUE], BLUE))

    def test_alert_covers_a_game(self):
        self.lights.set(BLUE)
        self.lights.set_game(HOT)
        self.lights.set_alert(ALERT)
        self.lights.set_game(GREEN)
        self.assertEqual(self.shown(), [BLUE, HOT, ALERT])
        self.lights.set_alert(None)
        self.lights.set_game(None)
        self.assertEqual(self.shown(), [GREEN, BLUE])

    def test_effects_with_their_own_colors_are_imitated_when_very_dim(self):
        for effect in ("smooth", "wave-left", "wave-right"):
            self.lights.set(Builtin(effect, BLUE.colors, 1, .4))
            self.lights.set(Builtin(effect, BLUE.colors, 1, 1))
        breath = Builtin("breath", BLUE.colors, 1, .1)
        self.lights.set(breath)
        shown = self.shown()
        self.assertEqual(shown[0], ("smooth", .4))
        self.assertEqual([type(s) for s in shown], [tuple, Builtin] * 3 + [Builtin])

    def test_off_is_dark(self):
        self.lights.set(Off())
        self.assertEqual(self.shown(), [Builtin("static", ((0, 0, 0),) * 4)])
        self.assertEqual(self.lights.lighting, Off())

    def test_refused_choice_keeps_the_old_one(self):
        self.lights.set(BLUE)
        self.keyboard.broken = True
        with self.assertRaises(HardwareError):
            self.lights.set(GREEN)
        self.assertEqual((self.lights.lighting, self.lights.error), (BLUE, None))

    def test_animation_that_no_longer_exists_is_reported(self):
        lights = Lights(self.keyboard, ANIMATIONS, Animated("gone"))
        lights.resend()
        self.assertIn("gone", lights.error)
        for alert in (None, ALERT):
            lights.set_alert(alert)
            with self.subTest(alert), self.assertRaises(HardwareError):
                lights.set(Animated("also-gone"))

    def test_lost_keyboard_is_reported_until_lighting_works_again(self):
        self.lights.set(AURORA)
        self.lights.failed("unplugged")
        self.assertEqual(self.lights.error, "unplugged")
        self.lights.resend()
        self.assertIsNone(self.lights.error)

    def test_only_animations_pause(self):
        self.lights.set_condition("battery", True)
        self.lights.set(BLUE)
        self.assertEqual((self.lights.paused, self.keyboard.paused), ([], False))
        self.lights.set(AURORA)
        self.assertEqual((self.lights.paused, self.keyboard.paused), (["battery"], True))
        self.lights.set_pause_on_battery(False)
        self.assertEqual((self.lights.paused, self.keyboard.paused), ([], False))
        self.lights.set_condition("locked", True)
        self.assertEqual((self.lights.paused, self.keyboard.paused), (["locked"], True))

    def test_dim_effects_pause_because_the_app_animates_them(self):
        self.lights.set_condition("idle", True)
        for effect in ("smooth", "wave-left", "wave-right"):
            for brightness, paused in ((.4, ["idle"]), (1, [])):
                with self.subTest(effect, brightness=brightness):
                    self.lights.set(Builtin(effect, BLUE.colors, 1, brightness))
                    self.assertEqual((self.lights.paused, self.keyboard.paused), (paused, bool(paused)))
        self.lights.set(Builtin("breath", BLUE.colors, 1, .4))  # the keyboard does this by itself
        self.assertEqual(self.lights.paused, [])

    def test_alert_covers_the_choice_and_then_returns_it(self):
        self.lights.set_condition("idle", True)
        self.lights.set(AURORA)
        self.lights.set_alert(ALERT)
        self.assertEqual((self.lights.lighting, self.lights.paused, self.keyboard.paused), (AURORA, [], False))
        self.lights.set_alert(None)
        self.assertEqual(self.shown(), [("aurora", 2), ALERT, ("aurora", 2)])
        self.assertEqual((self.lights.paused, self.keyboard.paused), (["idle"], True))

    def test_unchanged_alert_is_sent_once(self):
        for _ in range(3):
            self.lights.set_alert(ALERT)
        self.lights.set_alert(HOT)
        self.assertEqual(self.shown(), [ALERT, HOT])

    def test_choice_made_during_an_alert_shows_after_it(self):
        self.lights.set(BLUE)
        self.lights.set_alert(ALERT)
        self.lights.set(GREEN)
        self.assertEqual(self.lights.lighting, GREEN)
        self.assertEqual(self.shown(), [BLUE, ALERT])
        self.lights.set_alert(None)
        self.assertEqual(self.shown(), [GREEN])

    def test_alert_survives_sleep(self):
        self.lights.set(BLUE)
        self.lights.set_alert(ALERT)
        self.shown()
        self.lights.resend()
        self.assertEqual(self.shown(), [ALERT])

    def test_refused_alert_leaves_the_animation_and_is_tried_again(self):
        self.lights.set_condition("idle", True)
        self.lights.set(AURORA)
        self.keyboard.broken = True
        self.lights.set_alert(ALERT)
        self.assertEqual((self.lights.error, self.lights.paused), ("unplugged", ["idle"]))
        self.keyboard.broken = False
        self.shown()
        self.lights.set(BLUE)  # nothing covers it, so it shows at once
        self.lights.set_alert(ALERT)
        self.lights.set_alert(ALERT)
        self.assertEqual((self.shown(), self.lights.error), ([BLUE, ALERT], None))

    def test_alert_does_not_stay_when_the_choice_is_refused_after_it(self):
        self.lights.set(BLUE)
        self.lights.set_alert(ALERT)
        self.keyboard.broken = True
        self.lights.set_alert(None)
        self.assertEqual(self.lights.error, "unplugged")
        self.keyboard.broken = False
        self.shown()
        self.lights.set_alert(None)
        self.lights.set_alert(None)
        self.assertEqual((self.shown(), self.lights.error), ([BLUE], None))

    def test_plain_white_follows_an_alert_when_nothing_was_chosen(self):
        self.lights.set_alert(ALERT)
        self.lights.set_alert(None)
        self.assertEqual(self.shown(), [ALERT, Builtin("static", ((255, 255, 255),) * 4, brightness=1)])
        self.assertIsNone(self.lights.lighting)

    def test_alert_that_never_showed_leaves_an_unchosen_keyboard_alone(self):
        self.keyboard.broken = True
        self.lights.set_alert(ALERT)
        self.keyboard.broken = False
        self.lights.set_alert(None)
        self.assertEqual((self.shown(), self.lights.error), ([], None))


if __name__ == "__main__":
    unittest.main()
