"""Home: scenes, the active rule, insights and live readings."""
import time

from gi.repository import Adw, Gtk, Pango

from .automation import animation_names, matches, possible, summary
from .pages import (ADVANCED, WHEN, Page, ValueCard, active_scene, battery_status, firmware_mode, group, match_rows,
                    mode_name, readings, show)
from .updates import UpdateCard

MOST_INSIGHTS = 2
SMOOTH_HZ = 60  # lower rates save little and look rough


class Heat:
    """Whether the CPU is hot, without changing its mind at every spike."""
    HOT_C, COOL_C, SECONDS = 85, 75, 10

    def __init__(self):
        self.hot = False
        self._since = None  # when the temperature began to disagree

    def update(self, cpu_c: float | None, now: float) -> bool:
        if (cpu_c is not None and cpu_c > (self.COOL_C if self.hot else self.HOT_C)) == self.hot:
            self._since = None
        elif self._since is None:
            self._since = now
        elif now - self._since >= self.SECONDS:
            self.hot, self._since = not self.hot, None
        return self.hot


def listed(names: list[str]) -> str:
    more = len(names) - 3
    return ", ".join(names[:3]) + (f" and {more} more" if more > 0 else "")


def insights(state: dict, hot: bool) -> dict[str, tuple]:
    """What is worth telling the user, by kind, as the texts and value for its row."""
    reading, cooling = state["reading"], state["cooling"]
    selected, actual, on_battery = state["profile"], firmware_mode(state), reading["on_ac"] is False
    found = {}
    # Smart Cooling runs the laptop in another mode on purpose.
    if selected and actual and selected != actual and not cooling["level"] and actual not in ADVANCED:
        found["mismatch"] = ("The selected mode is not active",
                             f"{mode_name(selected)} is selected, but the laptop is using {mode_name(actual)}",
                             "_Apply Again", selected)
    if hot and cooling["available"] and not cooling["enabled"]:
        found["cooling"] = ("The CPU is running hot",
                            "Smart Cooling can ease off until it cools down, then return to your mode",
                            "_Turn On", True)
    if selected == "performance" and on_battery:
        found["profile"] = ("Performance is on while on battery", "This drains the battery faster",
                            "Use _Balanced", "balanced")
    if on_battery and reading["gpu_awake"] and state["gpu_users"]:
        found["gpu"] = ("NVIDIA graphics are awake on battery", "This uses extra power. "
                        f"Apps that have the NVIDIA GPU open: {listed(state['gpu_users'])}.", None, None)
    lower = min((hz for hz in state["refresh_rates"] if hz >= SMOOTH_HZ), default=None)
    if on_battery and lower and (state["refresh_hz"] or 0) > lower:
        found["refresh"] = (f"The screen runs at {state['refresh_hz']} Hz on battery",
                            f"{lower} Hz uses less power", f"Use {lower} _Hz", lower)
    return found


class InsightRow(Adw.ActionRow):
    def __init__(self, fix):
        super().__init__(use_markup=False, visible=False)
        self._value = None
        self.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
        self._button = Gtk.Button(use_underline=True, valign=Gtk.Align.CENTER)
        self._button.connect("clicked", lambda _: fix(self._value))
        self.add_suffix(self._button)

    def show_insight(self, title, detail, action, value):
        self._value = value
        self.set_title(title)
        self.set_subtitle(detail)
        self._button.set_label(action or "")
        self._button.set_visible(bool(action))


