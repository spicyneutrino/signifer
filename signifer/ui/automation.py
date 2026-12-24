"""The automation page: scenes, the rules that apply them, and keyboard alerts."""
import re
import unicodedata

from gi.repository import Adw, Gtk, Pango

from ..model import AUTO, TRIGGERS
from .keyboard import EFFECTS
from .pages import ADVANCED, PROFILES, Choice, Page, TwoColumnPage, add_button, group, match_rows, mode_name, underlined

SETTINGS = ("profile", "refresh_hz", "lighting", "charge_limit")  # what a scene can name
LEAVE = ("Leave as is", None)
OFF = {"kind": "off"}
RULES = {"game": ("A game is running", "Steam games, and games that use GameMode"),
         "battery_below": ("Battery is low", "Ends when the charge is 3% above this level"),
         "time": ("Time of day", "Can run past midnight"),
         "battery": ("On battery", "While the charger is unplugged"),
         "ac": ("Plugged in", "While the charger is connected")}
LIMITS = {"ppt_pl1_spl": "CPU {} W", "ppt_pl2_sppt": "CPU bursts {} W", "cpu_temp": "CPU {} °C",
          "gpu_nv_ctgp": "GPU {} W", "gpu_temp": "GPU {} °C"}
ALERTS = {"low_battery": ("_Low Battery", "Breathing red from 15%, until above 20% or plugged in"),
          "hot": ("_Very Hot", "Orange when the CPU stays at 95 °C or more, until it cools down"),
          "charged": ("_Charging Finished", "Breathing green for 10 seconds")}


def animation_names(state: dict) -> dict[str, str]:
    return {a["id"]: a["name"] for a in state["animations"]}


def lighting_name(lighting: dict, names: dict) -> str:
    match lighting["kind"]:
        case "off":
            return "Backlight off"
        case "builtin":
            return EFFECTS[lighting["effect"]]
        case _:
            return names.get(lighting["id"], "Unknown animation")


def summary(scene: dict, names: dict) -> str:
    parts = []
    if scene["profile"]:
        parts.append(mode_name(scene["profile"]))
    if scene["refresh_hz"]:
        parts.append(f"{scene['refresh_hz']}\u00a0Hz")
    if scene["lighting"]:
        parts.append(lighting_name(scene["lighting"], names))
    if scene["charge_limit"] is not None:
        parts.append(f"Charge limit {'on' if scene['charge_limit'] else 'off'}")
    if scene["limits"]:
        parts.append("CPU and GPU limits")
    return ", ".join(parts) or "Changes nothing"


def possible(scene: dict, state: dict) -> dict:
    """The scene without what this laptop cannot do now."""
    missing = {"profile": scene["profile"] not in state["profiles"], "refresh_hz": not state["refresh_rates"],
               "lighting": not state["keyboard"], "charge_limit": state["charge_limit"] is None}
    return scene | {name: None for name, gone in missing.items() if gone}


def matches(scene: dict, state: dict) -> bool:
    named = [name for name in SETTINGS if scene[name] is not None]
    if scene["limits"]:
        limited = scene["id"] in state["limited_scenes"]
    else:  # Max Power and Custom Limits are not the mode that the scene names
        limited = not scene["profile"] or state["reading"]["firmware_profile"] not in ADVANCED
    lighting = scene["lighting"]
    if lighting and lighting.get("id") == AUTO and "colors" not in lighting and state["lighting"]:
        state = state | {"lighting": {k: v for k, v in state["lighting"].items() if k != "colors"}}
    return limited and bool(named or scene["limits"]) and all(scene[name] == state[name] for name in named)


def new_id(name: str, state: dict) -> str:
    # A rule may still name a deleted scene. A new scene must not bring that rule back to life.
    return unique_id(name, {scene["id"] for scene in state["scenes"]} | {rule["scene"] for rule in state["rules"]},
                     unnamed="scene")


def unique_id(name: str, taken: set[str], unnamed: str, prefix="") -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = id = prefix + (re.sub(r"[^a-z0-9]+", "-", plain)[:30].strip("-") or unnamed)
    number = 1
    while id in taken:
        number += 1
        id = f"{base}-{number}"
    return id


