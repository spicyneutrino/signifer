"""The keyboard page: a four-zone preview, its settings and the gallery."""
from gi.repository import Adw, Gdk, GLib, Graphene, Gsk, Gtk, Pango

from ..model import BRIGHTNESS, MY_COLORS
from .games import KEYS, UNITS, start, zone as zone_of
from .pages import Page, add_button, group, match_rows, set_by
from .previews import preview

MINE = "ripple-own"  # the animation with the user's own two colors
ZONES = ("Left", "Center left", "Center right", "Number pad")
EFFECTS = {"static": "Static", "breath": "Breathing", "smooth": "Color Cycle",
           "wave-left": "Wave Left", "wave-right": "Wave Right"}
ARROWS = {"wave-left": "go-previous-symbolic", "wave-right": "go-next-symbolic"}
COLORED = ("static", "breath")
LEVELS = dict(zip(BRIGHTNESS, (("Minimum", .3), ("Low", .45), ("Medium", .65), ("High", 1))))  # and in the picture
RAINBOW = ((255, 60, 60), (240, 200, 40), (40, 210, 130), (70, 110, 255))
DARK = ((0, 0, 0),) * 4
# What each animation roughly looks like while its picture stands still.
PALETTES = {
    "aurora": ((0, 224, 120), (0, 200, 200), (30, 90, 255), (110, 60, 220)),
    "candle": ((205, 80, 10), (255, 140, 40), (230, 100, 20), (170, 60, 8)),
    "police": ((255, 30, 30), (200, 0, 20), (10, 40, 220), (40, 90, 255)),
    "sweep": ((0, 30, 45), (0, 110, 145), (0, 200, 250), (0, 30, 45)),
    "sunset": ((255, 130, 30), (255, 60, 60), (200, 20, 100), (100, 10, 140)),
    "ocean": ((0, 30, 120), (20, 90, 175), (80, 190, 230), (10, 60, 150)),
    "fire": ((190, 20, 0), (240, 90, 5), (255, 150, 20), (210, 40, 0)),
    "storm": ((18, 26, 80), (30, 42, 110), (190, 200, 240), (18, 26, 80)),
    "heartbeat": ((230, 0, 30), (90, 0, 14), (90, 0, 14), (230, 0, 30)),
    "rain": ((0, 6, 40), (70, 130, 180), (120, 220, 255), (30, 70, 110)),
    "comet": ((0, 10, 20), (15, 60, 110), (40, 140, 220), (150, 225, 255)),
    "neon": ((255, 0, 140), (170, 70, 175), (85, 140, 215), (0, 210, 255)),
    "lava": ((70, 0, 190), (255, 35, 0), (255, 170, 0), (110, 10, 145)),
    "fireflies": ((0, 12, 22), (190, 255, 20), (0, 12, 22), (100, 140, 20)),
    "tide": ((0, 80, 175), (0, 130, 185), (190, 255, 240), (255, 110, 10)),
    "battery": ((0, 255, 0), (0, 255, 0), (0, 255, 0), (0, 50, 0)),
    "ripple-auto": ((0, 0, 0), (40, 90, 255), (30, 26, 24), (255, 235, 210)),
    "ripple-light": ((0, 0, 0), (40, 90, 255), (40, 90, 255), (0, 0, 0)),
    "ripple-dark": ((255, 235, 210), (30, 26, 24), (30, 26, 24), (255, 235, 210)),
    "ripple-color": ((0, 90, 255), (255, 150, 0), (255, 150, 0), (0, 90, 255)),
    "ripple-own": (MY_COLORS[0], MY_COLORS[1], MY_COLORS[1], MY_COLORS[0]),
    "paint": ((255, 0, 60), (255, 200, 0), (0, 200, 120), (120, 40, 255)),
    "heat": ((0, 0, 90), (0, 160, 130), (220, 200, 0), (255, 0, 0)),
    "bounce": ((0, 60, 20), (0, 255, 75), (120, 0, 255), (50, 0, 110)),
    "wake": ((14, 3, 34), (255, 70, 20), (255, 200, 90), (255, 70, 20)),
    "temperature": ((0, 60, 255), (0, 220, 120), (240, 200, 0), (255, 30, 0)),
    "music": ((255, 30, 0), (255, 150, 0), (0, 220, 140), (40, 80, 255)),
}
TYPING = "The app learns only which part of the keyboard you press, never which key"
FOLLOWS = {"temperature": "Temperature follows the CPU temperature",
           "music": "Music follows what the laptop plays, not the microphone",
           "battery": "Battery Gauge lights as much of the keyboard as the battery is charged",
           "ripple-auto": "Auto Ripple sends light out if the keyboard was dark when you chose it, "
                          f"and darkness over your colors if it was lit. {TYPING}",
           "ripple-light": f"Light Ripple sends light out from where you type. {TYPING}",
           "ripple-dark": f"Dark Ripple sends darkness out from where you type. {TYPING}",
           "ripple-color": f"Color Ripple sends the opposite color out from where you type. {TYPING}",
           "ripple-own": f"My Ripple sends your wave color out from where you type. {TYPING}",
           "paint": f"Paint spreads a new color from where you type. {TYPING}",
           "heat": f"Typing Heat turns from blue to red as you type faster. {TYPING}",
           "bounce": f"Bounce sends a light out from where you type, and it turns back at both ends. {TYPING}",
           "wake": f"Wake Up glows where you type, and is dim when you stop. {TYPING}"}