class SceneCard(Gtk.FlowBoxChild):
    def __init__(self, id):
        super().__init__(css_classes=["card", "activatable", "scene"], accessible_role=Gtk.AccessibleRole.BUTTON)
        self.id = id
        self._name = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                               css_classes=["heading"])
        self._check = Gtk.Image(icon_name="object-select-symbolic", css_classes=["accent"])
        self._summary = Gtk.Label(xalign=0, yalign=0, vexpand=True, wrap=True, lines=3, width_chars=10,
                                  wrap_mode=Pango.WrapMode.WORD_CHAR, ellipsize=Pango.EllipsizeMode.END,
                                  css_classes=["caption", "dim-label"])
        top = Gtk.Box(spacing=6)
        top.append(self._name)
        top.append(self._check)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        box.append(top)
        box.append(self._summary)
        self.set_child(box)

    def show_scene(self, name, detail, current):
        self._name.set_label(name)
        self._summary.set_label(detail)
        self._check.set_visible(current)
        (self.add_css_class if current else self.remove_css_class)("current")
        if self.get_tooltip_text() != f"{name}: {detail}":
            self.set_tooltip_text(f"{name}: {detail}")
        self.update_property([Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
                             [name, f"In use now. {detail}" if current else detail])


class HomePage(Page):
    width = 860

    def __init__(self, window):
        self._window, self._heat = window, Heat()
        self._insights = {kind: InsightRow(fix) for kind, fix in {  # most useful first
            "mismatch": window.set_profile, "cooling": window.set_cooling, "profile": window.set_profile,
            "gpu": None, "refresh": window.set_refresh}.items()}
        self._insight_group = group(*self._insights.values())

        self._cards = {}
        self._scenes = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=12,
                                   row_spacing=12, min_children_per_line=2, max_children_per_line=4, vexpand=False)
        self._scenes.connect("child-activated", lambda _, card: window.apply_scene(card.id))
        self._scenes_group = group(self._scenes, title="Scenes")
        self._rule = Adw.ActionRow(use_markup=False)
        self._rule.add_prefix(Gtk.Image(icon_name="media-playlist-repeat-symbolic", css_classes=["accent"]))
        self._rule_group = group(self._rule)
        self._active = None  # the scene that a rule turned on, once known

        self._battery = ValueCard("Battery", "battery-symbolic")
        self._power = ValueCard("Power draw", "ac-adapter-symbolic")
        self._cpu = ValueCard("CPU temperature", "power-profile-performance-symbolic")
        self._fan = ValueCard("Fan", "weather-windy-symbolic")
        self._gpu = ValueCard("NVIDIA graphics", "video-display-symbolic")
        super().__init__(UpdateCard(window), self._insight_group, self._rule_group, self._scenes_group,
                         readings(self._battery, self._power, self._cpu, self._fan, self._gpu, title="Now"))

    def update(self, state):
        reading = state["reading"]
        self._battery.show_value(show(reading["battery_pct"], "{}%"), battery_status(reading))
        self._power.show_value(show(reading["battery_w"], "{:.1f} W"),
                               title="Charging power" if reading["charging"] else "Power draw")
        self._cpu.show_value(show(reading["cpu_c"], "{:.0f} °C"),
                             "Smart Cooling is bringing it down" if state["cooling"]["level"] else "")
        self._fan.show_value(show(reading["fan_rpm"], "{} RPM"))
        self._gpu.set_visible(reading["gpu_awake"] is not None)
        self._gpu.show_value({True: "Awake", False: "Asleep", None: ""}[reading["gpu_awake"]],
                             f"Used by {listed(state['gpu_users'])}" if state["gpu_users"] else
                             {True: "Using extra power", False: "Saving power", None: ""}[reading["gpu_awake"]])

        found = insights(state, self._heat.update(reading["cpu_c"], time.monotonic()))
        shown = [kind for kind in self._insights if kind in found][:MOST_INSIGHTS]
        focus = self._window.get_focus()
        used = focus and any(focus.is_ancestor(row) for kind, row in self._insights.items() if kind not in shown)
        for kind, row in self._insights.items():
            if kind in shown:
                row.show_insight(*found[kind])
            row.set_visible(kind in shown)
        self._insight_group.set_visible(bool(shown))

        rule, scene = active_scene(state)
        if not state["held"]:  # the user has changed all that it set
            scene = None
        if scene:
            self._rule.set_title(f"{scene['name']} is on because {WHEN[rule['trigger']].format(**rule)}")
            self._rule.set_subtitle("Your own settings come back afterwards")
        self._rule_group.set_visible(bool(scene))
        active = scene["name"] if scene else ""
        if self._active not in (None, active) and self._window.is_active():
            self._window.say(self._rule.get_title() if scene else f"{self._active} is off again")
        self._active = active

        scenes, names = {scene["id"]: possible(scene, state) for scene in state["scenes"]}, animation_names(state)
        match_rows(self._cards, list(scenes), self._add_card, self._scenes.remove)
        for id, card in self._cards.items():
            card.show_scene(scenes[id]["name"], summary(scenes[id], names), matches(scenes[id], state))
        self._scenes_group.set_visible(bool(scenes))
        if used:  # its focus would go to the top of the window
            rows = *self._insights.values(), *self._cards.values()
            next((row for row in rows if row.get_visible()), self).grab_focus()

    def _add_card(self, id):
        card = SceneCard(id)
        self._scenes.append(card)
        return card