class EditDialog(Adw.Dialog):
    """A form that is filled once, sends on Save, and stays open if that fails."""

    def __init__(self, window, title, height):
        super().__init__(title=title, content_width=460, content_height=height)
        self._window = window
        cancel = Gtk.Button(label="_Cancel", use_underline=True, valign=Gtk.Align.CENTER)
        cancel.connect("clicked", lambda _: self.close())
        self._save_button = Gtk.Button(label="_Save", use_underline=True, valign=Gtk.Align.CENTER,
                                       css_classes=["suggested-action"])
        self._save_button.connect("clicked", lambda _: self._save())
        # Large text needs two lines in a narrow window.
        heading = Gtk.Label(label=title, css_classes=["heading"], justify=Gtk.Justification.CENTER, wrap=True, lines=2,
                            ellipsize=Pango.EllipsizeMode.END)
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False, title_widget=heading)
        header.pack_start(cancel)
        header.pack_end(self._save_button)
        self._error = Adw.Banner(use_markup=False)
        self._view = Adw.ToolbarView()
        self._view.add_top_bar(header)
        self._view.add_top_bar(self._error)
        self.set_child(self._view)
        self.set_default_widget(self._save_button)

    def _finished(self, error):
        if error:
            self._error.set_title(error)
            self._error.set_revealed(True)
            self._window.say(error)
            self._save_button.set_sensitive(True)
            focus = self._window.get_focus()
            if not focus or not focus.is_ancestor(self._view.get_content()):  # it was on Save, which could not keep it
                self._save_button.grab_focus()
        else:
            self.force_close()

    def _deleted(self, error):
        shown = self.get_mapped()
        self._finished(error)
        if shown and not error:  # what had the focus before this dialog is gone
            self._window.views.get_visible_child().add.grab_focus()

    def _ask(self, heading, body, action, act):
        """Ask before something that can't be undone."""
        confirm = Adw.AlertDialog(heading=heading, body=body)
        confirm.add_response("cancel", "_Cancel")
        confirm.add_response(action.lower(), f"_{action}")
        confirm.set_response_appearance(action.lower(), Adw.ResponseAppearance.DESTRUCTIVE)
        confirm.connect(f"response::{action.lower()}", lambda *_: act())
        confirm.present(self)


class SceneDialog(EditDialog):
    def __init__(self, window, scene=None):
        super().__init__(window, "Edit Scene" if scene else "New Scene", 600)
        self._id = scene and scene["id"]
        self._name = Adw.EntryRow(title="_Name", use_underline=True, max_length=40, activates_default=True)
        self._name.connect("changed", self._check)
        self._choices = {name: Choice(title, self._check) for name, title in (
            ("profile", "_Power mode"), ("refresh_hz", "_Refresh rate"),
            ("lighting", "_Keyboard"), ("charge_limit", "Charge _limit"))}
        current = Adw.ButtonRow(title="_Use Current Settings", use_underline=True)
        current.connect("activated", lambda _: (
            self._fill(window.state), window.get_advanced(self._use_current_limits)))
        self._limits = self._saved_limits = scene and scene["limits"]
        self._current_limits = None  # what Advanced Settings has now
        self._limits_row = Adw.SwitchRow(title="Use My CPU and _GPU Limits", use_underline=True,
                                         active=bool(self._limits))
        self._limits_row.connect("notify::active", self._limits_chosen)
        self._show_limits()
        window.get_advanced(self._offer_limits)
        groups = [group(self._name), group(*self._choices.values(), self._limits_row, current, title="Settings",
                                           description=(
            "A scene changes only what you set here. To use other keyboard colors, "
            "set them on the Keyboard page first."))]
        self._fill(scene or dict.fromkeys(SETTINGS))
        if scene:
            self._name.set_text(scene["name"])
            if any(rule["scene"] == self._id for rule in window.state["rules"]):
                groups[0].set_description("A rule uses this scene. If the rule is active now, "
                                          "changes apply the next time it starts.")
            delete = Adw.ButtonRow(title="_Delete Scene…", use_underline=True)
            delete.add_css_class("destructive-action")
            delete.connect("activated", lambda _: self._confirm_delete())
            groups.append(group(delete))
        else:
            self._name.connect("map", lambda row: row.grab_focus())
        self._view.set_content(Page(*groups))
        self._check()

    def _fill(self, values):
        state = self._window.state
        names, lit = animation_names(state), state["last_lit"]
        chosen, current = values["lighting"], state["lighting"]
        lights = [LEAVE, ("Backlight off", OFF)]
        if current and current["kind"] == "builtin":
            lights.append((f"{EFFECTS[current['effect']]}, as now", current))
        if chosen and chosen["kind"] == "builtin" and chosen != current:
            lights.append((f"{EFFECTS[chosen['effect']]}, as saved", chosen))
        for id, name in names.items():
            # A scene picks the colors for Auto Ripple when it is applied, so it does not copy today's.
            same = next((light for light in (chosen, id != AUTO and current) if light and light.get("id") == id), None)
            lights.append((name, same or {"kind": "animated", "id": id, "brightness": lit["brightness"] if lit else 2}))
        if chosen and chosen["kind"] == "animated" and chosen["id"] not in names:
            lights.append((lighting_name(chosen, names), chosen))
        rates = sorted({*state["refresh_rates"], values["refresh_hz"]} - {None})
        offered = {"profile": "power" not in state["errors"], "refresh_hz": rates, "lighting": state["keyboard"],
                   "charge_limit": state["charge_limit"] is not None}
        for name, options in {
                "profile": [LEAVE, *((title, profile) for profile, (title, _) in PROFILES.items()
                                     if profile in (*state["profiles"], values["profile"]))],
                "refresh_hz": [LEAVE, *((f"{hz} Hz", hz) for hz in rates)],
                "lighting": lights,
                "charge_limit": [LEAVE, ("On", True), ("Off", False)]}.items():
            self._choices[name].offer(options, values[name])
            self._choices[name].set_visible(bool(offered[name]) or values[name] is not None)

    def _offer_limits(self, advanced, error):
        if not error and advanced["supported"] and advanced["available"]:
            self._current_limits = {name: limit["value"] for name, limit in advanced["limits"].items()}
        self._show_limits()

    def _use_current_limits(self, advanced, error):
        self._offer_limits(advanced, error)
        if not error:
            self._limits_row.set_active(bool(self._current_limits) and advanced["mode"] == "custom")
            self._limits_chosen(self._limits_row, None)  # it may have been on, with older limits

    def _limits_chosen(self, row, _):
        self._limits = (self._current_limits or self._saved_limits) if row.get_active() else None
        self._show_limits()
        self._check()

    def _show_limits(self):
        limits = self._limits or self._current_limits or self._saved_limits
        self._limits_row.set_visible(bool(limits))
        if limits:
            other = self._limits and self._current_limits and self._limits != self._current_limits
            self._limits_row.set_subtitle(
                ", ".join(text.format(limits[name]) for name, text in LIMITS.items() if name in limits)
                + "\nAsks for your password and needs the charger. Rules skip this."
                + " To use the limits now in Advanced Settings, turn this off and on again." * bool(other))

    def _check(self, *_):
        self._save_button.set_sensitive(bool(self._name.get_text().strip()) and (bool(self._limits) or any(
            choice.value is not None for choice in self._choices.values())))

    def _save(self):
        self._save_button.set_sensitive(False)
        name, state = self._name.get_text().strip(), self._window.state
        self._id = self._id or new_id(name, state)
        scene = {"id": self._id, "name": name, **{name: c.value for name, c in self._choices.items()},
                 "limits": self._limits}
        scenes = [scene if s["id"] == self._id else s for s in state["scenes"]]
        self._window.set_scenes(scenes if scene in scenes else [*scenes, scene], self._finished)

    def _confirm_delete(self):
        used = [RULES[rule["trigger"]][0] for rule in self._window.state["rules"] if rule["scene"] == self._id]
        self._ask("Delete This Scene?", "This can’t be undone" if not used else
                  f"These rules use it and will be turned off: {', '.join(used)}" if len(used) > 1 else
                  f"The rule “{used[0]}” uses it and will be turned off", "Delete", self._delete)

    def _delete(self):
        state = self._window.state
        rules = [rule for rule in state["rules"] if rule["scene"] != self._id]
        if rules != state["rules"]:
            self._window.set_rules(rules)
        self._window.set_scenes([s for s in state["scenes"] if s["id"] != self._id], self._deleted)


