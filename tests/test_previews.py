import unittest
from unittest import mock

from signifer.model import EFFECTS, Builtin
from signifer.service import keys, live
from signifer.service.animations import ANIMATIONS
from signifer.ui.previews import preview
from tests.test_animations import most_flashes_in_a_second

COLORS = [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 255]]
FOLLOWING = ("temperature", "battery", "music", "ripple-auto", "ripple-light", "ripple-dark", "ripple-color",
             "ripple-own", "paint", "heat", "bounce", "wake")


def effect(name, speed=1):
    return {"kind": "builtin", "effect": name, "colors": COLORS, "speed": speed, "brightness": 2}


def play(lighting, seconds):
    animation = preview(lighting, {})
    return [animation.render(n / animation.fps) for n in range(seconds * animation.fps)], animation.fps


class PreviewsTest(unittest.TestCase):
    def test_every_preview_moves_and_stays_safe(self):
        moving = [effect(name, speed) for name in EFFECTS if name != "static" for speed in range(1, 5)]
        moving += [{"kind": "animated", "id": id} for id in FOLLOWING]
        moving.append({"kind": "animated", "id": "ripple-auto", "colors": COLORS})
        for lighting in moving:
            with self.subTest(lighting):
                frames, fps = play(lighting, 30)
                for frame in frames:
                    Builtin("static", frame)  # rejects anything but whole numbers from 0 to 255
                self.assertGreater(len(set(frames[:3 * fps])), 3)
                self.assertLessEqual(most_flashes_in_a_second(frames, fps), 3)

    def test_examples_never_touch_the_real_keys_or_sound(self):
        with mock.patch.object(keys.Keys, "start") as listen, mock.patch.object(live.Recorder, "start") as record:
            for id in FOLLOWING:
                play({"kind": "animated", "id": id}, 1)
        listen.assert_not_called()
        record.assert_not_called()

    def test_animations_are_the_ones_the_keyboard_plays(self):
        self.assertIs(preview({"kind": "animated", "id": "fire"}, {}), ANIMATIONS["fire"])

    def test_own_colors_show(self):
        frames, _ = play({"kind": "animated", "id": "ripple-own", "colors": [[9, 9, 9], [0, 255, 0]]}, 2)
        self.assertEqual(frames[0], ((9, 9, 9),) * 4)
        self.assertGreater(max(zone[1] for frame in frames for zone in frame), 200)

    def test_waves_go_the_way_they_say(self):
        for name, before in (("wave-left", 1), ("wave-right", -1)):  # the zone that shows the color earlier
            render = preview(effect(name), {}).render
            self.assertEqual(render(1.6)[1], render(0)[1 + before])  # a zone is a fifth of a turn: 1.6 s

    def test_still_or_unknown_has_no_preview(self):
        for lighting in (effect("static"), {"kind": "off"}, {"kind": "animated", "id": "gone"}):
            self.assertIsNone(preview(lighting, {}))


if __name__ == "__main__":
    unittest.main()
