import unittest

from signifer.model import ALERTS, Reading
from signifer.service.alerts import CHARGED, HOT, LOW_BATTERY, Alerts


class AlertsTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.alerts = Alerts(lambda: self.now)

    def see(self, enabled=ALERTS, after=0, **reading):
        self.now += after
        return self.alerts.update(Reading(**reading), enabled)

    def test_low_battery_lasts_until_above_20_percent(self):
        for percent, alert in ((16, None), (15, LOW_BATTERY), (20, LOW_BATTERY), (21, None), (16, None)):
            with self.subTest(percent):
                self.assertEqual(self.see(battery_pct=percent, on_ac=False), alert)

    def test_plugging_in_ends_low_battery(self):
        self.see(battery_pct=9, on_ac=False)
        self.assertIsNone(self.see(battery_pct=9, on_ac=True))

    def test_low_battery_ignores_missing_readings(self):
        self.assertIsNone(self.see(battery_pct=9))
        self.assertIsNone(self.see(on_ac=False))
        self.see(battery_pct=9, on_ac=False)
        self.assertEqual(self.see(), LOW_BATTERY)
        self.assertEqual(self.see(on_ac=False), LOW_BATTERY)

    def test_hot_needs_ten_seconds_and_lasts_until_below_85(self):
        for after, cpu, alert in ((0, 95, None), (9, 99, None), (1, 95, HOT), (5, 85, HOT), (5, 84.9, None),
                                  (5, 96, None), (10, 96, HOT)):
            with self.subTest(after=after, cpu=cpu):
                self.assertEqual(self.see(after=after, cpu_c=cpu), alert)

    def test_short_dip_or_missing_temperature_starts_the_ten_seconds_again(self):
        for gap in (94, None):
            with self.subTest(gap):
                self.see(cpu_c=96)
                self.see(after=5, cpu_c=gap)
                self.assertIsNone(self.see(after=5, cpu_c=96))
                self.see(cpu_c=50)

    def test_missing_temperature_does_not_end_hot(self):
        self.see(cpu_c=96)
        self.see(after=10, cpu_c=96)
        self.assertEqual(self.see(after=60), HOT)

    def test_charged_shows_for_ten_seconds(self):
        self.see(charging=True, on_ac=True)
        self.assertEqual(self.see(charging=False, on_ac=True), CHARGED)
        self.assertEqual(self.see(after=9, charging=False, on_ac=True), CHARGED)
        self.assertIsNone(self.see(after=1, charging=False, on_ac=True))

    def test_charged_needs_a_change_while_plugged_in(self):
        self.assertIsNone(self.see(charging=False, on_ac=True))  # already full at startup
        self.see(charging=True, on_ac=True)
        self.assertIsNone(self.see(charging=False, on_ac=False))  # unplugged
        self.see(charging=True, on_ac=True)
        self.see(charging=True, on_ac=False)  # the battery's reading is late
        self.assertIsNone(self.see(charging=False, on_ac=True))  # plugged in again, above the limit

    def test_unplugging_ends_charged(self):
        self.see(charging=True, on_ac=True)
        self.assertEqual(self.see(charging=False, on_ac=True), CHARGED)  # the charger's reading was late
        self.assertIsNone(self.see(after=1, on_ac=False))
        self.assertIsNone(self.see(charging=False, on_ac=True))

    def test_charged_waits_out_missing_readings(self):
        self.see(charging=True, on_ac=True)
        self.assertIsNone(self.see(on_ac=True))
        self.assertIsNone(self.see(charging=False))
        self.assertEqual(self.see(charging=False, on_ac=True), CHARGED)

    def test_strongest_alert_wins(self):
        self.see(cpu_c=96, charging=True, on_ac=True)
        self.assertEqual(self.see(after=10, cpu_c=96, charging=False, on_ac=True), HOT)
        self.assertEqual(self.see(cpu_c=96, battery_pct=10, on_ac=False), LOW_BATTERY)
        self.assertEqual(self.see(cpu_c=96, battery_pct=10, on_ac=True), HOT)
        self.see(cpu_c=96, charging=True, on_ac=True)
        self.assertEqual(self.see(cpu_c=60, charging=False, on_ac=True), CHARGED)

    def test_disabled_alert_stops_and_does_not_return_from_old_readings(self):
        low = {"battery_pct": 15, "on_ac": False}
        self.see(**low)
        self.assertIsNone(self.see(enabled=("hot",), **low))
        self.see(cpu_c=96, charging=True, on_ac=True)
        self.see(enabled=())
        self.assertIsNone(self.see(after=3600, cpu_c=96, charging=False, on_ac=True))


if __name__ == "__main__":
    unittest.main()
