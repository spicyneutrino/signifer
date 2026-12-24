import math
import os
import random
import sys
import tempfile
import time
import unittest
from array import array
from dataclasses import replace
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from signifer.model import Animated, Builtin, HardwareError, Off, Reading
from signifer.service.animations import ANIMATIONS
from signifer.service.keyboard import encode
from signifer.service.lights import Lights
from signifer.service.live import RATE, ZONES, Levels, Recorder, battery, music, temperature
from signifer.service.player import Player
from tests.test_animations import most_flashes_in_a_second

DARK = ((0, 0, 0),) * 4
FPS = 30


def tone(hz, volume=10000):
    return lambda t: volume * math.sin(2 * math.pi * hz * t)


def beat(sound, per_second, share=.5):
    return lambda t: sound(t) if t * per_second % 1 < share else 0


class TemperatureTest(unittest.TestCase):
    def setUp(self):
        self.now, self.cpu_c, self.reads = 1000.0, 45, 0
        self.animation = temperature(self, lambda: self.now)

    def read(self):
        self.reads += 1
        return Reading(cpu_c=self.cpu_c)

    def after(self, seconds):
        colors = []
        for _ in range(seconds * 10):
            self.now += .1
            colors.append(self.animation.render(0))
        for frame in colors:
            Builtin("static", frame)
            self.assertEqual(len(set(frame)), 1)
        return colors

    def test_blue_when_cool_through_green_and_yellow_to_red_when_hot(self):
        self.assertEqual((self.animation.id, self.animation.name), ("temperature", "Temperature"))
        for cpu_c, expected in ((20, (0, 0, 255)), (45, (0, 0, 255)), (67.5, (0, 255, 0)),
                                (78.75, (255, 255, 0)), (90, (255, 0, 0)), (105, (255, 0, 0))):
            with self.subTest(cpu_c):
                self.cpu_c = cpu_c
                self.assertEqual(temperature(self, lambda: self.now).render(0), (expected,) * 4)

    def test_changes_gradually(self):
        self.after(3)
        self.cpu_c = 90
        colors = self.after(20)
        self.assertEqual((colors[0][0], colors[-1][0]), ((0, 0, 255), (255, 0, 0)))
        self.assertLess(max(abs(a - b) for one, two in zip(colors, colors[1:]) for a, b in zip(one[0], two[0])), 80)

    def test_holds_its_color_when_the_reading_is_missing(self):
        self.cpu_c = 90
        self.after(1)
        self.cpu_c = None
        self.assertEqual(set(self.after(10)), {((255, 0, 0),) * 4})

    def test_works_when_there_never_was_a_reading(self):
        self.cpu_c = None
        self.assertEqual(set(self.after(3)), {((0, 0, 255),) * 4})

    def test_reads_at_most_every_two_seconds(self):
        self.after(20)
        self.assertIn(self.reads, (10, 11))


class BatteryTest(unittest.TestCase):
    def shown(self, percent, charging=False):
        """Two seconds and a bit of the gauge."""
        now = [0.0]
        gauge = battery(self, lambda: now[0])
        self.read = lambda: Reading(battery_pct=percent, charging=charging)
        colors = []
        for now[0] in (n / 10 for n in range(32)):
            colors.append(gauge.render(0))
            Builtin("static", colors[-1])
        return colors

    def test_lights_as_much_of_the_keyboard_as_is_charged(self):
        green, dark = (0, 255, 0), (0, 0, 0)
        for percent, expected in ((100, (green,) * 4), (75, (green, green, green, dark)), (0, DARK), (None, DARK)):
            with self.subTest(percent):
                self.assertEqual(set(self.shown(percent)), {expected})
        self.assertEqual([any(zone) for zone in self.shown(30)[0]], [True, True, False, False])
        red, green, _ = self.shown(10)[0][0]
        self.assertGreater(red, green)

    def test_glows_while_charging(self):
        colors = self.shown(50, charging=True)
        self.assertEqual(len({frame[:2] for frame in colors}), 1)
        self.assertGreater(len({frame[2] for frame in colors}), 5)
        self.assertEqual({frame[3] for frame in colors}, {(0, 0, 0)})


class LevelsTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.levels = Levels(lambda: self.now)

    def play(self, sound, seconds):
        """The colors while a sound plays. sound gives the sample at a time, or is None for silence."""
        colors, piece = [], RATE // FPS
        for frame in range(round(seconds * FPS)):
            self.now += 1 / FPS
            if sound:
                self.levels.hear(array("h", [round(sound((frame * piece + n) / RATE)) for n in range(piece)]))
            colors.append(self.levels.render(0))
            Builtin("static", colors[-1])
        return colors

    def brightness(self, colors):
        return [max(zone) for zone in colors]

    def test_bass_to_treble_goes_left_to_right(self):
        for zone, hz in enumerate((70, 300, 900, 2800)):
            with self.subTest(hz):
                self.setUp()
                shown = self.brightness(self.play(tone(hz), 2)[-1])
                self.assertEqual(shown.index(max(shown)), zone)
                self.assertGreater(shown[zone], 200)
                self.assertLess(sorted(shown)[-2], .6 * shown[zone])

    def test_adapts_to_the_volume(self):
        for volume in (300, 30000):
            with self.subTest(volume):
                self.setUp()
                self.assertGreater(max(self.brightness(self.play(tone(70, volume), 2)[-1])), 200)

    def test_quiet_music_after_loud_music_becomes_bright_again(self):
        self.play(tone(70, 30000), 2)
        self.assertLess(max(self.brightness(self.play(tone(70, 1000), 2)[-1])), 60)
        self.assertGreater(max(self.brightness(self.play(tone(70, 1000), 40)[-1])), 200)

    def test_noise_near_silence_stays_dark(self):
        noise = random.Random(1)
        self.assertEqual(set(self.play(lambda _t: noise.randint(-6, 6), 5)), {DARK})

    def test_silence_fades_to_dark(self):
        self.assertNotEqual(self.play(tone(70), 1)[-1], DARK)
        colors = self.play(None, 1.5)
        self.assertNotEqual(colors[2], DARK)
        self.assertEqual(colors[-1], DARK)

    def test_beats_are_visible(self):
        shown = [max(self.brightness(colors)) for colors in self.play(beat(tone(70), 1.5, .2), 6)[60:]]
        self.assertGreater(max(shown) - min(shown), 100)

    def test_no_sound_flashes_three_times_a_second(self):
        chance = random.Random(2)
        bursts = [chance.random() < .5 for _ in range(400)]
        pitches = [chance.choice((70, 300, 900, 2800)) for _ in range(400)]
        sounds = {f"{hz} Hz tone, {rate} beats": beat(tone(hz, 30000), rate)
                  for hz in (70, 2800) for rate in (2, 2.5, 3, 4, 5, 8, 13)}
        sounds |= {
            "bass and treble take turns": lambda t: tone(70 if t * 5 % 1 < .5 else 2800, 30000)(t),
            "random bursts": lambda t: tone(200, 30000)(t) if bursts[int(t * 15)] else 0,
            "random pitches": lambda t: tone(pitches[int(t * 12)], 30000)(t),
            "random volume": lambda t: 30000 * chance.uniform(-1, 1) * bursts[int(t * 10)],
        }
        for name, sound in sounds.items():
            with self.subTest(name):
                self.setUp()
                colors = self.play(sound, 15)
                self.assertGreater(len(set(colors)), 10)
                self.assertLess(most_flashes_in_a_second(colors, FPS), 3)


# Writes a loud 100 Hz square wave in odd pieces, then does what the test asks.
PLAY = """import os, sys, time
open(sys.argv[1], "a").write(f"{os.getpid()}\\n")
sound = (b"\\x10\\x27" * 40 + b"\\xf0\\xd8" * 40) * 5
def play(times):
    for _ in range(times):
        os.write(1, sound[:333]); time.sleep(.02); os.write(1, sound[333:]); time.sleep(.02)
"""


class MusicTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name) / "started"

    def music(self, then):
        animation = music(command=(sys.executable, "-c", PLAY + then, str(self.log)))
        self.addCleanup(animation.stop)
        return animation

    def pids(self):
        return [int(line) for line in self.log.read_text().split()] if self.log.exists() else []

    def wait_for(self, ready):
        """Run the main loop as the player does, until ready."""
        late = time.monotonic() + 10
        timer = GLib.timeout_add(20, lambda: True)
        while not ready():
            self.assertLess(time.monotonic(), late)
            GLib.MainContext.default().iteration(True)
        GLib.source_remove(timer)

    def assert_gone(self, pid):
        """Not running, and no zombie either."""
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_nothing_runs_until_it_starts(self):
        animation = self.music("play(999)")
        self.assertEqual((animation.id, animation.name, animation.render(0)), ("music", "Music", DARK))
        animation.stop()
        self.assertEqual(self.pids(), [])

    def test_follows_the_sound_and_ends_at_once(self):
        animation = self.music("play(999)")
        for run in (1, 2):
            animation.start()
            self.wait_for(lambda: max(animation.render(0)[0]) > 150)
            started = time.monotonic()
            animation.stop()
            self.assertLess(time.monotonic() - started, .1)
            self.assertEqual(len(self.pids()), run)
            self.assert_gone(self.pids()[-1])
            self.wait_for(lambda: animation.render(0) == DARK)

    def test_silence_goes_dark_and_costs_no_work(self):
        animation = self.music("play(10); time.sleep(99)")
        animation.start()
        self.wait_for(lambda: animation.render(0) != DARK)
        self.wait_for(lambda: animation.render(0) == DARK)
        # Another test's timer may go off once, but a recorder that keeps the loop busy shows up every time.
        busy = sum(GLib.MainContext.default().iteration(False) for _ in range(100))
        self.assertLess(busy, 10)
        os.kill(self.pids()[0], 0)

    def test_recorder_that_dies_is_reported_once_and_not_restarted(self):
        animation = self.music("play(10)")
        with self.assertLogs(level="WARNING") as logs:
            animation.start()
            self.wait_for(lambda: animation.render(0) != DARK)
            self.wait_for(lambda: logs.records)
            later = time.monotonic() + .3
            self.wait_for(lambda: time.monotonic() > later)
        self.assertEqual((len(logs.records), len(self.pids())), (1, 1))
        with self.assertRaisesRegex(HardwareError, "sound system"):
            animation.render(0)
        self.assert_gone(self.pids()[0])
        animation.stop()
        animation.start()
        self.wait_for(lambda: len(self.pids()) == 2)

    def test_samples_cut_in_half_are_joined(self):
        heard = array("h")
        recorder = Recorder((sys.executable, "-c", PLAY + "play(1); time.sleep(99)", str(self.log)), heard.extend)
        self.addCleanup(recorder.stop)
        recorder.start()
        self.wait_for(lambda: len(heard) >= 400)
        self.assertEqual(heard, array("h", ([10000] * 40 + [-10000] * 40) * 5))

    def test_missing_recorder_is_reported(self):
        animation = music(command=("/nonexistent/pw-record",))
        with self.assertLogs(level="WARNING") as logs:
            animation.start()
        self.assertEqual(len(logs.records), 1)
        with self.assertRaises(HardwareError):
            animation.render(0)
        animation.stop()
        self.assertEqual(animation.render(0), DARK)

    def lights(self, animation):
        """The real player and lights, with a keyboard that keeps what it was sent."""
        self.sent = []
        lights = Lights(Player(self.sent.append, lambda message: lights.failed(message)), {"music": animation})
        return lights

    def rests(self, silence, then, ending):
        go = self.log.with_name(f"go {silence}")
        animation, drawn = self.music(f"play(10)\nwhile not os.path.exists({str(go)!r}): {silence}\n{then}"), []
        lights = self.lights(replace(animation, render=lambda t: drawn.append(t) or animation.render(t)))
        lights.set(Animated("music"))
        dark = self.sent[0]
        self.wait_for(lambda: self.sent[-1] != dark)
        self.wait_for(lambda: self.sent[-1] == dark)
        for wait in (.1, .3):
            before, later = len(drawn), time.monotonic() + wait
            self.wait_for(lambda: time.monotonic() > later)
        self.assertEqual(len(drawn), before)
        go.touch()
        self.wait_for(lambda: ending(lights, dark))
        lights.set(Off())

    def test_rests_in_silence_and_wakes_for_sound(self):
        for silence in ("time.sleep(.03)", "os.write(1, bytes(480)); time.sleep(.03)"):
            with self.subTest(silence):
                self.rests(silence, "play(999)", lambda _lights, dark: self.sent[-1] != dark)

    def test_reports_a_recorder_that_dies_while_it_rests(self):
        with self.assertLogs(level="WARNING"):
            self.rests("time.sleep(.03)", "", lambda lights, _dark: lights.error)

    def test_does_not_listen_while_the_lock_is_unsure_but_others_run(self):
        lights = self.lights(self.music("play(999)"))
        lights._animations["aurora"] = ANIMATIONS["aurora"]
        lights.set_condition("unsure", True)
        lights.set(Animated("aurora"))
        self.assertEqual(lights.paused, [])
        lights.set(Animated("music"))
        self.assertEqual(lights.paused, ["unsure"])
        later = time.monotonic() + .3
        self.wait_for(lambda: time.monotonic() > later)
        self.assertEqual(self.pids(), [])
        lights.set_condition("unsure", False)
        self.wait_for(self.pids)

    def test_does_not_start_when_chosen_while_locked(self):
        lights = self.lights(self.music("play(999)"))
        lights.set_condition("locked", True)
        lights.set(Animated("music"))
        later = time.monotonic() + .3
        self.wait_for(lambda: time.monotonic() > later)
        self.assertEqual(self.pids(), [])

    def test_shows_its_colors_while_paused_on_battery(self):
        still = encode(Builtin("static", tuple(color for _, _, color in ZONES)))
        for before in (True, False):
            with self.subTest(on_battery_before=before):
                animation = self.music("play(999)")
                lights = self.lights(animation)
                if before:
                    lights.set_condition("battery", True)
                lights.set(Animated("music"))
                lights.set_condition("battery", True)
                self.assertEqual(self.sent[-1], still)
                lights.resend()  # after sleep
                self.assertEqual((self.sent[-1], animation.stop()), (still, None))

    def test_keeps_going_while_nobody_types_but_not_when_locked(self):
        lights = self.lights(self.music("play(999)"))
        lights.set(Animated("music"))
        lights.set_condition("idle", True)
        self.assertEqual(lights.paused, [])
        lights.set_condition("locked", True)
        self.assertEqual(lights.paused, ["locked"])

    def test_stays_on_while_nobody_types_and_goes_dark_when_locked(self):
        lights = self.lights(self.music("play(999)"))
        lights.set_dark_when_away(True)
        lights.set(Animated("music"))
        dark = self.sent[0]
        lights.set_condition("idle", True)
        self.wait_for(lambda: self.sent[-1] != dark)
        lights.set(Builtin("static", ((255, 0, 0),) * 4))  # this one does go dark
        self.assertEqual(self.sent[-1], dark)
        lights.set(Animated("music"))
        self.wait_for(lambda: self.sent[-1] != dark)
        lights.set_condition("locked", True)
        self.assertEqual(self.sent[-1], dark)
        self.assert_gone(self.pids()[-1])

    def test_the_others_pause_while_you_are_away(self):
        sensors = mock.Mock(read=lambda: Reading(cpu_c=60, battery_pct=50))
        for animation in (temperature(sensors), battery(sensors)):
            with self.subTest(animation.id):
                lights = Lights(Player([].append, self.fail), {animation.id: animation})
                lights.set(Animated(animation.id))
                lights.set_condition("idle", True)
                self.assertEqual(lights.paused, ["idle"])

    def test_dead_recorder_shows_an_error_until_chosen_again(self):
        lights = self.lights(self.music("play(5)"))
        with self.assertLogs(level="WARNING"):
            lights.set(Animated("music"))
            self.wait_for(lambda: lights.error)
        lights.set(Animated("music"))
        self.assertIsNone(lights.error)
        self.wait_for(lambda: len(self.pids()) == 2)


if __name__ == "__main__":
    unittest.main()
