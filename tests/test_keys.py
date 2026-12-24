import random
import socket
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from gi.repository import GLib

from signifer.model import Animated, Builtin, HardwareError
from signifer.service.keyboard import encode
from signifer.service.keys import Keys, typing
from signifer.service.lights import Lights
from signifer.service.player import Player
from tests.test_animations import most_flashes_in_a_second

DARK = ((0, 0, 0),) * 4
MIXED = (0, 0, 255), (0, 0, 0), (200, 90, 0), (40, 0, 20)
DIM = (0, 0, 60), (0, 0, 0), (50, 20, 0), (95, 0, 20)


class KeysTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = str(Path(folder.name) / "reader")
        self.reader = socket.socket(socket.AF_UNIX)
        self.addCleanup(self.reader.close)
        self.reader.bind(path)
        self.reader.listen()
        self.reader.settimeout(1)
        self.keys, self.pressed = Keys(path), []
        self.addCleanup(self.keys.stop)

    def start(self):
        self.keys.start(lambda *press: self.pressed.append(press))
        connection = self.reader.accept()[0]
        self.addCleanup(connection.close)
        return connection

    def wait_for(self, ready):
        late = time.monotonic() + 1
        while not ready():
            self.assertLess(time.monotonic(), late, "timed out")
            GLib.MainContext.default().iteration(False)

    def test_hears_zone_and_speed(self):
        self.start().send(bytes((0, 3, 1 + 4 * 2, 2 + 4 * 3)))
        self.wait_for(lambda: len(self.pressed) == 4)
        self.assertEqual(self.pressed, [(0, 0), (3, 0), (1, 2), (2, 3)])

    def test_stop_hangs_up_so_the_reader_ends(self):
        connection = self.start()
        self.keys.stop()
        connection.settimeout(1)
        self.assertEqual(connection.recv(1), b"")

    def test_missing_reader_is_explained(self):
        self.keys = Keys("/nonexistent/reader")
        with self.assertLogs(level="WARNING"):
            self.keys.start(self.fail)
        with self.assertRaisesRegex(HardwareError, "setup-typing.sh"):
            typing(self.keys)[0].render(0)
        self.keys.stop()
        self.assertEqual(typing(self.keys)[0].render(0), DARK)

    def test_reader_that_ends_is_explained(self):
        self.start().close()
        self.wait_for(lambda: self.keys.failure)
        self.keys.stop()
        self.assertIsNone(self.keys.failure)
        self.start()

    def test_lock_stops_listening_and_never_holds_half_a_wave(self):
        sent, now = [], [0.0]
        dark = next(a for a in typing(self.keys, lambda: now[0]) if a.id == "ripple-dark")
        lights = Lights(Player(sent.append, self.fail), {dark.id: dark})
        lights.set(Animated(dark.id))
        calm, connection = sent[-1], self.reader.accept()[0]
        self.addCleanup(connection.close)
        connection.send(b"\0")
        late = time.monotonic() + .1
        self.wait_for(lambda: time.monotonic() > late)
        now[0] = .1
        self.assertNotEqual(encode(Builtin("static", dark.render(0))), calm)
        lights.set_condition("locked", True)
        self.assertEqual(sent[-1], calm)
        connection.settimeout(1)
        self.assertEqual(connection.recv(1), b"")

    def test_draws_nothing_after_typing_until_the_next_key(self):
        def run(seconds):
            late = time.monotonic() + seconds
            self.wait_for(lambda: time.monotonic() > late)
        for id in ("ripple-auto", "ripple-light", "ripple-dark", "ripple-own", "heat", "bounce", "wake"):
            with self.subTest(id):
                sent, drawn, now = [], [], [1000.0]
                found = next(a for a in typing(self.keys, lambda: now[0]) if a.id == id)
                animation = replace(found, render=lambda t, found=found, drawn=drawn: drawn.append(t) or found.render(t))
                lights = Lights(Player(sent.append, lambda message: lights.failed(message)), {id: animation})
                lights.set(Animated(id))
                connection = self.reader.accept()[0]
                self.addCleanup(connection.close)
                for zone in (1, 2):  # the second key comes after a rest
                    connection.send(bytes((zone + 4 * 3,)))
                    run(.1)
                    calm, now[0] = sent[-1], now[0] + .3
                    self.wait_for(lambda: sent[-1] != calm)
                    now[0] += 100
                    run(.1)
                    before, calm = len(drawn), sent[-1]
                    run(.15)
                    self.assertEqual(len(drawn), before)
                connection.send(b"\3")
                self.wait_for(lambda: len(drawn) > before + 1)
                self.assertEqual(sent[-1], calm)  # no jump, because no time has passed since the key
                now[0] += 100
                run(.1)
                connection.close()
                self.wait_for(lambda: lights.error)
                lights.set(Builtin("static", DARK))

    def test_nothing_listens_while_the_lock_is_unsure(self):
        for animation in typing(self.keys):
            with self.subTest(animation.id):
                lights = Lights(Player([].append, self.fail), {animation.id: animation})
                lights.set_condition("unsure", True)
                lights.set(Animated(animation.id))
                self.reader.settimeout(.02)
                with self.assertRaises(TimeoutError):
                    self.reader.accept()

    def test_own_colors(self):
        sent, own = [], next(a for a in typing(self.keys) if a.id == "ripple-own")
        lights = Lights(Player(sent.append, self.fail), {own.id: own})
        pair = (10, 20, 30), (200, 100, 0)
        lights.set(Animated(own.id, colors=pair))
        self.assertEqual(sent[-1], encode(Builtin("static", (pair[0],) * 4)))
        lights.set(Animated(own.id))
        self.assertEqual(sent[-1], encode(Builtin("static", own.render(0))))
        lights.set(Builtin("static", DARK))


