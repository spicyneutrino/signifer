import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from signifer.report import report
from signifer.service.fake import FakeSensors

STATE = {"reading": asdict(FakeSensors().read()) | {"fan_rpm": None}, "cooling": {"supported": False, "available": False},
         "keyboard": False, "profiles": ["balanced"], "charge_limit": None, "refresh_rates": [60, 165],
         "scenes": [{"id": "x", "name": "Jane's desk"}],
         "errors": {"rules": "Jane's desk: failed", "config": "Settings are in /home/jane/.config"}}


class ReportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def write(self, path, text):
        path = self.root / "sys" / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")

    def test_names_the_parts_and_nothing_about_the_owner(self):
        for name, text in (("sys_vendor", "LENOVO"), ("product_version", "Legion 7"), ("product_name", "82XX"),
                           ("product_serial", "SECRET1"), ("product_uuid", "SECRET2")):
            self.write(f"class/dmi/id/{name}", text)
        for port, vendor, product in (("1-1", "048d", "c985"), ("1-2", "046d", "c52b")):
            self.write(f"bus/usb/devices/{port}/idVendor", vendor)
            self.write(f"bus/usb/devices/{port}/idProduct", product)
            self.write(f"bus/usb/devices/{port}/serial", "SECRET3")
        self.write("class/firmware-attributes/lenovo-wmi-other-0/attributes/cpu_temp/current_value", "90")
        with mock.patch("platform.release", return_value="7.3.9-janes-build"):
            text = report(STATE, self.root)
        for line in ("Laptop: LENOVO Legion 7 (82XX)", "Kernel: 7.3.9", "USB lighting parts: 048d:c985",
                     "Firmware limits: cpu_temp", "Keyboard Signifer can light: not found", "Charge limit: not found",
                     "Refresh rates: 60, 165", "Readings missing: fan speed",
                     "Parts with a problem now: config, rules"):
            self.assertIn(line, text.splitlines())
        for private in ("SECRET", "jane", "c52b"):
            self.assertNotIn(private, text.lower() if private == "jane" else text)

    def test_odd_firmware_text_and_no_power_service(self):
        self.write("class/dmi/id/product_name", "")
        (self.root / "sys/class/dmi/id/product_name").write_bytes(b"\xff\xfe")
        text = report(STATE | {"errors": {"power": "gone"}}, self.root)
        self.assertIn("(unknown)", text)
        self.assertIn("\nPower modes: unavailable\n", text)

    def test_empty_system_without_the_service(self):
        text = report(None, self.root)
        self.assertIn("Laptop: unknown unknown (unknown)", text)
        self.assertIn("USB lighting parts: none", text)
        self.assertTrue(text.endswith("Background service: not reachable"))


if __name__ == "__main__":
    unittest.main()
