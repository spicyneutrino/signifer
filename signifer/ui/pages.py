"""Battery, Power, and the pieces every page is built from."""
import time

from gi.repository import Adw, GLib, Gtk, Pango

from ..model import SCRIPTS
from .chart import History

PROFILES = {
    "power-saver": ("Power Saver", "Quiet and cool, with the longest battery life"),
    "balanced": ("Balanced", "A good fit for everyday work"),
    "performance": ("Performance", "Full speed, with more heat and fan noise"),
}
SETUP = f"sudo {SCRIPTS}/setup-cooling.sh"
ADVANCED_SETUP = f"sudo {SCRIPTS}/setup-advanced.sh"
ADVANCED = {"max-power": "Max Power", "custom": "Custom Limits"}  # firmware modes beyond our three
SLEEPS_SHOWN = 5
MUCH_SLEEP_W = 1
MIN_PCT = 5  # below this, a whole percentage is too coarse to tell how much a full battery holds
FIRMWARE = {"low-power": "power-saver", "quiet": "power-saver"}  # firmware's words for our modes

WHEN = {"game": "a game is running", "battery_below": "the battery went below {percent}%",
        "time": "it is between {start} and {end}", "battery": "the laptop is on battery",
        "ac": "the charger is connected"}


def underlined(title: str, letter: str) -> str:
    """The title with its access key marked, for titles that are also shown elsewhere."""
    return title.replace(letter, f"_{letter}", 1)


def show(value, template: str) -> str:
    return "Unavailable" if value is None else template.format(value)


def duration(minutes: int | None) -> str:
    if minutes is None:
        return "Unavailable"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def sleep_texts(sleep: dict) -> tuple[str, str, str]:
    """Title, subtitle and value for the row of one sleep."""
    start, end = time.localtime(sleep["start"]), time.localtime(sleep["end"])
    detail = f"{duration(round(sleep['asleep_s'] / 60))} asleep, {show(sleep['watts'], '{:.1f} W on average')}"
    if (sleep["watts"] or 0) > MUCH_SLEEP_W:
        detail += "\nMore than usual for sleep"
    return (time.strftime("%a %-d %b, %H:%M", start) + time.strftime(" to %H:%M", end), detail,
            show(sleep["lost_pct"], "{:.1f}% lost"))


def active_scene(state: dict) -> tuple[dict | None, dict | None]:
    """The active rule and its scene."""
    rule = next((r for r in state["rules"] if r["trigger"] == state["active_rule"]), None)
    return rule, rule and next((s for s in state["scenes"] if s["id"] == rule["scene"]), None)


def set_by(state: dict, name: str) -> str | None:
    """Which rule holds this setting now, for the row that shows it."""
    rule, scene = active_scene(state)
    if scene and name in state["held"]:
        return f"Set by {scene['name']}, because {WHEN[rule['trigger']].format(**rule)}"
    return None


def mode_reason(state: dict) -> str:
    """Why the mode in use is not simply the chosen one."""
    if not state["reading"]["firmware_profile"] or state["cooling"]["problem"]:
        return ""  # unknown, or the Smart Cooling row explains it
    if state["cooling"]["level"]:
        return "Smart Cooling is easing it until the CPU cools down"
    if state["reading"]["firmware_profile"] in ADVANCED:
        return "From Advanced Settings or a scene’s limits"
    return ""


def mode_name(mode: str) -> str:
    return PROFILES[mode][0] if mode in PROFILES else ADVANCED.get(mode) or mode.replace("-", " ").capitalize()


def firmware_mode(state: dict) -> str | None:
    mode = state["reading"]["firmware_profile"]
    return FIRMWARE.get(mode, mode)


def cooling_status(cooling: dict) -> str:
    if cooling["problem"]:
        return cooling["problem"]
    if cooling["level"]:
        return {"warm": "Warm: still in Performance, with less CPU boost.",
                "hot": "Hot: using Balanced without CPU boost."}[cooling["level"]] + (
                    " GNOME’s power menu may show no mode until this ends.")
    if not cooling["supported"]:
        return "Needs TuneD, which is not running on this system"
    if not cooling["available"]:
        return "Not set up yet"
    if not cooling["enabled"]:
        return "Off"
    if cooling["paused"]:
        return "Paused for 10 minutes, because you changed the power mode"
    return "Watching the temperature"


def battery_status(reading: dict) -> str:
    if reading["charging"]:
        return "Charging"
    return {True: "Plugged in, not charging", False: "On battery", None: ""}[reading["on_ac"]]


