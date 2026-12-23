"""python3 -m signifer.service [--fake]"""
import contextlib
import logging
import signal
import sys
import tempfile
from pathlib import Path

from gi.repository import Gio, GLib, GLibUnix

from .server import Server

STOP_S = 10  # for giving back the power mode; if it takes longer, the next start does it


def real(session_bus) -> Server:
    from .animations import ANIMATIONS
    from . import live
    from .advanced import Advanced
    from .display import Display
    from .games import Games
    from .gpu import gpu_users
    from .keyboard import Keyboard
    from .keys import Keys, typing
    from .player import Player
    from .power import Power
    from .sensors import Sensors
    from .session import Session
    system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    sensors, keyboard = Sensors(), Keyboard()
    animations = ANIMATIONS | {a.id: a for a in (
        live.temperature(sensors), live.battery(sensors), live.music(), *typing(Keys()))}
    return Server(session_bus, sensors, lambda changed: Power(system_bus, changed),
                  lambda failed: Player(keyboard.send, failed),
                  lambda *handlers: Session(session_bus, system_bus, *handlers),
                  lambda changed: Display(session_bus, changed), lambda changed: Games(session_bus, changed),
                  gpu_users, animations, Path(GLib.get_user_config_dir()) / "signifer" / "config.json",
                  Advanced(), keyboard.found)


def fake(session_bus, folder: str) -> Server:
    from . import live
    from .animations import ANIMATIONS
    from .fake import FakeAdvanced, FakeDisplay, FakeGames, FakePlayer, FakePower, FakeSensors, FakeSession
    from .keys import Keys, typing
    sensors = FakeSensors()
    animations = ANIMATIONS | {a.id: a for a in (
        live.temperature(sensors), live.battery(sensors), live.music(), *typing(Keys()))}
    return Server(session_bus, sensors, FakePower, FakePlayer, FakeSession,
                  FakeDisplay, FakeGames, lambda: [], animations, Path(folder) / "config.json", FakeAdvanced())


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    session_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    loop, failed = GLib.MainLoop(), []

    def lost():
        logging.error("another copy of the service is already running")
        failed.append(True)
        loop.quit()

    def stop():
        GLib.timeout_add_seconds(STOP_S, loop.quit)
        server.stop(lambda _error: loop.quit())

    simulated = "--fake" in sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="signifer-") if simulated else contextlib.nullcontext() as folder:
        server = fake(session_bus, folder) if simulated else real(session_bus)
        server.start(lost)
        add = getattr(GLibUnix, "signal_add", None) or GLibUnix.signal_add_full  # PyGObject 3.50 has only this one
        for number in (signal.SIGINT, signal.SIGTERM):
            add(GLib.PRIORITY_DEFAULT, number, stop)
        loop.run()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
