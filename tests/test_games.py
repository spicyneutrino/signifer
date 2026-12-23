import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import GLib

from legion_controls.service import games
from legion_controls.service.games import Games

from .test_power import connect, own, private_bus, serve, wait_for

GAMEMODE, PATH = "com.feralinteractive.GameMode", "/com/feralinteractive/GameMode"
XML = f'<interface name="{GAMEMODE}"><property name="ClientCount" type="i" access="read"/></interface>'
REAPER = ("/home/me/.local/share/Steam/ubuntu12_32/reaper", "SteamLaunch", "AppId=620", "--", "portal2")


class GamesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.address = private_bus(self)
        self.changes = []
        self.games = Games(connect(self.address), lambda: self.changes.append(self.games.running), self.root)
        self.addCleanup(self.games.set_enabled, False)

    def run_process(self, pid, *command):
        path = self.root / "proc" / str(pid) / "cmdline"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"".join(part.encode() + b"\0" for part in command))

    def add_gamemode(self, count):
        bus, properties = connect(self.address), {"ClientCount": GLib.Variant("i", count)}
        serve(bus, PATH, XML, properties)
        own(bus, GAMEMODE)

        def set_count(count):
            properties["ClientCount"] = GLib.Variant("i", count)
            bus.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                            GLib.Variant("(sa{sv}as)", (GAMEMODE, properties, [])))
        return bus, set_count

    def test_steam_game_starts_and_ends(self):
        with patch.object(games, "SCAN_S", 1):
            self.games.set_enabled(True)
            self.assertFalse(self.games.running)
            self.run_process(10, *REAPER)
            wait_for(self, lambda: self.games.running)
            self.run_process(11, *REAPER)
            shutil.rmtree(self.root / "proc/10")
            shutil.rmtree(self.root / "proc/11")
            wait_for(self, lambda: not self.games.running)
        self.assertEqual(self.changes, [True, False])

    def test_mentioning_a_game_is_not_playing_one(self):
        self.run_process(10, "vim", "SteamLaunch AppId=620.txt")
        self.run_process(11, "grep", "-r", "SteamLaunch", "/home/me")
        self.run_process(12, "bash", "-c", "pgrep -f 'reaper SteamLaunch AppId=620'")
        self.run_process(13, "/usr/bin/steam")
        self.run_process(14)  # a kernel thread
        (self.root / "proc/15").mkdir()  # ended while we looked
        self.games.set_enabled(True)
        self.assertFalse(self.games.running)

    def test_only_while_enabled(self):
        self.run_process(10, *REAPER)
        self.assertFalse(self.games.running)
        self.games.set_enabled(True)
        self.games.set_enabled(True)
        self.assertTrue(self.games.running)
        self.games.set_enabled(False)
        self.assertFalse(self.games.running)
        self.assertEqual(self.changes, [True, False])

    def test_gamemode_clients(self):
        self.games.set_enabled(True)
        bus, set_count = self.add_gamemode(1)
        wait_for(self, lambda: self.games.running)
        set_count(2)
        set_count(0)
        wait_for(self, lambda: not self.games.running)
        set_count(1)
        wait_for(self, lambda: self.games.running)
        bus.close_sync()  # GameMode crashed
        wait_for(self, lambda: not self.games.running)
        self.assertEqual(self.changes, [True, False, True, False])

    def test_enabled_while_gamemode_is_already_in_use(self):
        _bus, _set_count = self.add_gamemode(1)  # dropping the bus would disconnect it
        self.games.set_enabled(True)
        wait_for(self, lambda: self.games.running)
        self.games.set_enabled(False)
        self.assertFalse(self.games.running)
        self.games.set_enabled(True)
        self.assertTrue(self.games.running)


if __name__ == "__main__":
    unittest.main()
