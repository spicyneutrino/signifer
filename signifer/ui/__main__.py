"""python3 -m signifer.ui"""
import os
import sys

import gi

os.environ.setdefault("GSK_RENDERER", "gl")  # GTK's default, Vulkan, keeps the NVIDIA GPU awake
from gi.repository import Gio, GLib

try:
    Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
        "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, Gio.DBusCallFlags.NONE, 5000)
except GLib.Error:
    os.environ.setdefault("GTK_A11Y", "none")  # some desktops have no such bus, and there Window.say() crashes GTK
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw

from .. import bus
from .window import PAGES, Window


class App(Adw.Application):
    restarting = False  # after an update

    def __init__(self):
        super().__init__(application_id=bus.APP_ID)
        GLib.set_application_name("Signifer")
        self.set_accels_for_action("window.close", ["<Control>q"])
        self.set_accels_for_action("win.close-top", ["<Control>w"])
        self.set_accels_for_action("win.shortcuts", ["<Control>question"])
        for number, page in enumerate(PAGES, 1):
            self.set_accels_for_action(f"win.page::{page}", [f"<Control>{number}"])

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()


if __name__ == "__main__":
    app = App()
    status = app.run(sys.argv)
    if app.restarting:
        os.execv(sys.executable, [sys.executable, "-m", "signifer.ui"])
    sys.exit(status)