class TimeRow(Adw.ActionRow):
    def __init__(self, title, time, changed):
        super().__init__(title=title, use_underline=True)
        self._parts = []
        for value, limit, name in zip(time.split(":"), (23, 59), ("hour", "minute")):
            spin = Gtk.SpinButton.new_with_range(0, limit, 1)
            spin.set_wrap(True)
            spin.set_numeric(True)
            spin.set_width_chars(2)
            spin.set_valign(Gtk.Align.CENTER)
            spin.connect("output", lambda s: s.set_text(f"{s.get_value_as_int():02}") or True)
            spin.set_value(int(value))
            spin.update()
            spin.connect("changed", changed)
            spin.update_property([Gtk.AccessibleProperty.LABEL], [f"{title.strip('_')} {name}"])
            if self._parts:
                self.add_suffix(Gtk.Label(label=":"))
            self.add_suffix(spin)
            self._parts.append(spin)
        self.set_activatable_widget(self._parts[0])

    @property
    def value(self) -> str:
        """With a number that is still being typed."""
        return ":".join(f"{min(int(text), int(part.get_adjustment().get_upper())) if text.isdecimal() else part.get_value_as_int():02}"
                        for part, text in ((part, part.get_text()) for part in self._parts))

    def commit(self):
        for part in self._parts:
            part.update()


