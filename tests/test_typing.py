"""The separate program that reads the keyboard. Pipes stand in for the devices."""
import importlib.machinery
import importlib.util
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

PROGRAM = Path(__file__).parent.parent / "packaging/typing/signifer-typing"
loader = importlib.machinery.SourceFileLoader("typing_reader", str(PROGRAM))
reader = importlib.util.module_from_spec(importlib.util.spec_from_loader("typing_reader", loader))
sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
loader.exec_module(reader)
sys.dont_write_bytecode = before
A, H, ENTER, KEYPAD_5, VOLUME_UP = 30, 35, 28, 76, 115


class ReaderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.now, self.files = Path(folder.name), 100.0, {}
        self.keyboard = self.add("event5", "0003", "048d", "c992")
        self.other = self.add("event7", "0003", "046d", "c52b")

    def add(self, name, *ids):
        folder = self.root / "sys/class/input" / name / "device/id"
        folder.mkdir(parents=True)
        for part, text in zip(("bustype", "vendor", "product"), ids):
            (folder / part).write_text(text + "\n")
        (self.root / "dev/input").mkdir(parents=True, exist_ok=True)
        os.mkfifo(self.root / "dev/input" / name)
        self.files[name] = os.open(self.root / "dev/input" / name, os.O_RDWR)
        self.addCleanup(lambda: name in self.files and os.close(self.files.pop(name)))
        return self.files[name]

    def run_reader(self):
        """Starts it as systemd does, with one app connected, and waits out the silence at first."""
        path = str(self.root / "reader")
        self.listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(self.listener.close)
        self.listener.bind(path)
        self.listener.listen()
        self.app = self.connect()
        self.start_reader()
        self.now += 5

    def start_reader(self):
        self.thread = threading.Thread(target=reader.follow, args=(self.listener, self.root, lambda: self.now),
                                       daemon=True)
        self.thread.start()
        time.sleep(.1)

    def connect(self):
        client = socket.socket(socket.AF_UNIX)
        self.addCleanup(client.close)
        client.settimeout(.15)
        client.connect(str(self.root / "reader"))
        return client

    def press(self, *codes, value=1, kind=1, to=None):
        os.write(to or self.keyboard, b"".join(reader.EVENT.pack(0, 0, kind, code, value) for code in codes))

    def heard(self, client=None):
        try:
            return list((client or self.app).recv(64))
        except TimeoutError:
            return []

    def test_only_presses_of_the_built_in_keyboard_become_zones(self):
        self.run_reader()
        for code, zone in ((A, 0), (H, 1), (ENTER, 2), (KEYPAD_5, 3)):
            self.now += 5
            self.press(code)
            self.assertEqual(self.heard(), [zone])
        self.now += 5
        self.press(A, value=0)
        self.press(A, value=2)  # held down
        self.press(A, kind=4)
        self.press(VOLUME_UP)
        self.press(A, to=self.other)
        self.assertEqual(self.heard(), [])

    def test_number_keys_do_not_say_where_they_are(self):
        keypad = [71, 72, 73, 75, 76, 77, 79, 80, 81, 82]
        self.assertEqual({reader.ZONE[key] for key in keypad}, {3})
        self.run_reader()
        for key in (2, 11):  # 1 and 0, at both ends
            zones = set()
            for _ in range(60):
                self.now += 5
                self.press(key)
                zones.update(self.heard())
            self.assertEqual(zones, {0, 1, 2, 3})

    def test_fast_typing_is_never_reported_key_by_key(self):
        self.run_reader()
        reports = []
        for n in range(40):  # ten keys a second for four seconds
            self.press((A, H, ENTER, KEYPAD_5)[n % 4])
            time.sleep(.005)
            self.now += .1
        reports = self.heard()
        self.assertLessEqual(len(reports), 4 / reader.GAP_S + 1)
        self.assertEqual(reports[-1] >> 2, 3)  # fast
        self.assertTrue(all(report < 16 for report in reports))

    def test_connecting_again_or_twice_reveals_no_more(self):
        self.run_reader()
        second = self.connect()
        time.sleep(.05)
        self.press(A)
        self.assertEqual((self.heard(), self.heard(second)), ([0], [0]))
        for _ in range(5):  # a new connection for every key, 0.1 seconds apart
            self.now += .1
            again = self.connect()
            time.sleep(.02)
            self.press(H)
            self.assertEqual(self.heard(again), [])
            again.close()
        self.app.close()
        second.close()
        self.thread.join(2)
        for _ in range(5):  # and a new reader for every key
            self.now += .1
            again = self.connect()
            self.start_reader()
            self.press(H)
            self.assertEqual(self.heard(again), [])
            again.close()
            self.thread.join(2)
            self.assertFalse(self.thread.is_alive())

    def test_ends_when_the_app_hangs_up_and_ignores_what_it_says(self):
        self.run_reader()
        self.app.send(b"everything please")
        self.press(H)
        self.assertEqual(self.heard(), [1])
        self.app.close()
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def test_ends_when_the_keyboard_goes(self):
        self.run_reader()
        self.press(A)
        self.assertEqual(self.heard(), [0])
        os.close(self.files.pop("event5"))
        self.thread.join(2)
        self.assertEqual((self.thread.is_alive(), self.app.recv(1)), (False, b""))

    def test_hangs_up_when_there_is_no_keyboard_it_knows(self):
        (self.root / "sys/class/input/event5/device/id/product").write_text("ffff\n")
        self.run_reader()
        self.thread.join(2)
        self.assertEqual((self.thread.is_alive(), self.app.recv(1)), (False, b""))
        with self.assertRaises(BlockingIOError):  # nobody is left waiting
            self.listener.accept()

    def test_every_key_has_one_zone(self):
        keys = [key for zone in reader.ZONE_KEYS for key in zone]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertLessEqual({*range(1, 84), 87, 88, 96, 97, 98, 100, *range(102, 109), 109, 111, 125}, set(keys))


if __name__ == "__main__":
    unittest.main()
