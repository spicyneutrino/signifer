import random
import unittest

from signifer.model import Builtin
from signifer.ui.games import ZONE_KEYS, Chase, Slither, Snake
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
        for zone in range(4):
            game.press(zone, .5)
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


def hunt(game, _now):
    """Goes for the food, and turns at the ends."""
    if not .1 < game.head < 2.9:
        return 1 if game.head < 1 else -1
    return 1 if game.food > game.head else -1


class SlitherTest(unittest.TestCase):
    def test_wall_or_hunger_ends_it(self):
        game = Slither(random.Random(1))
        game.food = 0
        game.advance(game.READY_S + 2.6 / 1.3)
        self.assertFalse(game.over)
        game.advance(game.READY_S + 2.8 / 1.3)
        self.assertTrue(game.over)
        game = Slither(random.Random(1))
        game.food = 3
        play(game, 8, lambda g, now: 1 if g.head < 1 else -1 if g.head > 2 else None)
        self.assertEqual((game.over, game.score), (True, 0))

    def test_eating_makes_it_longer_and_faster(self):
        game = Slither(random.Random(1))
        before = game.length, game.speed
        play(game, 40, hunt)
        self.assertGreater(game.score, 15)
        self.assertGreater(game.length, before[0])
        self.assertGreater(game.speed, before[1])

    def test_looks_like_a_snake(self):
        game = Slither(random.Random(1))
        game.score, game.food = 11, 3
        game.head = 0
        game._trail = [(0, 0)]
        for n in range(1, 80):
            game.advance(game.READY_S + n * .02)
            game.colors(game.READY_S + n * .02)
            if game.head >= 2:
                break
        tail, body, head = (sum(zone) for zone in game.colors(game.READY_S + n * .02 + .001)[:3])
        self.assertLess(20, tail)
        self.assertLess(tail, body)
        self.assertLess(body, head)

    def test_never_flashes_too_often(self):
        chance = random.Random(5)
        players = {"hunter": hunt, "random": lambda g, now: chance.choice((-1, 1)),
                   "back and forth": lambda g, now: -g._way,
                   "on an edge": lambda g, now: -1 if g.head > 1.5 else 1}
        for name, choose in players.items():
            for score in (0, 20):
                for seed in range(6):
                    with self.subTest(name, score=score, seed=seed):
                        game = Slither(random.Random(seed))
                        game.score = score
                        self.assertLessEqual(most_flashes_in_a_second(play(game, 20, choose), FPS), 3)


class SnakeTest(unittest.TestCase):
    def test_eating_grows_and_edges_are_open(self):
        game = Snake(random.Random(1))
        game.food = (8, 2)
        game.advance(.5 + 2 * .24)
        self.assertEqual((game.score, len(game.body)), (1, 4))
        game.food = (0, 0)
        game.advance(20)
        self.assertFalse(game.over)
        self.assertEqual({y for _, y in game.body}, {2})

    def test_quick_corner_turns_twice_and_never_back(self):
        game = Snake(random.Random(1))
        game.food = (0, 0)
        for way in ((-1, 0), (0, 1), (0, -1), (-1, 0)):
            game.press(way, 0)
        game.advance(.5 + .24)
        self.assertEqual(game.body[:3], [(5, 3), (6, 3), (6, 2)])

    def test_biting_itself_ends_it_but_its_moving_tail_is_free(self):
        for length, over in ((4, False), (5, True)):
            game = Snake(random.Random(1))
            game.food = (0, 0)
            game.body = [(6 - n, 2) for n in range(length)]
            for now, way in ((0, (0, 1)), (.1, (-1, 0)), (.51, (0, -1))):
                game.press(way, now)
            game.advance(.5 + 2 * .24 + .01)
            self.assertEqual(game.over, over)

    def test_never_flashes_too_often(self):
        for seed in range(12):
            chance = random.Random(seed)

            def edge(game, now):  # back and forth over the edge between two parts of the keyboard
                x = game.body[0][0]
                return chance.choice(WAYS) if not 3 <= x <= 6 else (0, 1) if n_turns(now) % 2 else (1 - 2 * (x > 4), 0)

            def n_turns(now):
                return int(now / .12)
            for choose in (lambda g, now: chance.choice(WAYS), edge):
                game = Snake(chance)
                game.score = 40  # full speed
                frames = play(game, 20, choose)
                self.assertLessEqual(most_flashes_in_a_second(frames, FPS), 3)

    def test_full_board_ends(self):
        game = Snake(random.Random(1))
        game.body = [(x, y) for x in range(19) for y in range(6)]
        game._place_food()
        self.assertTrue(game.over)
        game.colors(1)


if __name__ == "__main__":
    unittest.main()
