import time
import unittest

from signifer.model import Animated, Builtin, HardwareError, Off
from signifer.service.animations import ANIMATIONS, Animation
from signifer.service.fake import FakePlayer
from signifer.service.lights import Lights

from .test_power import wait_for

BLUE = Builtin("static", ((0, 0, 255),) * 4)
GREEN = Builtin("static", ((0, 255, 0),) * 4)
ALERT = Builtin("breath", ((255, 0, 0),) * 4)
HOT = Builtin("static", ((255, 90, 0),) * 4)
DARK = Builtin("static", ((0, 0, 0),) * 4)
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
        self.assertEqual((self.lights.paused, self.shown()), (["battery"], [BLUE, DARK]))
        self.lights.set_pause_on_battery(False)
        self.assertEqual(self.shown(), [("aurora", 2)])
        self.assertEqual((self.lights.paused, self.keyboard.paused), ([], False))
        self.lights.set_condition("locked", True)
        self.assertEqual((self.lights.paused, self.keyboard.paused), (["locked"], True))

    def test_animations_go_dark_on_battery_and_return_with_the_charger(self):
        for lighting in AURORA, Builtin("smooth", BLUE.colors, 1, .4):
            with self.subTest(lighting):
                self.lights.set(lighting)
                playing = self.shown()
                self.lights.set_condition("battery", True)
                self.lights.set_condition("idle", True)
                self.assertEqual((self.shown(), self.lights.paused), ([DARK], ["battery"]))
                self.lights.set_condition("idle", False)
                self.lights.set_condition("battery", False)
                self.assertEqual((self.shown(), self.lights.paused, self.keyboard.paused), (playing, [], False))

    def test_playing_on_battery_lasts_until_the_charger_is_connected(self):
        self.lights.set_plays_on_battery(True)  # means nothing on the charger
        self.lights.set(AURORA)
        self.lights.set_condition("battery", True)
        self.assertEqual(self.shown(), [("aurora", 2), DARK])
        self.lights.set_plays_on_battery(True)
        self.assertEqual((self.shown(), self.lights.paused, self.keyboard.paused), ([("aurora", 2)], [], False))
        self.lights.set_condition("battery", False)
        self.assertEqual((self.shown(), self.keyboard.paused), ([], False))  # it just goes on
        self.lights.set_condition("battery", True)
        self.assertEqual((self.shown(), self.lights.paused), ([DARK], ["battery"]))
        self.lights.set_plays_on_battery(True)
        self.lights.set_plays_on_battery(False)
        self.assertEqual(self.shown(), [("aurora", 2), DARK])

    def test_alerts_and_games_show_on_battery(self):
        self.lights.set(AURORA)
        self.lights.set_condition("battery", True)
        self.lights.set_game(GREEN)
        self.lights.set_alert(ALERT)
        self.assertEqual(self.lights.paused, [])
        self.lights.set_alert(None)
        self.lights.set_game(None)
        self.assertEqual(self.shown(), [("aurora", 2), DARK, GREEN, ALERT, GREEN, DARK])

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

    def away(self, lighting=AURORA):
        """The option is on, and this was sent before the screen locked."""
        self.lights.set_dark_when_away(True)
        if lighting:
            self.lights.set(lighting)
        self.shown()
        self.lights.set_condition("locked", True)

    def test_goes_dark_while_away_and_comes_back(self):
        self.away()
        self.lights.set_condition("idle", True)
        self.assertEqual((self.shown(), self.lights.lighting, self.lights.paused), ([DARK], AURORA, []))
        self.lights.set_condition("idle", False)
        self.lights.resend()  # after sleep
        self.assertEqual(self.shown(), [DARK])
        self.lights.set_condition("locked", False)
        self.assertEqual((self.shown(), self.keyboard.paused), ([("aurora", 2)], False))

    def test_stays_lit_while_away_without_the_option(self):
        self.lights.set(BLUE)
        self.lights.set_condition("idle", True)
        self.lights.set_condition("locked", True)
        self.assertEqual(self.shown(), [BLUE])
        self.lights.set_dark_when_away(True)
        self.lights.set_dark_when_away(False)
        self.assertEqual(self.shown(), [DARK, BLUE])

    def test_battery_does_not_count_as_away(self):
        self.away(BLUE)
        self.lights.set_condition("locked", False)
        self.shown()
        self.lights.set_condition("battery", True)
        self.assertEqual(self.shown(), [])

    def test_choice_made_while_away_shows_afterwards(self):
        self.away()
        self.lights.set(GREEN)  # a rule
        with self.assertRaises(HardwareError):
            self.lights.set(Animated("gone"))
        self.assertEqual((self.shown(), self.lights.lighting), ([DARK], GREEN))
        self.lights.set(Off())
        self.lights.set_condition("locked", False)
        self.assertEqual(self.shown(), [DARK])  # turned off, so it stays off

    def test_alerts_show_while_away_but_games_do_not(self):
        self.away()
        self.lights.set_game(GREEN)
        self.lights.set_game(HOT)
        self.lights.set_alert(ALERT)
        self.lights.set_alert(None)
        self.assertEqual(self.shown(), [DARK, ALERT, DARK])

    def test_a_game_goes_dark_when_the_user_leaves_even_if_music_was_chosen(self):
        music = Animation("music", "Music", 30, lambda _seconds: BLUE.colors, live=True)
        self.lights = Lights(self.keyboard, {"music": music}, dark_when_away=True)
        self.lights.set(Animated("music"))
        self.lights.set_condition("idle", True)
        self.shown()
        self.lights.set_game(GREEN)
        self.assertEqual(self.shown(), [DARK])
        self.lights.set_game(None)
        self.assertEqual(self.shown(), [("music", 2)])

    def test_a_keyboard_nobody_chose_for_is_left_alone_while_away(self):
        self.away(None)
        self.lights.set_game(GREEN)
        self.lights.set_game(None)
        self.lights.set_condition("locked", False)
        self.assertEqual(self.shown(), [])
        self.lights.set_game(GREEN)
        self.lights.set_condition("locked", True)
        self.lights.set_game(None)
        self.assertEqual(self.shown(), [GREEN, DARK])  # it is ours now
        self.lights.set_condition("locked", False)
        self.assertEqual(self.shown(), [Builtin("static", ((255, 255, 255),) * 4, brightness=1)])

    def test_first_choice_while_away_waits(self):
        self.away(None)
        self.lights.set(BLUE)
        self.assertEqual(self.shown(), [DARK])

    def test_an_animation_pauses_while_locked_even_if_the_keyboard_refuses_to_go_dark(self):
        self.lights.set_dark_when_away(True)
        self.lights.set(AURORA)
        self.keyboard.broken = True
        self.lights.set_condition("locked", True)
        self.assertEqual((self.keyboard.paused, self.lights.error), (True, "unplugged"))
        self.keyboard.broken = False
        self.shown()
        self.lights.set(BLUE)
        self.assertEqual((self.shown(), self.lights.error), ([DARK], None))

    def test_light_that_the_keyboard_refuses_on_return_is_tried_again_until_it_works(self):
        changes = []
        self.lights = Lights(self.keyboard, ANIMATIONS, dark_when_away=True, changed=lambda: changes.append(True))
        self.away(BLUE)
        self.keyboard.broken = True
        self.lights.set_condition("locked", False)
        self.assertEqual(self.lights.error, "unplugged")
        wait_for(self, lambda: changes)  # once in vain
        self.keyboard.broken = False
        self.shown()
        wait_for(self, lambda: len(changes) == 2, seconds=4)
        self.assertEqual((self.shown(), self.lights.error), ([BLUE], None))

    def test_a_picture_that_the_keyboard_refuses_later_is_tried_again(self):
        self.lights.set(BLUE)
        self.shown()
        self.lights.failed("unplugged")  # the flash limit made it wait
        wait_for(self, lambda: self.keyboard.shown)
        self.assertEqual((self.shown(), self.lights.error), ([BLUE], None))

    def test_a_newer_choice_ends_the_tries(self):
        self.away(BLUE)
        self.keyboard.broken = True
        self.lights.set_condition("locked", False)
        self.keyboard.broken = False
        self.lights.set(GREEN)
        self.shown()
        late = time.monotonic() + 1.5
        wait_for(self, lambda: time.monotonic() > late)
        self.assertEqual(self.shown(), [])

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
        self.lights.set(BLUE)  # any change is another try
        self.lights.set_alert(ALERT)
        self.assertEqual((self.shown(), self.lights.error), ([ALERT], None))

    def test_choice_made_after_a_refused_alert_shows_the_alert_first(self):
        self.lights.set(BLUE)
        self.lights.set_alert(ALERT)
        self.keyboard.broken = True
        self.lights.set_alert(HOT)
        self.keyboard.broken = False
        self.shown()
        self.lights.set(GREEN)
        self.assertEqual((self.shown(), self.lights.lighting, self.lights.error), ([HOT], GREEN, None))
        self.lights.set_alert(None)
        self.assertEqual(self.shown(), [GREEN])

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
