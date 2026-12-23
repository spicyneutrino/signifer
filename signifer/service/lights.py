"""Decides what the keyboard shows: an alert if there is one, then a game, otherwise the user's choice."""
from ..model import Animated, Builtin, Colors, HardwareError, Lighting, Off
from .animations import imitate

BLACK = ((0, 0, 0),) * 4
# The keyboard cannot be read, so this follows an alert when the user never chose a lighting.
PLAIN = Builtin("static", ((255, 255, 255),) * 4, brightness=1)


class Lights:
    def __init__(self, player, animations: dict, lighting: Lighting | None = None,
                 pause_on_battery: bool = True):
        self._player, self._animations = player, animations
        self.lighting = lighting  # the user's choice; None means never chosen
        self.error: str | None = None
        self._pause_on_battery = pause_on_battery
        self._conditions: set[str] = set()
        self._alert: Builtin | None = None
        self._game: Builtin | None = None
        self._playing = False  # the keyboard shows the game, so its next picture goes on from that
        self._showing: Lighting | None = None  # what the keyboard last accepted
        self._unsent = False  # the keyboard refused what it should be showing
        self._fallback: Builtin | None = None

    @property
    def _covering(self) -> Builtin | None:
        """What hides the user's choice for now."""
        return self._alert or self._game

    @property
    def paused(self) -> list[str]:
        if not isinstance(self._showing, Animated):
            return []
        ignored = {"battery"} if not self._pause_on_battery else set()
        if self._showing.id in self._animations and self._animations[self._showing.id].live:
            ignored.add("idle")  # listening to music is not being away
        return sorted(self._conditions - ignored)

    def set(self, lighting: Lighting) -> None:
        """The new choice. During an alert or a game it waits. Raises HardwareError and keeps the old one."""
        if self._covering is None or self._unsent:
            self._show(lighting)
            self._unsent = self._covering is not None
        else:
            self._check(lighting)
        self.lighting = lighting

    def colors(self, lighting: Lighting | None) -> Colors:
        """Roughly what a lighting shows. Black when nothing is known."""
        match lighting:
            case Builtin("static" | "breath", colors):
                return colors
            case Builtin():
                return PLAIN.colors
            case Animated(id) if id in self._animations:
                animation = self._animation(lighting)
                try:
                    # Some begin dark, so look for the first light.
                    looks = [animation.still] if animation.still else map(animation.render, range(20))
                    return next((colors for colors in looks if any(map(any, colors))), BLACK)
                except HardwareError:
                    pass
        return BLACK

    def set_alert(self, alert: Builtin | None) -> None:
        """Safe to call often: sends only a change, or one the keyboard refused before."""
        if alert != self._alert or self._unsent:
            self._alert = alert
            self.resend()

    def set_game(self, game: Builtin | None) -> None:
        """The next picture of a game, or None when it ends."""
        if game != self._game or self._unsent:
            self._game = game
            if self._alert is None or self._unsent:
                self.resend()

    def set_condition(self, name: str, active: bool) -> None:
        """name is "battery", "idle" or "locked"."""
        (self._conditions.add if active else self._conditions.discard)(name)
        self._player.set_paused(bool(self.paused))

    def set_pause_on_battery(self, enabled: bool) -> None:
        self._pause_on_battery = enabled
        self._player.set_paused(bool(self.paused))

    def resend(self) -> None:
        """Show what belongs on the keyboard, at startup and after sleep. Failures go to error."""
        lighting = self._covering or self.lighting or self._fallback
        self._unsent = False
        if lighting is None:
            self.error = None
            return
        try:
            self._show(lighting)
        except HardwareError as error:
            self.error = str(error)
            self._unsent = True
        else:
            if self._covering:
                self._fallback = PLAIN

    def failed(self, message: str) -> None:
        """The player lost the keyboard in the middle of an animation."""
        self.error = message

    def _check(self, lighting: Lighting) -> None:
        if isinstance(lighting, Animated) and lighting.id not in self._animations:
            raise HardwareError(f"The saved animation {lighting.id!r} no longer exists")

    def _animation(self, lighting: Animated):
        animation = self._animations[lighting.id]
        return animation.recolor(lighting.colors) if lighting.colors and animation.recolor else animation

    def _show(self, lighting: Lighting) -> None:
        self._check(lighting)
        match lighting:
            case Off():
                self._player.show(Builtin("static", BLACK))
            case Builtin("smooth" | "wave-left" | "wave-right", colors, speed, brightness) if brightness < 1:
                # The keyboard picks these colors itself, and cannot make them darker.
                self._player.play(imitate(lighting.effect, colors, speed), brightness)
            case Builtin():
                self._player.show(lighting, moving=self._playing and lighting is self._game)
            case Animated():
                self._player.play(self._animation(lighting), lighting.brightness)
        self.error = None
        self._showing, self._playing = lighting, lighting is self._game
        self._player.set_paused(bool(self.paused))
