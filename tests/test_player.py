import random
import unittest
from dataclasses import replace
from unittest import mock

from gi.repository import GLib

from signifer.model import Balance, Builtin, HardwareError
from signifer.service import player as player_module
from signifer.service.animations import Animation
from signifer.service.keyboard import encode
from signifer.service.lights import Lights
from signifer.service.player import Flashes, Player
from tests.test_animations import most_flashes_in_a_second


def color(value):
    return ((value, 0, 0),) * 4


# Red shows the animation time in tenths of a second.
COUNTER = Animation("counter", "Counter", 200, lambda t: color(round(t * 10)))
RED = Builtin("static", color(255))


class PlayerTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patch = mock.patch.object(player_module, "time", mock.Mock(monotonic=lambda: self.now))
        patch.start()
        self.addCleanup(patch.stop)
        self.sent, self.errors, self.broken = [], [], False
        self.attempts = 0
        self.player = Player(self.send, self.errors.append)
        self.addCleanup(self.stop)

    def stop(self):
        self.broken = False
        self.player.show(RED)

    def send(self, message):
        self.attempts += 1
        if self.broken:
            raise HardwareError("The keyboard is gone.")
        self.sent.append(message)

    def run_loop(self, milliseconds=30):
        """Let several 5 ms animation ticks happen on the real main loop."""
        done = []
        GLib.timeout_add(milliseconds, lambda: done.append(True))
        while not done:
            GLib.MainContext.default().iteration(True)

    def reds(self):
        return [message[5] for message in self.sent]

    def test_animation_follows_the_clock_at_the_chosen_brightness(self):
        self.player.play(COUNTER, 1)
        self.now += 2
        self.run_loop()
        self.assertEqual(self.sent, [encode(Builtin("static", color(c), brightness=1)) for c in (0, 20)])

    def test_knows_the_colors_on_the_keyboard(self):
        self.player.play(COUNTER, .1)
        self.now += 2
        self.run_loop()
        self.assertEqual(self.player.colors, color(20))
        self.assertEqual(self.sent[-1][4:6], bytes([1, 2]))
        self.player.show(Builtin("smooth", color(1)))
        self.assertIsNone(self.player.colors)

    def test_new_balance_changes_the_light_but_not_the_animation(self):
        white = Animation("white", "White", 200, lambda t: ((255,) * 3,) * 4)
        self.player.set_balance(Balance())
        self.assertEqual(self.sent, [])  # nothing is lit yet
        self.player.show(Builtin("static", ((255,) * 3,) * 4))
        self.assertLess(self.sent[-1][5], 60)
        self.player.set_balance(Balance(on=False))
        self.assertEqual(self.sent[-1][5:8], b"\xff" * 3)
        self.player.play(white, 2)
        self.player.set_balance(Balance())
        self.now += .1
        self.run_loop()
        self.assertLess(self.sent[-1][5], 60)
        self.assertEqual(self.player.colors, ((255,) * 3,) * 4)  # the window shows the screen's

    def test_new_balance_never_sends_a_refused_lighting(self):
        self.player.show(RED)
        self.broken = True
        with self.assertRaises(HardwareError):
            self.player.show(Builtin("static", ((0, 90, 255),) * 4))
        self.broken = False
        self.player.set_balance(Balance(warmth=1))
        self.assertEqual(self.sent, [encode(RED)])

    def test_nothing_flashes_more_than_three_times_a_second_whoever_asks(self):
        for value in (0, 255) * 10:  # another program, ten times a second
            self.player.show(Builtin("static", color(value)))
            self.now += .1
        # The first may be a change too, because nobody knows what the keyboard showed before.
        self.assertEqual(self.reds()[:7], [0, 255, 0, 255, 0, 255, 255])
        self.assertLess(len(self.sent), 17)
        self.player.show(RED)
        waiting = len(self.sent)
        self.now += 1
        self.run_loop(80)
        self.assertEqual((self.reds()[-1], len(self.sent) - waiting <= 1), (255, True))  # the newest still arrives

    def test_going_dark_and_back_never_flashes_too_often(self):
        smooth = Builtin("smooth", color(0))
        for lighting in (RED, smooth):
            with self.subTest(lighting.effect):
                self.now += 9
                self.sent.clear()
                lights = Lights(self.player, {}, lighting)
                lights.set_dark_when_away(True)
                for away in (True, False) * 5:  # ten times within a second
                    lights.set_condition("locked", away)
                    self.now += .1
                self.assertLessEqual(sum(a != b for a, b in zip(self.sent, self.sent[1:])), 6)  # up and down
                self.now += 1
                self.run_loop(80)
                self.assertEqual(self.sent[-1], encode(lighting))

    def test_no_order_of_pictures_flashes_more_than_three_times_a_second(self):
        chance, dark, on = random.Random(3), (0, 0, 0), (255, 255, 255)
        halves = [(on, dark, on, dark), (dark,) * 4, (dark, on, dark, on), (dark,) * 4]  # as a game could
        orders = {"halves": lambda n: halves[n % 4],
                  "zones": lambda _n: tuple(chance.choice((dark, on)) for _ in range(4)),
                  "colors": lambda _n: tuple(tuple(chance.choices((0, 90, 180, 255), k=3)) for _ in range(4))}
        for name, order in orders.items():
            for every in (.05, .1, .2):
                with self.subTest(name, every=every):
                    flashes, shown, seen = Flashes(), (dark,) * 4, []
                    for n in range(round(20 / every)):
                        picture = order(n)
                        if flashes.show(encode(Builtin("static", picture)), n * every, lambda _: None):
                            shown = picture
                        seen.append(shown)
                    self.assertGreater(len(set(seen)), 2)
                    self.assertLessEqual(most_flashes_in_a_second(seen, round(1 / every)), 3)

    def test_color_cycle_and_waves_count_as_light(self):
        smooth, dark = Builtin("smooth", color(0)), Builtin("static", color(0))
        for lighting in (dark, smooth) * 5:
            self.player.show(lighting)
            self.now += .1
        self.assertLessEqual(sum(a != b for a, b in zip(self.sent, self.sent[1:])), 6)

    def test_a_late_picture_the_keyboard_refuses_is_reported(self):
        for value in (0, 255, 0, 255, 0, 255, 0):
            self.player.show(Builtin("static", color(value)))
        self.broken, self.now = True, self.now + 1
        self.run_loop(80)
        self.assertEqual(self.errors, ["The keyboard is gone."])

    def test_flashes_of_different_colors_count_together(self):
        seen = []
        for n in range(24):
            self.player.show(Builtin("static", (((0, 0, 0), (255, 0, 0), (0, 0, 0), (0, 255, 0))[n % 4],) * 4))
            seen.append(tuple(tuple(self.sent[-1][5 + 3 * z:8 + 3 * z]) for z in range(4)))
            self.now += .1
        self.assertGreater(len(set(seen)), 2)
        self.assertLessEqual(most_flashes_in_a_second(seen, 10), 3)

    def test_refused_pictures_do_not_count_as_shown(self):
        seen = [color(0)]

        def look(value):
            try:
                self.player.show(Builtin("static", color(value)))
            except HardwareError:
                pass
            seen.append(((self.reds()[-1], 0, 0),) * 4)
            self.now += .05
        look(0)
        self.broken = True
        look(255)
        self.broken, self.now = False, self.now + 1
        for value in (255, 0) * 6:
            look(value)
        self.assertLessEqual(most_flashes_in_a_second(seen, 20), 3)

    def test_unchanged_frames_are_not_sent(self):
        self.player.play(COUNTER, 2)
        self.run_loop()
        self.assertEqual(self.attempts, 1)

    def test_same_lighting_is_sent_again_on_request(self):
        """After sleep the keyboard may have forgotten it."""
        self.player.show(RED)
        self.player.show(RED)
        self.assertEqual(self.sent, [encode(RED)] * 2)

    def test_pause_holds_and_resume_continues_from_the_same_moment(self):
        self.player.play(COUNTER, 2)
        self.now += 1
        self.run_loop()
        self.player.set_paused(True)
        self.player.set_paused(True)
        self.now += 5
        self.run_loop()
        self.assertEqual(self.reds(), [0, 10])
        self.player.set_paused(False)
        self.player.set_paused(False)
        self.now += 0.5
        self.run_loop()
        self.assertEqual(self.reds(), [0, 10, 15])

    def test_playing_while_paused_shows_only_the_first_frame(self):
        self.player.play(COUNTER, 2, paused=True)
        self.now += 1
        self.run_loop()
        self.assertEqual(self.reds(), [0])
        self.player.set_paused(False)
        self.now += 1
        self.run_loop()
        self.assertEqual(self.reds(), [0, 10])

    def test_builtin_lighting_ends_the_animation(self):
        self.player.play(COUNTER, 2)
        self.player.show(RED)
        self.player.set_paused(True)
        self.player.set_paused(False)
        self.now += 1
        self.run_loop()
        self.assertEqual(self.reds(), [0, 255])

    def test_only_the_newest_animation_runs(self):
        self.player.play(COUNTER, 2)
        self.player.play(Animation("still", "Still", 200, lambda t: color(99)), 2)
        self.now += 1
        self.run_loop()
        self.assertEqual(self.reds(), [0, 99])

    def test_failure_during_an_animation_is_reported_once_then_silent(self):
        self.player.play(COUNTER, 2)
        self.broken = True
        self.now += 1
        self.run_loop(60)
        self.assertEqual(self.errors, ["The keyboard is gone."])
        self.assertEqual(self.attempts, 2)
        self.player.set_paused(True)
        self.player.set_paused(False)
        self.run_loop()
        self.assertEqual(self.attempts, 2)

        self.broken = False
        self.player.play(COUNTER, 2)
        self.now += 1
        self.run_loop()
        self.assertEqual(self.reds(), [0, 0, 10])

    def test_failure_on_request_is_raised_and_keeps_the_current_animation(self):
        self.player.play(COUNTER, 2)
        self.broken = True
        for request in (lambda: self.player.show(RED), lambda: self.player.play(COUNTER, 2)):
            with self.assertRaises(HardwareError):
                request()
        self.assertEqual(self.errors, [])
        self.broken = False
        self.now += 1
        self.run_loop()
        self.assertEqual(self.reds(), [0, 10])

    def live(self, name):
        """An animation that writes down when it starts and stops."""
        return Animation(name, name, 200, lambda t: color(round(t * 10)),
                         lambda: self.calls.append(f"start {name}"), lambda: self.calls.append(f"stop {name}"))

    def test_source_runs_only_while_its_animation_does(self):
        self.calls = []
        self.player.play(self.live("a"), 2)
        self.player.play(self.live("b"), 2)
        self.player.set_paused(True)
        self.player.set_paused(True)
        self.player.set_paused(False)
        self.player.show(RED)
        self.player.show(RED)
        self.player.set_paused(True)
        self.player.set_paused(False)
        self.assertEqual(self.calls, ["start a", "stop a", "start b", "stop b", "start b", "stop b"])

    def test_source_does_not_start_while_paused(self):
        self.calls = []
        self.player.play(self.live("a"), 2, paused=True)
        self.player.show(RED)
        self.assertEqual(self.calls, [])
        self.player.play(self.live("b"), 2, paused=True)
        self.player.set_paused(False)
        self.assertEqual(self.calls, ["start b"])

    def resting(self):
        """An animation at rest from its second picture on, and what wakes it."""
        wakes, times = [], []

        def rest(wake):
            wakes.append(wake)
            return True
        animation = replace(self.live("a"), render=lambda t: times.append(t) or color(0), rest=rest)
        self.calls = []
        self.player.play(animation, 2)
        self.now += 1
        self.run_loop()
        return wakes, times

    def test_an_animation_at_rest_is_drawn_again_only_after_it_wakes(self):
        wakes, times = self.resting()
        self.assertEqual(times, [0, 1])
        self.now += 1
        wakes[0]()
        wakes[0]()
        self.run_loop()
        self.assertEqual((times, self.calls), ([0, 1, 2], ["start a"]))

    def test_source_at_rest_still_stops_and_cannot_wake_afterwards(self):
        for end in (lambda: self.player.set_paused(True), lambda: self.player.show(RED)):
            wakes, times = self.resting()
            end()
            wakes[0]()
            self.run_loop()
            self.assertEqual((times, self.calls), ([0, 1], ["start a", "stop a"]))
            self.player.show(RED)

    def test_source_stops_once_when_the_keyboard_is_lost(self):
        self.calls = []
        self.player.play(self.live("a"), 2)
        self.broken = True
        self.now += 1
        self.run_loop()
        self.broken = False
        self.player.set_paused(True)
        self.player.set_paused(False)
        self.player.show(RED)
        self.assertEqual(self.calls, ["start a", "stop a"])

    def test_source_keeps_running_when_a_new_lighting_is_refused(self):
        self.calls = []
        self.player.play(self.live("a"), 2)
        self.broken = True
        for request in (lambda: self.player.show(RED), lambda: self.player.play(self.live("b"), 2)):
            with self.assertRaises(HardwareError):
                request()
        self.assertEqual(self.calls, ["start a"])


if __name__ == "__main__":
    unittest.main()
