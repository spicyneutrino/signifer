import time
import unittest
from unittest import mock

from gi.repository import GLib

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

    def test_counts_as_locked_until_the_lock_service_answers(self):
        calls, bus = [], connect(self.address)
        serve(bus, "/org/gnome/ScreenSaver", LOCK_XML, {}, lambda _name, _args, call: calls.append(call))
        own(bus, LOCK)
        self.start()
        self.assertEqual(self.conditions, {"locked": True})  # at once
        self.wait(lambda: calls)
        self.pass_time()  # KDE's missing service is no answer
        self.assertTrue(self.conditions["locked"])
        calls[0].return_value(GLib.Variant("(b)", (False,)))
        self.wait_for(locked=False)

    def test_a_lock_service_that_never_answers_does_not_stop_the_lighting_forever(self):
        calls, bus = [], connect(self.address)
        serve(bus, "/org/gnome/ScreenSaver", LOCK_XML, {}, lambda _name, _args, call: calls.append(call))
        own(bus, LOCK)
        with mock.patch.object(session_module, "LOCK_WAIT_S", 1), self.assertLogs(level="WARNING"):
            self.start()
            self.wait_for(locked=False)

    def test_a_lock_service_that_disappears_does_not_unlock(self):
        lock = self.add_lock(True)
        self.start()
        self.wait_for(idle=False)
        self.pass_time()
        with self.assertLogs(level="WARNING"):  # it is asked once more, which starts GNOME's again
            lock.close_sync()
            self.pass_time()
        self.assertTrue(self.conditions["locked"])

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
