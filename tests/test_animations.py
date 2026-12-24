import unittest

from signifer.model import Builtin, Frame, colors_at
from signifer.service.animations import ANIMATIONS

SECONDS = 180


def frames(animation, seconds=SECONDS):
    return [animation.render(n / animation.fps) for n in range(seconds * animation.fps)]


def most_flashes_in_a_second(colors, fps):
    """A flash is a rise and a fall of at least 10% of full scale, in red, green, blue or all three
    together, of any zone or of the whole keyboard. Stricter than WCAG 2.3.1, which counts only luminance and saturated red."""
    worst = 0
    zones = [[frame[z] for frame in colors] for z in range(4)]
    zones.append([[sum(c) / 4 for c in zip(*frame)] for frame in colors])
    for zone in zones:
        for values in (*zip(*zone), [sum(color) / 3 for color in zone]):
            changes, direction, low, high = [], 0, values[0], values[0]
            for n, value in enumerate(values):
                low, high = min(low, value), max(high, value)
                if direction != 1 and value - low >= 25.5:
                    changes.append(n)
                    direction, high = 1, value
                elif direction != -1 and high - value >= 25.5:
                    changes.append(n)
                    direction, low = -1, value
            for i, start in enumerate(changes):
                worst = max(worst, sum(n < start + fps for n in changes[i:]) / 2)
    return worst


class AnimationsTest(unittest.TestCase):
    def test_library(self):
        self.assertEqual([(a.id, a.name) for a in ANIMATIONS.values()], [(n.split()[0].lower(), n) for n in (
            "Aurora", "Candle", "Police", "Sweep", "Sunset", "Ocean", "Fire", "Storm", "Heartbeat", "Rain", "Comet",
            "Neon", "Lava Lamp", "Fireflies", "Tide")])

    def test_flash_meter_notices_a_strobe(self):
        def strobe(hz):
            return [((255 * (int(n * hz / 15) % 2),) * 3,) * 4 for n in range(300)]
        self.assertGreater(most_flashes_in_a_second(strobe(5), 30), 3)
        self.assertLessEqual(most_flashes_in_a_second(strobe(2), 30), 3)

    def test_every_animation_stays_safe_valid_and_moving(self):
        for animation in ANIMATIONS.values():
            with self.subTest(animation.id):
                self.assertLessEqual(animation.fps, 30)
                colors = frames(animation)
                for frame in colors:
                    Builtin("static", frame)  # rejects anything but whole numbers from 0 to 255
                self.assertLessEqual(most_flashes_in_a_second(colors, animation.fps), 3)
                self.assertGreater(len(set(colors[:10 * animation.fps])), 1)

    def test_same_moment_always_looks_the_same(self):
        for animation in ANIMATIONS.values():
            with self.subTest(animation.id):
                forward = frames(animation, 20)
                backward = [animation.render(n / animation.fps) for n in reversed(range(len(forward)))]
                self.assertEqual(forward, backward[::-1])

    def test_only_police_and_lightning_jump(self):
        for animation in ANIMATIONS.values():
            if animation.id in ("police", "storm"):
                continue
            with self.subTest(animation.id):
                colors = frames(animation, 60)
                jump = max(abs(a - b) for one, two in zip(colors, colors[1:])
                           for x, y in zip(one, two) for a, b in zip(x, y))
                self.assertLess(jump, 64)

    def test_frames_hold_then_fade_and_repeat(self):
        dark, light = ((0, 0, 0),) * 4, ((100, 200, 50),) * 4
        frames = Frame(dark, 1000, 1000), Frame(light, 0, 500)
        for seconds, expected in ((0, dark), (.99, dark), (1.5, ((50, 100, 25),) * 4), (2, light),
                                  (2.25, ((50, 100, 25),) * 4), (2.5, dark), (4, ((50, 100, 25),) * 4)):
            with self.subTest(seconds):
                self.assertEqual(colors_at(frames, seconds), expected)


if __name__ == "__main__":
    unittest.main()
