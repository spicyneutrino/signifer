"""Making the keyboard look like the screen: the hue, and that it adds no flashes."""
import random
import unittest
from unittest import mock

from signifer.model import Balance, Builtin, balance_from_dict, own_animation_from_dict
from signifer.service import player as player_module
from signifer.service.animations import ANIMATIONS, own
from signifer.service.keyboard import encode, matched
from signifer.service.keys import typing
from signifer.service.player import Player
from signifer.ui.games import Snake
from signifer.ui.previews import preview
from tests.test_animations import most_flashes_in_a_second
from tests.test_play import FPS, WAYS, play
from tests.test_previews import FOLLOWING

ON = Balance()
BALANCES = ON, Balance(warmth=-10, tint=10), Balance(warmth=10, tint=-10)


def unpacked(message):
    return tuple(tuple(message[i:i + 3]) for i in (5, 8, 11, 14))


def sent(animation, balance, seconds, before=lambda now: None):
    """The colors that reach the keyboard. before(now) can press keys."""
    now, messages = [0.0], []
    with (mock.patch.object(player_module, "time", mock.Mock(monotonic=lambda: now[0])),
          mock.patch.object(player_module, "GLib")):
        player = Player(messages.append, None)
        player.set_balance(balance)
        player.play(animation, 2)
        frames = []
        for n in range(seconds * animation.fps):
            now[0] = n / animation.fps
            before(now[0])
            player._tick()
            frames.append(unpacked(player._last))
    return frames


class MatchingTest(unittest.TestCase):
    def test_white_gets_far_less_red_and_green_than_blue(self):
        red, green, blue = matched((255, 255, 255), ON)
        self.assertEqual(blue, 255)
        self.assertTrue(30 < green < red < 60)

    def test_gray_has_the_hue_of_white(self):
        for a, b in zip(matched((255,) * 3, ON), matched((128,) * 3, ON)):
            self.assertAlmostEqual(a / 255, b / 128, delta=.01)

    def test_strongest_part_stays_and_pure_colors_do_not_change(self):
        for color in ((255, 0, 0), (0, 90, 0), (0, 0, 7), (0, 0, 0)):
            self.assertEqual(matched(color, ON), color)
        for color in ((255, 120, 0), (30, 200, 90), (1, 2, 3)):
            self.assertEqual(max(matched(color, ON)), max(color))
        self.assertLess(matched((255, 120, 0), ON)[1], 60)  # orange no longer leans to yellow

    def test_sliders_move_white_and_off_changes_nothing(self):
        white = (255,) * 3
        self.assertGreater(matched(white, Balance(warmth=5))[0], matched(white, ON)[0])
        self.assertLess(matched(white, Balance(tint=5))[1], matched(white, ON)[1])
        self.assertEqual(matched((255, 120, 9), Balance(on=False, warmth=5)), (255, 120, 9))

    def test_bad_input_is_rejected(self):
        for bad in (None, 3, [], {"on": 1}, {"warmth": 11}, {"tint": .5}, {"warmth": True}, {"pink": 1}):
            with self.subTest(bad), self.assertRaises(ValueError):
                balance_from_dict(bad)

    def check(self, animation, seconds, before=lambda now: None):
        for balance in BALANCES:
            with self.subTest(balance):
                self.assertLessEqual(most_flashes_in_a_second(
                    sent(animation, balance, seconds, before), animation.fps), 3)

    def test_animations_stay_safe(self):
        for id in (*ANIMATIONS, *FOLLOWING):
            for balance in BALANCES:
                with self.subTest(id=id, balance=balance):
                    animation = ANIMATIONS.get(id) or preview({"kind": "animated", "id": id}, {})
                    self.assertLessEqual(most_flashes_in_a_second(sent(animation, balance, 20), animation.fps), 3)

    def test_own_animations_stay_safe_and_exact(self):
        chance, levels = random.Random(1), (0, 1, 10, 40, 80, 128, 200, 255)
        made = [([[10, 255, 255]] * 4, [[255, 40, 128]] * 4, [[10, 1, 128]] * 4)]  # once flashed four times
        made += [[[[chance.choice(levels) for _ in range(3)] for _ in range(4)] for _ in range(chance.randrange(2, 5))]
                 for _ in range(60)]
        for frames in made:
            fade = chance.choice((0, 50, 200))
            animation = own(own_animation_from_dict({"id": "my-a", "name": "A", "frames": [
                {"colors": colors, "hold_ms": 200 - fade, "fade_ms": fade} for colors in frames]}))
            with self.subTest(frames=frames, fade=fade):
                self.check(animation, 4)
                if not fade:
                    self.assertEqual(sent(animation, ON, 1)[0], tuple(matched(tuple(c), ON) for c in frames[0]))

    def test_typing_stays_safe(self):
        chance = random.Random(4)
        styles = lambda n: 1, lambda n: n % 2 * 3, lambda n: n % 2, lambda n: chance.randrange(4)
        kinds = [(id, None) for id in ("ripple-color", "ripple-light", "ripple-dark", "paint", "bounce", "heat", "wake")]
        kinds += [("ripple-own", ((0, 0, 90), (255, 120, 0))), ("ripple-own", ((128, 128, 1), (200, 200, 255))),
                  ("ripple-auto", ((60, 60, 5), (60, 40, 60), (5, 90, 90), (5, 40, 5))),
                  ("ripple-auto", ((90, 255, 0), (128, 60, 0), (60, 5, 1), (10, 255, 200))),
                  ("ripple-auto", ((255, 255, 255),) * 4)]
        for id, colors in kinds:
            for rate in (1.7, 3, 5, 12):
                for number, zone in enumerate(styles):
                    for balance in (Balance(on=False), *BALANCES):
                        with self.subTest(id=id, colors=colors, rate=rate, style=number, balance=balance):
                            clock, press, typed = [0.0], [None], [0]
                            keys = mock.Mock(failure=None, start=lambda to, _failed: press.__setitem__(0, to))
                            animation = next(a for a in typing(keys, lambda: clock[0]) if a.id == id)
                            if colors:
                                animation = animation.recolor(colors)

                            def before(now):
                                clock[0] = now
                                while typed[0] / rate <= now:
                                    press[0](zone(typed[0]), 3)
                                    typed[0] += 1
                            self.assertLessEqual(most_flashes_in_a_second(sent(animation, balance, 6, before), 30), 3)

    def test_snake_stays_safe(self):
        for seed in range(6):
            chance = random.Random(seed)
            game = Snake(chance)
            game.score, game.body = 40, game.body[:1]
            frames = play(game, 20, lambda g, now: chance.choice(WAYS))
            for balance in BALANCES:
                with self.subTest(seed=seed, balance=balance):
                    self.assertLessEqual(most_flashes_in_a_second(
                        [unpacked(encode(Builtin("static", frame), balance)) for frame in frames], FPS), 3)


if __name__ == "__main__":
    unittest.main()