class RuleDialog(EditDialog):
    def __init__(self, window, trigger):
        title, detail = RULES[trigger]
        super().__init__(window, title, 340)
        self._trigger = trigger
        state = window.state
        rule = next((r for r in state["rules"] if r["trigger"] == trigger), None) or {}
        scenes = [(scene["name"], scene["id"]) for scene in state["scenes"]]
        self._scene = Choice("Sc_ene", self._check)
        self._details = []
        if trigger == "battery_below":
            self._percent = Adw.SpinRow.new_with_range(1, 99, 1)
            self._percent.set_title("_Below this charge (%)")
            self._percent.set_use_underline(True)
            self._percent.set_accessible_role(Gtk.AccessibleRole.GROUP)  # libadwaita hides this kind of row from screen readers
            self._percent.set_value(rule.get("percent") or 20)
            self._details = [self._percent]
        elif trigger == "time":
            self._start = TimeRow("_From", rule.get("start") or "22:00", self._check)
            self._end = TimeRow("_To", rule.get("end") or "07:00", self._check)
            self._details = [self._start, self._end]
        known = rule.get("scene") if rule.get("scene") in dict(map(reversed, scenes)) else None
        self._scene.offer([("None, rule is off", None), *scenes], known)
        self._view.set_content(Page(group(self._scene, *self._details, description=detail)))
        self._check()

    def _check(self, *_):
        for row in self._details:
            row.set_visible(self._scene.value is not None)
        self._save_button.set_sensitive(
            self._trigger != "time" or self._scene.value is None or self._start.value != self._end.value)

    def _save(self):
        rule = {"trigger": self._trigger, "scene": self._scene.value}
        # A number that is still being typed counts too.
        if self._trigger == "battery_below":
            self._percent.update()
            rule["percent"] = round(self._percent.get_value())
        elif self._trigger == "time":
            self._start.commit()
            self._end.commit()
            rule |= {"start": self._start.value, "end": self._end.value}
        self._check()
        if not self._save_button.get_sensitive():
            return
        self._save_button.set_sensitive(False)
        rules = [r for r in self._window.state["rules"] if r["trigger"] != self._trigger]
        self._window.set_rules([*rules, rule] if rule["scene"] else rules, self._finished)


class AutomationPage(TwoColumnPage):
    def __init__(self, window):
        self._window = window
        self.add = add_button("New Scene", lambda: SceneDialog(window).present(window))
        self._scenes = {}
        self._scenes_group = group(title="Scenes", header_suffix=self.add, description=(
            "Apply them from Home, or with a rule"))

        self._rules = {}
        for trigger, letter in zip(TRIGGERS, "gaTOP"):
            row = Adw.ActionRow(title=underlined(RULES[trigger][0], letter), use_underline=True, use_markup=False,
                                activatable=True)
            row.active = Gtk.Label(label="Active now", css_classes=["accent"])
            row.add_suffix(row.active)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _, t=trigger: RuleDialog(window, t).present(window))
            self._rules[trigger] = row
        self._rules_group = group(*self._rules.values(), title="Rules")

        self._alerts = {}
        for name, (title, detail) in ALERTS.items():
            self._alerts[name] = Adw.SwitchRow(title=title, use_underline=True, subtitle=detail)
            self._alerts[name].connect("notify::active", lambda *_: window.set_alerts(
                [name for name, row in self._alerts.items() if row.get_active()]))
        self._alerts_group = group(
            *self._alerts.values(), title="Keyboard Alerts",
            description="An alert replaces the keyboard lighting for a while, then your lighting comes back")
        super().__init__((self._scenes_group, self._alerts_group), (self._rules_group,))

    def update(self, state):
        scenes, names = {scene["id"]: scene for scene in state["scenes"]}, animation_names(state)
        match_rows(self._scenes, list(scenes), self._add_scene, self._scenes_group.remove)
        for id, row in self._scenes.items():
            row.set_title(scenes[id]["name"])
            row.set_subtitle(summary(scenes[id], names))

        rules = {rule["trigger"]: rule for rule in state["rules"]}
        for trigger, row in self._rules.items():
            rule = rules.get(trigger)
            row.set_subtitle(self._describe(rule, scenes) if rule else "Off")
            row.active.set_visible(bool(rule) and trigger == state["active_rule"])
        self._rules_group.set_sensitive(bool(scenes or rules))
        self._rules_group.set_description(
            "A rule applies a scene while something is true, then puts your settings back. "
            "If several are true, the highest one in this list wins." if scenes else "Add a scene first")
        self._alerts_group.set_visible(state["keyboard"])
        for name, row in self._alerts.items():
            row.set_active(name in state["alerts"])

    def _describe(self, rule, scenes):
        if rule["scene"] not in scenes:
            return "Does nothing, because its scene was deleted"
        detail = {"battery_below": " below {percent}%", "time": " from {start} to {end}"}.get(rule["trigger"], "")
        return scenes[rule["scene"]]["name"] + detail.format(**rule)

    def _add_scene(self, id):
        row = Adw.ActionRow(use_markup=False, activatable=True)
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        row.connect("activated", lambda _: SceneDialog(self._window, next(
            s for s in self._window.state["scenes"] if s["id"] == id)).present(self._window))
        self._scenes_group.add(row)
        return row
