import unittest
from unittest import mock

from legion_controls.model import Reading
from legion_controls.service import history
from legion_controls.service.history import History

HOUR = 3600
WALL = 1_798_000_000  # Unix time when the fake laptop starts


class FakePower:
    answers = {"charge": [[WALL, 50.0]], "rate": [[WALL, 9.5]]}

    def get_history(self, kind, done): done(self.answers[kind])


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.awake, self.asleep = 1000.0, 0.0
        self.reading = Reading(cpu_c=50.0, battery_wh=40.0, battery_pct=50, on_ac=False, charging=False)
        self.timers, self.saved = [], []  # timers are (due, seconds, callback)
        patcher = mock.patch.object(history.GLib, "timeout_add_seconds", self.add_timer)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.history = self.make()
        self.history.start()

    def make(self, sleeps=()):
        return History(self, FakePower(), sleeps, self.saved.append, lambda: WALL + self.awake + self.asleep,
                       lambda: self.awake, lambda: self.awake + self.asleep)

    def read(self): return self.reading

    def set(self, **values):
        self.reading = Reading(**vars(self.reading) | values)

    def add_timer(self, seconds, callback):
        self.timers.append((self.awake + seconds, seconds, callback))

    def pass_time(self, seconds):
        """Stay awake; timers run when they are due."""
        end = self.awake + seconds
        while self.timers and min(timer[0] for timer in self.timers) <= end:
            timer = min(self.timers, key=lambda timer: timer[0])
            self.timers.remove(timer)
            self.awake = timer[0]
            if timer[2]():
                self.add_timer(*timer[1:])
        self.awake = end

    def sleep(self, seconds, **values):
        self.asleep += seconds
        self.set(**values)

    def report(self):
        answers = []
        self.history.report(answers.append)
        return answers[0]

    def test_sleep_is_reported_once_with_a_settled_reading(self):
        self.pass_time(30)
        self.history.sample()  # sleep begins
        began = WALL + self.awake + self.asleep
        self.sleep(8 * HOUR)  # still the old energy
        self.history.sample()
        self.pass_time(1)
        self.set(battery_wh=36.0, battery_pct=45)
        self.pass_time(2)
        self.history.sample()  # the server's call
        self.pass_time(300)
        self.assertEqual(self.saved, [({"start": began, "end": began + 8 * HOUR, "asleep_s": 8 * HOUR,
                                        "lost_pct": 5.0, "watts": 0.5},)])
        self.assertEqual(self.report()["sleeps"], list(self.saved[0]))

    def test_every_order_of_the_calls_gives_one_report(self):
        for before, after in ((True, (0, 3)), (True, (3,)), (False, (0, 3)), (False, (3,)), (False, ()),
                              (True, (0, 1, 3, 4))):
            for since_sample in (0, 58, 59):  # the minute timer is due at 60
                with self.subTest(before=before, after=after, since_sample=since_sample):
                    self.setUp()
                    self.pass_time(since_sample)
                    if before:
                        self.history.sample()
                    self.sleep(2 * HOUR, battery_wh=39.0)
                    for wait in after:
                        self.pass_time(wait)
                        self.history.sample()
                    self.pass_time(200)
                    self.assertEqual([len(sleeps) for sleeps in self.saved], [1])
                    self.assertEqual((self.saved[0][0]["watts"], self.saved[0][0]["asleep_s"]), (.5, 2 * HOUR))

    def test_sleeping_again_before_the_reading_settles(self):
        self.sleep(HOUR)
        self.history.sample()
        self.pass_time(1)
        self.sleep(HOUR)
        self.pass_time(2)
        self.set(battery_wh=39.0)
        self.pass_time(100)
        self.assertEqual([(s["asleep_s"], s["watts"]) for sleeps in self.saved for s in sleeps], [(2 * HOUR, .5)])

    def test_no_report_for_a_short_or_cancelled_sleep(self):
        for seconds in (0, 9 * 60):
            self.history.sample()
            self.sleep(seconds, battery_wh=self.reading.battery_wh - 1)
            self.history.sample()
            self.pass_time(100)
        self.assertEqual(self.saved, [])
        self.sleep(10 * 60, battery_wh=37.0)  # and the short ones did not add to the next
        self.pass_time(100)
        self.assertEqual((self.saved[0][0]["asleep_s"], self.saved[0][0]["watts"]), (600, 6.0))

    def test_no_report_with_the_charger(self):
        on, off = {"on_ac": True}, {"on_ac": False}
        for before, after in ((on, on), (on, off), (off, on), ({"on_ac": None}, off), (off, {"charging": True}),
                              (off, {"battery_wh": 41.0})):
            with self.subTest(before=before, after=after):
                self.setUp()
                self.set(**before)
                self.history.sample()
                self.sleep(HOUR, **{"battery_wh": 39.0} | after)
                self.pass_time(100)
                self.assertEqual(self.saved, [])

    def test_no_report_without_battery_values(self):
        for before, after in (({"battery_wh": None}, {"battery_wh": 39.0}), ({}, {"battery_wh": None}),
                              ({"battery_pct": None}, {}), ({"battery_pct": 0, "battery_wh": 0.0}, {})):
            with self.subTest(before=before, after=after):
                self.setUp()
                self.set(**before)
                self.history.sample()
                self.sleep(HOUR, **after)
                self.pass_time(100)
                self.assertEqual(self.saved, [])

    def test_a_tiny_gain_counts_as_nothing_lost(self):
        self.sleep(HOUR, battery_wh=40.05)
        self.pass_time(100)
        self.assertEqual((self.saved[0][0]["lost_pct"], self.saved[0][0]["watts"]), (0, 0))

    def test_only_the_newest_sleeps_are_kept(self):
        self.history = self.make(tuple({"start": n} for n in range(14)))
        self.history.sample()
        self.sleep(HOUR, battery_wh=39.0)
        self.history.sample()
        self.pass_time(10)
        self.assertEqual([sleep["start"] for sleep in self.saved[-1]][:13], list(range(1, 14)))
        self.assertEqual(len(self.saved[-1]), 14)

    def test_report_has_a_day_of_temperature(self):
        self.set(cpu_c=None)
        self.pass_time(60)
        self.set(cpu_c=61.5)
        self.pass_time(60)
        self.assertEqual(self.report(), {"battery": [[WALL, 50.0], [WALL + 1120, 50]], "power": [[WALL, 9.5]], "sleeps": [],
                                         "recent": None,
                                         "temperature": [[WALL + 1000, 50.0], [WALL + 1120, 61.5]]})
        self.sleep(23.99 * HOUR)
        self.assertEqual(len(self.report()["temperature"]), 1)
        self.pass_time(30 * HOUR)
        self.assertEqual(len(self.report()["temperature"]), 1440)

    def use(self, minutes, watts, **values):
        for _ in range(minutes):
            self.set(battery_wh=self.reading.battery_wh - watts / 60, **values)
            self.pass_time(60)

    def test_recent_power_is_an_average_of_ten_minutes(self):
        self.use(20, 40)
        self.use(5, 10)
        self.use(5, 30)
        self.assertEqual(self.report()["recent"], {"charging": False, "watts": 20.0, "minutes": 10})

    def test_recent_power_needs_three_minutes(self):
        self.assertIsNone(self.report()["recent"])  # one sample
        self.use(2, 12)
        self.assertIsNone(self.report()["recent"])
        self.use(1, 12)
        self.assertEqual(self.report()["recent"], {"charging": False, "watts": 12.0, "minutes": 3})

    def test_recent_power_allows_for_inexact_timers(self):
        for interval in (59.9, 60.1):
            with self.subTest(interval=interval):
                self.setUp()
                self.timers.clear()
                minutes = []
                for _ in range(12):
                    self.awake += interval
                    self.set(battery_wh=self.reading.battery_wh - .2)
                    self.history.sample()
                    minutes.append((self.report()["recent"] or {}).get("minutes"))
                self.assertEqual(minutes, [None, None, 3, 4, 5, 6, 7, 8, 9, 10, 10, 10])

    def test_recent_power_starts_again_with_the_charger(self):
        self.use(10, 12)
        self.use(3, -50, on_ac=True, charging=True)
        self.assertIsNone(self.report()["recent"])
        self.use(1, -50)
        self.assertEqual(self.report()["recent"], {"charging": True, "watts": 50.0, "minutes": 3})
        self.use(5, 0, charging=False)  # the charge limit is reached
        self.assertIsNone(self.report()["recent"])
        self.use(3, 12, on_ac=False)
        self.assertIsNone(self.report()["recent"])
        self.use(1, 12)
        self.assertEqual(self.report()["recent"], {"charging": False, "watts": 12.0, "minutes": 3})

    def test_recent_power_leaves_out_a_sleep(self):
        self.use(10, 12)
        self.sleep(60, battery_wh=30.0)  # even a short one
        self.pass_time(60)
        self.assertIsNone(self.report()["recent"])
        self.pass_time(60)
        self.use(3, 12)
        self.assertEqual(self.report()["recent"], {"charging": False, "watts": 12.0, "minutes": 3})

    def test_no_recent_power_without_usable_values(self):
        for values in ({"battery_wh": None}, {"charging": None}, {"on_ac": None}, {"charging": None, "on_ac": None},
                       {"on_ac": True}, {}):  # {} is 0 W: the energy never changes
            with self.subTest(values=values):
                self.setUp()
                self.set(**values)
                self.pass_time(600)
                self.assertIsNone(self.report()["recent"])
        self.use(5, -5)  # gains energy, though it says it is on battery
        self.assertIsNone(self.report()["recent"])
        self.use(5, 12)
        self.set(battery_wh=None)
        self.pass_time(60)
        self.assertIsNone(self.report()["recent"])


if __name__ == "__main__":
    unittest.main()
