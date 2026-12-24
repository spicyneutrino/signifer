import os
import time
import unittest
from unittest import mock

from gi.repository import Gio, GLib

from signifer.service import session as session_module
from signifer.service.session import Session

from .test_power import connect, own, private_bus, serve

UPOWER, LOCK, IDLE = "org.freedesktop.UPower", "org.gnome.ScreenSaver", "org.gnome.Mutter.IdleMonitor"
UPOWER_XML = f'<interface name="{UPOWER}"><property name="OnBattery" type="b" access="read"/></interface>'
LOCK_XML = f'<interface name="{LOCK}"><method name="GetActive"><arg type="b" direction="out"/></method></interface>'
IDLE_XML = f"""<interface name="{IDLE}">
<method name="AddIdleWatch"><arg type="t" direction="in"/><arg type="u" direction="out"/></method>
<method name="AddUserActiveWatch"><arg type="u" direction="out"/></method></interface>"""


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.address = private_bus(self)
        self.conditions, self.resumes, self.suspends = {}, 0, 0
        self.enterContext(mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": ""}))

    def start(self):
        def resumed(): self.resumes += 1
        def suspended(): self.suspends += 1
        bus = connect(self.address)
        self.session = Session(bus, bus, self.conditions.__setitem__, resumed, suspended)
        self.session.start()

    def wait(self, ready):
        deadline = time.monotonic() + 3
        while not ready():
            self.assertLess(time.monotonic(), deadline, f"gave up waiting; conditions: {self.conditions}")
            GLib.MainContext.default().iteration(False)
            time.sleep(0.001)

    def wait_for(self, **conditions):
        self.wait(lambda: conditions.items() <= self.conditions.items())

    def add_upower(self, on_battery):
        bus = connect(self.address)
        serve(bus, "/org/freedesktop/UPower", UPOWER_XML, {"OnBattery": GLib.Variant("b", on_battery)})
        own(bus, UPOWER)
        return bus

    def add_lock(self, locked, name=LOCK, path="/org/gnome/ScreenSaver", interface=LOCK):
        bus = connect(self.address)
        serve(bus, path, LOCK_XML.replace(LOCK, interface), {},
              lambda _name, _args, call: call.return_value(GLib.Variant("(b)", (locked,))))
        own(bus, name)
        return bus

    def add_idle(self, first_id=1):
        """Returns the bus and the watches in the order they were added: (id, milliseconds or None)."""
        bus, watches = connect(self.address), []

        def add(_name, args, call):
            watches.append((first_id + len(watches), args[0] if args else None))
            call.return_value(GLib.Variant("(u)", (watches[-1][0],)))
        serve(bus, "/org/gnome/Mutter/IdleMonitor/Core", IDLE_XML, {}, add)
        own(bus, IDLE)
        return bus, watches

    def fire(self, bus, watch):
        bus.emit_signal(None, "/org/gnome/Mutter/IdleMonitor/Core", IDLE, "WatchFired", GLib.Variant("(u)", (watch,)))

    def test_reports_current_state_then_changes(self):
        upower, lock = self.add_upower(True), self.add_lock(True)
        self.start()
        self.wait_for(battery=True, locked=True)
        upower.emit_signal(None, "/org/freedesktop/UPower", "org.freedesktop.DBus.Properties", "PropertiesChanged",
                           GLib.Variant("(sa{sv}as)", (UPOWER, {"OnBattery": GLib.Variant("b", False)}, [])))
        lock.emit_signal(None, "/org/gnome/ScreenSaver", LOCK, "ActiveChanged", GLib.Variant("(b)", (False,)))
        self.wait_for(battery=False, locked=False)

    def test_services_that_start_late_or_restart(self):
        self.start()
        self.wait_for(locked=False, idle=False)
        upower, lock = self.add_upower(True), self.add_lock(True)
        self.wait_for(battery=True, locked=True)
        upower.close_sync()
        lock.close_sync()
        upower, lock = self.add_upower(False), self.add_lock(False)
        self.wait_for(battery=False, locked=False)

    def pass_time(self, seconds=.2):
        end = time.monotonic() + seconds
        self.wait(lambda: time.monotonic() > end)

    def until_unlocked(self):
        """Four times, and more on a slow computer. A wait that begins again each time never ends."""
        for number in range(15):
            if number >= 4 and not self.conditions["locked"]:
                break
            yield

    def slow_lock(self, bus=None):
        """A lock service whose answers the test gives. Returns the bus and the calls."""
        calls, bus = [], bus or connect(self.address)
        serve(bus, "/org/gnome/ScreenSaver", LOCK_XML, {}, lambda _name, _args, call: calls.append(call))
        own(bus, LOCK)
        return bus, calls

    def says(self, bus, locked):
        bus.emit_signal(None, "/org/gnome/ScreenSaver", LOCK, "ActiveChanged", GLib.Variant("(b)", (locked,)))

    def answer(self, call, locked):
        call.return_value(GLib.Variant("(b)", (locked,)))

    def test_counts_as_locked_until_the_lock_service_answers(self):
        _bus, calls = self.slow_lock()
        self.start()
        self.assertEqual(self.conditions, {"locked": True, "unsure": True})  # at once
        self.wait(lambda: calls)
        self.pass_time()  # KDE's missing service is no answer
        self.assertEqual(self.conditions["locked"], True)
        self.answer(calls[0], False)
        self.wait_for(locked=False, unsure=False)

    def test_without_an_answer_the_lighting_runs_after_a_while_but_nothing_may_listen(self):
        with mock.patch.object(session_module, "LOCK_WAIT_S", 1):
            _bus, calls = self.slow_lock()
            self.start()
            self.wait_for(locked=False)
            self.assertTrue(self.conditions["unsure"])
            self.answer(calls[-1], False)
            self.wait_for(unsure=False)

    def test_an_answer_older_than_a_signal_does_not_count(self):
        bus, calls = self.slow_lock()
        self.start()
        self.wait(lambda: calls)
        self.says(bus, True)
        self.wait_for(locked=True, unsure=False)
        self.answer(calls[0], False)
        self.pass_time()
        self.assertTrue(self.conditions["locked"])

    def test_a_lock_service_that_is_replaced_is_asked_until_it_answers(self):
        first, calls = self.slow_lock()
        self.start()
        self.wait(lambda: calls)
        self.answer(calls[0], True)
        self.wait_for(locked=True, unsure=False)
        with self.assertLogs(level="WARNING"):
            first.close_sync()
            self.wait_for(unsure=True)
            _second, calls = self.slow_lock()
            self.wait(lambda: calls)
            calls[0].return_dbus_error("org.freedesktop.DBus.Error.Failed", "not ready")
            self.wait(lambda: len(calls) == 2)
        self.assertEqual(self.conditions["locked"], True)
        self.answer(calls[1], False)
        self.wait_for(locked=False, unsure=False)

    def test_a_lock_service_that_disappears_does_not_unlock(self):
        with mock.patch.object(session_module, "LOCK_WAIT_S", 1):
            lock = self.add_lock(True)
            self.start()
            self.wait_for(locked=True, unsure=False)
            with self.assertLogs(level="WARNING"):
                lock.close_sync()
                self.wait_for(unsure=True)
                self.assertTrue(self.conditions["locked"])
                self.wait_for(locked=False)  # the lighting may go on
            self.pass_time(1.2)
            self.assertTrue(self.conditions["unsure"])

    def test_nothing_listens_on_gnome_and_kde_until_their_lock_service_answers(self):
        for desktop, lock in (("ubuntu:GNOME", (LOCK,)), ("KDE", (
                "org.kde.screensaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"))):
            with self.subTest(desktop), mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": desktop}), \
                    mock.patch.object(session_module, "LOCK_WAIT_S", 1), self.assertLogs(level="WARNING"):
                self.conditions = {}  # the session before still reports to the old one
                self.start()
                self.wait_for(locked=False)  # the lighting may go on
                self.pass_time()
                self.assertTrue(self.conditions["unsure"])
                service = self.add_lock(False, *lock)
                self.wait_for(unsure=False)
                service.close_sync()

    def test_nothing_listens_once_a_lock_service_that_answered_is_gone(self):
        lock = self.add_lock(False)
        self.start()
        self.wait_for(locked=False, unsure=False)
        with self.assertLogs(level="WARNING"):
            lock.close_sync()
            self.wait_for(unsure=True)
            self.pass_time(1.2)
        self.assertTrue(self.conditions["unsure"])
        _lock = self.add_lock(False)
        self.wait_for(unsure=False)

    def test_a_lock_service_that_starts_later_is_asked_first(self):
        self.start()
        self.wait_for(locked=False, unsure=False)  # a desktop without one
        _bus, calls = self.slow_lock()
        self.wait_for(unsure=True)
        self.assertFalse(self.conditions["locked"])
        self.wait(lambda: calls)
        self.answer(calls[-1], False)
        self.wait_for(unsure=False)

    def test_another_desktops_lock_service_matters_until_it_fails(self):
        _bus, calls = self.slow_lock()
        path, interface = "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"
        kde = self.add_lock(False, "org.kde.screensaver", path, interface)
        self.start()
        self.wait(lambda: calls)
        self.pass_time()
        self.assertTrue(self.conditions["unsure"])  # KDE's answer does not speak for this one
        self.assertTrue(self.conditions["locked"])
        calls[-1].return_dbus_error("org.freedesktop.DBus.Error.Failed", "GNOME does not run")
        self.wait_for(locked=False, unsure=False)
        kde.emit_signal(None, path, interface, "ActiveChanged", GLib.Variant("(b)", (True,)))
        self.wait_for(locked=True)

    def test_a_lock_service_that_hangs_is_not_outvoted(self):
        call = Session._call

        def quick(session, *args, failed=None, **kinds):  # as after 3 seconds without an answer
            late = GLib.Error.new_literal(Gio.io_error_quark(), "Timeout was reached", Gio.IOErrorEnum.TIMED_OUT)
            if args[1] == session_module.LOCK:
                return GLib.idle_add(lambda: failed(late))
            return call(session, *args, failed=failed, **kinds)
        _open = (self.add_lock(False, "org.kde.screensaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"),
                 self.add_lock(False))
        with mock.patch.object(Session, "_call", quick), self.assertLogs(level="WARNING"):
            self.start()
            self.pass_time(1.3)
        self.assertEqual(self.session._answers(), ["unlocked"])  # KDE's
        self.assertTrue(self.conditions["unsure"])

    def test_what_was_known_before_sleep_does_not_count_after_it(self):
        bus, calls = self.slow_lock()
        own(bus, "org.freedesktop.login1")
        self.start()
        self.wait(lambda: calls)
        self.answer(calls.pop(), False)
        self.wait_for(unsure=False)
        seen = []
        self.session._on_suspend = self.session._on_resume = lambda: seen.append(self.conditions["unsure"])
        for sleeping in (True, False):
            bus.emit_signal(None, "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                            "PrepareForSleep", GLib.Variant("(b)", (sleeping,)))
        self.wait(lambda: len(seen) == 2 and calls)
        self.assertEqual(seen, [True, True])
        self.answer(calls[-1], True)
        self.wait_for(locked=True, unsure=False)

    def test_nothing_listens_between_going_to_sleep_and_waking(self):
        lock, path, interface = self.add_lock(False), "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"
        kde = self.add_lock(False, "org.kde.screensaver", path, interface)
        own(lock, "org.freedesktop.login1")
        self.start()
        self.wait_for(unsure=False)

        def sleeping(value):
            lock.emit_signal(None, "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                             "PrepareForSleep", GLib.Variant("(b)", (value,)))
        sleeping(True)
        self.wait_for(unsure=True)
        self.says(lock, False)
        kde.emit_signal(None, path, interface, "ActiveChanged", GLib.Variant("(b)", (False,)))
        self.pass_time()
        self.assertTrue(self.conditions["unsure"])
        sleeping(False)
        self.wait_for(unsure=False)

    def test_a_lock_service_that_keeps_restarting_does_not_hold_up_the_lighting(self):
        _bus, calls = self.slow_lock()
        kde = "org.kde.screensaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"
        with mock.patch.object(session_module, "LOCK_WAIT_S", 1):
            self.start()
            for _ in self.until_unlocked():
                lock = self.add_lock(False, *kde)
                self.pass_time(.4)
                lock.close_sync()
            self.assertFalse(self.conditions["locked"])
            self.assertTrue(self.conditions["unsure"])

    def test_a_lock_service_that_fails_again_and_again_does_not_hold_up_the_lighting(self):
        _bus, _calls = self.slow_lock()
        path, interface = "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"
        with mock.patch.object(session_module, "LOCK_WAIT_S", 1):
            lock = self.add_lock(True, "org.kde.screensaver", path, interface)
            self.start()
            self.wait(lambda: self.session._answers())
            lock.close_sync()
            for _ in self.until_unlocked():
                lock = connect(self.address)
                serve(lock, path, LOCK_XML.replace(LOCK, interface), {}, lambda *_: None)  # never answers
                own(lock, "org.kde.screensaver")
                self.pass_time(.4)
                lock.close_sync()
            self.assertEqual((self.conditions["locked"], self.conditions["unsure"]), (False, True))

    def test_an_idle_service_that_goes_away_cannot_leave_the_user_away(self):
        bus, calls = connect(self.address), []
        serve(bus, "/org/gnome/Mutter/IdleMonitor/Core", IDLE_XML, {}, lambda name, _args, call: calls.append((name, call)))
        own(bus, IDLE)
        self.start()
        self.wait(lambda: calls)
        with self.assertLogs(level="WARNING"):
            calls.pop()[1].return_dbus_error("org.freedesktop.DBus.Error.Failed", "not ready")
            self.wait(lambda: calls)  # asked again
        calls.pop()[1].return_value(GLib.Variant("(u)", (7,)))
        self.pass_time()
        self.fire(bus, 7)
        self.wait(lambda: calls)
        with self.assertLogs(level="WARNING"):
            calls.pop()[1].return_dbus_error("org.freedesktop.DBus.Error.Failed", "not ready")
            self.wait(lambda: calls)  # asked again
        name, call = calls.pop()
        self.assertEqual(name, "AddUserActiveWatch")
        self.conditions.clear()
        bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ReleaseName",
                      GLib.Variant("(s)", (IDLE,)), None, 0, 1000, None)
        self.wait_for(idle=False)
        call.return_value(GLib.Variant("(u)", (8,)))
        self.pass_time()
        self.assertFalse(self.conditions["idle"])

    def test_kde_lock(self):
        path, interface = "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver"
        lock = self.add_lock(True, "org.kde.screensaver", path, interface)
        with self.assertNoLogs():
            self.start()
            self.wait_for(locked=True, idle=False)
            end = time.monotonic() + .2  # the missing GNOME lock must not count as unlocked
            self.wait(lambda: time.monotonic() > end)
            self.assertTrue(self.conditions["locked"])
            for locked in (False, True):
                lock.emit_signal(None, path, interface, "ActiveChanged", GLib.Variant("(b)", (locked,)))
                self.wait_for(locked=locked)

    def test_idle_until_the_user_returns_every_time(self):
        bus, watches = self.add_idle()
        self.start()
        self.wait(lambda: watches == [(1, 120_000)])
        for active_watch in (2, 3):
            self.fire(bus, 1)
            self.wait_for(idle=True)
            self.fire(bus, active_watch)
            self.wait_for(idle=False)

    def test_idle_ends_when_the_desktop_restarts_and_works_again(self):
        bus, watches = self.add_idle()
        self.start()
        self.wait(lambda: watches)
        self.fire(bus, 1)
        self.wait_for(idle=True)
        bus.close_sync()
        self.wait_for(idle=False)
        bus, watches = self.add_idle(first_id=50)
        self.wait(lambda: watches == [(50, 120_000)])
        self.fire(bus, 50)
        self.wait_for(idle=True)

    def test_suspend_before_sleep_and_resume_after_waking(self):
        self.start()
        self.wait_for(locked=False)
        bus = self.add_lock(False)
        own(bus, "org.freedesktop.login1")

        def sleeping(value):
            bus.emit_signal(None, "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                            "PrepareForSleep", GLib.Variant("(b)", (value,)))
        sleeping(True)
        # The lock signal follows on the same connection, so the sleep signal has arrived by then.
        bus.emit_signal(None, "/org/gnome/ScreenSaver", LOCK, "ActiveChanged", GLib.Variant("(b)", (True,)))
        self.wait_for(locked=True)
        self.assertEqual((self.suspends, self.resumes), (1, 0))
        sleeping(False)
        self.wait(lambda: self.resumes == 1)
        self.assertEqual(self.suspends, 1)


if __name__ == "__main__":
    unittest.main()
