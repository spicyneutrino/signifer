import os
import random
import tempfile
import time
import unittest
from pathlib import Path

from gi.repository import GLib

from legion_controls.model import Animated, Builtin, HardwareError
from legion_controls.service.keyboard import encode
from legion_controls.service.keys import KEYBOARD, ZONE_KEYS, Keys, typing
from legion_controls.service.lights import Lights
from legion_controls.service.player import Player
from tests.test_animations import most_flashes_in_a_second

DARK = ((0, 0, 0),) * 4
A, B, L, SHIFT, KEYPAD_5, F24 = 4, 5, 15, 225, 93, 115


def report(*keys, listed=6, bitmap=False):
    """What the keyboard sends while these keys are down."""
    data = bytearray(3 + listed + 28)
    data[0] = 1
    data[1] = sum(1 << key - 224 for key in keys if key >= 224)
    for n, key in enumerate(key for key in keys if key < 224):
        if bitmap:
            data[3 + listed + key // 8] |= 1 << key % 8
        else:
            data[3 + n] = key
    return bytes(data)


class KeysTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.pressed = Path(folder.name), []
        (self.root / "dev").mkdir()
        self.keyboard = self.add("hidraw0", "0000048D:0000C992")
        self.keys = Keys(self.root)
        self.addCleanup(self.keys.stop)

    def add(self, name, id, descriptor=KEYBOARD):
        """A pipe in place of the device. Returns its other end."""
        device = self.root / "sys/class/hidraw" / name / "device"
        device.mkdir(parents=True)
        (device / "uevent").write_text(f"HID_ID=0003:{id}\n")
        (device / "report_descriptor").write_bytes(descriptor)
        os.mkfifo(self.root / "dev" / name)
        fd = os.open(self.root / "dev" / name, os.O_RDWR)
        self.addCleanup(lambda: fd in self.closed or os.close(fd))
        self.closed = set()
        return fd

    def send(self, *reports, to=None):
        """The zones pressed by these reports."""
        self.pressed.clear()
        for data in reports:
            os.write(to or self.keyboard, data)
            late = time.monotonic() + .02
            while time.monotonic() < late:
                GLib.MainContext.default().iteration(False)
        return self.pressed

    def test_a_press_becomes_its_zone_once(self):
        self.keys.start(self.pressed.append)
        for keys, zones in (((A,), [0]), ((A, B), [1]), ((A, B, L), [2]), ((A, KEYPAD_5), [3]), ((), []),
                            ((SHIFT,), [0]), ((SHIFT, A), [0]), ((F24,), [])):
            with self.subTest(keys):
                self.assertEqual(self.send(report(*keys)), zones)

    def test_both_kinds_of_report(self):
        self.keys.start(self.pressed.append)
        self.assertEqual(self.send(report(L, listed=12), report(), report(L, bitmap=True)), [2, 2])
        self.assertEqual(self.send(b"\2\4\0", b"\1"), [])

    def test_every_key_has_one_zone(self):
        keys = [key for zone in ZONE_KEYS for key in zone]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertLessEqual({*range(4, 50), *range(51, 71), 73, *range(74, 100), *range(224, 232)}, set(keys))

    def test_only_the_built_in_keyboard_is_opened(self):
        other = self.add("hidraw1", "0000046D:0000C52B")
        lighting = self.add("hidraw2", "0000048D:0000C994", b"\6\x89\xff")
        self.keys.start(self.pressed.append)
        self.assertEqual(self.send(report(A), to=other) + self.send(report(A), to=lighting), [])

    def test_nothing_is_read_before_the_start_or_after_the_stop(self):
        self.assertEqual(self.send(report(A)), [])
        self.keys.start(self.pressed.append)
        self.send(report())
        self.keys.stop()
        self.assertEqual(self.send(report(A)), [])

    def test_missing_or_forbidden_keyboard_is_explained(self):
        (self.root / "dev/hidraw0").unlink()
        with self.assertLogs(level="WARNING"):
            self.keys.start(self.pressed.append)
        with self.assertRaisesRegex(HardwareError, "permission"):
            typing(self.keys)[0].render(0)
        self.keys.stop()
        self.assertEqual(typing(self.keys)[0].render(0), DARK)

    def test_unplugged_keyboard_is_explained(self):
        self.keys.start(self.pressed.append)
        os.close(self.keyboard)
        self.closed.add(self.keyboard)
        late = time.monotonic() + 1
        while not self.keys.failure and time.monotonic() < late:
            GLib.MainContext.default().iteration(False)
        self.assertEqual(self.keys.failure, "The keyboard was disconnected")

    def test_lock_stops_reading_and_never_holds_half_a_wave(self):
        sent, now = [], [0.0]
        dark = next(a for a in typing(self.keys, lambda: now[0]) if a.id == "ripple-dark")
        lights = Lights(Player(sent.append, self.fail), {dark.id: dark})
        lights.set(Animated(dark.id))
        calm = sent[-1]
        self.assertEqual(self.send(report(A)), [])  # it goes to the animation
        now[0] = .1
        self.assertNotEqual(encode(Builtin("static", dark.render(0))), calm)
        lights.set_condition("locked", True)
        self.assertEqual(sent[-1], calm)
        self.assertEqual(self.keys._open, {})
        lights.set_condition("locked", False)
        self.assertTrue(self.keys._open)
        lights.set(Builtin("static", DARK))
        self.assertEqual(self.keys._open, {})


class TypingTest(unittest.TestCase):
    failure = None

    def start(self, press): self.press = press
    def stop(self): pass

    def setUp(self):
        self.now = 1000.0
        self.effects = {a.id: a for a in typing(self, lambda: self.now)}

    def play(self, id, presses, seconds):
        """The colors while pressing a zone at each (time, zone)."""
        effect, frames, begin, waiting = self.effects[id], [], self.now, list(presses)
        effect.start()
        for frame in range(round(seconds * effect.fps)):
            self.now = begin + frame / effect.fps
            while waiting and begin + waiting[0][0] <= self.now:
                self.press(waiting.pop(0)[1])
            frames.append(effect.render(0))
            Builtin("static", frames[-1])
        return frames

    def test_a_wave_starts_at_the_key_and_spreads(self):
        for id in ("ripple-light", "ripple-dark", "ripple-color"):
            with self.subTest(id):
                self.setUp()
                calm = self.effects[id].render(0)
                frames = self.play(id, [(0, 0)], 4)
                reached = [next(n for n, frame in enumerate(frames) if frame[z] != calm[z] and
                                max(abs(a - b) for a, b in zip(frame[z], calm[z])) > 30) for z in range(4)]
                self.assertEqual(reached, sorted(set(reached)))
                self.assertLess(max(abs(a - b) for one, two in zip(frames[-1], calm) for a, b in zip(one, two)), 60)  # Color Ripple drifts

    def test_light_goes_on_dark_and_dark_goes_on_light(self):
        self.assertEqual(self.effects["ripple-light"].render(0), DARK)
        self.assertGreater(max(max(frame[1]) for frame in self.play("ripple-light", [(0, 1)], 1)), 200)
        self.assertGreater(min(self.effects["ripple-dark"].render(0)[1]), 200)
        self.assertLess(min(max(frame[1]) for frame in self.play("ripple-dark", [(0, 1)], 1)), 60)

    def test_paint_stays(self):
        before = self.effects["paint"].render(0)
        frames = self.play("paint", [(0, 3)], 5)
        self.assertEqual(len(set(frames[-1])), 1)
        self.assertNotEqual(frames[-1], before)

    def test_heat_follows_speed(self):
        red, blue = ([zone[c] for zone in self.play("heat", [(n / 10, 1) for n in range(80)], 8)[-1]][0] for c in (0, 2))
        self.assertGreater(red, 150)
        self.setUp()
        red, _, blue = self.play("heat", [(n, 1) for n in range(8)], 8)[-1][0]
        self.assertGreater(blue, red)

    def test_no_typing_flashes_more_than_three_times_a_second(self):
        chance = random.Random(4)
        styles = {"one zone": lambda n: 1, "both ends": lambda n: n % 2 * 3, "two zones": lambda n: n % 2,
                  "anywhere": lambda n: chance.randrange(4)}
        for id in self.effects:
            for style, zone in styles.items():
                for rate in (1.7, 3, 5, 12):
                    with self.subTest(id=id, style=style, rate=rate):
                        self.setUp()
                        frames = self.play(id, [(n / rate, zone(n)) for n in range(round(12 * rate))], 12)
                        self.assertGreater(len(set(frames)), 10)
                        self.assertLessEqual(most_flashes_in_a_second(frames, 30), 3)


if __name__ == "__main__":
    unittest.main()
