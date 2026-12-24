import unittest
from unittest import mock

from gi.repository import GLib

from signifer.model import Reading
from signifer.service.cooling import Cooling
from signifer.service.power import HOT, WARM

TUNED = {"power-saver": "powersave", "balanced": "balanced", "performance": "throughput-performance"}
MODES = {name: mode for mode, name in TUNED.items()}
FIRMWARE = {"powersave": "low-power", "balanced": "balanced", "throughput-performance": "performance",
            WARM: "performance", HOT: "balanced"}


class Laptop:
    """TuneD, PPD, the firmware and the temperature, one simulated second at a time.

    As on the real one, PPD names a new mode at once, and TuneD puts it in place `delay` seconds later."""

    def __init__(self, tuned=TUNED["performance"], remembered=None, enabled=True, temperature=60):
        self.now, self.delay, self.fails, self.max_queue = 0, 1, False, 0
        self.queue = []  # [profile, seconds left, done]
        self.tuned, self.profile, self.cooling_available = tuned, MODES.get(tuned), True
        self.firmware = FIRMWARE[tuned]
        self.ready, self.holds, self.lasting_profile = True, False, None
        self.heat = lambda laptop: temperature
        self.history, self.requests = [], []  # (time, tuned)
        self.saved, self.announced = remembered, 0
        self.cooling = self.new_service(enabled)

    def new_service(self, enabled=True):
        self.queue = [[name, left, lambda error: None] for name, left, _done in self.queue]
        self.cooling = Cooling(self, self, self.announce, self.save, lambda: self.now)
        self.cooling.start(self.saved)
        self.cooling.set_enabled(enabled)
        return self.cooling

    def save(self, base):
        self.saved = base
        return True
    def announce(self): self.announced += 1

    def read(self):
        return Reading(cpu_c=self.heat(self), firmware_profile=self.firmware)

    # The Power interface

    def set_tuned(self, name, done):
        self.request(name, done)

    def set_profile(self, mode, done):
        selected = self.queue[-1][0] if self.queue else self.tuned
        if selected == TUNED[mode] and self.queue:  # PPD skips it, and Power waits for TuneD
            waiting = self.queue[-1][2]
            self.queue[-1][2] = lambda error: (waiting(error), done(error))
        elif self.request(TUNED[mode], done):
            self.name_mode(mode)

    def request(self, name, done):
        self.requests.append((self.now, name))
        self.max_queue = max(self.max_queue, 1 + len(self.queue))
        if self.fails:
            done("no")
            return False
        self.queue.append([name, self.delay, done])
        return True

    def name_mode(self, mode):
        self.profile = mode
        self.cooling.power_changed()

    # What the user and time do

    def pick(self, mode):
        """GNOME's menu, or Fn+Q when tuned-ppd notices it."""
        self.queue.append([TUNED[mode], self.delay, lambda error: None])
        self.name_mode(mode)

    def run(self, seconds):
        for _ in range(int(seconds)):
            self.now += 1
            if self.queue:
                self.queue[0][1] -= 1
                if self.queue[0][1] <= 0:
                    name, _left, done = self.queue.pop(0)
                    self.tuned, self.firmware = name, FIRMWARE[name]
                    self.history.append((self.now, name))
                    self.cooling.power_changed()
                    if not self.queue:
                        self.profile = MODES.get(name)
                        self.cooling.power_changed()
                    done(None)
            if self.now % 5 == 0:
                self.cooling.tick()

    @property
    def names(self): return [name for _time, name in self.history]


def measured(laptop):
    """Light use: Performance keeps heating up, and both cooling profiles stay cool."""
    return 59 if laptop.tuned in (WARM, HOT) else 88


