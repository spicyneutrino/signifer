"""Connects the controller to D-Bus and to the hardware it is given."""
import json
import logging
from pathlib import Path

from gi.repository import Gio, GLib

from .. import bus
from ..model import HardwareError
from .controller import Controller


class Server:
    def __init__(self, connection: Gio.DBusConnection, sensors, make_power, make_player, make_session,
                 animations: dict, settings: Path):
        self._bus = connection
        self._power = make_power(self._changed)
        player = make_player(lambda message: self._controller.keyboard_failed(message))
        self._controller = Controller(sensors, self._power, player, animations, settings, self._changed)
        self._session = make_session(self._controller.set_condition, self._resumed)
        interface = Gio.DBusNodeInfo.new_for_xml(bus.XML).interfaces[0]
        connection.register_object(bus.PATH, interface, self._handle, None, None)

    def start(self, lost) -> None:
        """Take the service's name, then the hardware. Calls lost() if another copy has the name."""
        def ready(*_):
            self._power.start()
            self._session.start()
            self._controller.reapply()
        Gio.bus_own_name_on_connection(self._bus, bus.NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                       ready, lambda *_: lost())

    def _resumed(self):
        self._controller.reapply()
        # The keyboard can take a moment to reconnect after sleep.
        GLib.timeout_add_seconds(3, self._controller.reapply)

    def _changed(self):
        self._bus.emit_signal(None, bus.PATH, bus.NAME, "Changed", None)

    def _handle(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        def done(error=None):
            if error:
                invocation.return_dbus_error(bus.NAME + ".Error", error)
            else:
                invocation.return_value(None)

        args = parameters.unpack()
        try:
            match method:
                case "GetState":
                    invocation.return_value(GLib.Variant("(s)", (json.dumps(self._controller.state()),)))
                case "SetProfile": self._controller.set_profile(*args, done)
                case "SetChargeLimit": self._controller.set_charge_limit(*args, done)
                case "SetLighting":
                    self._controller.set_lighting(json.loads(args[0]))
                    done()
                case "SetPauseOnBattery":
                    self._controller.set_pause_on_battery(*args)
                    done()
        except (HardwareError, ValueError) as error:
            done(str(error))
        except Exception as error:
            logging.exception("%s failed", method)
            done(f"Unexpected error: {error}")
