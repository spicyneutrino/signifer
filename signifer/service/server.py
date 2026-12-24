"""Connects the controller to D-Bus and to the hardware it is given."""
import json
import logging
from pathlib import Path

from gi.repository import Gio, GLib

from .. import bus
from ..model import NOT_TEXT, HardwareError
from .controller import Controller
from .history import History


class Server:
    def __init__(self, connection: Gio.DBusConnection, sensors, make_power, make_player, make_session,
                 make_display, make_games, gpu_users, animations: dict, settings: Path, advanced,
                 has_keyboard=lambda: True):
        self._bus = connection
        self._power = make_power(lambda: self._controller.power_changed())
        self._display = make_display(self._changed)
        player = make_player(lambda message: self._controller.keyboard_failed(message))
        games = make_games(lambda: self._controller.games_changed())
        self._controller = Controller(sensors, self._power, player, self._display, games, gpu_users,
                                      animations, settings, self._changed, advanced, has_keyboard)
        self._history = History(sensors, self._power, self._controller.sleeps, self._controller.remember_sleeps)
        self._session = make_session(self._controller.set_condition, self._resumed, self._history.sample)
        interface = Gio.DBusNodeInfo.new_for_xml(bus.XML).interfaces[0]
        connection.register_object(bus.PATH, interface, self._handle, None, None)

    def start(self, lost) -> None:
        """Take the service's name, then the hardware. Calls lost() if another copy has the name."""
        def ready(*_):
            self._power.start()
            self._display.start()
            self._session.start()  # before the lighting, which may listen only while the screen is unlocked
            self._controller.start()
            self._history.start()
        Gio.bus_own_name_on_connection(self._bus, bus.NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                                       ready, lambda *_: lost())

    def stop(self, done) -> None:
        """Give the user's power mode back. done(error) follows."""
        self._controller.stop(done)

    def _resumed(self):
        def again():  # returns None, so it runs once
            self._controller.reapply()
            self._history.sample()
        self._controller.reapply()
        # The keyboard can take a moment to reconnect after sleep.
        GLib.timeout_add_seconds(3, again)

    def _changed(self):
        self._bus.emit_signal(None, bus.PATH, bus.NAME, "Changed", None)

    def _handle(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        def done(error=None):
            if error:
                invocation.return_dbus_error(bus.NAME + ".Error", NOT_TEXT.sub("\N{REPLACEMENT CHARACTER}", error))
            else:
                invocation.return_value(None)

        args = parameters.unpack()
        try:
            match method:
                case "GetState":
                    invocation.return_value(GLib.Variant("(s)", (json.dumps(self._controller.state()),)))
                case "GetHistory":
                    self._history.report(lambda history: invocation.return_value(
                        GLib.Variant("(s)", (json.dumps(history),))))
                case "GetColors":
                    invocation.return_value(GLib.Variant("(s)", (json.dumps(self._controller.colors()),)))
                case "GetAdvanced":
                    invocation.return_value(GLib.Variant("(s)", (json.dumps(self._controller.advanced()),)))
                case "SetAdvanced": self._controller.set_advanced(json.loads(args[0]), done)
                case "SetProfile": self._controller.set_profile(*args, done)
                case "SetChargeLimit": self._controller.set_charge_limit(*args, done)
                case "SetLighting":
                    self._controller.set_lighting(json.loads(args[0]))
                    done()
                case "ShowGame":
                    self._controller.show_game(json.loads(args[0]))
                    done()
                case "SetPauseOnBattery":
                    self._controller.set_pause_on_battery(*args)
                    done()
                case "SetPlaysOnBattery":
                    self._controller.set_plays_on_battery(*args)
                    done()
                case "SetDarkWhenAway":
                    self._controller.set_dark_when_away(*args)
                    done()
                case "SetBalance":
                    self._controller.set_balance(json.loads(args[0]))
                    done()
                case "SetRefresh": self._controller.set_refresh(*args, done)
                case "SetCooling":
                    self._controller.set_cooling(*args)
                    done()
                case "SetChargeFullOnce": self._controller.set_charge_full_once(*args, done)
                case "ApplyScene": self._controller.apply_scene(*args, done)
                case "Restore": self._controller.restore(done)
                case "SetAnimations":
                    self._controller.set_animations(json.loads(args[0]))
                    done()
                case "SetScenes":
                    self._controller.set_scenes(json.loads(args[0]))
                    done()
                case "SetRules":
                    self._controller.set_rules(json.loads(args[0]))
                    done()
                case "SetAlerts":
                    self._controller.set_alerts(json.loads(args[0]))
                    done()
        except (HardwareError, ValueError) as error:
            done(str(error))
        except Exception as error:
            logging.exception("%s failed", method)
            done(f"Unexpected error: {error}")