class CoolingTest(unittest.TestCase):
    def laptop(self, *args, **kwargs):
        laptop = Laptop(*args, **kwargs)
        self.addCleanup(lambda: (setattr(laptop, "tuned", "balanced"), laptop.cooling.set_enabled(False)))
        return laptop

    def at(self, level):
        """A laptop in Performance, cooled to this level."""
        laptop = self.laptop(temperature={None: 60, WARM: 88, HOT: 95}[level])
        laptop.run(40)
        self.assertEqual(laptop.tuned, level or TUNED["performance"])
        laptop.heat = lambda _: 80
        return laptop

    # Levels

    def test_a_mode_chosen_before_the_first_answer_of_the_power_service_stays(self):
        laptop, asked = Laptop("balanced"), []
        laptop.ready, laptop.profile = False, None
        laptop.set_profile = lambda mode, done: asked.append((mode, done))
        cooling = laptop.new_service()
        cooling.choose("performance", lambda error: self.assertIsNone(error))
        laptop.ready = True
        laptop.name_mode("balanced")  # what it was before
        laptop.tuned = TUNED["performance"]
        laptop.name_mode("performance")
        asked[0][1](None)
        self.assertEqual([mode for mode, _ in asked], ["performance"])
        self.assertEqual(cooling.base, "performance")

    def test_warm_needs_20_seconds(self):
        laptop = self.laptop(temperature=85)
        laptop.run(20)
        self.assertEqual(laptop.requests, [])
        laptop.run(10)
        self.assertEqual(laptop.tuned, WARM)
        self.assertEqual((laptop.cooling.state()["level"], laptop.cooling.base, laptop.saved),
                         ("warm", "performance", "performance"))

    def test_a_short_spike_does_nothing(self):
        laptop = self.laptop()
        laptop.heat = lambda l: 97 if l.now % 60 < 10 else 75
        laptop.run(3600)
        self.assertEqual(laptop.requests, [])

    def test_hot_steps_back_through_warm_in_performance(self):
        laptop = self.at(HOT)
        laptop.heat = lambda _: 60
        laptop.run(600)
        self.assertEqual(laptop.names, [WARM, HOT, WARM, TUNED["performance"]])
        self.assertIsNone(laptop.saved)
        self.assertEqual(laptop.cooling.base, "performance")

    def test_a_burst_of_heat_that_warm_can_handle_never_reaches_hot(self):
        laptop = self.laptop()
        laptop.heat = lambda l: 97 if l.tuned != WARM else 70
        laptop.run(60)
        self.assertEqual(laptop.names, [WARM])

    def test_balanced_uses_only_hot(self):
        laptop = self.laptop("balanced", temperature=90)
        laptop.run(300)
        self.assertEqual(laptop.requests, [])
        laptop.heat = lambda _: 93
        laptop.run(30)
        laptop.heat = lambda _: 60
        laptop.run(300)
        self.assertEqual(laptop.names, [HOT, "balanced"])

    def test_never_cools_power_saver_when_off_or_without_profiles(self):
        saver, off, missing = self.laptop("powersave"), self.laptop(enabled=False), self.laptop()
        missing.cooling_available = False
        for laptop in (saver, off, missing):
            laptop.heat = lambda _: 98
            laptop.run(600)
            self.assertEqual(laptop.requests, [])

    def test_no_flapping_over_three_hours(self):
        laptop = self.laptop()
        laptop.heat = measured
        laptop.run(3 * 3600)
        entered = [time for time, name in laptop.history if name == WARM]
        waits = [round((left - time) / 60) for (time, name), (left, _) in zip(laptop.history, laptop.history[1:])
                 if name == WARM]
        self.assertEqual(waits, [2, 4, 8, 16, 32, 32, 32, 32])
        self.assertLessEqual(len(entered), 9)
        self.assertEqual(laptop.max_queue, 1)

    def test_waits_are_short_again_after_30_cool_minutes(self):
        laptop = self.laptop()
        laptop.heat = measured
        laptop.run(20 * 60)
        laptop.heat = lambda _: 60
        laptop.run(60 * 60)
        self.assertEqual(laptop.tuned, TUNED["performance"])
        laptop.heat = measured
        laptop.run(160)
        self.assertEqual(laptop.names[-2:], [WARM, TUNED["performance"]])

    # The user's choice wins

    def assert_paused(self, laptop, mode):
        """The mode is in place and stays for 10 minutes of heat, then cooling works again."""
        self.assertEqual((laptop.tuned, laptop.cooling.base), (TUNED[mode], mode))
        self.assertIsNone(laptop.saved)
        self.assertTrue(laptop.cooling.state()["paused"])
        count = len(laptop.history)
        laptop.heat = lambda _: 95
        laptop.run(490)
        self.assertEqual(len(laptop.history), count)
        laptop.run(190)
        self.assertFalse(laptop.cooling.state()["paused"])
        self.assertEqual(laptop.tuned, HOT if mode != "power-saver" else "powersave")

    def test_mode_picked_elsewhere(self):
        for level in (None, WARM, HOT):
            for mode in TUNED:
                if (level, mode) == (None, "performance"):
                    continue  # not a change
                for delay in (1, 40):
                    with self.subTest(level=level, mode=mode, delay=delay):
                        laptop = self.at(level)
                        laptop.delay = delay
                        laptop.pick(mode)
                        laptop.run(delay + 1)
                        laptop.delay = 1
                        laptop.run(40)
                        self.assertNotIn(TUNED["performance"] if mode != "performance" else None, laptop.names)
                        self.assert_paused(laptop, mode)

    def test_fn_q_seen_only_in_the_firmware(self):
        for level, firmware, mode in ((None, "low-power", "power-saver"), (None, "balanced", "balanced"),
                                      (WARM, "low-power", "power-saver"), (WARM, "balanced", "balanced"),
                                      (HOT, "low-power", "power-saver"), (HOT, "performance", "performance")):
            with self.subTest(level=level, mode=mode):
                laptop = self.at(level)
                laptop.firmware = firmware
                laptop.run(20)
                self.assert_paused(laptop, mode)

    def test_slow_switch_is_not_mistaken_for_fn_q(self):
        laptop = self.at(None)
        laptop.delay = 19 * 60
        laptop.pick("power-saver")
        laptop.run(20 * 60)
        self.assertEqual(laptop.requests, [])
        self.assertEqual(laptop.cooling.base, "power-saver")

    def test_unknown_firmware_mode_is_left_alone(self):
        laptop = self.laptop(temperature=97)
        laptop.firmware = "custom"
        laptop.run(600)
        self.assertEqual(laptop.requests, [])

    def test_choosing_in_the_app_ends_cooling_without_a_pause(self):
        laptop, results = self.at(WARM), []
        laptop.cooling.choose("balanced", results.append)
        self.assertEqual(laptop.saved, "balanced")
        laptop.run(5)
        self.assertEqual((results, laptop.tuned, laptop.saved), ([None], "balanced", None))
        self.assertFalse(laptop.cooling.state()["paused"])

    def test_choosing_while_a_switch_is_pending(self):
        laptop, first, second = self.laptop(temperature=88), [], []
        laptop.delay = 19 * 60
        laptop.run(60)
        self.assertEqual(laptop.requests, [(25, WARM)])
        self.assertIn("still changing", laptop.cooling.state()["problem"])
        laptop.cooling.choose("balanced", first.append)
        laptop.cooling.choose("power-saver", second.append)
        self.assertEqual((first, second, laptop.saved), ([None], [], "power-saver"))
        laptop.run(19 * 60)
        laptop.delay = 1
        laptop.run(20 * 60)
        self.assertEqual((second, laptop.names, laptop.max_queue), ([None], [WARM, "powersave"], 1))
        self.assertIsNone(laptop.cooling.state()["problem"])
        self.assertIsNone(laptop.saved)

    def test_the_window_gets_an_answer_before_a_slow_switch_ends(self):
        laptop, results = self.at(None), []
        laptop.delay = 60
        with mock.patch("signifer.service.cooling.SLOW_S", 0):
            laptop.cooling.choose("balanced", results.append)
            while not results:
                GLib.MainContext.default().iteration(True)
        laptop.run(120)
        self.assertEqual((len(results), laptop.tuned), (1, "balanced"))
        self.assertIn("still changing", results[0])

    def test_a_mode_held_for_a_while_does_not_pause_cooling(self):
        laptop = self.at(None)
        laptop.holds, laptop.lasting_profile = True, "performance"  # GNOME's low battery saver
        laptop.pick("power-saver")
        laptop.run(20)
        self.assertFalse(laptop.cooling.state()["paused"])
        laptop.holds, laptop.lasting_profile = False, None
        laptop.pick("performance")
        laptop.run(20)
        self.assertEqual((laptop.cooling.state()["paused"], laptop.cooling.base), (False, "performance"))
        laptop.pick("balanced")  # with Fn+Q
        laptop.run(20)
        self.assertTrue(laptop.cooling.state()["paused"])

    def test_mode_from_before_a_hold_pauses_cooling_when_picked_later(self):
        laptop = self.at(None)
        laptop.holds, laptop.lasting_profile = True, "performance"
        laptop.pick("power-saver")
        laptop.run(20)
        laptop.holds, laptop.lasting_profile = False, None
        laptop.pick("balanced")  # with Fn+Q, which ends the hold
        laptop.run(700)
        self.assertFalse(laptop.cooling.state()["paused"])
        laptop.pick("performance")
        laptop.run(20)
        self.assertTrue(laptop.cooling.state()["paused"])

    def test_picking_elsewhere_while_a_switch_is_pending(self):
        laptop = self.laptop(temperature=88)
        laptop.delay = 10
        laptop.run(27)
        laptop.queue.insert(0, ["balanced", 2, lambda error: None])  # GNOME's request got there first
        laptop.name_mode("balanced")
        laptop.run(40)
        self.assertEqual(laptop.names, ["balanced", WARM, "balanced"])
        self.assertTrue(laptop.cooling.state()["paused"])

    def test_picking_elsewhere_right_after_choosing_in_the_app(self):
        for chosen, picked in (("balanced", "power-saver"), ("power-saver", "balanced")):
            with self.subTest(chosen=chosen):
                laptop = self.at(None)
                laptop.delay = 40
                laptop.cooling.choose(chosen, lambda error: None)
                laptop.pick(picked)
                laptop.run(300)
                self.assertEqual(laptop.names, [TUNED[chosen], TUNED[picked]])

    # Undoing cooling

    def test_crash_recovery(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                laptop = self.at(HOT)
                self.assertEqual(laptop.saved, "performance")
                old = laptop.cooling
                laptop.new_service(enabled)
                old._power = self.laptop("balanced")
                old.set_enabled(False)
                laptop.run(5)
                self.assertEqual((laptop.tuned, laptop.saved), (TUNED["performance"], None))

    def test_leftover_cooling_without_a_remembered_mode(self):
        laptop = self.laptop(HOT, enabled=False)
        laptop.run(5)
        self.assertEqual((laptop.tuned, laptop.saved), ("balanced", None))

    def test_starting_before_the_profile_is_known(self):
        laptop = self.laptop(HOT, remembered="performance", enabled=False)
        laptop.queue.clear()
        laptop.requests.clear()
        laptop.tuned, laptop.saved = None, "performance"
        laptop.new_service(False)
        self.assertEqual((laptop.requests, laptop.saved), ([], "performance"))
        laptop.tuned = HOT
        laptop.cooling.power_changed()
        laptop.run(5)
        self.assertEqual((laptop.tuned, laptop.saved), (TUNED["performance"], None))

    def test_charger_pulled_while_hot(self):
        laptop = self.at(HOT)
        laptop.cooling.power_source_changed()
        laptop.run(60)
        self.assertEqual(laptop.names, [WARM, HOT, TUNED["performance"]])
        self.assertFalse(laptop.cooling.state()["paused"])
        laptop.heat = lambda _: 95
        laptop.run(40)
        self.assertEqual(laptop.names[3:], [WARM, HOT])

    def test_release_waits_for_a_pending_switch(self):
        laptop, results = self.laptop(temperature=88), []
        laptop.delay = 4
        laptop.run(26)
        laptop.cooling.release(results.append)
        laptop.run(3)
        self.assertEqual(results, [])
        laptop.run(8)
        self.assertEqual((results, laptop.names, laptop.max_queue), ([None], [WARM, TUNED["performance"]], 1))

    def test_turning_it_off_restores_the_mode(self):
        laptop = self.at(WARM)
        laptop.cooling.set_enabled(False)
        laptop.run(5)
        self.assertEqual((laptop.tuned, laptop.cooling._timer), (TUNED["performance"], 0))

    def test_missing_sensor(self):
        laptop = self.at(WARM)
        laptop.heat = lambda _: None
        laptop.run(600)
        self.assertEqual(laptop.names, [WARM, TUNED["performance"]])
        self.assertIn("temperature", laptop.cooling.state()["problem"])
        laptop.heat = lambda _: 60
        laptop.run(5)
        self.assertIsNone(laptop.cooling.state()["problem"])

    # Failures

    def test_failed_cooling_is_not_retried_every_sample(self):
        laptop = self.laptop(temperature=88)
        laptop.fails = True
        laptop.run(300)
        self.assertIn(len(laptop.requests), range(2, 6))
        self.assertTrue(laptop.cooling.state()["problem"])
        self.assertIsNone(laptop.saved)
        self.assertEqual(laptop.cooling.base, "performance")

    def test_failed_restore_is_reported_and_tried_again(self):
        laptop, results = self.at(WARM), []
        laptop.requests.clear()
        laptop.fails = True
        laptop.cooling.set_enabled(False)
        laptop.cooling.release(results.append)
        laptop.run(170)
        self.assertEqual(results, ["no"])
        self.assertIn(len(laptop.requests), range(2, 5))
        self.assertIn("could not be restored", laptop.cooling.state()["problem"])
        self.assertEqual((laptop.saved, laptop.cooling.base), ("performance", "performance"))
        laptop.fails = False
        laptop.run(70)
        self.assertEqual((laptop.tuned, laptop.saved), (TUNED["performance"], None))
        self.assertIsNone(laptop.cooling.state()["problem"])

    def test_mode_picked_elsewhere_after_a_failed_restore(self):
        laptop = self.at(WARM)
        laptop.fails = True
        laptop.cooling.set_enabled(False)
        laptop.pick("balanced")
        laptop.run(5)
        self.assertEqual((laptop.tuned, laptop.saved), ("balanced", None))
        self.assertIsNone(laptop.cooling.state()["problem"])

    def test_replaced_switch_leaves_the_newer_mode(self):
        for level, start in ((None, lambda laptop: laptop.cooling.choose("balanced", lambda error: None)),
                             (WARM, lambda laptop: laptop.cooling.set_enabled(False))):
            with self.subTest(level=level):
                laptop = self.at(level)
                laptop.delay = 5
                start(laptop)
                laptop.pick("power-saver")
                laptop.queue.pop(0)[2]("replaced")  # TuneD only does the last one
                laptop.requests.clear()
                laptop.run(200)
                self.assertEqual((laptop.tuned, laptop.requests, laptop.saved), ("powersave", [], None))
                self.assertIsNone(laptop.cooling.state()["problem"])

    def test_release_without_tuned_is_not_a_success(self):
        laptop, results = self.at(WARM), []
        laptop.tuned = laptop.profile = None
        laptop.cooling.power_changed()
        laptop.cooling.release(results.append)
        self.assertIn("could not be restored", results[0])
        self.assertEqual(laptop.saved, "performance")

    def test_failed_choice(self):
        for level in (None, WARM):
            with self.subTest(level=level):
                laptop, results = self.at(level), []
                laptop.fails = True
                laptop.cooling.choose("balanced", results.append)
                self.assertEqual(results, ["no"])
                laptop.fails = False
                laptop.run(70)
                self.assertEqual(laptop.tuned, "balanced" if level else TUNED["performance"])

    def test_nothing_is_announced_while_nothing_changes(self):
        laptop = self.laptop()
        laptop.run(5)
        before = laptop.announced
        laptop.run(600)
        self.assertEqual(laptop.announced, before)


if __name__ == "__main__":
    unittest.main()
