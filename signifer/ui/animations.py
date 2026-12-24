"""The editor for the user's own animations."""
from gi.repository import Adw, Gtk

from ..model import MAX_FRAMES, MAX_MS, MIN_FRAME_MS, colors_at, own_animation_from_dict
from .automation import EditDialog, unique_id
from .keyboard import ZONES, Preview, Swatch, color_of, rgba
from .pages import Page, add_button, group

START = [{"colors": [[0, 200, 255], [40, 110, 255], [120, 70, 255], [220, 50, 200]], "hold_ms": 500, "fade_ms": 1500},
         {"colors": [[220, 50, 200], [255, 70, 90], [255, 130, 40], [255, 190, 40]], "hold_ms": 500, "fade_ms": 1500}]
PREVIEW_US = 33_000  # between pictures


class FrameRow(Adw.ExpanderRow):
    def __init__(self, frame, changed, act):
        super().__init__()
        self._changed = changed
        self._swatch = Swatch((), "static")
        self._swatch.set_size_request(64, 28)
        self._swatch.set_hexpand(False)
        self._swatch.set_valign(Gtk.Align.CENTER)
        self.add_prefix(self._swatch)

        self._colors = []
        colors = Adw.WrapBox(child_spacing=6, line_spacing=6, justify=Adw.JustifyMode.FILL, justify_last_line=True,
                             margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        for zone, color in zip(ZONES, frame["colors"]):
            button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False, title=f"{zone} Color"),
                                           rgba=rgba(color), tooltip_text=f"{zone} color")
            button.update_property([Gtk.AccessibleProperty.LABEL], [f"{zone} color"])
            button.connect("notify::rgba", self._update)
            self._colors.append(button)
            colors.append(button)

        self._times = []
        for title, ms in (("Hold (seconds)", frame["hold_ms"]), ("Fade to next (seconds)", frame["fade_ms"])):
            row = Adw.SpinRow.new_with_range(0, MAX_MS / 1000, 0.1)
            row.set_title(title)
            row.set_digits(1)
            row.set_numeric(True)
            row.set_accessible_role(Gtk.AccessibleRole.GROUP)  # libadwaita hides this kind of row from screen readers
            row.set_value(ms / 1000)
            row.connect("notify::value", self._update)
            self._times.append(row)

        self._buttons = {}
        actions = Gtk.Box(spacing=6, homogeneous=True, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        for action, icon in (("Move Up", "go-up-symbolic"), ("Move Down", "go-down-symbolic"),
                             ("Duplicate", "edit-copy-symbolic"), ("Delete", "user-trash-symbolic")):
            button = Gtk.Button(icon_name=icon, tooltip_text=action, css_classes=["flat"])
            button.connect("clicked", lambda _, a=action: act(self, a))
            self._buttons[action] = button
            actions.append(button)
        for child in (colors, *self._times, actions):
            self.add_row(child if isinstance(child, Gtk.ListBoxRow) else
                         Gtk.ListBoxRow(child=child, activatable=False, focusable=False))
        self._update()

    @property
    def frame(self) -> dict:
        hold, fade = (round(row.get_value() * 10) * 100 for row in self._times)
        return {"colors": [color_of(button) for button in self._colors], "hold_ms": hold, "fade_ms": fade}

    def _update(self, *_):
        """Neither time can go so low that the frame gets too short."""
        for row, other in (self._times, self._times[::-1]):
            row.get_adjustment().set_lower(max(0, MIN_FRAME_MS / 1000 - round(other.get_value(), 1)))
        frame = self.frame
        self._swatch.set_colors(tuple(map(tuple, frame["colors"])))
        self.set_subtitle(f"Holds {frame['hold_ms'] / 1000:g} s, fades {frame['fade_ms'] / 1000:g} s")
        self._changed()

    def place(self, index, count):
        self.set_title(f"Frame {index + 1}")
        for action, possible in (("Move Up", index > 0), ("Move Down", index < count - 1),
                                 ("Duplicate", count < MAX_FRAMES), ("Delete", count > 1)):
            self._buttons[action].set_sensitive(possible)

    def focus(self, *actions):
        """Focus the first of these buttons that can be used."""
        next(b for b in (self._buttons[action] for action in actions) if b.get_sensitive()).grab_focus()

    def commit(self):
        for row in self._times:
            row.update()


class AnimationDialog(EditDialog):
    def __init__(self, window, animation=None):
        super().__init__(window, "Edit Animation" if animation else "New Animation", 680)
        self._id = animation and animation["id"]
        self._rows, self._frames = [], ()
        self._name = Adw.EntryRow(title="_Name", use_underline=True, max_length=40, activates_default=True)
        self._name.set_text(animation["name"] if animation else "")
        self._name.connect("changed", self._check)

        self._preview = Preview()
        self._drawn_at = 0
        self._preview.add_tick_callback(self._play)  # runs only while the preview is on screen
        for side in ("start", "end", "top", "bottom"):
            self._preview.set_property(f"margin-{side}", 12)
        self._view.add_top_bar(self._preview)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self._add = add_button("Add Frame", lambda: self._insert(
            len(self._rows), self._rows[-1].frame).set_expanded(True))
        groups = [group(self._name), group(self._list, title="Frames", header_suffix=self._add, description=(
            f"Played in order, again and again. A frame lasts at least {MIN_FRAME_MS / 1000:g} seconds."))]
        if animation:
            delete = Adw.ButtonRow(title="_Delete Animation…", use_underline=True)
            delete.add_css_class("destructive-action")
            delete.connect("activated", lambda _: self._confirm_delete())
            groups.append(group(delete))
        else:
            self._name.connect("map", lambda row: row.grab_focus())
        self._view.set_content(Page(*groups))
        for frame in animation["frames"] if animation else START:
            self._insert(len(self._rows), frame)
        self._show_at(0)
        self._saved = self._value()
        self.set_can_close(False)
        self.connect("close-attempt", lambda _: self._leave())
        self._check()

    def _value(self) -> tuple[str, list[dict]]:
        return self._name.get_text().strip(), [row.frame for row in self._rows]

    # Frames

    def _insert(self, index, frame) -> FrameRow:
        row = FrameRow(frame, self._frames_changed, self._act)
        self._rows.insert(index, row)
        self._list.insert(row, index)
        self._frames_changed()
        return row

    def _act(self, row, action):
        index = self._rows.index(row)
        if action == "Duplicate":
            self._insert(index + 1, row.frame)
            return
        self._rows.remove(row)
        self._list.remove(row)
        if action == "Delete":
            self._frames_changed()
            self._rows[min(index, len(self._rows) - 1)].grab_focus()
            return
        index += -1 if action == "Move Up" else 1
        self._rows.insert(index, row)
        self._list.insert(row, index)
        self._frames_changed()
        row.focus(action, "Move Up", "Move Down")

    def _frames_changed(self):
        if not self._rows:
            return
        for index, row in enumerate(self._rows):
            row.place(index, len(self._rows))
        self._add.set_sensitive(len(self._rows) < MAX_FRAMES)
        self._frames = own_animation_from_dict(
            {"id": "my-preview", "name": "Preview", "frames": [row.frame for row in self._rows]}).frames
        self._drawn_at = 0

    def _play(self, _preview, clock):
        now = clock.get_frame_time()
        if now - self._drawn_at >= PREVIEW_US:
            self._drawn_at = now
            self._show_at(now / 1_000_000 if Adw.get_enable_animations(self) else 0)
        return True

    def _show_at(self, seconds):
        self._preview.show_colors(colors_at(self._frames, seconds), 1, "Animation preview")

    # Leaving

    def _check(self, *_):
        self._save_button.set_sensitive(bool(self._name.get_text().strip()))

    def _leave(self):
        for row in self._rows:
            row.commit()
        if self._value() == self._saved:
            self.force_close()
        else:
            self._ask("Discard Changes?", "What you changed in this animation will be lost",
                      "Discard", self.force_close)

    def _save(self):
        self._save_button.set_sensitive(False)
        for row in self._rows:
            row.commit()  # a number that is still being typed counts too
        name, frames = self._value()
        state = self._window.state
        self._id = self._id or unique_id(name, {a["id"] for a in state["animations"]}, "animation", "my-")
        animation = {"id": self._id, "name": name, "frames": frames}
        own = [animation if a["id"] == self._id else a for a in state["own_animations"]]
        self._window.set_animations(own if animation in own else [*own, animation], self._play_saved)

    def _play_saved(self, error):
        # The service already shows the new frames. Choosing it again would count as the user's own
        # choice, even when a rule is playing it.
        if not error and (self._window.state["lighting"] or {}).get("id") != self._id:
            lit = self._window.state["last_lit"]
            self._window.set_lighting({"kind": "animated", "id": self._id,
                                       "brightness": lit["brightness"] if lit else 2})
        self._finished(error)

    def _confirm_delete(self):
        used = [scene["name"] for scene in self._window.state["scenes"]
                if (scene["lighting"] or {}).get("id") == self._id]
        self._ask("Delete This Animation?", "This can’t be undone" if not used else
                  f"These scenes use it and will show its first colors instead: {', '.join(used)}"
                  if len(used) > 1 else
                  f"The scene “{used[0]}” uses it and will show its first colors instead", "Delete", self._delete)

    def _delete(self):
        self._window.set_animations(
            [a for a in self._window.state["own_animations"] if a["id"] != self._id], self._deleted)
