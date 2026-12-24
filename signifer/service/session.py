"""Watches for battery power, screen lock, inactivity, sleep and waking."""
import logging
import os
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
LOCK_WAIT_S = 10  # an unknown lock holds up the lighting for this long, and listening until there is an answer
LONGEST_PAUSE_S = 60  # between questions to a service that does not answer
MISSING = Gio.DBusError.SERVICE_UNKNOWN, Gio.DBusError.NAME_HAS_NO_OWNER
SILENT = ((Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT), (Gio.dbus_error_quark(), Gio.DBusError.NO_REPLY),
          (Gio.dbus_error_quark(), Gio.DBusError.TIMEOUT), (Gio.dbus_error_quark(), Gio.DBusError.TIMED_OUT))


class Session:
    def __init__(self, session_bus: Gio.DBusConnection, system_bus: Gio.DBusConnection,
                 on_condition: Callable[[str, bool], None], on_resume: Callable[[], None],
                 on_suspend: Callable[[], None] = lambda: None):
        self._session, self._system = session_bus, system_bus
        self._on_condition, self._on_resume, self._on_suspend = on_condition, on_resume, on_suspend
        self._idle_watch = self._active_watch = None
        # What each lock service said last: "locked" or "unlocked". "absent" when there is none, None before we know.
        self._said: dict[tuple, str | None] = {LOCK: None, KDE_LOCK: None}
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")
        self._own_locks = {lock for name, lock in (("GNOME", LOCK), ("KDE", KDE_LOCK)) if name in desktop}
        self._unsure: set[tuple] = set()  # those for which that may be out of date
        self._asleep = False  # from just before the laptop sleeps until it woke up
        self._wait_timer = 0
        self._turns: dict[tuple, object] = {}  # changes when answers on their way from a service become worthless

    def start(self) -> None:
        """Reports the screen as locked at once, until it is known, so that nothing listens before."""
        self._doubt(LOCK, KDE_LOCK)
        self._subscribe(self._system, UPOWER, "PropertiesChanged", self._battery_changed, PROPERTIES)
        self._subscribe(self._system, LOGIND, "PrepareForSleep", self._sleep)
        for lock in (LOCK, KDE_LOCK):
            self._subscribe(self._session, lock, "ActiveChanged", partial(self._lock_heard, lock))
        self._subscribe(self._session, IDLE, "WatchFired", self._watch_fired)
        # These run now and again whenever the service restarts.
        self._watch(self._system, UPOWER, self._read_battery, lambda: None)
        for lock in (LOCK, KDE_LOCK):
            read = partial(self._read_lock, lock)  # also when it is lost, which starts GNOME's again
            self._watch(self._session, lock, read, read, Gio.BusNameWatcherFlags.NONE)
        self._watch(self._session, IDLE, self._add_idle_watch, self._idle_lost)

    def _read_battery(self):
        self._call(self._system, UPOWER, "Get", GLib.Variant("(ss)", (UPOWER[2], "OnBattery")),
                   lambda on_battery: self._on_condition("battery", on_battery), PROPERTIES)

    def _battery_changed(self, _interface, changed, _invalidated):
        if "OnBattery" in changed:
            self._on_condition("battery", changed["OnBattery"])

    def _sleep(self, sleeping):
        # After waking, nothing may listen before the lock is known again.
        self._asleep = sleeping
        self._unsure.clear()  # a new wait begins
        self._doubt(LOCK, KDE_LOCK)
        if sleeping:
            self._on_suspend()
        else:
            for lock in (LOCK, KDE_LOCK):
                self._read_lock(lock)
            self._on_resume()

    def _doubt(self, *locks):
        """What these said no longer counts, and neither do their answers on the way."""
        # A service that keeps restarting does not make the wait for another one longer.
        if not self._unsure or any(
                self._said[lock] == "locked" and lock not in self._unsure for lock in locks):
            if self._wait_timer:
                GLib.source_remove(self._wait_timer)
            self._wait_timer = GLib.timeout_add_seconds(LOCK_WAIT_S, self._stop_waiting)
        for lock in locks:
            self._turns[lock] = object()
            self._unsure.add(lock)
        self._report_lock()

    def _stop_waiting(self):
        self._wait_timer = 0
        self._report_lock()

    def _read_lock(self, lock):
        self._doubt(lock)

        def ask(pause=1):
            self._call(self._session, lock, "GetActive", None, partial(self._lock_heard, lock),
                       failed=partial(failed, pause))

        def failed(pause, error):
            # A lock service that is gone does not tell whether the screen is locked, but a desktop other than GNOME
            # and KDE may have none. Another desktop's may be installed too, and only fail.
            missing = any(error.matches(Gio.dbus_error_quark(), code) for code in MISSING)
            silent = any(error.matches(*code) for code in SILENT)
            if missing and self._said[lock] in (None, "absent") and lock not in self._own_locks or not self._said[lock] and not silent and self._answers():
                self._lock_known(lock, "absent")
            else:
                self._retry(lock, ask, pause, error)
        ask()

    def _lock_heard(self, lock, locked):
        self._lock_known(lock, "locked" if locked else "unlocked")

    def _lock_known(self, lock, said):
        self._turns[lock] = object()  # an answer still on its way is older than this
        self._said[lock] = said
        self._unsure.discard(lock)
        self._report_lock()

    def _report_lock(self):
        """Condition "locked" is for all animations, "unsure" for those that listen."""
        answers = self._answers()
        doubts = [self._said[lock] for lock in self._unsure]
        self._on_condition("locked", "locked" in answers
                           or self._wait_timer > 0 and ("locked" in doubts or None in doubts))
        self._on_condition("unsure", self._asleep or bool(doubts))

    def _answers(self) -> list[str]:
        return [said for lock, said in self._said.items() if lock not in self._unsure and said in ("locked", "unlocked")]

    def _add_idle_watch(self):
        self._turns[IDLE] = object()

        def added(watch): self._idle_watch = watch
        self._ask_idle("AddIdleWatch", GLib.Variant("(t)", (IDLE_MS,)), added)

    def _ask_idle(self, method, args, done, pause=1):
        self._call(self._session, IDLE, method, args, done,
                   failed=partial(self._retry, IDLE, partial(self._ask_idle, method, args, done), pause))

    def _retry(self, service, ask, pause, error):
        if pause == 1:
            logging.warning("%s does not answer: %s", service[0], error.message)
        turn = self._turns[service]

        def again():  # returns None, so it runs once
            if self._turns[service] is turn:
                ask(min(pause * 2, LONGEST_PAUSE_S))
        GLib.timeout_add_seconds(pause, again)

    def _watch_fired(self, watch):
        if watch == self._idle_watch:
            # Report idle only once we are sure to hear about its end.
            self._ask_idle("AddUserActiveWatch", None, self._idle_began)
        elif watch == self._active_watch:
            self._active_watch = None  # Mutter removes it after it fires
            self._on_condition("idle", False)

    def _idle_began(self, watch):
        self._active_watch = watch
        self._on_condition("idle", True)

    def _idle_lost(self):
        self._turns[IDLE] = object()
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

    def _call(self, bus, service, method, args, done, interface=None, failed=None):
        """done or failed follows, unless the service's turn changes before the answer."""
        name, path, own_interface = service
        turn = self._turns.get(service)

        def finish(bus, result):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error as error:
                if self._turns.get(service) is not turn:
                    return
                if failed:
                    failed(error)
                else:
                    logging.warning("%s.%s failed: %s", name, method, error.message)
            else:
                if self._turns.get(service) is turn:
                    done(*reply)
        bus.call(name, path, interface or own_interface, method, args, None,
                 Gio.DBusCallFlags.NONE, 3000, None, finish)
