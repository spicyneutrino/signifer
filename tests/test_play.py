import random
import unittest

from signifer.model import Builtin
from signifer.ui.games import KEYS, ZONE_KEYS, Chase, Snake, start, zone
from tests.test_animations import most_flashes_in_a_second
from tests.test_typing import reader

FPS = 30
WAYS = (1, 0), (-1, 0), (0, 1), (0, -1)


def play(game, seconds, choose):
    """choose(game, now) gives the key to press before each picture, or None."""
    frames = []
    for n in range(seconds * FPS):
        now = n / FPS
        if (key := choose(game, now)) is not None:
            game.press(key, now)
        game.advance(now)
        frames.append(game.colors(now))
        Builtin("static", frames[-1])  # rejects anything but whole numbers from 0 to 255
    return frames


class ChaseTest(unittest.TestCase):
    def lit(self, game, now):
        return next((z for z, color in enumerate(game.colors(now)) if any(color)), None) if now >= game._lit_at else None

    def test_catching_scores_and_gets_faster(self):
        game = Chase(random.Random(1))
        zones = []
        for _ in range(30):
            now = game._lit_at + .3
            zones.append(self.lit(game, now))
            game.press(zones[-1], now)
        self.assertEqual((game.score, game.over), (30, False))
        self.assertTrue(all(a != b for a, b in zip(zones, zones[1:])))
        self.assertLess(game.patience, 1)

    def test_wrong_part_or_no_key_ends_it(self):
        for key in (True, False):
            game = Chase(random.Random(1))
            now = game._lit_at + .1
            if key:
                game.press((self.lit(game, now) + 1) % 4, now)
            else:
                game.advance(now + 1.8)
                self.assertFalse(game.over)
                game.advance(now + 2)
            self.assertTrue(game.over)

    def test_keys_between_lights_are_ignored(self):
        game = Chase(random.Random(1))
        for z in range(4):
            game.press(z, .5)
        self.assertEqual((game.score, game.over), (0, False))

    def test_never_flashes_too_often(self):
        for delay in (0, .1, .3, .6):  # even hands that need no time at all
            with self.subTest(delay):
                game = Chase(random.Random(3))
                frames = play(game, 40, lambda g, now: g._zone if g._lit_at + delay <= now < 35 else None)
                self.assertGreater(game.score, 20)
                self.assertTrue(game.over)
                self.assertLessEqual(most_flashes_in_a_second(frames, FPS), 3)

    def test_parts_are_those_of_the_typing_reader(self):
        self.assertEqual(ZONE_KEYS, reader.ZONE_KEYS)


class SnakeTest(unittest.TestCase):
    def test_eating_grows_and_edges_are_open(self):
        game = Snake(random.Random(1))
        game.food = (2, 8)
        game.advance(.5 + 2 * .24)
        self.assertEqual((game.score, len(game.body)), (1, 4))
        game.food = (0, 0)
        game.advance(20)
        self.assertFalse(game.over)
        self.assertEqual({row for row, _ in game.body}, {2})

    def test_up_and_down_goes_to_the_key_there_and_keeps_its_column(self):
        game = Snake(random.Random(1))
        game.food = (0, 0)
        game.press((0, 1), 0)
        places = []
        for n in range(7):
            game.advance(.5 + n * .24)
            places.append(game.body[0])
        self.assertEqual([row for row, _ in places], [3, 4, 5, 0, 1, 2, 3])
        self.assertEqual(places[2], (5, 4))  # the space bar
        self.assertEqual(places[5], (2, 6))  # where it began
        for row, place in places:
            self.assertLessEqual(start((row, place)), 7)
            self.assertGreater(start((row, place + 1)), 7)

    def test_quick_corner_turns_twice_and_never_back(self):
        game = Snake(random.Random(1))
        game.food = (0, 0)
        for way in ((-1, 0), (0, 1), (0, -1), (-1, 0)):
            game.press(way, 0)
        game.advance(.5 + .24)
        self.assertEqual([row for row, _ in game.body], [3, 3, 2])
        self.assertEqual(game.body[0][1], game.body[1][1] - 1)

    def test_biting_itself_ends_it(self):
        game = Snake(random.Random(1))
        game.food = (0, 0)
        game.body = [(2, 6 - n) for n in range(6)]
        for now, way in ((0, (0, 1)), (.1, (-1, 0)), (.51, (0, -1))):
            game.press(way, now)
        game.advance(.5 + 2 * .24 + .01)
        self.assertTrue(game.over)

    def test_zones_show_what_is_on_their_keys(self):
        game = Snake(random.Random(1))
        game.food = (2, 16)
        game.body = [(2, 7), (2, 6), (2, 5)]
        left, near, far, right = game._blend()
        self.assertGreater(near[1], 150)  # the snake
        self.assertGreater(near[1], max(left[1], far[1]))
        self.assertGreater(right[0], 2 * right[1])  # only the food
        before = game._blend()
        game.body = [(2, 8), (2, 7), (2, 6)]  # one key further shows, also within a zone
        after = game._blend()
        self.assertGreater(after[2][1], before[2][1])
        self.assertLess(after[0][1], before[0][1])
        game.food = (2, 5)  # in the zone of the snake: both mix
        self.assertGreater(min(game._blend()[1][:2]), 100)

    def test_every_key_has_the_zone_that_the_picture_shows(self):
        for row in range(len(KEYS)):
            self.assertEqual(sum(KEYS[row]), 19)
            zones = [zone((row, n)) for n in range(len(KEYS[row]))]
            self.assertEqual((zones, set(zones)), (sorted(zones), {0, 1, 2, 3}))

    def test_never_flashes_too_often(self):
        def edge(game, _now):  # back and forth where two zones meet
            row, place = game.body[0]
            return (0, 1) if game._direction[0] else (-1 if start((row, place)) > 4.5 else 1, 0)
        for seed in range(12):
            chance = random.Random(seed)
            for choose in (lambda g, now: chance.choice(WAYS), edge):
                game = Snake(chance)
                game.score = 40  # full speed
                game.body = game.body[:1]  # so that it lives longer
                self.assertLessEqual(most_flashes_in_a_second(play(game, 20, choose), FPS), 3)

    def test_full_board_ends(self):
        game = Snake(random.Random(1))
        game.body = [(row, n) for row, keys in enumerate(KEYS) for n in range(len(keys))]
        game._place_food()
        self.assertTrue(game.over)
        game.colors(1)


if __name__ == "__main__":
    unittest.main()