def time_left(reading: dict, recent: dict | None, target: int | None) -> tuple[str, str, str] | None:
    """Title, subtitle and value, or None when it cannot be known. recent is from the History JSON in bus.py.
    target is the percentage where charging stops, or None when nobody knows."""
    charging, energy, percent = reading["charging"], reading["battery_wh"], reading["battery_pct"]
    # recent can be a minute old, from before the charger was plugged in or out.
    if not recent or energy is None or not recent["charging"] == charging == reading["on_ac"]:
        return None
    title, detail = "Time left", f"At {recent['watts']:.1f} W, the average of the last {recent['minutes']} minutes"
    if charging:
        if percent is None or target is None or not MIN_PCT <= percent < target:
            return None
        energy *= (target - percent) / percent
        title = "Time until the charge limit" if target < 100 else "Time until full"
        detail += "" if target < 100 else ". Charging slows down near full, so it can take longer"
    minutes = 5 * round(12 * energy / recent["watts"])
    return title, detail, f"About {duration(minutes)}" if minutes else "Less than 5 min"


def set_classes(widget, classes: list[str]) -> None:
    """GTK draws the page again when classes are set, even if they are the same."""
    if set(widget.get_css_classes()) != set(classes):
        widget.set_css_classes(classes)


class ValueRow(Adw.ActionRow):
    def __init__(self, title):
        super().__init__(title=title, use_markup=False)
        self._value = Gtk.Label(css_classes=["numeric"])
        self.add_suffix(self._value)
        self.reset_relation(Gtk.AccessibleRelation.LABELLED_BY)  # it would hide the name that has the value

    def set_value(self, text):
        self._value.set_label(text)
        set_classes(self._value, ["numeric", "dim-label"] if text == "Unavailable" else ["numeric"])
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{self.get_title()}, {text}"])


class ValueCard(Gtk.FlowBoxChild):
    """One reading, with its value in large type."""

    def __init__(self, title, icon=None):
        super().__init__(css_classes=["card", "reading"], focusable=False, can_target=False,  # or it lights up under the pointer
                         accessible_role=Gtk.AccessibleRole.GROUP)
        self._title, self._value, self._detail = (
            Gtk.Label(xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR) for _ in range(3))
        self._title.set_label(title)
        self._title.set_css_classes(["dim-label"])
        self._detail.set_css_classes(["caption", "dim-label"])
        self._detail.set_visible(False)
        top = Gtk.Box(spacing=6)
        if icon:
            top.append(Gtk.Image(icon_name=icon, css_classes=["dim-label"]))
        top.append(self._title)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        for child in (top, self._value, self._detail):
            box.append(child)
        self.set_child(box)

    def limit_width(self):
        """A long detail must not change how many cards fit in a line."""
        for label in (self._title, self._value, self._detail):
            label.set_max_width_chars(15)

    def show_value(self, text, detail="", title=None):
        if title:
            self._title.set_label(title)
        self._value.set_label(text)
        set_classes(self._value, ["title-4", "dim-label"] if text == "Unavailable" else ["title-2", "numeric"])
        self._detail.set_label(detail)
        self._detail.set_visible(bool(detail))
        self.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                             [f"{self._title.get_label()}, {text}", detail])


def readings(*cards, **properties) -> Adw.PreferencesGroup:
    box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=12, row_spacing=12,
                      min_children_per_line=2, max_children_per_line=len(cards),
                      can_focus=False)  # without a card that takes focus, it would stop Tab here
    for card in cards:
        if len(cards) > 2:
            card.limit_width()
        box.append(card)
    return group(box, **properties)


def group(*rows, **properties) -> Adw.PreferencesGroup:
    result = Adw.PreferencesGroup(**properties)
    for row in rows:
        result.add(row)
    return result


def add_button(name, act) -> Gtk.Button:
    button = Gtk.Button(icon_name="list-add-symbolic", tooltip_text=name, css_classes=["flat"], valign=Gtk.Align.CENTER)
    button.update_property([Gtk.AccessibleProperty.LABEL], [name])
    button.connect("clicked", lambda _: act())
    return button


def setup_row(window, command: str, title="To set it up, run this once in a terminal") -> Adw.ActionRow:
    row = Adw.ActionRow(use_markup=False, title=title, subtitle=command, subtitle_selectable=True)
    copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy Command",
                      valign=Gtk.Align.CENTER, css_classes=["flat"])
    copy.connect("clicked", lambda _: window.copy(command))
    row.add_suffix(copy)
    return row