class TypingTest(unittest.TestCase):
    failure = None

    def start(self, press, _failed): self.press = press
    def stop(self): pass

    def setUp(self):
        self.now = 1000.0
        self.effects = {a.id: a for a in typing(self, lambda: self.now)}
        auto = self.effects["ripple-auto"].recolor
        self.effects |= {"auto bright": auto(((255, 255, 255),) * 4), "auto mixed": auto(MIXED),
                         "auto dim": auto(DIM)}

    def play(self, id, presses, seconds, speed=0):
        """The colors while pressing a zone at each (time, zone)."""
        effect, frames, begin, waiting = self.effects[id], [], self.now, list(presses)
        effect.start()
        for frame in range(round(seconds * effect.fps)):
            self.now = begin + frame / effect.fps
            while waiting and begin + waiting[0][0] <= self.now:
                self.press(waiting.pop(0)[1], speed)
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

    def test_auto_sends_light_over_dim_colors_and_dark_over_bright_ones(self):
        self.assertEqual(self.effects["ripple-auto"].render(0), DARK)
        for id, ground, dark in (("auto dim", DIM, False), ("auto mixed", MIXED, True)):
            frames = self.play(id, [(0, 1)], 3)
            self.assertEqual(frames[0], ground)
            for z, color in enumerate(ground):
                peaks = [max(frame[z]) for frame in frames]
                if dark:
                    self.assertEqual(max(peaks), max(color))
                    self.assertLessEqual(min(peaks), max(color) / 2)
                else:
                    self.assertEqual(min(peaks), max(color))
                    self.assertGreater(max(peaks), 150)

    def test_own_waves_have_the_chosen_color(self):
        self.effects["mine"] = self.effects["ripple-own"].recolor(((0, 0, 50), (250, 0, 0)))
        frames = self.play("mine", [(0, 1)], 3)
        self.assertEqual(frames[0], ((0, 0, 50),) * 4)
        self.assertGreater(max(frame[1][0] for frame in frames), 200)

    def test_paint_stays(self):
        before = self.effects["paint"].render(0)
        frames = self.play("paint", [(0, 3)], 5)
        self.assertEqual(len(set(frames[-1])), 1)
        self.assertNotEqual(frames[-1], before)

    def test_heat_follows_speed(self):
        red, blue = ([zone[c] for zone in self.play("heat", [(n * .6, 1) for n in range(14)], 8, speed=3)[-1]][0] for c in (0, 2))
        self.assertGreater(red, 150)
        self.setUp()
        red, _, blue = self.play("heat", [(n, 1) for n in range(8)], 8)[-1][0]
        self.assertGreater(blue, red)

    def test_bounce_starts_at_the_key_and_turns_back_at_both_ends(self):
        frames = self.play("bounce", [(0, 1)], 8)
        # It is red on the way out, green after the right end and violet after the left end.
        for channel, path in (0, [1, 2, 3]), (1, [3, 2, 1, 0]), (2, [0, 1, 2]):
            reached = [next(n for n, frame in enumerate(frames) if frame[z][channel] > 80) for z in path]
            self.assertEqual(reached, sorted(set(reached)))

    def test_wake_up_glows_most_where_you_type(self):
        glow = [sum(color) for color in self.play("wake", [(n * .6, 0) for n in range(4)], 2)[-1]]
        self.assertEqual(glow, sorted(glow, reverse=True))
        self.assertGreater(glow[0], 2 * glow[3])

    def test_bounce_and_wake_up_rest_after_typing(self):
        for id in ("bounce", "wake"):
            with self.subTest(id):
                rest = self.effects[id].still
                self.assertEqual(self.effects[id].render(0), rest)
                frames = self.play(id, [(n * .6, n % 4) for n in range(10)], 25)
                self.assertGreater(max(max(map(max, frame)) for frame in frames), 200)
                self.assertEqual(set(frames[-60:]), {rest})

    def test_no_typing_flashes_more_than_three_times_a_second(self):
        chance = random.Random(4)
        styles = {"one zone": lambda n: 1, "both ends": lambda n: n % 2 * 3, "two zones": lambda n: n % 2,
                  "anywhere": lambda n: chance.randrange(4)}
        for id in self.effects:
            for style, zone in styles.items():
                for rate in (.4, 1.7, 3, 5, 12):
                    with self.subTest(id=id, style=style, rate=rate):
                        self.setUp()
                        frames = self.play(id, [(n / rate, zone(n)) for n in range(round(12 * rate))], 12)
                        self.assertGreater(len(set(frames)), 10)
                        self.assertLessEqual(most_flashes_in_a_second(frames, 30), 3)


if __name__ == "__main__":
    unittest.main()
