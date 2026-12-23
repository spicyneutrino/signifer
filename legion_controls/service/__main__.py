"""python3 -m legion_controls.service [--fake]"""
import logging
import signal
import sys
import tempfile
from pathlib import Path

from gi.repository import Gio, GLib, GLibUnix

from .server import Server


def real(session_bus) -> Server:
    from .animations import ANIMATIONS
    from .keyboard import Keyboard
    from .player import Player
    from .power import Power
    from .sensors import Sensors
    from .session import Session
    system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    return Server(session_bus, Sensors(), lambda changed: Power(system_bus, changed),
                  lambda failed: Player(Keyboard().send, failed),
                  lambda condition, resumed: Session(session_bus, system_bus, condition, resumed),
                  ANIMATIONS, Path(GLib.get_user_config_dir()) / "legion-controls" / "config.json")


def fake(session_bus, folder: str) -> Server:
    from .animations import ANIMATIONS
    from .fake import FakePlayer, FakePower, FakeSensors, FakeSession
    return Server(session_bus, FakeSensors(), FakePower, FakePlayer, FakeSession,
                  ANIMATIONS, Path(folder) / "config.json")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    session_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    loop, failed = GLib.MainLoop(), []

    def lost():
        logging.error("another copy of the service is already running")
        failed.append(True)
        loop.quit()

    with tempfile.TemporaryDirectory(prefix="legion-controls-") as folder:
        server = fake(session_bus, folder) if "--fake" in sys.argv[1:] else real(session_bus)
        server.start(lost)
        for number in (signal.SIGINT, signal.SIGTERM):
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, number, loop.quit)
        loop.run()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
