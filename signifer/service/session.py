"""Watches for battery power, screen lock, inactivity, sleep and waking."""
import logging
from collections.abc import Callable
from functools import partial

from gi.repository import Gio, GLib

UPOWER = ("org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower")
LOCK = ("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver")
KDE_LOCK = ("org.kde.screensaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver")
IDLE = ("org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor")
LOGIND = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
PROPERTIES = "org.freedesktop.DBus.Properties"
IDLE_MS = 120_000
LOCK_WAIT_S = 10  # for the first answer about the lock


class Session:
    def __init__(self, session_bus: Gio.DBusConnection, system_bus: Gio.DBusConnection,
                 on_condition: Callable[[str, bool], None], on_resume: Callable[[], None],
                 on_suspend: Callable[[], None] = lambda: None):
        self._session, self._system = session_bus, system_bus
        self._on_condition, self._on_resume, self._on_suspend = on_condition, on_resume, on_suspend
        self._idle_watch = self._active_watch = None
        self._locks: set[tuple] = set()  # the lock services that say the screen is locked
        self._unknown = {LOCK, KDE_LOCK}  # those that have not answered yet

    def start(self) -> None:
        """Reports the screen as locked at once, until it is known, so that nothing listens before."""
        self._on_condition("locked", True)
        GLib.timeout_add_seconds(LOCK_WAIT_S, self._stop_waiting)
        self._subscribe(self._system, UPOWER, "PropertiesChanged", self._battery_changed, PROPERTIES)
        self._subscribe(self._system, LOGIND, "PrepareForSleep",
                        lambda sleeping: self._on_suspend() if sleeping else self._on_resume())
        for lock in (LOCK, KDE_LOCK):
            self._subscribe(self._session, lock, "ActiveChanged", partial(self._locked, lock))
        self._subscribe(self._session, IDLE, "WatchFired", self._watch_fired)
        # These run now and again whenever the service restarts.
        self._watch(self._system, UPOWER, self._read_battery, lambda: None)
        for lock, flags in ((LOCK, Gio.BusNameWatcherFlags.AUTO_START), (KDE_LOCK, Gio.BusNameWatcherFlags.NONE)):
            self._watch(self._session, lock, partial(self._read_lock, lock), partial(self._lock_lost, lock), flags)
        self._watch(self._session, IDLE, self._add_idle_watch, self._idle_lost)

    def _read_battery(self):
        self._call(self._system, UPOWER, "Get", GLib.Variant("(ss)", (UPOWER[2], "OnBattery")),
                   lambda on_battery: self._on_condition("battery", on_battery), PROPERTIES)

    def _battery_changed(self, _interface, changed, _invalidated):
        if "OnBattery" in changed:
            self._on_condition("battery", changed["OnBattery"])

    def _read_lock(self, lock):
        self._call(self._session, lock, "GetActive", None, partial(self._locked, lock))

    def _locked(self, lock, locked):
        self._unknown.discard(lock)
        (self._locks.add if locked else self._locks.discard)(lock)
        self._on_condition("locked", bool(self._locks or self._unknown))

    def _lock_lost(self, lock):
        if lock in self._locks:
            self._read_lock(lock)  # the screen stays locked until the service, which this starts again, says otherwise
        else:
            self._locked(lock, False)

    def _stop_waiting(self):
        if self._unknown:
            logging.warning("nothing says whether the screen is locked")
            self._unknown.clear()
            self._on_condition("locked", bool(self._locks))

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
    def _watch(bus, service, appeared, vanished, flags=Gio.BusNameWatcherFlags.AUTO_START):
        # Without AUTO_START nothing may have started GNOME's lock service yet at login.
        Gio.bus_watch_name_on_connection(bus, service[0], flags,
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
