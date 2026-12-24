"""The games, played on the real keyboard and shown in a dialog."""
from gi.repository import Adw, Gdk, GLib, Gtk

from .games import KEYS, RED, ZONE, Chase, Snake, zone
from .keyboard import DARK, Preview, draw_keys, key_paths, push_deck

FRAME_MS = 33
RESEND_S = 1  # the service ends a game it hears nothing from
REST_S = 1  # before a key begins the next game, because hands are still busy when one ends
STEER = {name: way for names, way in ((("Left", "a"), (-1, 0)), (("Right", "d"), (1, 0)),
                                      (("Up", "w"), (0, -1)), (("Down", "s"), (0, 1))) for name in names}


class Board(Preview):
    """The snake and its food on their keys. The other keys show, more faintly, what the real keyboard shows."""

    def show_game(self, game, colors):
        self._game = game
        self.show_colors(colors, 1, "Snake on the keyboard")
        self.queue_draw()

    def do_snapshot(self, snapshot):
        width, height, game = self.get_width(), self.get_height(), self._game
        push_deck(snapshot, width, height)
        keys = [(row, n) for row, line in enumerate(KEYS) for n in range(len(line))]
        body = game.body if game else []
        food = game and game.food
        for z, color in enumerate(self._look[0]):
            draw_keys(snapshot, width, key_paths(width, height, [
                key for key in keys if zone(key) == z and key not in body and key != food]), color, .3)
        if game:
            draw_keys(snapshot, width, key_paths(width, height, body[1:]), RED if game.over else game.BODY, 1, .9)
            draw_keys(snapshot, width, key_paths(width, height, body[:1]), RED if game.over else game.HEAD, 1, 1)
        if food:  # dark inside, so that it does not differ only in color
            draw_keys(snapshot, width, key_paths(width, height, [food]), game.FOOD, 1, .15)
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
        text = self.HELP
        if window.state["keyboard"] and not window.state["lighting"]:
            text += ".\n\nAfter the game the keyboard turns plain white, because you have not chosen a lighting yet"
        help = Gtk.Label(label=text, wrap=True, justify=Gtk.Justification.CENTER, css_classes=["dim-label"])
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
            self._window.say(status)
        colors = self._game.colors(self._now)
        self._show(colors)
        now = GLib.get_monotonic_time() / 1_000_000
        if self._window.state["keyboard"] and not self._sending and (
                colors != self._sent or now - self._sent_at >= RESEND_S):
            self._sent, self._sent_at, self._sending = colors, now, True
            self._window.show_game(colors, self._answered)

    def _answered(self, _result, error):
        self._sending = False
        if error and error != self._problem.get_label():
            self._window.say(error)
        self._problem.set_label(error or "")
        self._problem.set_visible(bool(error))

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
            if self._sent:
                self._window.show_game(None, lambda *_: None)


class ChaseDialog(GameDialog):
    TITLE, WIDTH, GAME, KEYS = "Light Chase", 560, Chase, "any key"
    HELP = ("Look at your keyboard. When a part lights up, press any key there before the light fades. "
            "Each one is a little faster")

    def __init__(self, window):
        super().__init__(window, Preview())
        self._show(DARK)

    def _key(self, _value, code):
        return ZONE.get(code - 8)  # Wayland and X11 count from 8

    def _show(self, colors):
        self._picture.show_colors(colors, 1, "Keyboard with the light to catch")


class SnakeDialog(GameDialog):
    TITLE, WIDTH, GAME, KEYS = "Snake", 860, Snake, "an arrow key"
    HELP = ("Steer with the arrow keys or W, A, S and D. The edges are open. Your keyboard has four lights, so each "
            "shows a mix of what is on its keys: green for the snake, brighter near its head, and orange for the food")

    def __init__(self, window):
        super().__init__(window, Board())
        self._show(DARK)

    def _key(self, value, _code):
        return STEER.get(Gdk.keyval_name(Gdk.keyval_to_lower(value)))

    def _show(self, colors):
        self._picture.show_game(self._game, colors)


GAMES = {"snake": SnakeDialog, "chase": ChaseDialog}