UNKNOWN = ((90, 95, 110), (125, 130, 145), (125, 130, 145), (90, 95, 110))
PAUSES = {"battery": "the laptop is on battery", "idle": "you are away", "locked": "the screen is locked",
          "unsure": "the desktop does not say whether the screen is locked"}
MIRROR_FPS = 30
WHITE_S = 8  # how long the keyboard stays white after a slider moved
MARGIN = 0.018  # around the keys, as a part of the width


def rgba(color, dim=1.0, alpha=1.0) -> Gdk.RGBA:
    result = Gdk.RGBA()  # PyGObject 3.50 ignores values given here
    result.red, result.green, result.blue = (channel / 255 * dim for channel in color)
    result.alpha = alpha
    return result


def color_of(button: Gtk.ColorDialogButton) -> list[int]:
    color = button.get_rgba()
    return [round(channel * 255) for channel in (color.red, color.green, color.blue)]


def look(id: str, own: dict[str, dict]) -> tuple:
    """Four colors that stand for an animation. One's own shows frames from start to end, left to right."""
    if id not in own:
        return PALETTES.get(id, UNKNOWN)
    frames = own[id]["frames"]
    return tuple(tuple(frames[zone * len(frames) // 4]["colors"][zone]) for zone in range(4))


def rect(x, y, width, height) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, width, height)


def rounded(area, radius) -> Gsk.RoundedRect:
    result = Gsk.RoundedRect()
    result.init_from_rect(area, radius)
    return result


class Moving(Gtk.Widget):
    """A picture that can play an animation while it is on screen."""

    def __init__(self, **properties):
        super().__init__(**properties)
        self._frame = None  # the colors to show instead of the still ones
        self._timer = 0
        self.connect("unmap", lambda _: self.stop())

    @property
    def playing(self) -> bool:
        return bool(self._timer)

    def play(self, animation):
        began = GLib.get_monotonic_time()
        self._run(animation and animation.fps, lambda: self._show_frame(
            animation.render((GLib.get_monotonic_time() - began) / 1_000_000)))

    def mirror(self, ask):
        """Show the colors that ask(done) gives, over and over."""
        waiting = False

        def draw():
            nonlocal waiting
            if not waiting:
                waiting, timer = True, self._timer
                ask(lambda colors, _error: answered(colors, timer))

        def answered(colors, timer):
            nonlocal waiting
            waiting = False
            if timer == self._timer:
                self._show_frame(colors and tuple(map(tuple, colors)))
        self._run(MIRROR_FPS, draw)

    def _run(self, fps, draw):
        self.stop()
        if not fps or not self.get_mapped() or not Adw.get_enable_animations(self):
            return

        def tick():
            if self.get_root().is_suspended() or not Adw.get_enable_animations(self):
                self._timer = 0
                self._show_frame(None)
                return GLib.SOURCE_REMOVE
            draw()
            return GLib.SOURCE_CONTINUE
        self._timer = GLib.timeout_add(1000 // fps, tick)
        draw()

    def stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._show_frame(None)

    def _show_frame(self, frame):
        if frame != self._frame:
            self._frame = frame
            self.queue_draw()


def push_deck(snapshot, width, height):
    deck = rect(0, 0, width, height)
    snapshot.push_rounded_clip(rounded(deck, width * MARGIN))
    snapshot.append_color(rgba((24, 24, 28)), deck)


def key_paths(width, height, keys) -> tuple[Gsk.Path, Gsk.Path]:
    """The outlines of these keys and of their letters."""
    margin = width * MARGIN
    unit, row_height = (width - 2 * margin) / UNITS, (height - 2 * margin) / len(KEYS)
    gap = unit * 0.07
    keycaps, legends = Gsk.PathBuilder(), Gsk.PathBuilder()
    for row, place in keys:
        x, size = start((row, place)), KEYS[row][place]
        keycaps.add_rounded_rect(rounded(rect(
            margin + x * unit + gap, margin + row * row_height + gap,
            size * unit - 2 * gap, row_height - 2 * gap), unit * 0.14))
        legends.add_rounded_rect(rounded(rect(
            margin + (x + size / 2 - 0.15) * unit, margin + (row + 0.42) * row_height,
            unit * 0.3, row_height * 0.16), unit * 0.06))
    return keycaps.to_path(), legends.to_path()


def draw_keys(snapshot, width, paths, color, dim, inside=0.3):
    """inside is how much of the light the keys themselves show."""
    keycaps, legends = paths
    unit, lit = width * (1 - 2 * MARGIN) / UNITS, any(color)
    if lit:
        snapshot.push_blur(unit * 0.3)
        snapshot.append_fill(keycaps, Gsk.FillRule.WINDING, rgba(color, dim))
        snapshot.append_stroke(keycaps, Gsk.Stroke.new(unit * 0.2), rgba(color, dim))
        snapshot.pop()
    snapshot.append_fill(keycaps, Gsk.FillRule.WINDING, rgba(color, dim * inside) if lit else rgba((52, 52, 58)))
    snapshot.append_fill(legends, Gsk.FillRule.WINDING, rgba(color, dim) if lit else rgba((78, 78, 86)))


class Preview(Moving):
    """The keyboard with each zone lit in its color."""

    def __init__(self):
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG, hexpand=True)
        self._look = self._description = None
        self._drawn_size, self._zones = None, []

    def show_colors(self, colors, dim, description):
        if self._look != (colors, dim):
            self._look = colors, dim
            self.queue_draw()
        if self._description != description:
            self._description = description
            self.update_property([Gtk.AccessibleProperty.LABEL], [description])

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 280, 800, -1, -1
        height = (for_size if for_size > 0 else 280) * 0.32
        return int(height), int(height), -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        colors, dim = self._look
        colors = self._frame or colors
        if self._drawn_size != (width, height):
            self._drawn_size, self._zones = (width, height), self._draw_keys(width, height)
        push_deck(snapshot, width, height)
        for paths, color in zip(self._zones, colors):
            draw_keys(snapshot, width, paths, color, dim)
        snapshot.pop()

    def _draw_keys(self, width, height):
        """The outlines of the keys and of their letters, for each zone."""
        return [key_paths(width, height, [(row, n) for row, keys in enumerate(KEYS) for n in range(len(keys))
                                          if zone_of((row, n)) == zone]) for zone in range(4)]


class Swatch(Moving):
    """A small picture of one effect or animation."""

    def __init__(self, colors, effect=None):
        super().__init__(height_request=48, width_request=132, hexpand=True)
        self._colors, self._effect = colors, effect

    def set_colors(self, colors):
        if self._colors != colors:
            self._colors = colors
            self.queue_draw()

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        area = rect(0, 0, width, height)
        colors = self._frame or self._colors
        snapshot.push_rounded_clip(rounded(area, 8))
        if self._effect in COLORED:
            for zone, color in enumerate(colors):
                snapshot.append_color(rgba(color), rect(zone * width / 4, 0, width / 4 + 1, height))
        else:
            across = self._effect != "smooth"  # a color cycle changes every zone together
            stops = [Gsk.ColorStop() for _ in colors]
            for index, (stop, color) in enumerate(zip(stops, colors)):
                stop.offset, stop.color = index / (len(stops) - 1), rgba(color)
            snapshot.append_linear_gradient(area, Graphene.Point().init(0, 0), Graphene.Point().init(
                width if across else 0, 0 if across else height), stops)
        if self._effect == "breath" and not self._frame:
            clear, dark = Gsk.ColorStop(), Gsk.ColorStop()
            clear.offset, clear.color = 0.1, rgba((0, 0, 0), alpha=0)
            dark.offset, dark.color = 1, rgba((0, 0, 0), alpha=0.85)
            snapshot.append_linear_gradient(area, Graphene.Point().init(0, 0),
                                            Graphene.Point().init(0, height), [clear, dark])
        snapshot.pop()
        edge = self.get_color()  # or white would not show on a light page, nor black on a dark one
        edge.alpha *= 0.25
        snapshot.append_border(rounded(area, 8), [1] * 4, [edge] * 4)


class KeyboardPage(Page):
    width = 860

    def __init__(self, window):
        self._window = window
        self._builtin = {"kind": "builtin", "effect": "static", "colors": [[60, 120, 255]] * 4,
                         "speed": 2, "brightness": 2}  # what choosing an effect starts from
        self._last = self._first = self._builtin  # what turning the light back on restores
        self._pair = [list(color) for color in MY_COLORS]  # the colors of My Ripple
        self._own = {}  # the user's animations by id
        self._moving = self._played = None  # the lighting to play on the keyboard, and what plays

        self._preview = Preview()
        self._caption = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._color_buttons = []
        self._colors = Gtk.Box(spacing=12, homogeneous=True)
        for zone, name in enumerate(ZONES):
            button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False, title=f"{name} Color"))
            button.connect("notify::rgba", self._color_chosen, zone)
            self._color_buttons.append(button)
            self._colors.append(button)
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for child in (self._preview, self._colors, self._caption):
            top.append(child)

        self._on = Adw.SwitchRow(title="_Backlight", use_underline=True, use_markup=False)
        self._on.connect("notify::active", lambda row, _: window.set_lighting(
            self._last if row.get_active() else {"kind": "off"}))
        self._one_color = Adw.SwitchRow(title="Use _One Color", use_underline=True, active=True)
        self._one_color.connect("notify::active", self._one_color_changed)
        self._brightness = Adw.ComboRow(title="B_rightness", use_underline=True, model=Gtk.StringList.new(
            [label for label, _ in LEVELS.values()]))
        self._brightness.connect("notify::selected", lambda row, _: self._change(
            brightness=BRIGHTNESS[row.get_selected()]))
        self._speed = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 4, 1)
        self._speed.set_size_request(180, -1)
        self._speed.set_margin_top(6)
        self._speed.set_margin_bottom(6)
        self._speed.set_round_digits(0)
        for value, label in ((1, "Slow"), (2, None), (3, None), (4, "Fast")):
            self._speed.add_mark(value, Gtk.PositionType.BOTTOM, label)
        self._speed.connect("value-changed", lambda scale: self._change(speed=round(scale.get_value())))
        self._speed_row = Adw.ActionRow(title="_Speed", use_underline=True, activatable_widget=self._speed)
        self._speed_row.add_suffix(self._speed)
        self._speed.update_property([Gtk.AccessibleProperty.LABEL], ["Speed"])

        self._pair_buttons, pair_rows = [], []
        for part, title in enumerate(("Back_ground color", "_Wave color")):
            name = title.replace("_", "")
            button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False, title=name),
                                           valign=Gtk.Align.CENTER)
            button.update_property([Gtk.AccessibleProperty.LABEL], [name])
            button.connect("notify::rgba", self._pair_chosen, part)
            row = Adw.ActionRow(title=title, use_underline=True, activatable_widget=button)
            row.add_suffix(button)
            self._pair_buttons.append(button)
            pair_rows.append(row)
        self._pair_group = group(*pair_rows)

        self._no_tile = Gtk.ToggleButton()  # never shown; keeps every tile in one group
        self._effects = self._gallery()
        self._effect_tiles = {}
        self._own_colors = {effect: Swatch(RAINBOW, effect) for effect in COLORED}
        for effect, name in EFFECTS.items():
            swatch = self._own_colors.get(effect) or Swatch(RAINBOW, effect)
            picture = Gtk.Overlay(child=swatch)
            if effect in ARROWS:
                picture.add_overlay(Gtk.Image(icon_name=ARROWS[effect], pixel_size=24,
                                              halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
            self._effect_tiles[effect] = self._add_tile(
                self._effects, name, picture, swatch, lambda e=effect: {**self._builtin, "effect": e})
        self._animations = self._gallery()
        self._animation_tiles = {}
        self.add = add_button("New Animation", window.edit_animation)
        self._animations_group = group(self._animations, title="Animations", header_suffix=self.add)
        self._live = self._gallery()

        self._match = Adw.ExpanderRow(title="Keyboard Color _Calibration", use_underline=True, show_enable_switch=True,
                                       subtitle=(
            "The keyboard’s blue light is weak, so white looks yellow without this"))
        self._match.connect("notify::enable-expansion", self._balance_chosen)
        self._balance, self._showing_white, self._loading = {}, 0, False
        for name, title, low, high in (("warmth", "White Warm_th", "Cooler", "Warmer"),
                                       ("tint", "White T_int", "Greener", "Pinker")):
            scale = self._balance[name] = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -10, 10, 1)
            scale.set_size_request(180, -1)
            scale.set_margin_top(6)
            scale.set_margin_bottom(6)
            scale.set_round_digits(0)
            for value, label in ((-10, low), (0, None), (10, high)):
                scale.add_mark(value, Gtk.PositionType.BOTTOM, label)
            scale.update_property([Gtk.AccessibleProperty.LABEL], [title.replace("_", "")])
            scale.connect("value-changed", self._balance_chosen)
            row = Adw.ActionRow(title=title, use_underline=True, activatable_widget=scale)
            row.add_suffix(scale)
            self._match.add_row(row)
        self._match.add_row(Adw.ActionRow(title="To Adjust", subtitle=(
            "Move a slider, and the keyboard turns white for a few seconds. Compare it with something white on "
            "your screen")))

        self._pause = Adw.SwitchRow(title="Sto_p Animations on Battery", use_underline=True,
                                    subtitle="The keyboard goes dark until you plug in")
        self._pause.connect("notify::active", lambda row, _: window.set_pause_on_battery(row.get_active()))
        self._once = Adw.SwitchRow(title="Play on Battery This Time", subtitle="Until you plug in")
        self._once.connect("notify::active", lambda row, _: window.set_plays_on_battery(row.get_active()))
        self._away = Adw.SwitchRow(title="Turn Off Light While Away",
                                   subtitle="When the screen locks, and on GNOME after 2 minutes without input")
        self._away.connect("notify::active", lambda row, _: window.set_dark_when_away(row.get_active()))
        self._controls = (
            top, group(self._on, self._once, self._one_color, self._brightness, self._speed_row),
            group(self._effects, title="Effects"), self._animations_group,
            group(self._live, title="Follow Your Typing or the Laptop"), self._pair_group,
            group(self._match, self._pause, self._away))
        self._missing = group(Adw.ActionRow(title="No keyboard lighting that this app can control was found", subtitle=(
            "It works with the four-zone keyboards of Legion, LOQ and IdeaPad Gaming laptops")))
        super().__init__(self._missing, *self._controls)
        self._preview.connect("map", lambda _: self._play())

    def update(self, state):
        self._missing.set_visible(not state["keyboard"])
        mine = (state["lighting"] or {}).get("id") == MINE
        for part in self._controls:
            part.set_visible(state["keyboard"] and (mine or part is not self._pair_group))
        lighting = state["lighting"] or {"kind": "off"}
        kind = lighting["kind"]
        effect = lighting.get("effect")
        names = {a["id"]: a["name"] for a in state["animations"]}
        own = self._own = {a["id"]: a for a in state["own_animations"]}
        if self._showing_white and state["lighting"] != self._white_over:
            GLib.source_remove(self._showing_white)
            self._showing_white = 0
            self._window.show_game(None, lambda *_: None)
        self._last = state["last_lit"] or self._first
        if self._last["kind"] == "builtin":
            self._builtin = self._last
        if self._last.get("id") == MINE:
            self._pair = self._last.get("colors", self._pair)
        colors = self._builtin["colors"]
        if any(color != colors[0] for color in colors):
            self._one_color.set_active(False)

        self._on.set_active(kind != "off")
        self._on.set_subtitle((set_by(state, "lighting") or "") if state["lighting"] else "Not set by this app yet")
        self._one_color.set_visible(effect in COLORED)
        self._colors.set_visible(effect in COLORED)
        self._speed_row.set_visible(kind == "builtin" and effect != "static")
        self._brightness.set_visible(kind != "off")
        self._speed.set_value(self._builtin["speed"])
        self._brightness.set_selected(BRIGHTNESS.index(self._last["brightness"]))
        self._label_colors()
        for button, color in zip(self._color_buttons + self._pair_buttons, [*colors, *self._pair]):
            if color_of(button) != color:
                button.set_rgba(rgba(color))

        match_rows(self._animation_tiles, list(names), lambda id: self._add_animation(id, id in own),
                   lambda tile: tile.cell.get_parent().remove(tile.cell))
        for id, tile in self._animation_tiles.items():
            tile.swatch.set_colors(self._look(id, own))
            self._name_tile(tile, names[id])
        for swatch in self._own_colors.values():
            swatch.set_colors(colors)
        chosen = self._effect_tiles.get(effect) or self._animation_tiles.get(lighting.get("id"))
        (chosen or self._no_tile).set_active(True)
        self._pause.set_active(state["pause_on_battery"])
        once = state.get("plays_on_battery", False)  # missing from an older service
        self._once.set_active(once)
        self._once.set_visible(once or "battery" in state["paused"])
        self._away.set_active(state["dark_when_away"])
        self._loading = True
        self._match.set_enable_expansion(state["balance"]["on"])
        for name, scale in self._balance.items():
            scale.set_value(state["balance"][name])
        self._loading = False

        if kind == "off":
            shown, name = DARK, "Backlight off" if state["lighting"] else "Choose an effect to light the keyboard"
        elif kind == "builtin":
            shown, name = colors if effect in COLORED else RAINBOW, EFFECTS[effect]
        else:
            shown = self._look(lighting["id"], own)
            name = names.get(lighting["id"], "Unknown animation")
        if "battery" in state["paused"]:
            shown, name = DARK, f"{name} is off because {PAUSES['battery']}"
        elif state["paused"]:
            name += " is paused because " + " and ".join(
                PAUSES.get(reason, reason) for reason in state["paused"])
        else:
            name = FOLLOWS.get(lighting.get("id"), name)
        self._caption.set_label(name)
        self._preview.show_colors(shown, LEVELS[self._last["brightness"]][1], f"Keyboard preview: {name}")
        self._moving = None if state["paused"] else lighting
        self._play()

    def _play(self):
        """The same lighting plays on. It begins again only after something stopped it."""
        lighting = self._moving
        wanted = lighting and ({**lighting, "brightness": None}, self._own.get(lighting.get("id")))
        if wanted != self._played or not self._preview.playing:
            self._played = wanted
            if lighting and lighting["kind"] == "animated":
                self._preview.mirror(self._window.get_colors)
            else:
                self._preview.play(lighting and preview(lighting, self._own))

    def _look(self, id, own):
        if id != MINE:
            return look(id, own)
        ground, wave = map(tuple, self._pair)
        return ground, wave, wave, ground

    def _gallery(self):
        gallery = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=6,
                              row_spacing=6, min_children_per_line=2, max_children_per_line=5)
        gallery.connect("child-activated", lambda _, cell: cell.tile.set_active(True))
        return gallery

    def _add_animation(self, id, own):
        swatch = Swatch(UNKNOWN)
        tile = self._add_tile(self._live if id in FOLLOWS else self._animations, "", swatch, swatch, lambda: {
            "kind": "animated", "id": id, "brightness": self._last["brightness"],
            **({"colors": self._pair} if id == MINE else {})})
        if id in FOLLOWS:
            tile.cell.set_tooltip_text(FOLLOWS[id])
            tile.cell.update_property([Gtk.AccessibleProperty.DESCRIPTION], [FOLLOWS[id]])
        tile.edit = None
        if own:
            tile.edit = Gtk.Button(icon_name="document-edit-symbolic", css_classes=["osd", "circular", "edit"],
                                   halign=Gtk.Align.END, valign=Gtk.Align.START)
            tile.edit.connect("clicked", lambda _: self._window.edit_animation(id))
            tile.cell.set_child(None)
            corner = Gtk.Overlay(child=tile)
            corner.add_overlay(tile.edit)
            tile.cell.set_child(corner)
        return tile

    def _name_tile(self, tile, name):
        if tile.name.get_label() == name:
            return
        tile.name.set_label(name)
        for part in tile, tile.cell:
            part.update_property([Gtk.AccessibleProperty.LABEL], [name])
        if tile.edit:
            tile.edit.set_tooltip_text(f"Edit {name}")
            tile.edit.update_property([Gtk.AccessibleProperty.LABEL], [f"Edit {name}"])

    def _add_tile(self, gallery, name, picture, swatch, lighting):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        label = Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=12)
        box.append(picture)
        box.append(label)
        # The gallery moves focus between its cells with the arrow keys, so the button inside takes none.
        tile = Gtk.ToggleButton(child=box, group=self._no_tile, css_classes=["flat", "tile"], focusable=False)
        cell = Gtk.FlowBoxChild(child=tile)
        tile.name, tile.cell, tile.swatch, cell.tile = label, cell, swatch, tile
        for part in tile, cell:
            part.update_property([Gtk.AccessibleProperty.LABEL], [name])
        cell.update_state([Gtk.AccessibleState.SELECTED], [0])
        tile.connect("notify::active", lambda t, _: cell.update_state(
            [Gtk.AccessibleState.SELECTED], [int(t.get_active())]))
        tile.connect("toggled", lambda t: t.get_active() and self._choose(lighting(), cell))
        # Under the pointer, or reached with the keyboard. Focus from a click would play for as long as it stays.
        looked_at = Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.FOCUS_VISIBLE

        def follow(cell, before):
            now = bool(cell.get_state_flags() & looked_at)
            if now != bool(before & looked_at):
                swatch.play(preview(lighting(), self._own) if now else None)
        cell.connect("state-flags-changed", follow)
        gallery.append(cell)
        return tile

    def _choose(self, lighting, cell):
        """Settings above the tiles come and go with a choice. The tiles stay where they are on screen."""
        scroll, page = self.get_child().get_vadjustment(), self.get_child().get_child().get_child()
        value, place = scroll.get_value(), cell.compute_bounds(page)[1].get_y()
        self._window.set_lighting(lighting)
        frames = iter((GLib.SOURCE_CONTINUE, GLib.SOURCE_REMOVE))

        def follow(*_):
            again = next(frames)
            if not again:  # the second frame, because the first one does the layout after this
                scroll.set_value(value + cell.compute_bounds(page)[1].get_y() - place)
            return again
        if value:
            self.add_tick_callback(follow)

    def _label_colors(self):
        one = self._one_color.get_active()
        for button, name in zip(self._color_buttons, ZONES):
            label = "Keyboard color" if one else f"{name} color"
            button.set_tooltip_text(label)
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.set_visible(not one or name == ZONES[0])

    def _change(self, **changes):
        self._window.set_lighting({**self._last, **changes})

    def _color_chosen(self, button, _, zone):
        colors = list(self._builtin["colors"])
        colors[zone] = color_of(button)
        self._change(colors=[colors[zone]] * 4 if self._one_color.get_active() else colors)

    def _balance_chosen(self, control, *_):
        if self._loading:
            return
        balance = {"on": self._match.get_enable_expansion(),
                   **{name: round(scale.get_value()) for name, scale in self._balance.items()}}
        self._window.set_balance(balance)
        lighting = self._window.state["lighting"]
        if control is not self._match and lighting:  # a keyboard that was never set stays alone
            self._white_left, self._white_over = WHITE_S, lighting
            if not self._showing_white:
                self._show_white()
                self._showing_white = GLib.timeout_add_seconds(1, self._show_white)

    def _show_white(self):
        """The service ends it by itself when this stops asking."""
        self._white_left -= 1
        # A dialog can be a game, which has the keyboard then.
        if self._white_left < 0 or not self.get_mapped() or self._window.get_visible_dialog():
            self._showing_white = 0
            return GLib.SOURCE_REMOVE
        self._window.show_game([[255, 255, 255]] * 4, lambda *_: None)
        return GLib.SOURCE_CONTINUE

    def _pair_chosen(self, button, _, part):
        pair = list(self._pair)
        pair[part] = color_of(button)
        self._change(colors=pair)

    def _one_color_changed(self, *_):
        self._label_colors()
        colors = self._builtin["colors"]
        if self._one_color.get_active() and any(color != colors[0] for color in colors):
            self._change(colors=[colors[0]] * 4)
