"""Making the keyboard look like the screen: the hue, and that it adds no flashes."""
import random
import unittest
from unittest import mock

from signifer.model import Balance, Builtin, balance_from_dict
from signifer.service import player as player_module
from signifer.service.animations import ANIMATIONS
from signifer.service.keyboard import shares
from signifer.service.keys import typing
from signifer.service.player import Player
from signifer.ui.games import Snake
from signifer.ui.previews import preview
from tests.test_animations import most_flashes_in_a_second
from tests.test_play import FPS, WAYS, play
from tests.test_previews import FOLLOWING

BALANCES = Balance(), Balance(warmth=-10, tint=10), Balance(warmth=10, tint=-10)


def matched(color, balance=Balance()):
    return [round(v * share) for v, share in zip(color, shares(color, balance))]


def sent(frames, fps, balance):
    """The colors that reach the keyboard when these are drawn one after another."""
    now, messages = [0.0], []
    with mock.patch.object(player_module, "time", mock.Mock(monotonic=lambda: now[0])):
        player = Player(messages.append, None)
        player.set_balance(balance)
        for n, frame in enumerate(frames):
            now[0] = n / fps
            player.show(Builtin("static", frame), moving=n > 0)
    return [[tuple(message[i:i + 3]) for i in (5, 8, 11, 14)] for message in messages]


def typed(animation, clock, press, rate, zone, seconds=12):
    frames, keys = [], 0
    for n in range(seconds * 30):
        clock[0] = n / 30
        while keys / rate <= clock[0]:
            press[0](zone(keys), 3)
            keys += 1
        frames.append(animation.render(0))
    return frames


class MatchingTest(unittest.TestCase):
    def test_white_gets_far_less_red_and_green_than_blue(self):
        red, green, blue = matched((255, 255, 255))
        self.assertEqual(blue, 255)
        self.assertTrue(30 < green < red < 60)

    def test_gray_has_the_hue_of_white(self):
        white, gray = matched((255,) * 3), matched((128,) * 3)
        for a, b in zip(white, gray):
            self.assertAlmostEqual(a / 255, b / 128, delta=.01)

    def test_strongest_part_stays_and_pure_colors_do_not_change(self):
        for color in ((255, 0, 0), (0, 90, 0), (0, 0, 7), (0, 0, 0)):
            self.assertEqual(matched(color), list(color))
        for color in ((255, 120, 0), (30, 200, 90), (1, 2, 3)):
            self.assertEqual(max(matched(color)), max(color))
        self.assertLess(matched((255, 120, 0))[1], 60)  # orange no longer leans to yellow

    def test_sliders_move_white_and_off_changes_nothing(self):
        plain = matched((255,) * 3)
        self.assertGreater(matched((255,) * 3, Balance(warmth=5))[0], plain[0])
        self.assertLess(matched((255,) * 3, Balance(tint=5))[1], plain[1])
        self.assertEqual(matched((255, 120, 9), Balance(on=False, warmth=5)), [255, 120, 9])

    def test_bad_input_is_rejected(self):
        for bad in (None, 3, {"on": 1}, {"warmth": 11}, {"tint": .5}, {"warmth": True}, {"pink": 1}):
            with self.subTest(bad), self.assertRaises(ValueError):
                balance_from_dict(bad)

    def check(self, frames, fps):
        for balance in BALANCES:
            with self.subTest(balance):
                self.assertLessEqual(most_flashes_in_a_second(sent(frames, fps, balance), fps), 3)

    def test_animations_stay_safe(self):
        for id in (*ANIMATIONS, *FOLLOWING):
            with self.subTest(id):
                animation = ANIMATIONS.get(id) or preview({"kind": "animated", "id": id}, {})
                self.check([animation.render(n / animation.fps) for n in range(40 * animation.fps)], animation.fps)

    def test_typing_stays_safe(self):
        chance = random.Random(4)
        styles = lambda n: 1, lambda n: n % 2 * 3, lambda n: n % 2, lambda n: chance.randrange(4)
        for id in ("ripple-color", "ripple-own", "ripple-dark", "paint", "bounce"):
            for rate in (1.7, 3, 5, 12):
                for number, zone in enumerate(styles):
                    with self.subTest(id=id, rate=rate, style=number):
                        clock, press = [0.0], [None]
                        keys = mock.Mock(failure=None, start=lambda to: press.__setitem__(0, to))
                        animation = next(a for a in typing(keys, lambda: clock[0]) if a.id == id)
                        animation.start()
                        self.check(typed(animation, clock, press, rate, zone), 30)

    def test_snake_stays_safe(self):
        for seed in range(6):
            chance = random.Random(seed)
            game = Snake(chance)
            game.score, game.body = 40, game.body[:1]
            self.check(play(game, 20, lambda g, now: chance.choice(WAYS)), FPS)


if __name__ == "__main__":
    unittest.main()
