"""Notices running games: Steam's by their launcher process, others through GameMode."""
import re
from collections.abc import Callable
from pathlib import Path

from gi.repository import Gio, GLib

GAMEMODE = "com.feralinteractive.GameMode"
PATH = "/com/feralinteractive/GameMode"
PROPERTIES = "org.freedesktop.DBus.Properties"
SCAN_S = 10
# Steam runs every game as "reaper SteamLaunch AppId=123 -- ...". Arguments end in a zero byte, so
# an editor or a search for this text does not match.
STEAM_GAME = re.compile(rb"\0SteamLaunch\0AppId=\d")


class Games:
    """`running` is always False while disabled. `changed` is called only when `running` changes."""

    def __init__(self, session_bus: Gio.DBusConnection, changed: Callable[[], None], root: Path = Path("/")):
        self._bus, self._changed, self._proc = session_bus, changed, root / "proc"
        self._timer: int | None = None
        self._steam, self._clients = False, 0
        self.running = False
        # GameMode starts on demand, when a game asks for it. Nothing here may start it.
        session_bus.signal_subscribe(GAMEMODE, PROPERTIES, "PropertiesChanged", PATH, None,
                                     Gio.DBusSignalFlags.NONE, lambda *_: self._read_clients())
        Gio.bus_watch_name_on_connection(session_bus, GAMEMODE, Gio.BusNameWatcherFlags.NONE,
                                         lambda *_: self._read_clients(), lambda *_: self._set_clients(0))

    def set_enabled(self, enabled: bool) -> None:
        """Looks for a Steam game at once, so this can call `changed` before it returns."""
        if enabled == (self._timer is not None):
            return
        if enabled:
            self._timer = GLib.timeout_add_seconds(SCAN_S, self._scan)
            self._scan()
        else:
            GLib.source_remove(self._timer)
            self._timer = None
            self._update()

    def _scan(self):
        self._steam = any(map(_is_steam_game, self._proc.glob("[0-9]*/cmdline")))
        self._update()
        return GLib.SOURCE_CONTINUE

    def _read_clients(self):
        def finish(bus, result):
            try:
                self._set_clients(bus.call_finish(result).unpack()[0])
            except GLib.Error:
                pass  # it has just quit, which the name watch reports
        self._bus.call(GAMEMODE, PATH, PROPERTIES, "Get", GLib.Variant("(ss)", (GAMEMODE, "ClientCount")), None,
                       Gio.DBusCallFlags.NO_AUTO_START, 3000, None, finish)

    def _set_clients(self, count):
        self._clients = count
        self._update()

    def _update(self):
        running = self._timer is not None and (self._steam or self._clients > 0)
        if running != self.running:
            self.running = running
            self._changed()


def _is_steam_game(cmdline: Path) -> bool:
    try:
        return bool(STEAM_GAME.search(cmdline.read_bytes()))
    except OSError:  # the process has ended
        return False
