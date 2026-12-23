"""Settings that need the user's password: more power, own limits, and switches in the firmware."""
from gi.repository import Adw, Gtk

from .pages import ADVANCED, ADVANCED_SETUP, Page, group, setup_row

LIMITS = {  # name: title and unit
    "ppt_pl1_spl": ("CPU power, lasting", "watts"),
    "ppt_pl2_sppt": ("CPU power, short bursts", "watts"),
    "gpu_nv_ctgp": ("NVIDIA GPU power", "watts"),
    "cpu_temp": ("CPU temperature limit", "°C"),
    "gpu_temp": ("NVIDIA GPU temperature limit", "°C"),
}
SWITCHES = {
    "fast_charging": ("Fast charging", "Warms the battery more, which wears it sooner"),
    "fn_lock": ("Fn lock", "The same as pressing Fn+Esc"),
    "usb_charging": ("Charge other devices while off", "Keeps power on the USB port with the battery symbol"),
}


class AdvancedDialog(Adw.Dialog):
    def __init__(self, window):
        super().__init__(title="Advanced Settings", content_width=520, content_height=720)
        self._window, self._updating, self._advanced = window, False, None
        self._message = Adw.Banner(use_markup=False)
        self._setup = group(setup_row(window, ADVANCED_SETUP))

        self._power = {}
        for mode, detail in (("max-power", "The highest speed the laptop allows, and the loudest fan"),
                             ("custom", "Uses the limits below")):
            row = Adw.SwitchRow(title=ADVANCED[mode], subtitle=detail)
            row.connect("notify::active", self._power_chosen, mode)
            self._power[mode] = row
        self._power_group = group(*self._power.values(), title="More Power", description=(
            "Needs the charger. Ends when you unplug or choose a normal power mode. "
            "Smart Cooling rests meanwhile, but the laptop still protects itself from heat."))

        self._limits = {}
        for name, (title, unit) in LIMITS.items():
            row = Adw.SpinRow.new_with_range(0, 1, 1)
            row.set_title(f"{title} ({unit})")
            row.set_numeric(True)
            row.connect("notify::value", self._limit_changed)
            self._limits[name] = row
        self._apply = Adw.ButtonRow(title="Apply Limits")
        self._apply.connect("activated", lambda _: self._use_custom())
        self._limits_group = group(*self._limits.values(), self._apply, title="Limits", description=(
            "The laptop decides the lowest and highest values. More power means more heat and noise."))

        self._switches = {}
        for name, (title, detail) in SWITCHES.items():
            row = Adw.SwitchRow(title=title, subtitle=detail)
            row.connect("notify::active", lambda row, _, name=name: self._send({name: row.get_active()}))
            self._switches[name] = row
        self._switches_group = group(*self._switches.values(), title="Other")
        self._reset = Adw.ButtonRow(title="Reset Everything Here")
        self._reset.add_css_class("destructive-action")
        self._reset.connect("activated", lambda _: self._send({"reset": True}))
        self._reset_group = group(self._reset)

        view = Adw.ToolbarView(content=Page(self._setup, self._power_group, self._limits_group,
                                            self._switches_group, self._reset_group))
        view.add_top_bar(Adw.HeaderBar())
        view.add_top_bar(self._message)
        self.set_child(view)
        self._groups = self._power_group, self._limits_group, self._switches_group, self._reset_group
        self._setup.set_visible(False)
        self._allow(False)
        self._load()

    def _load(self, problem=None):
        def show(advanced, error):
            self._message.set_title(problem or error or "")
            self._message.set_revealed(bool(problem or error))
            if not error:
                self._show(advanced)
        self._window.get_advanced(show)

    def _show(self, advanced):
        self._advanced, self._updating = advanced, True
        limited = bool(self._window.state["charge_limit"])
        self._setup.set_visible(not advanced["available"])
        self._allow(advanced["available"])
        for mode, row in self._power.items():
            row.set_active(advanced["mode"] == mode)
        self._power["custom"].set_visible(bool(advanced["limits"]))
        self._limits_group.set_visible(bool(advanced["limits"]))
        for name, row in self._limits.items():
            limit = advanced["limits"].get(name)
            row.set_visible(bool(limit))
            if limit:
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
            self._allow(False)
            self._window.end_advanced_mode(self._load)
        elif mode == "custom":
            self._use_custom()
        else:
            self._send({"mode": mode})

    def _send(self, change):
        if self._updating:
            return
        self._allow(False)
        self._message.set_title("Waiting for your password")
        self._message.set_revealed(True)
        self._window.set_advanced(change, self._load)
