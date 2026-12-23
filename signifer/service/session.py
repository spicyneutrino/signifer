"""Watches for battery power, screen lock, inactivity, sleep and waking."""
import logging
from collections.abc import Callable

from gi.repository import Gio, GLib

UPOWER = ("org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower")
LOCK = ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver")
IDLE = ("org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor")
LOGIND = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
PROPERTIES = "org.freedesktop.DBus.Properties"
IDLE_MS = 120_000


class Session:
    def __init__(self, session_bus: Gio.DBusConnection, system_bus: Gio.DBusConnection,
                 on_condition: Callable[[str, bool], None], on_resume: Callable[[], None],
                 on_suspend: Callable[[], None] = lambda: None):
        self._session, self._system = session_bus, system_bus
        self._on_condition, self._on_resume, self._on_suspend = on_condition, on_resume, on_suspend
        self._idle_watch = self._active_watch = None

    def start(self) -> None:
        self._subscribe(self._system, UPOWER, "PropertiesChanged", self._battery_changed, PROPERTIES)
        self._subscribe(self._system, LOGIND, "PrepareForSleep",
                        lambda sleeping: self._on_suspend() if sleeping else self._on_resume())
        self._subscribe(self._session, LOCK, "ActiveChanged", self._locked)
        self._subscribe(self._session, IDLE, "WatchFired", self._watch_fired)
        # These run now and again whenever the service restarts.
        self._watch(self._system, UPOWER, self._read_battery, lambda: None)
        self._watch(self._session, LOCK, self._read_lock, lambda: self._locked(False))
        self._watch(self._session, IDLE, self._add_idle_watch, self._idle_lost)

    def _read_battery(self):
        self._call(self._system, UPOWER, "Get", GLib.Variant("(ss)", (UPOWER[2], "OnBattery")),
                   lambda on_battery: self._on_condition("battery", on_battery), PROPERTIES)

    def _battery_changed(self, _interface, changed, _invalidated):
        if "OnBattery" in changed:
            self._on_condition("battery", changed["OnBattery"])

    def _read_lock(self):
        self._call(self._session, LOCK, "GetActive", None, self._locked)

    def _locked(self, locked):
        self._on_condition("locked", locked)

    def _add_idle_watch(self):
        def added(watch): self._idle_watch = watch
        self._call(self._session, IDLE, "AddIdleWatch", GLib.Variant("(t)", (IDLE_MS,)), added)

    def _watch_fired(self, watch):
        if watch == self._idle_watch:
            # Report idle only once we are sure to hear about its end.
            self._call(self._session, IDLE, "AddUserActiveWatch", None, self._idle_began)
        elif watch == self._active_watch:
            self._active_watch = None  # Mutter removes it after it fires
            self._on_condition("idle", False)

    def _idle_began(self, watch):
        self._active_watch = watch
        self._on_condition("idle", True)

    def _idle_lost(self):
        self._idle_watch = self._active_watch = None
        self._on_condition("idle", False)

    @staticmethod
    def _subscribe(bus, service, signal, handler, interface=None):
        name, path, own_interface = service
        bus.signal_subscribe(name, interface or own_interface, signal, path, None,
                             Gio.DBusSignalFlags.NONE, lambda *args: handler(*args[5].unpack()))

    @staticmethod
    def _watch(bus, service, appeared, vanished):
        # Without AUTO_START nothing may have started GNOME's lock service yet at login.
        Gio.bus_watch_name_on_connection(bus, service[0], Gio.BusNameWatcherFlags.AUTO_START,
                                         lambda *_: appeared(), lambda *_: vanished())

    @staticmethod
    def _call(bus, service, method, args, done, interface=None):
        name, path, own_interface = service

        def finish(bus, result):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error as error:
                logging.warning("%s.%s failed: %s", name, method, error.message)
            else:
                done(*reply)
        bus.call(name, path, interface or own_interface, method, args, None,
                 Gio.DBusCallFlags.NONE, 3000, None, finish)
