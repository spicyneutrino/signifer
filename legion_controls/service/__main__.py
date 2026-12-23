"""python3 -m legion_controls.service [--fake]"""
import json
import logging
import signal
import sys
import tempfile
from pathlib import Path

from gi.repository import Gio, GLib, GLibUnix

from .. import bus
from ..model import HardwareError
from .controller import Controller


class Service:
    def __init__(self, fake: bool):
        self._loop = GLib.MainLoop()
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        if fake:
            from .fake import FAKE_ANIMATIONS, FakePlayer, FakePower, FakeSensors
            self._folder = tempfile.TemporaryDirectory(prefix="legion-controls-")
            settings = Path(self._folder.name) / "config.json"
            self._controller = Controller(FakeSensors(), FakePower(), FakePlayer(),
                                          FAKE_ANIMATIONS, settings, self._changed)
        else:
            from .animations import ANIMATIONS
            from .keyboard import Keyboard
            from .player import Player
            from .power import Power
            from .sensors import Sensors
            from .session import Session
            system = Gio.bus_get_sync(Gio.BusType.SYSTEM)
            settings = Path(GLib.get_user_config_dir()) / "legion-controls" / "config.json"
            player = Player(Keyboard().send, lambda message: self._controller.keyboard_failed(message))
            self._controller = Controller(Sensors(), Power(system), player, ANIMATIONS,
                                          settings, self._changed)
            self._session = Session(self._bus, system, self._controller.set_condition,
                                    self._resumed)

    def run(self) -> int:
        interface = Gio.DBusNodeInfo.new_for_xml(bus.XML).interfaces[0]
        self._bus.register_object(bus.PATH, interface, self._handle, None, None)
        self._exit = 0
        Gio.bus_own_name_on_connection(self._bus, bus.NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                       self._ready, self._lost)
        for number in (signal.SIGINT, signal.SIGTERM):
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, number, self._loop.quit)
        self._loop.run()
        return self._exit

    def _ready(self, *_):
        # Only touch hardware once we know no other copy of the service is running.
        if hasattr(self, "_session"):
            self._session.start()
        self._controller.reapply()

    def _lost(self, *_):
        logging.error("another copy of the service is already running")
        self._exit = 1
        self._loop.quit()

    def _resumed(self):
        self._controller.reapply()
        # The keyboard can take a moment to reconnect after sleep.
        GLib.timeout_add_seconds(3, self._controller.reapply)

    def _changed(self):
        self._bus.emit_signal(None, bus.PATH, bus.NAME, "Changed", None)

    def _handle(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        args = parameters.unpack()
        try:
            match method:
                case "GetState":
                    reply = GLib.Variant("(s)", (json.dumps(self._controller.state()),))
                    return invocation.return_value(reply)
                case "SetProfile": self._controller.set_profile(*args)
                case "SetChargeLimit": self._controller.set_charge_limit(*args)
                case "SetLighting": self._controller.set_lighting(json.loads(args[0]))
                case "SetPauseOnBattery": self._controller.set_pause_on_battery(*args)
            invocation.return_value(None)
        except (HardwareError, ValueError) as error:
            invocation.return_dbus_error(bus.NAME + ".Error", str(error))
        except Exception as error:
            logging.exception("%s failed", method)
            invocation.return_dbus_error(bus.NAME + ".Error", f"Unexpected error: {error}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(Service("--fake" in sys.argv[1:]).run())
