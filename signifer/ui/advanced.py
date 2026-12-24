"""Settings that need the user's password: more power, own limits, and switches in the firmware."""
from gi.repository import Adw, GLib, Gtk

from .pages import ADVANCED, ADVANCED_SETUP, Page, group, setup_row

REFRESH_SECONDS = 2
LIMITS = {  # name: title and unit
    "ppt_pl1_spl": ("CPU power, _lasting", "watts"),
    "ppt_pl2_sppt": ("CPU power, short _bursts", "watts"),
    "gpu_nv_ctgp": ("_NVIDIA GPU power", "watts"),
    "cpu_temp": ("CPU _temperature limit", "°C"),
    "gpu_temp": ("NVIDIA _GPU temperature limit", "°C"),
}
SWITCHES = {
    "fast_charging": ("_Fast Charging", "Warms the battery more, which wears it sooner"),
    "fn_lock": ("Fn Loc_k", "The same as pressing Fn+Esc"),
    "usb_charging": ("Charge _Other Devices While Off", "Keeps power on the USB port with the battery symbol"),
}


class AdvancedDialog(Adw.Dialog):
    def __init__(self, window):
        super().__init__(title="Advanced Settings", content_width=520, content_height=720)
        self._window, self._updating, self._busy = window, False, True
        self._focused = None  # what had the focus before a change
        self._message = Adw.Banner(use_markup=False)
        self._setup = group(setup_row(self, ADVANCED_SETUP))

        self._power = {}
        for mode, detail in (("max-power", "The highest speed the laptop allows, and the loudest fan"),
                             ("custom", "Uses the limits below")):
            row = Adw.SwitchRow(title=f"_{ADVANCED[mode]}", use_underline=True, subtitle=detail)
            row.connect("notify::active", self._power_chosen, mode)
            self._power[mode] = row
        self._power_group = group(*self._power.values(), title="More Power", description=(
            "Needs the charger. Ends when you unplug or choose a normal power mode. "
            "Smart Cooling rests meanwhile, but the laptop still protects itself from heat."))

        self._limits = {}
        for name, (title, unit) in LIMITS.items():
            row = Adw.SpinRow.new_with_range(0, 1, 1)
            row.set_title(f"{title} ({unit})")
            row.set_use_underline(True)
            row.set_numeric(True)
            row.set_accessible_role(Gtk.AccessibleRole.GROUP)  # libadwaita hides this kind of row from screen readers
            row.connect("notify::value", self._limit_changed)
            self._limits[name] = row
        self._apply = Adw.ButtonRow(title="_Apply Limits", use_underline=True)
        self._apply.connect("activated", lambda _: self._use_custom())
        self._limits_group = group(*self._limits.values(), self._apply, title="Limits", description=(
            "The laptop decides the lowest and highest values. More power means more heat and noise."))

        self._switches = {}
        for name, (title, detail) in SWITCHES.items():
            row = Adw.SwitchRow(title=title, use_underline=True, subtitle=detail)
            row.connect("notify::active", lambda row, _, name=name: self._send({name: row.get_active()}))
            self._switches[name] = row
        self._switches_group = group(*self._switches.values(), title="Other")
        self._reset = Adw.ButtonRow(title="_Reset Everything Here", use_underline=True)
        self._reset.add_css_class("destructive-action")
        self._reset.connect("activated", lambda _: self._send({"reset": True}))
        self._reset_group = group(self._reset)

        view = Adw.ToolbarView(content=Page(self._setup, self._power_group, self._limits_group,
                                            self._switches_group, self._reset_group))
        view.add_top_bar(Adw.HeaderBar())
        view.add_top_bar(self._message)
        self._toasts = Adw.ToastOverlay(child=view)
        self.set_child(self._toasts)
        self._groups = self._power_group, self._limits_group, self._switches_group, self._reset_group
        self._setup.set_visible(False)
        self._allow(False)
        self._load(limits=True)
        # Fn+Esc, unplugging and Fn+Q change these too, and not all of them send a signal.
        timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self._follow)
        self.connect("closed", lambda _: GLib.source_remove(timer))

    def copy(self, text):
        self.get_clipboard().set(text)
        self._toasts.add_toast(Adw.Toast(title="Copied"))
        self._window.say("Copied")

    def _load(self, problem=None, limits=False):
        """After opening, and after every change. limits also puts the limits back to what is in use."""
        def show(advanced, error):
            self._busy = False
            self._tell(problem or error)
            if not error:
                self._show(advanced, limits)
            if self._focused:
                self._focused.grab_focus()
                self._focused = None
        self._window.get_advanced(show)

    def _follow(self):
        def show(advanced, error):
            if self._busy:
                return
            if error:
                self._allow(False)
            else:
                self._show(advanced, limits=False)
        if not self._busy and self.get_mapped() and not self._window.is_suspended():
            self._window.get_advanced(show)
        return GLib.SOURCE_CONTINUE

    def _show(self, advanced, limits):
        self._updating = True
        limited = bool(self._window.state["charge_limit"])
        self._setup.set_visible(advanced["supported"] and not advanced["available"])
        self._allow(advanced["supported"] and advanced["available"])
        if not advanced["supported"]:
            self._tell("These settings only work on the Legion 5 16IRX9 (83DG)")
        for mode, row in self._power.items():
            row.set_active(advanced["mode"] == mode)
        self._power["custom"].set_visible(bool(advanced["limits"]))
        self._limits_group.set_visible(bool(advanced["limits"]))
        for name, row in self._limits.items():
            limit = advanced["limits"].get(name)
            row.set_visible(bool(limit))
            if limit and limits:
                row.get_adjustment().configure(limit["value"], limit["min"], limit["max"], 1, 5, 0)
                row.set_subtitle(f"Normally {limit['default']}, from {limit['min']} to {limit['max']}")
        for name, row in self._switches.items():
            row.set_visible(advanced[name] is not None)
            row.set_active(bool(advanced[name]))
        self._switches["fast_charging"].set_sensitive(not limited)
        self._switches["fast_charging"].set_subtitle(
            "Turn off the charge limit first" if limited else SWITCHES["fast_charging"][1])
        self._updating = False
        self._limit_changed()

    def _allow(self, allowed):
        for part in self._groups:
            part.set_sensitive(allowed)

    def _limit_changed(self, *_):
        """The short CPU limit is never below the lasting one."""
        if self._updating:
            return
        lasting, burst = self._limits["ppt_pl1_spl"], self._limits["ppt_pl2_sppt"]
        if burst.get_visible() and burst.get_value() < lasting.get_value():
            burst.set_value(lasting.get_value())

    def _use_custom(self):
        for row in self._limits.values():
            row.update()  # a number that is still being typed counts too
        self._send({"mode": "custom", "limits": {
            name: round(row.get_value()) for name, row in self._limits.items() if row.get_visible()}})

    def _power_chosen(self, row, _, mode):
        if self._updating:
            return
        if not row.get_active():
            self._wait("Changing the power mode")
            self._window.end_advanced_mode(self._load)
        elif mode == "custom":
            self._use_custom()
        else:
            self._send({"mode": mode})

    def _send(self, change):
        if self._updating:
            return
        self._wait("Waiting for your password")
        # A refused change keeps the limits being edited, and so does one that has nothing to do with them.
        self._window.set_advanced(change, lambda error: self._load(
            error, limits=not error and ("limits" in change or "reset" in change)))

    def _wait(self, message):
        self._busy = True
        self._focused = self._window.get_focus()
        self._allow(False)
        self._tell(message)

    def _tell(self, message):
        if message and (message != self._message.get_title() or not self._message.get_revealed()):
            self._window.say(message)
        self._message.set_title(message or "")
        self._message.set_revealed(bool(message))
