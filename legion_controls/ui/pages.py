"""Home, Battery and Performance."""
from gi.repository import Adw, Gtk

PROFILES = {
    "power-saver": ("Power Saver", "Quiet and cool, with the longest battery life"),
    "balanced": ("Balanced", "A good fit for everyday work"),
    "performance": ("Performance", "Full speed, with more heat and fan noise"),
}
FIRMWARE = {"low-power": "power-saver", "quiet": "power-saver"}  # firmware's words for our modes


def show(value, template: str) -> str:
    return "Unavailable" if value is None else template.format(value)


def duration(minutes: int | None) -> str:
    if minutes is None:
        return "Unavailable"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def mode_name(mode: str) -> str:
    return PROFILES[mode][0] if mode in PROFILES else mode.replace("-", " ").capitalize()


def firmware_mode(state: dict) -> str | None:
    mode = state["reading"]["firmware_profile"]
    return FIRMWARE.get(mode, mode)


def battery_status(reading: dict) -> str:
    if reading["charging"]:
        return "Charging"
    return {True: "Plugged in, not charging", False: "On battery", None: ""}[reading["on_ac"]]


def time_left(reading: dict, limited: bool) -> tuple[str, str]:
    if reading["charging"] and limited:
        return "Time until full", "Stops at the limit"
    if reading["charging"]:
        return "Time until full", duration(reading["battery_minutes"])
    if reading["on_ac"]:
        return "Time left", "Plugged in"
    return "Time left", duration(reading["battery_minutes"])


class ValueRow(Adw.ActionRow):
    def __init__(self, title, icon=None):
        super().__init__(title=title, use_markup=False)
        if icon:
            self.add_prefix(Gtk.Image(icon_name=icon))
        self._value = Gtk.Label(css_classes=["numeric"])
        self.add_suffix(self._value)

    def set_value(self, text):
        self._value.set_label(text)
        self._value.set_css_classes(["numeric", "dim-label"] if text == "Unavailable" else ["numeric"])
        self.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])


def group(*rows, **properties) -> Adw.PreferencesGroup:
    result = Adw.PreferencesGroup(**properties)
    for row in rows:
        result.add(row)
    return result


class Page(Adw.Bin):
    """A scrolling column of groups."""
    width = 600

    def __init__(self, *children):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                      margin_top=24, margin_bottom=24, margin_start=12, margin_end=12)
        for child in children:
            box.append(child)
        super().__init__(vexpand=True, child=Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            child=Adw.Clamp(maximum_size=self.width, tightening_threshold=self.width, child=box)))


class HomePage(Page):
    def __init__(self, window):
        self._fix = None  # the mode the insight's button selects
        self._insight = Adw.ActionRow(use_markup=False)
        self._insight.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
        self._button = Gtk.Button(valign=Gtk.Align.CENTER)
        self._button.connect("clicked", lambda *_: window.set_profile(self._fix))
        self._insight.add_suffix(self._button)
        self._insight_group = group(self._insight, visible=False)

        self._battery = ValueRow("Battery", "battery-symbolic")
        self._power = ValueRow("Power draw", "ac-adapter-symbolic")
        self._cpu = ValueRow("CPU temperature", "power-profile-performance-symbolic")
        self._fan = ValueRow("Fan", "weather-windy-symbolic")
        self._gpu = ValueRow("NVIDIA graphics", "video-display-symbolic")
        super().__init__(self._insight_group, group(self._battery, self._power, title="Power"),
                         group(self._cpu, self._fan, self._gpu, title="System"))

    def update(self, state):
        reading = state["reading"]
        self._battery.set_value(show(reading["battery_pct"], "{}%"))
        self._battery.set_subtitle(battery_status(reading))
        self._power.set_title("Charging power" if reading["charging"] else "Power draw")
        self._power.set_value(show(reading["battery_w"], "{:.1f} W"))
        self._cpu.set_value(show(reading["cpu_c"], "{:.0f} °C"))
        self._fan.set_value(show(reading["fan_rpm"], "{} RPM"))
        self._gpu.set_value({True: "Awake", False: "Asleep", None: "Unavailable"}[reading["gpu_awake"]])
        self._gpu.set_subtitle({True: "Using extra power", False: "Saving power", None: ""}[reading["gpu_awake"]])

        selected, actual = state["profile"], firmware_mode(state)
        if selected == "performance" and reading["on_ac"] is False:
            self._advise("Performance is on while on battery", "This drains the battery faster.",
                         "Use Balanced", "balanced")
        elif selected and actual and selected != actual:
            self._advise("The selected mode is not active",
                         f"{mode_name(selected)} is selected, but the laptop is using {mode_name(actual)}.",
                         "Apply Again", selected)
        else:
            self._insight_group.set_visible(False)

    def _advise(self, title, detail, action, profile):
        self._fix = profile
        self._insight.set_title(title)
        self._insight.set_subtitle(detail)
        self._button.set_label(action)
        self._insight_group.set_visible(True)


