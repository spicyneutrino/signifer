"""The built-in screen's refresh rate, through GNOME's Mutter.

Changes last until the screen setup changes or the user logs out; monitors.xml is never written."""
import logging
from collections.abc import Callable

from gi.repository import Gio, GLib

MUTTER = "org.gnome.Mutter.DisplayConfig"
PATH = "/org/gnome/Mutter/DisplayConfig"
TEMPORARY = 1  # ApplyMonitorsConfig method
TIMEOUT_MS = 10_000
# Mutter resets these when they are left out: name to send, name in its state, type.
KEEP = (("underscanning", "is-underscanning", "b"), ("color-mode", "color-mode", "u"), ("rgb-range", "rgb-range", "u"))

Done = Callable[[str | None], None]  # receives an error message, or None on success


class Display:
    """`refresh_hz` is None and `rates` is empty while the built-in screen is off, as with the lid closed."""

    def __init__(self, session_bus: Gio.DBusConnection, changed: Callable[[], None]):
        self._bus, self._changed = session_bus, changed
        self._queue: list[tuple[int, Done]] = []  # the first one is being applied
        self.refresh_hz: int | None = None
        self.rates: list[int] = []
        self.ready = False  # the screen has been read at least once

    def start(self) -> None:
        self._bus.signal_subscribe(MUTTER, MUTTER, "MonitorsChanged", PATH, None,
                                   Gio.DBusSignalFlags.NONE, lambda *_: self._refresh())
        # Read now, and again whenever Mutter restarts.
        Gio.bus_watch_name_on_connection(self._bus, MUTTER, Gio.BusNameWatcherFlags.NONE,
                                         lambda *_: self._refresh(), lambda *_: self._update([]))

    def set_refresh(self, hz: int, done: Done) -> None:
        # One at a time, so the latest request always wins.
        self._queue.append((hz, done))
        if len(self._queue) == 1:
            self._apply()

    def _apply(self, failed_serial=None):
        hz = self._queue[0][0]

        def read(state, error):
            if error:
                return self._finish("The screen settings are not available")
            serial, monitors, _, _ = state
            connector, current, modes = _builtin(monitors)
            if hz == current:
                return self._finish(None)
            if hz not in modes:
                return self._finish(f"The built-in screen does not offer {hz} Hz" if connector
                                    else "The built-in screen is off")
            if serial == failed_serial:
                return self._finish("The refresh rate could not be changed")

            def applied(_reply, error):
                if error and failed_serial is None:
                    self._apply(serial)  # try again if the screens changed in the meantime
                else:
                    self._finish(error and "The refresh rate could not be changed")
            self._call("ApplyMonitorsConfig", _config(state, connector, modes[hz]), applied)
        self._call("GetCurrentState", None, read)

    def _finish(self, error):
        def finish():
            _, done = self._queue.pop(0)
            if self._queue:
                self._apply()
            done(error)
        self._refresh(finish)

    def _refresh(self, then=lambda: None):
        def read(state, error):
            if error:
                logging.warning("Reading the screen settings failed: %s", error)
            else:
                self.ready = True
                self._update(state[1])
            then()
        self._call("GetCurrentState", None, read)

    def _update(self, monitors):
        _, current, modes = _builtin(monitors)
        if (current, sorted(modes)) != (self.refresh_hz, self.rates):
            self.refresh_hz, self.rates = current, sorted(modes)
            self._changed()

    def _call(self, method, args, done):
        """done(reply, error); exactly one of them is None."""
        def finish(bus, result):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error as error:
                done(None, error.message)
            else:
                done(reply, None)
        self._bus.call(MUTTER, PATH, MUTTER, method, args, None, Gio.DBusCallFlags.NONE, TIMEOUT_MS, None, finish)


def _current(modes):
    return next((mode for mode in modes if mode[6].get("is-current")), None)


def _builtin(monitors) -> tuple[str | None, int | None, dict[int, str]]:
    """The active built-in screen's connector, its rate, and the mode for each rate it can change to."""
    def kind(mode): return mode[1], mode[2], mode[6].get("refresh-rate-mode", "fixed")

    for spec, modes, properties in monitors:
        current = _current(modes)
        if properties.get("is-builtin") and current:
            # Several modes can round to one rate (59.97, 60.01); the closest comes last and is kept.
            closest_last = sorted(modes, key=lambda mode: -abs(mode[3] - round(mode[3])))
            return spec[0], round(current[3]), {round(m[3]): m[0] for m in closest_last if kind(m) == kind(current)}
    return None, None, {}


def _config(state, connector, mode) -> GLib.Variant:
    """The current layout with one screen's mode replaced."""
    serial, monitors, layout, properties = state
    screens = {}
    for spec, modes, found in monitors:
        if current := _current(modes):
            screens[spec[0]] = (spec[0], mode if spec[0] == connector else current[0],
                                {name: GLib.Variant(kind, found[key]) for name, key, kind in KEEP if key in found})
    logical = [(*place, [screens[spec[0]] for spec in specs]) for *place, specs, _ in layout]
    extra = {}
    if properties.get("supports-changing-layout-mode"):
        extra["layout-mode"] = GLib.Variant("u", properties["layout-mode"])
    if leased := [spec for spec, _, found in monitors if found.get("is-for-lease")]:
        extra["monitors-for-lease"] = GLib.Variant("a(ssss)", leased)
    return GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})", (serial, TEMPORARY, logical, extra))
