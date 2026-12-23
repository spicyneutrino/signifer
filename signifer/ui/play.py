"""The games, played on the real keyboard and shown in a dialog."""
from gi.repository import Adw, Gdk, GLib, Gsk, Gtk

from .games import ZONE, Chase, Slither, Snake
from .keyboard import DARK, Preview, rect, rgba, rounded

FRAME_MS = 33
RESEND_S = 1  # the service ends a game it hears nothing from
REST_S = 1  # before a key begins the next game, because hands are still busy when one ends
STEER = {name: way for names, way in ((("Left", "a"), (-1, 0)), (("Right", "d"), (1, 0)),
                                      (("Up", "w"), (0, -1)), (("Down", "s"), (0, 1))) for name in names}


class Board(Gtk.Widget):
    """The snake and its food on the keys."""

    def __init__(self):
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG, hexpand=True)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Snake board"])
        self._game = None

    def show_game(self, game):
        self._game = game
        self.queue_draw()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 280, 760, -1, -1
        height = (for_size if for_size > 0 else 280) * Snake.HEIGHT // Snake.WIDTH
        return height, height, -1, -1

    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        size = min(width / Snake.WIDTH, height / Snake.HEIGHT)
        snapshot.append_color(rgba((24, 24, 28)), rect(0, 0, width, height))
        body = self._game.body if self._game else []
        for x in range(Snake.WIDTH):
            for y in range(Snake.HEIGHT):
                color, radius = (52, 52, 58), .15
                if (x, y) in body:
                    color = (225, 60, 60) if self._game.over else (120, 255, 150) if (x, y) == body[0] else (0, 190, 80)
                elif self._game and (x, y) == self._game.food:
                    color, radius = (255, 150, 30), .5  # round, so that it does not differ only in color
                area = rect((x + .06) * size, (y + .06) * size, .88 * size, .88 * size)
                snapshot.push_rounded_clip(rounded(area, .88 * size * radius))
                snapshot.append_color(rgba(color), area)
                snapshot.pop()


class GameDialog(Adw.Dialog):
    """Plays while the window has the focus. Closing it gives the keyboard its lighting back."""

    def __init__(self, window, picture):
        super().__init__(title=self.TITLE, content_width=self.WIDTH)
        self._window, self._picture = window, picture
        self._game = None
        self._now = self._ended_at = 0.0  # seconds played, and when this game ended
        self._drawn_at = GLib.get_monotonic_time()
        self._held = set()  # keys that are down, because a held key repeats
        self._sent, self._sent_at, self._sending = None, 0.0, False
        self._status = Gtk.Label(label=f"Press {self.KEYS} to start", css_classes=["title-2"], wrap=True,
                                 justify=Gtk.Justification.CENTER, accessible_role=Gtk.AccessibleRole.STATUS)
        help = Gtk.Label(label=self.HELP, wrap=True, justify=Gtk.Justification.CENTER, css_classes=["dim-label"])
        self._problem = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, visible=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_top=12, margin_bottom=24, margin_start=24, margin_end=24)
        for child in (picture, self._status, help, self._problem):
            box.append(child)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._key_pressed)
        keys.connect("key-released", lambda _, _value, code, _state: self._held.discard(code))
        self.add_controller(keys)
        self._timer = GLib.timeout_add(FRAME_MS, self._tick)
        self.connect("closed", lambda _: self._stop())

    def _key_pressed(self, _, value, code, _state):
        if value == Gdk.KEY_Escape:
            return Gdk.EVENT_PROPAGATE
        key = self._key(value, code)
        if key is None:
            return Gdk.EVENT_PROPAGATE
        if code not in self._held:
            self._held.add(code)
            self._press(key)
        return Gdk.EVENT_STOP

    def _press(self, key):
        if self._game and not self._game.over:
            self._game.press(key, self._now)
        elif not self._game or self._now - self._ended_at >= REST_S:
            self._game, self._now, self._ended_at = self.GAME(), 0.0, None
            self._game.press(key, 0)

    def _tick(self):
        now = GLib.get_monotonic_time()
        passed, self._drawn_at = (now - self._drawn_at) / 1_000_000, now
        if not self._window.is_active():
            self._held.clear()  # their release goes to another window
        elif self._game:
            self._now += min(passed, .1)  # a hiccup does not cost a game
            self._draw()
        return GLib.SOURCE_CONTINUE

    def _draw(self):
        self._game.advance(self._now)
        if self._game.over and self._ended_at is None:
            self._ended_at = self._now
        score = f"Score: {self._game.score}"
        status = f"Game over. {score}\nPress {self.KEYS} to play again" if self._game.over else score
        if status != self._status.get_label():
            self._status.set_label(status)
        colors = self._game.colors(self._now)
        self._show(colors)
        now = GLib.get_monotonic_time() / 1_000_000
        if self._window.state["keyboard"] and not self._sending and (
                colors != self._sent or now - self._sent_at >= RESEND_S):
            self._sent, self._sent_at, self._sending = colors, now, True
            self._window.show_game(colors, self._answered)

    def _answered(self, _result, error):
        self._sending = False
        self._problem.set_label(error or "")
        self._problem.set_visible(bool(error))

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
            if self._sent:
                self._window.show_game(None, lambda *_: None)


class KeyboardGameDialog(GameDialog):
    """A game on the real keyboard alone. The picture only copies it."""

    def __init__(self, window):
        super().__init__(window, Preview())
        self._show(DARK)

    def _key(self, _value, code):
        return ZONE.get(code - 8)  # Wayland and X11 count from 8

    def _show(self, colors):
        self._picture.show_colors(colors, 1, "The game on your keyboard")


class ChaseDialog(KeyboardGameDialog):
    TITLE, WIDTH, GAME, KEYS = "Light Chase", 560, Chase, "any key"
    HELP = ("Look at your keyboard. When a part lights up, press any key there before the light fades. "
            "Each one is a little faster")


class SlitherDialog(KeyboardGameDialog):
    TITLE, WIDTH, GAME, KEYS = "Keyboard Snake", 560, Slither, "any key"
    HELP = ("Look at your keyboard. The green snake glides over it and grows with each orange bite. Press any key on "
            "the left half to go left, or on the right half to go right. Turn before an end, and eat before the food fades")

    def _key(self, value, code):
        name, zone = Gdk.keyval_name(value), super()._key(value, code)
        if name in ("Left", "Right"):  # both are on the right half
            return -1 if name == "Left" else 1
        return None if zone is None else -1 if zone < 2 else 1


class SnakeDialog(GameDialog):
    TITLE, WIDTH, GAME, KEYS = "Snake on Screen", 800, Snake, "an arrow key"
    HELP = ("Steer with the arrow keys or W, A, S and D. The edges are open. "
            "Your keyboard glows green where the snake’s head is and orange where the food is")

    def __init__(self, window):
        super().__init__(window, Board())

    def _key(self, value, _code):
        return STEER.get(Gdk.keyval_name(Gdk.keyval_to_lower(value)))

    def _show(self, _colors):
        self._picture.show_game(self._game)


GAMES = {"slither": SlitherDialog, "chase": ChaseDialog, "snake": SnakeDialog}
