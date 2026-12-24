"""The whole service on a private bus, with simulated hardware."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from signifer import bus
from signifer.service.animations import ANIMATIONS, Animation
from signifer.service.fake import (FakeAdvanced, FakeDisplay, FakeGames, FakePlayer, FakePower, FakeSensors,
                                          FakeSession)
from signifer.service.player import Player
from signifer.service.server import Server

from .test_power import connect, private_bus, wait_for

ROOT = Path(__file__).parent.parent
AURORA = {"kind": "animated", "id": "aurora", "brightness": 2}


class ServerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = Path(folder.name) / "config.json"
        self.address = private_bus(self)
        self.client = connect(self.address)
        self.lost = []

    def start(self, player=FakePlayer):
        made = {}

        def keep(name, cls):
            def make(*args):
                made[name] = cls(*args)
                return made[name]
            return make
        self.server = Server(connect(self.address), FakeSensors(), keep("power", FakePower), keep("player", player),
                             keep("session", FakeSession), keep("display", FakeDisplay),
                             keep("games", FakeGames), lambda: ["Firefox"], ANIMATIONS, self.settings, FakeAdvanced())
        self.server.start(lambda: self.lost.append(True))
        self.power, self.player, self.session = made["power"], made["player"], made["session"]
        self.display, self.games = made["display"], made["games"]
        wait_for(self, lambda: self.session.started or self.lost)

    def call(self, method, signature=None, *args):
        """Returns (reply, error message)."""
        result = []

        def finish(client, reply):
            try:
                result.append((client.call_finish(reply).unpack(), None))
            except GLib.Error as error:
                result.append((None, error.message))
        self.client.call(bus.NAME, bus.PATH, bus.NAME, method, GLib.Variant(signature, args) if signature else None,
                         None, 0, 2000, None, finish)
        wait_for(self, lambda: result)
        return result[0]

    def state(self):
        return json.loads(self.call("GetState")[0][0])

    def test_program_starts_answers_and_stops(self):
        program = subprocess.Popen([sys.executable, "-W", "ignore", "-m", "signifer.service", "--fake"],
                                   env=os.environ | {"DBUS_SESSION_BUS_ADDRESS": self.address}, cwd=ROOT)
        self.addCleanup(program.wait)
        self.addCleanup(program.kill)
        wait_for(self, lambda: program.poll() is not None or self.call("GetState")[0], seconds=10)
        self.assertIsNone(program.poll())
        program.terminate()
        self.assertEqual(program.wait(5), 0)

    def test_commands_reach_the_hardware(self):
        self.start()
        self.call("SetProfile", "(s)", "performance")
        self.call("SetChargeLimit", "(b)", False)
        self.call("SetLighting", "(s)", json.dumps(AURORA))
        self.call("SetPauseOnBattery", "(b)", False)
        self.call("SetDarkWhenAway", "(b)", True)
        self.assertTrue(self.state()["dark_when_away"])
        self.call("SetBalance", "(s)", '{"on": false}')
        self.assertFalse(self.state()["balance"]["on"])
        self.assertEqual((self.power.profile, self.power.charge_limit), ("performance", False))
        self.assertEqual(self.player.shown, [("aurora", 2)])
        state = self.state()
        self.assertEqual((state["profile"], state["charge_limit"], state["lighting"], state["pause_on_battery"]),
                         ("performance", False, AURORA, False))

    def test_automation_commands_reach_the_service(self):
        self.start()
        scenes = [{"id": "quiet", "name": "Quiet", "profile": "power-saver", "refresh_hz": 60, "lighting": None,
                   "charge_limit": None, "limits": {"cpu_temp": 90}}]
        rules = [{"trigger": "time", "scene": "quiet", "percent": None, "start": "22:00", "end": "07:00"}]
        for call in (("SetScenes", "(s)", json.dumps(scenes)), ("SetRules", "(s)", json.dumps(rules)),
                     ("SetAlerts", "(s)", '["hot"]'), ("SetCooling", "(b)", True), ("SetChargeFullOnce", "(b)", True),
                     ("SetRefresh", "(i)", 60)):
            self.assertIsNone(self.call(*call)[1], call)
        state = self.state()
        self.assertEqual((state["scenes"], state["rules"], state["alerts"], state["cooling"]["enabled"],
                          state["charge_full_once"], state["refresh_hz"]), (scenes, rules, ["hot"], True, True, 60))
        self.assertIn("CPU and GPU limits not set. Plug in the charger first",
                      self.call("ApplyScene", "(s)", "quiet")[1])
        self.assertEqual(self.power.profile, "power-saver")
        for call in (("SetCooling", "(b)", False), ("SetRules", "(s)", "[]"), ("SetAlerts", "(s)", "[]"),
                     ("SetChargeFullOnce", "(b)", False)):
            self.call(*call)

    def test_history_and_own_animations_reach_the_window(self):
        sleep = {"start": 1, "end": 2, "asleep_s": 3, "lost_pct": 0.5, "watts": 0.4}
        self.settings.write_text(json.dumps({"sleeps": [sleep]}))
        self.start()
        history = json.loads(self.call("GetHistory")[0][0])
        self.assertEqual((history["sleeps"], history["battery"][-1][1]), ([sleep], 64))
        self.assertEqual(len(history["temperature"]), 1)
        self.server._controller.remember_sleeps((sleep, sleep))
        self.assertEqual(len(json.loads(self.settings.read_text())["sleeps"]), 2)
        mine = [{"id": "my-a", "name": "A", "frames": [{"colors": [[1, 2, 3]] * 4, "hold_ms": 200, "fade_ms": 0}]}]
        self.assertIsNone(self.call("SetAnimations", "(s)", json.dumps(mine))[1])
        self.assertEqual(self.state()["own_animations"], mine)

    def test_game_shows_for_a_moment_and_is_not_saved(self):
        self.start()
        self.call("SetLighting", "(s)", json.dumps(AURORA))
        green = [[0, 255, 0]] * 4
        self.assertIsNone(self.call("ShowGame", "(s)", json.dumps(green))[1])
        self.assertEqual(self.player.shown[-1].colors, ((0, 255, 0),) * 4)
        self.assertEqual(self.state()["lighting"], AURORA)
        self.assertEqual(json.loads(self.call("GetColors")[0][0]), green)
        self.call("ShowGame", "(s)", "null")
        self.assertEqual(self.player.shown[-1], ("aurora", 2))
        self.call("ShowGame", "(s)", json.dumps(green))
        wait_for(self, lambda: self.player.shown[-1] == ("aurora", 2))  # the window is gone
        for bad in ("[]", "5", "[[1, 2, 3]]", '[[0, 0, 256], [0, 0, 0], [0, 0, 0], [0, 0, 0]]'):
            self.assertIsNotNone(self.call("ShowGame", "(s)", bad)[1])
        self.assertEqual(self.player.shown[-1], ("aurora", 2))

    def test_restore_reaches_the_service(self):
        self.start()
        self.call("SetChargeFullOnce", "(b)", True)
        self.assertFalse(self.power.charge_limit)
        self.assertIsNone(self.call("Restore")[1])
        self.assertTrue(self.power.charge_limit)

    def test_refusals_reach_the_window(self):
        self.start()
        self.power.set_profile = lambda _profile, done: done("TuneD refused")
        self.assertIn("TuneD refused", self.call("SetProfile", "(s)", "balanced")[1])
        self.assertIn("unknown power mode", self.call("SetProfile", "(s)", "turbo")[1])
        self.assertTrue(self.call("SetLighting", "(s)", "{")[1])

    def test_text_that_dbus_cannot_carry_does_not_keep_an_error_from_arriving(self):
        self.settings = self.settings.parent / os.fsdecode(b"caf\xe9") / "config.json"
        self.settings.parent.mkdir()
        self.settings.write_text(r'{"balance": {"\ud800": 1}}')
        self.start()
        self.assertIn("Settings were damaged", self.state()["errors"]["config"])
        self.state()["errors"]["config"].encode()  # GTK cannot show it otherwise
        for method in ("SetBalance", "SetLighting", "SetScenes"):
            data = r'{"kind": "off", "\ud800": 1}' if method == "SetLighting" else r'{"\ud800": 1}'
            _, error = self.call(method, "(s)", f"[{data}]" if method == "SetScenes" else data)
            self.assertIn("unexpected keyword argument", error)

    def test_lighting_returns_after_restart_and_sleep(self):
        self.settings.write_text(json.dumps({"lighting": AURORA}))
        self.start()
        self.assertEqual(self.player.shown, [("aurora", 2)])
        self.session.on_resume()
        self.assertEqual(self.player.shown, [("aurora", 2)] * 2)
        wait_for(self, lambda: len(self.player.shown) == 3, seconds=5)  # for a keyboard slow to reconnect

    def test_session_and_keyboard_events_reach_the_state(self):
        self.start()
        self.call("SetLighting", "(s)", json.dumps(AURORA))
        self.session.on_condition("battery", True)
        self.player.on_error("unplugged")
        state = self.state()
        self.assertEqual((state["paused"], state["errors"]), (["battery"], {"keyboard": "unplugged"}))

    def test_nothing_listens_until_the_lock_is_known(self):
        started = []
        ear = Animation("ear", "Ear", 30, lambda _t: ((0, 0, 0),) * 4, lambda: started.append(True))
        self.settings.write_text(json.dumps({"lighting": {"kind": "animated", "id": "ear", "brightness": 2}}))

        def start(session):
            session.started = True
            session.on_condition("locked", True)
        with mock.patch.dict(ANIMATIONS, ear=ear), mock.patch.object(FakeSession, "start", start):
            self.start(lambda failed: Player(lambda _message: None, failed))
            self.assertEqual((started, self.state()["paused"]), ([], ["locked"]))
            self.session.on_condition("locked", False)
            self.assertEqual(started, [True])
            self.session.on_condition("locked", True)

    def test_second_copy_leaves_the_hardware_alone(self):
        self.settings.write_text(json.dumps({"lighting": AURORA}))
        self.start()
        self.start()
        self.assertEqual((self.lost, self.session.started, self.player.shown), ([True], False, []))


if __name__ == "__main__":
    unittest.main()
