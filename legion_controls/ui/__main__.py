"""python3 -m legion_controls.ui"""
import os
import sys

import gi

os.environ.setdefault("GSK_RENDERER", "gl")  # GTK's default, Vulkan, keeps the NVIDIA GPU awake
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from .. import bus
from .window import Window


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=bus.APP_ID)
        GLib.set_application_name("Legion Controls")
        self.set_accels_for_action("window.close", ["<Control>w", "<Control>q"])

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