class BatteryPage(Page):
    def __init__(self, window):
        self._limit = Adw.SwitchRow(title="Limit charging")
        self._limit.connect("notify::active", lambda row, _: window.set_charge_limit(row.get_active()))
        self._level = ValueRow("Level")
        self._time = ValueRow("Time left")
        self._health = ValueRow("Health")
        self._health.set_subtitle("Capacity compared with new")
        self._cycles = ValueRow("Charge cycles")
        super().__init__(group(self._level, self._time, title="Now"),
                         group(self._limit, title="Charging"),
                         group(self._health, self._cycles, title="Condition"))

    def update(self, state):
        reading, limit = state["reading"], state["charge_limit"]
        self._limit.set_active(bool(limit))
        self._limit.set_sensitive(limit is not None)
        self._limit.set_subtitle("Unavailable" if limit is None else
                                 "Stops before full, so the battery lasts more years")
        self._level.set_value(show(reading["battery_pct"], "{}%"))
        self._level.set_subtitle(battery_status(reading))
        title, value = time_left(reading, bool(limit))
        self._time.set_title(title)
        self._time.set_value(value)
        self._health.set_value(show(reading["battery_health_pct"], "{:.0f}%"))
        self._cycles.set_value(show(reading["battery_cycles"], "{}"))


class PerformancePage(Page):
    def __init__(self, window):
        self._modes = {}
        self._modes_group = Adw.PreferencesGroup(title="Power Mode")
        first = None
        for profile, (title, detail) in PROFILES.items():
            check = Gtk.CheckButton(group=first, valign=Gtk.Align.CENTER)
            first = first or check
            check.connect("toggled", lambda c, p=profile: c.get_active() and window.set_profile(p))
            row = Adw.ActionRow(title=title, subtitle=detail, activatable_widget=check)
            row.add_prefix(check)
            row.add_suffix(Gtk.Image(icon_name=f"power-profile-{profile}-symbolic", css_classes=["dim-label"]))
            self._modes_group.add(row)
            self._modes[profile] = check
        self._firmware = ValueRow("Mode the laptop is using")
        self._cpu = ValueRow("CPU temperature")
        self._fan = ValueRow("Fan")
        super().__init__(self._modes_group, group(self._firmware, self._cpu, self._fan, title="Now"))

    def update(self, state):
        reading = state["reading"]
        unavailable = "power" in state["errors"]
        self._modes_group.set_sensitive(not unavailable)
        self._modes_group.set_description(
            "Unavailable" if unavailable else None if state["profile"] else "Another TuneD profile is active")
        for profile, check in self._modes.items():
            check.set_active(profile == state["profile"])
        firmware = firmware_mode(state)
        self._firmware.set_value("Unavailable" if firmware is None else mode_name(firmware))
        self._cpu.set_value(show(reading["cpu_c"], "{:.0f} °C"))
        self._fan.set_value(show(reading["fan_rpm"], "{} RPM"))