def match_rows(rows: dict, ids: list, add, remove) -> None:
    """Add and remove rows until they match ids. Rows that stay keep their keyboard focus."""
    kept = [id for id in rows if id in ids]
    if ids[:len(kept)] != kept:
        kept = []
    for id in rows.keys() - set(kept):
        remove(rows.pop(id))
    for id in ids[len(kept):]:
        rows[id] = add(id)


class Choice(Adw.ComboRow):
    """A list of labels, each standing for a value."""

    def __init__(self, title, chosen):
        super().__init__(title=title, use_underline=True, use_markup=False)
        self._options = []
        self.connect("notify::selected", lambda *_: chosen(self.value))

    def offer(self, options: list[tuple[str, object]], value) -> None:
        """value must be one of the options."""
        if options != self._options:
            self._options = options
            self.set_model(Gtk.StringList.new([label for label, _ in options]))
        self.set_selected([v for _, v in options].index(value))

    @property
    def value(self):
        index = self.get_selected()
        return self._options[index][1] if index < len(self._options) else None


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


class TwoColumnPage(Page):
    """Two columns of groups, or one below the other in a narrow window."""
    width = 860

    def __init__(self, *columns):
        self._columns = Gtk.Box(spacing=24, homogeneous=True)
        for children in columns:
            column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
            for child in children:
                column.append(child)
            self._columns.append(column)
        super().__init__(self._columns)

    def set_narrow(self, narrow):
        self._columns.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)
        self._columns.set_homogeneous(not narrow)


class BatteryPage(TwoColumnPage):
    def __init__(self, window):
        self._limit = Adw.SwitchRow(title="_Limit Charging", use_underline=True, use_markup=False)
        self._limit.connect("notify::active", lambda row, _: window.set_charge_limit(row.get_active()))
        self._full_once = Adw.SwitchRow(title="Charge to _Full Once", use_underline=True,
                                        subtitle="Turns itself off when the battery is full or you unplug")
        self._full_once.connect("notify::active", lambda row, _: window.set_charge_full_once(row.get_active()))
        self._level = ValueCard("Level")
        self._time = ValueCard("Time left")
        self._recent = None
        self._health = ValueCard("Health")
        self._cycles = ValueCard("Charge cycles")
        # UPower records a level only when it changes, and averages neighbours.
        self._history = History("Battery level", "%", (0, 50, 100), ("lowest", min), steady=1.5)
        self._history_group = group(self._history, title="Last 24 Hours")
        self._sleeps = [ValueRow("") for _ in range(SLEEPS_SHOWN)]
        self._no_sleeps = Adw.ActionRow(title="No sleep on battery recorded yet")
        self._sleeps_group = group(self._no_sleeps, *self._sleeps, title="Sleep", visible=False,
                                   description="What the battery lost while the laptop slept unplugged")
        super().__init__((readings(self._level, self._time, title="Now"),
                          group(self._limit, self._full_once, title="Charging"),
                          readings(self._health, self._cycles, title="Condition")),
                         (self._history_group, self._sleeps_group))

    def update(self, state):
        reading, limit, once = state["reading"], state["charge_limit"], state["charge_full_once"]
        stop = f"at {state['charge_limit_pct']}%" if state["charge_limit_pct"] else "before full"
        self._limit.set_active(bool(limit))
        self._limit.set_sensitive(limit is not None)
        self._limit.set_subtitle("Unavailable" if limit is None else "Comes back after this full charge" if once else
                                 set_by(state, "charge_limit") or f"Stops {stop}, so the battery lasts more years")
        self._full_once.set_active(once)
        self._full_once.set_visible(bool(limit))
        self._level.show_value(show(reading["battery_pct"], "{}%"), battery_status(reading))
        self._reading, self._target = reading, state["charge_limit_pct"] if limit and not once else 100
        self._update_time()
        self._health.show_value(show(reading["battery_health_pct"], "{:.0f}%"), "Capacity compared with new")
        self._cycles.show_value(show(reading["battery_cycles"], "{}"))

    def _update_time(self):
        texts = time_left(self._reading, self._recent, self._target)
        self._time.set_visible(bool(texts))
        self._time.get_parent().set_min_children_per_line(2 if texts else 1)
        self._time.get_parent().set_max_children_per_line(2 if texts else 1)
        if texts:
            title, detail, value = texts
            self._time.show_value(value, detail, title)

    def show_history(self, history, error):
        self._recent = history and history["recent"]
        self._update_time()
        self._history.show_points(history and history["battery"], error)
        self._sleeps_group.set_visible(not error)
        if error:
            return
        sleeps = history["sleeps"][:-SLEEPS_SHOWN - 1:-1]
        self._no_sleeps.set_visible(not sleeps)
        for row, sleep in zip(self._sleeps, sleeps + [None] * SLEEPS_SHOWN):
            row.set_visible(bool(sleep))
            if sleep:
                title, detail, lost = sleep_texts(sleep)
                row.set_title(title)
                row.set_subtitle(detail)
                row.set_value(lost)


