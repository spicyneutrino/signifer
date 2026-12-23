import tempfile
import unittest
from pathlib import Path

from legion_controls.model import Reading
from legion_controls.service.sensors import Sensors

LAPTOP = {
    "class/hwmon/hwmon3/name": "nvme",
    "class/hwmon/hwmon3/temp1_label": "Package id 0",
    "class/hwmon/hwmon3/temp1_input": "30000",
    "class/hwmon/hwmon7/name": "coretemp",
    "class/hwmon/hwmon7/temp1_label": "Core 0",
    "class/hwmon/hwmon7/temp1_input": "50000",
    "class/hwmon/hwmon7/temp4_label": "Package id 0",
    "class/hwmon/hwmon7/temp4_input": "61500",
    "class/hwmon/hwmon9/name": "acpi_fan",
    "class/hwmon/hwmon9/fan1_input": "2200",
    "class/power_supply/ACAD/type": "Mains",
    "class/power_supply/ACAD/online": "0",
    "class/power_supply/A-mouse/type": "Battery",
    "class/power_supply/A-mouse/scope": "Device",
    "class/power_supply/A-mouse/capacity": "5",
    "class/power_supply/usb/type": "USB",
    "class/power_supply/usb/online": "1",
    "class/power_supply/BAT1/type": "Battery",
    "class/power_supply/BAT1/status": "Discharging",
    "class/power_supply/BAT1/capacity": "50",
    "class/power_supply/BAT1/cycle_count": "341",
    "class/power_supply/BAT1/energy_now": "36000000",
    "class/power_supply/BAT1/energy_full": "72000000",
    "class/power_supply/BAT1/energy_full_design": "80000000",
    "class/power_supply/BAT1/power_now": "18000000",
    "class/power_supply/BAT1/charge_types": "Fast [Standard] Long_Life",
    "bus/pci/devices/0000:00:02.0/vendor": "0x8086",
    "bus/pci/devices/0000:00:02.0/class": "0x030000",
    "bus/pci/devices/0000:00:02.0/power/runtime_status": "active",
    "bus/pci/devices/0000:01:00.0/vendor": "0x10de",
    "bus/pci/devices/0000:01:00.0/class": "0x030000",
    "bus/pci/devices/0000:01:00.0/power/runtime_status": "suspended",
    "bus/pci/devices/0000:01:00.1/vendor": "0x10de",
    "bus/pci/devices/0000:01:00.1/class": "0x040300",
    "bus/pci/devices/0000:01:00.1/power/runtime_status": "active",
    "firmware/acpi/platform_profile": "balanced",
}
BATTERY = "class/power_supply/BAT1/"
GPU = "bus/pci/devices/0000:01:00.0/power/runtime_status"


class SensorsTest(unittest.TestCase):
    def read(self, changes=None, files=LAPTOP) -> Reading:
        with tempfile.TemporaryDirectory() as folder:
            for name, text in {**files, **(changes or {})}.items():
                if text is not None:
                    path = Path(folder, "sys", name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(text if isinstance(text, bytes) else f"{text}\n".encode())
            return Sensors(Path(folder)).read()

    def test_devices_that_change_number_are_found_again(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in LAPTOP.items():
                path = Path(folder, "sys", name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            sensors, chips = Sensors(Path(folder)), Path(folder, "sys/class/hwmon")
            before = sensors.read()
            for old, new in (("hwmon7", "x"), ("hwmon3", "hwmon7"), ("x", "hwmon3")):
                (chips / old).rename(chips / new)
            self.assertEqual(sensors.read(), before)
            (chips / "hwmon3/name").unlink()
            self.assertIsNone(sensors.read().cpu_c)

    def test_reads_laptop_on_battery(self):
        self.assertEqual(self.read(), Reading(
            cpu_c=61.5, fan_rpm=2200, battery_w=18.0, battery_pct=50, battery_wh=36.0, battery_health_pct=90.0,
            battery_cycles=341, battery_minutes=120, charging=False, on_ac=False, gpu_awake=False,
            firmware_profile="balanced"))

    def test_nothing_available(self):
        self.assertEqual(self.read(files={}), Reading())

    def test_garbage_in_every_file(self):
        self.assertEqual(self.read({name: b"\xff\xfe" for name in LAPTOP}), Reading())

    def test_amd_laptop_without_nvidia(self):
        files = {name: text for name, text in LAPTOP.items() if not name.startswith("bus/pci/devices/0000:01")}
        chip = "class/hwmon/hwmon7/"
        reading = self.read({chip + "name": "k10temp", chip + "temp1_label": "Tccd1", chip + "temp4_label": "Tctl",
                             "bus/pci/devices/0000:00:02.0/vendor": "0x1002"}, files)
        self.assertEqual((reading.cpu_c, reading.gpu_awake), (61.5, None))

    def test_battery_with_another_name(self):
        files = {name.replace("BAT1", "CMB0"): text for name, text in LAPTOP.items()}
        self.assertEqual(self.read(files=files), self.read())

    def test_empty_or_missing_values_do_not_hide_others(self):
        for text in ("", None):
            reading = self.read({name: text for name in LAPTOP
                                 if not name.endswith(("/name", "/type", "/vendor", "/class", "_label", "/scope"))
                                 and "capacity" not in name})
            self.assertEqual(reading, Reading(battery_pct=50))

    def test_time_to_full(self):
        reading = self.read({BATTERY + "status": "Charging"})
        self.assertTrue(reading.charging)
        self.assertEqual(reading.battery_minutes, 120)

    def test_no_time_to_full_when_the_charge_limit_prevents_it(self):
        reading = self.read({BATTERY + "status": "Charging",
                             BATTERY + "charge_types": "Fast Standard [Long_Life]"})
        self.assertTrue(reading.charging)
        self.assertIsNone(reading.battery_minutes)

    def test_resting_battery_has_no_time(self):
        for status in ("Not charging", "Full"):
            reading = self.read({BATTERY + "status": status, BATTERY + "power_now": "0"})
            self.assertEqual((reading.charging, reading.battery_minutes, reading.battery_w), (False, None, 0))

    def test_zero_power_while_discharging(self):
        self.assertIsNone(self.read({BATTERY + "power_now": "0"}).battery_minutes)

    def test_gpu_awake_unless_suspended(self):
        self.assertTrue(self.read({GPU: "active"}).gpu_awake)
        self.assertTrue(self.read({GPU: "suspending"}).gpu_awake)


if __name__ == "__main__":
    unittest.main()
