import errno
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from signifer.model import Builtin, HardwareError
from signifer.service.keyboard import Keyboard, encode

COLORS = ((1, 2, 3), (4, 5, 6), (7, 8, 9), (10, 11, 12))
PACKAGING = Path(__file__).parent.parent / "packaging"
RULES = PACKAGING / "70-signifer.rules", PACKAGING / "typing/93-signifer-private-keyboard.rules"
LIGHTING_DESCRIPTOR = bytes.fromhex("0689ff09cca101")


class EncodeTest(unittest.TestCase):
    def test_exact_message_for_each_effect(self):
        rgb = "0102030405060708090a0b0c"
        for effect, start in {
            "static": "cc16010301" + rgb,
            "breath": "cc16030301" + rgb,
            "smooth": "cc16060301",
            "wave-right": "cc16040301" + "00" * 13 + "01",
            "wave-left": "cc16040301" + "00" * 14 + "01",
        }.items():
            with self.subTest(effect):
                self.assertEqual(encode(Builtin(effect, COLORS, speed=3, brightness=1)).hex(),
                                 start.ljust(66, "0"))

    def test_below_the_lowest_level_the_colors_get_darker(self):
        lighting = Builtin("static", ((255, 100, 0),) * 4, brightness=.1)
        self.assertEqual(encode(lighting).hex(), ("cc16010101" + "1a0a00" * 4).ljust(66, "0"))
        self.assertEqual(encode(Builtin("static", COLORS, brightness=2))[4], 2)
        for wrong in (0, .2, 3, True, "1", None):
            with self.assertRaises(ValueError):
                Builtin("static", COLORS, brightness=wrong)


class KeyboardTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "dev").mkdir()
        self.sent = []  # (device name, request, message)
        self.failures = []  # errno for each coming ioctl, before they succeed
        patch = mock.patch("signifer.service.keyboard.fcntl.ioctl", self.ioctl)
        patch.start()
        self.addCleanup(patch.stop)
        self.keyboard = Keyboard(self.root)
        self.addCleanup(self.keyboard._close)

    def ioctl(self, fd, request, message):
        if self.failures:
            code = self.failures.pop(0)
            raise OSError(code, os.strerror(code))
        self.sent.append((os.path.basename(os.readlink(f"/proc/self/fd/{fd}")), request, message))

    def add(self, name, hid_id="0003:0000048D:0000C994", descriptor=LIGHTING_DESCRIPTOR):
        device = self.root / "sys/class/hidraw" / name / "device"
        device.mkdir(parents=True)
        (device / "uevent").write_text(f"DRIVER=hid-generic\nHID_ID={hid_id}\n")
        (device / "report_descriptor").write_bytes(descriptor)
        (self.root / "dev" / name).touch(0o200)  # setup-typing.sh --private allows only writing

    def remove(self, name):
        (self.root / "sys/class/hidraw" / name / "device/uevent").unlink()
        (self.root / "sys/class/hidraw" / name / "device/report_descriptor").unlink()
        (self.root / "sys/class/hidraw" / name / "device").rmdir()
        (self.root / "sys/class/hidraw" / name).rmdir()
        (self.root / "dev" / name).unlink()

    def test_only_the_lighting_interface_is_written(self):
        self.add("hidraw0", hid_id="0003:0000046D:0000C52B")
        self.add("hidraw1", descriptor=b"\x05\x01\x09\x06")
        self.add("hidraw2")
        self.keyboard.send(bytes(33))
        self.assertEqual(self.sent, [("hidraw2", 0xC0214806, bytes(33))])

    def test_every_known_keyboard_gets_the_same_message(self):
        for product in "c955 c963 c965 c973 c975 c983 c984 c985 c993 c994 c995".split():
            with self.subTest(product):
                self.add("hidraw3", hid_id=f"0003:0000048D:0000{product.upper()}")
                self.assertTrue(Keyboard(self.root).found())
                self.keyboard.send(bytes(33))
                self.assertEqual(self.sent.pop(), ("hidraw3", 0xC0214806, bytes(33)))
                self.keyboard._close()
                self.remove("hidraw3")
                for rule in RULES:
                    self.assertIn(product, rule.read_text())

    def test_rules_never_let_programs_read_the_keyboard(self):
        for rule in RULES:
            self.assertNotIn('TAG+="uaccess"', rule.read_text())
            self.assertLessEqual(set(re.findall(r'MODE="(\d+)"', rule.read_text())), {"0600", "0622", "0644"})

    def test_private_rule_works_with_older_systemd_and_other_rules(self):
        rules = [line for line in RULES[1].read_text().splitlines() if line.startswith("SUBSYSTEM")]
        self.assertIn('IMPORT{builtin}="usb_id"', rules[0])  # systemd 257 does not, and then no other line matches
        for rule in rules[1:]:
            self.assertIn("ENV{ID_VENDOR_ID}", rule)
            mode = re.search(r'MODE="(\d+)"', rule)[1]
            self.assertIn(f'RUN="/usr/bin/chmod {mode} $devnode"', rule)  # in place of systemd letting the user in

    def test_other_devices_of_the_same_maker_are_left_alone(self):
        self.add("hidraw0", hid_id="0003:0000048D:0000C992")
        self.add("hidraw1", hid_id="0003:0000048D:0000C995", descriptor=b"\x05\x01\x09\x06")
        self.assertFalse(self.keyboard.found())
        with self.assertRaisesRegex(HardwareError, "not found"):
            self.keyboard.send(bytes(33))
        self.assertEqual(self.sent, [])

    def test_follows_the_device_when_it_reappears_under_another_name(self):
        self.add("hidraw2")
        self.keyboard.send(b"a" * 33)
        self.remove("hidraw2")
        self.add("hidraw5")
        self.failures = [errno.ENODEV]
        self.keyboard.send(b"b" * 33)
        self.assertEqual([(name, message[:1]) for name, _, message in self.sent],
                         [("hidraw2", b"a"), ("hidraw5", b"b")])

    def test_gives_up_after_one_retry_and_works_again_later(self):
        self.add("hidraw2")
        self.failures = [errno.EPIPE, errno.EPIPE]
        with self.assertRaises(HardwareError):
            self.keyboard.send(bytes(33))
        self.assertEqual(self.failures, [])
        self.keyboard.send(bytes(33))
        self.assertEqual(len(self.sent), 1)

    def test_missing_keyboard_is_explained_and_found_when_it_arrives(self):
        with self.assertRaisesRegex(HardwareError, "not found"):
            self.keyboard.send(bytes(33))
        self.add("hidraw0")
        self.keyboard.send(bytes(33))
        self.assertEqual(len(self.sent), 1)

    def test_missing_permission_is_explained(self):
        self.add("hidraw0")
        with mock.patch("signifer.service.keyboard.os.open", side_effect=PermissionError):
            with self.assertRaisesRegex(HardwareError, "No permission"):
                self.keyboard.send(bytes(33))


if __name__ == "__main__":
    unittest.main()