class PerformancePage(TwoColumnPage):
    def __init__(self, window):
        self._modes = {}
        self._modes_group = Adw.PreferencesGroup(title="Power Mode")
        first = None
        for (profile, (title, detail)), letter in zip(PROFILES.items(), "SBP"):
            check = Gtk.CheckButton(group=first, valign=Gtk.Align.CENTER)
            first = first or check
            check.connect("toggled", lambda c, p=profile: c.get_active() and window.set_profile(p))
            row = Adw.ActionRow(title=underlined(title, letter), use_underline=True, subtitle=detail,
                                activatable_widget=check)
            row.add_prefix(check)
            row.add_suffix(Gtk.Image(icon_name=f"power-profile-{profile}-symbolic", css_classes=["dim-label"]))
            self._modes_group.add(row)
            self._modes[profile] = check
        self._cooling = Adw.SwitchRow(title="Smart _Cooling", use_underline=True, use_markup=False)
        self._cooling.connect("notify::active", lambda row, _: window.set_cooling(row.get_active()))
        self._setup = setup_row(window, SETUP)
        self._refresh = Choice("_Refresh rate", window.set_refresh)
        self._firmware = ValueRow("Mode in use")
        self._modes_group.add(self._firmware)
        self._cpu = ValueCard("CPU temperature")
        self._fan = ValueCard("Fan")
        self._history = History("CPU temperature", " °C", (20, 60, 100), ("highest", max))
        self._history_group = group(self._history, title="CPU Temperature")
        advanced = Adw.ActionRow(title="_Advanced Settings", use_underline=True, activatable=True,
                                 subtitle="More power, limits, fast charging and firmware switches")
        advanced.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        advanced.connect("activated", lambda _: window.show_advanced())
        super().__init__((self._modes_group, group(
            self._cooling, self._setup, title="Cooling", description=(
                "When the CPU stays hot, the laptop eases off for a while, then returns to your mode")),
            group(self._refresh, title="Screen")),
            (readings(self._cpu, self._fan, title="Now"), self._history_group, group(advanced)))

    def update(self, state):
        reading = state["reading"]
        unavailable = "power" in state["errors"]
        self._modes_group.set_sensitive(not unavailable)
        holder = state.get("mode_holder")  # missing from an older service
        self._modes_group.set_description(
            "Unavailable" if unavailable else "Another TuneD profile is active" if not state["profile"] else
            GLib.markup_escape_text(f"Set by {holder} for now. The mode you had comes back afterwards" if holder
                                    else set_by(state, "profile") or ""))
        for profile, check in self._modes.items():
            check.set_active(profile == state["profile"])
            check.get_ancestor(Adw.ActionRow).set_sensitive(profile in state["profiles"])
        cooling = state["cooling"]
        self._cooling.set_active(cooling["enabled"])
        self._cooling.set_sensitive(cooling["available"] or cooling["enabled"])
        self._cooling.set_subtitle(cooling_status(cooling))
        self._setup.set_visible(cooling["supported"] and not cooling["available"])
        hz = state["refresh_hz"]
        rates = sorted({*state["refresh_rates"], hz} - {None})
        self._refresh.offer([(f"{rate} Hz", rate) for rate in rates] if hz else [("Unavailable", None)], hz)
        self._refresh.set_sensitive(hz is not None)
        self._refresh.set_subtitle(
            set_by(state, "refresh_hz") or "" if hz else "Needs GNOME, and the laptop’s own screen turned on")
        firmware = firmware_mode(state)
        self._firmware.set_value("Unavailable" if firmware is None else mode_name(firmware))
        self._firmware.set_subtitle(mode_reason(state))
        self._cpu.show_value(show(reading["cpu_c"], "{:.0f} °C"))
        self._fan.show_value(show(reading["fan_rpm"], "{} RPM"))

    def show_history(self, history, error):
        points = history and history["temperature"]
        # The service only has readings from the time you logged in.
        whole_day = bool(points) and points[0][0] < time.time() - 23.5 * 3600
        self._history_group.set_description("Last 24 hours" if whole_day else "Since you logged in")
        self._history.show_points(points, error, "over 24 hours" if whole_day else "since you logged in")
