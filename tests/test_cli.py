"""The signifer command against the service with simulated hardware, on a private bus."""
import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from gi.repository import GLib

from signifer import bus, cli, model
from signifer.service import automation

from .test_power import connect, own, private_bus, serve, wait_for

ROOT = Path(__file__).parent.parent
RED = {"kind": "builtin", "effect": "breath", "colors": [[255, 0, 0]] * 4, "speed": 1, "brightness": 1}


class CliTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.address = private_bus(self)
        self.env = os.environ | {"DBUS_SESSION_BUS_ADDRESS": self.address, "HOME": folder.name,
                                 "XDG_CONFIG_HOME": folder.name, "XDG_RUNTIME_DIR": folder.name}

    def popen(self, *args):
        return subprocess.Popen([sys.executable, "-m", "signifer.cli", *args], cwd=ROOT, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def run_cli(self, *args):
        """Returns (exit code, output, errors)."""
        process = self.popen(*args)
        out, err = process.communicate(timeout=20)
        return process.returncode, out, err

    def ok(self, *args):
        code, out, err = self.run_cli(*args)
        self.assertEqual((code, err), (0, ""), args)
        return out


class WithService(CliTest):
    def setUp(self):
        super().setUp()
        service = subprocess.Popen([sys.executable, "-m", "signifer.service", "--fake"], cwd=ROOT,
                                   env=self.env, stderr=subprocess.DEVNULL)
        self.addCleanup(service.wait)
        self.addCleanup(service.terminate)
        self.client = connect(self.address)

        def running():
            return self.client.call_sync("org.freedesktop.DBus", "/", "org.freedesktop.DBus", "NameHasOwner",
                                         GLib.Variant("(s)", (bus.NAME,)), None, 0, 2000, None).unpack()[0]
        wait_for(self, running, seconds=10)

    def call(self, method, value=None):
        return self.client.call_sync(bus.NAME, bus.PATH, bus.NAME, method,
                                     GLib.Variant("(s)", (json.dumps(value),)) if value is not None else None,
                                     None, 0, 2000, None).unpack()

    def state(self):
        return json.loads(self.call("GetState")[0])

    def test_status(self):
        lines = self.ok("status").splitlines()
        self.assertEqual(lines[:3], ["Mode: Balanced", "Charge limit: On", "Lighting: Not set by this app yet"])
        self.assertRegex(lines[3], r"^CPU temperature: \d\d °C$")
        self.assertEqual(lines[4:], ["Active rule: None"])
        self.call("SetLighting", {"kind": "animated", "id": "aurora"})
        self.call("SetRules", [{"trigger": "battery", "scene": "travel"}])
        self.assertIn("Active rule: On battery", self.ok("status"))
        self.assertIn("Lighting: Off", self.ok("status"))  # Travel turns it off
        self.assertIn("Set by the rule: mode, refresh rate, lighting\n", self.ok("status"))
        self.ok("mode", "balanced")
        self.assertIn("Set by the rule: refresh rate, lighting\n", self.ok("status"))

    def test_report(self):
        out = self.ok("report")
        self.assertIn("Keyboard Signifer can light: found\nPower modes: power-saver, balanced, performance\n", out)

    def test_scene(self):
        self.assertIn("gaming  Gaming\n", self.ok("scene"))
        self.ok("scene", "GAMING")
        self.assertEqual((self.state()["profile"], self.state()["lighting"]["id"]), ("performance", "aurora"))
        scenes = [{"id": id, "name": name, "profile": profile} for id, name, profile in (
            ("a", "Très Calme", "power-saver"), ("b", "Twin", None), ("c", "twin", None))]
        self.call("SetScenes", scenes)
        self.ok("scene", "TRÈS calme")
        self.assertEqual(self.state()["profile"], "power-saver")
        code, _, err = self.run_cli("scene", "Twin")
        self.assertEqual(code, 1)
        self.assertIn("b, c", err)
        code, _, err = self.run_cli("scene", "nope")
        self.assertEqual(code, 1)
        self.assertIn("no scene called “nope”", err)

    def test_scene_waits_for_a_password(self):
        with mock.patch.object(cli, "call", return_value=['{"scenes": [{"id": "gaming", "name": "Gaming"}]}']) as call:
            cli.scene(argparse.Namespace(name="gaming"))
        self.assertEqual(call.call_args, mock.call("ApplyScene", "(s)", "gaming", timeout=bus.PASSWORD_MS))

    def test_mode(self):
        self.ok("mode", "Performance")
        self.assertEqual(self.state()["profile"], "performance")
        self.ok("mode", "Power Saver")
        self.assertEqual(self.state()["profile"], "power-saver")
        code, _, err = self.run_cli("mode", "turbo")
        self.assertEqual(code, 1)
        self.assertIn("power-saver, balanced, performance", err)

    def test_light_comes_back_as_it_was(self):
        self.ok("light", "on")
        self.assertEqual(self.state()["lighting"], cli.FIRST_LIGHT)
        self.call("SetLighting", RED)
        self.ok("light", "off")
        self.assertEqual(self.state()["lighting"], {"kind": "off"})
        self.ok("light", "on")
        self.assertEqual(self.state()["lighting"], RED)
        self.ok("light", "toggle")
        self.assertEqual(self.state()["lighting"], {"kind": "off"})
        time.sleep(cli.REPEAT_S)
        self.ok("light", "toggle")
        self.assertEqual(self.state()["lighting"], RED)

    def test_held_shortcut_works_once(self):
        self.call("SetLighting", RED)
        for args in (("light", "toggle"), ("mode", "performance"), ("mode", "balanced")):
            repeats = [self.popen(*args) for _ in range(8)]
            for process in repeats:
                process.communicate(timeout=20)
            self.assertEqual(sorted(process.returncode for process in repeats), [0] + [1] * 7, args)
        self.assertEqual(self.state()["profile"], "balanced")
        self.assertEqual(self.state()["lighting"], {"kind": "off"})

    def test_cooling(self):
        self.ok("cooling", "on")
        self.assertTrue(self.state()["cooling"]["enabled"])
        self.ok("cooling", "off")
        self.assertFalse(self.state()["cooling"]["enabled"])


class WithoutService(CliTest):
    def test_report_says_the_service_is_not_reachable(self):
        self.assertTrue(self.ok("report").endswith("Background service: not reachable\n"))

    def test_service_not_running(self):
        for args in (["status"], ["scene", "work"], ["mode", "balanced"], ["light", "off"], ["cooling", "off"]):
            code, out, err = self.run_cli(*args)
            self.assertEqual((code, out), (1, ""), args)
            self.assertIn("service is not running", err)
            self.assertNotIn("Traceback", err)

    def test_no_session_bus(self):
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("did not answer", err)
        self.assertNotIn("Traceback", err)

    def test_status_from_an_older_service(self):
        state = {"held": ["profile"], "reading": {"firmware_profile": None, "cpu_c": None}, "lighting": None,
                 "charge_limit": None, "active_rule": "battery", "errors": {"config": "Not saved"}, "profile": "balanced",
                 "cooling": {"level": None}, "paused": ["battery"]}
        for old in (False, True):
            if old:
                del state["held"], state["paused"]
            with mock.patch.object(cli, "call", return_value=[json.dumps(state)]), mock.patch("builtins.print") as out:
                cli.status(None)
            self.assertEqual(mock.call("Set by the rule: mode") in out.mock_calls, not old)
            self.assertIn(mock.call("Problem: Not saved"), out.mock_calls)
            self.assertIn(mock.call("Lighting: Not set by this app yet" + (" (off on battery)" if not old else "")),
                          out.mock_calls)

    def test_refusals(self):
        def handle(method, _args, invocation):
            if method == "GetState":
                invocation.return_value(GLib.Variant("(s)", (json.dumps({"cooling": {"available": False}}),)))
            else:
                invocation.return_dbus_error(bus.NAME + ".Error", "TuneD refused")
        service = connect(self.address)
        serve(service, bus.PATH, bus.XML.strip().removeprefix("<node>").removesuffix("</node>"), {}, handle)
        own(service, bus.NAME)
        for args, message in ((["mode", "balanced"], "signifer: TuneD refused\n"),
                              (["cooling", "on"], "Smart Cooling is not set up yet")):
            process = self.popen(*args)
            wait_for(self, lambda: process.poll() is not None, seconds=20)
            _, err = process.communicate()
            self.assertEqual(process.returncode, 1)
            self.assertIn(message, err)

    def test_help_explains_each_command(self):
        help = self.ok("--help")
        for command in ("status", "scene", "mode", "light", "cooling", "report"):
            self.assertRegex(help, rf"(?m)^ +{command} +\w+")
            self.assertIn("usage: signifer " + command, self.ok(command, "--help"))
        self.assertEqual(self.run_cli("light", "dim")[0], 2)


class WordsTest(unittest.TestCase):
    def test_same_words_as_the_window(self):
        """Read from the source, because importing the window needs a display."""
        def table(module, name):
            tree = ast.parse((ROOT / f"signifer/ui/{module}.py").read_text())
            return next(ast.literal_eval(node.value) for node in tree.body
                        if isinstance(node, ast.Assign) and node.targets[0].id == name)
        titles = {id: title for id, (title, _) in table("pages", "PROFILES").items()}
        self.assertEqual(cli.MODES, titles | table("pages", "ADVANCED"))
        self.assertEqual(cli.EFFECTS, table("keyboard", "EFFECTS"))
        self.assertEqual(cli.RULES, {id: title for id, (title, _) in table("automation", "RULES").items()})
        self.assertEqual((set(cli.EFFECTS), set(cli.RULES)), (set(model.EFFECTS), set(model.TRIGGERS)))
        self.assertEqual(tuple(cli.SETTINGS), automation._VALUES)


if __name__ == "__main__":
    unittest.main()
