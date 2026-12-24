"""Decides what the keyboard shows. An alert comes first, then darkness while away, a game, darkness instead of an
animation on battery, and the user's choice."""
from collections.abc import Callable

from gi.repository import GLib

from ..model import Animated, Builtin, Colors, HardwareError, Lighting, Off
from .animations import Animation, imitate

BLACK = ((0, 0, 0),) * 4
LONGEST_PAUSE_S = 60  # between tries, while the keyboard refuses
# The keyboard cannot be read, so this follows an alert when the user never chose a lighting.
PLAIN = Builtin("static", ((255, 255, 255),) * 4, brightness=1)


def imitated(lighting: Lighting | None) -> bool:
    """The keyboard picks the colors of these effects itself, and cannot make them darker."""
    return (isinstance(lighting, Builtin) and lighting.effect in ("smooth", "wave-left", "wave-right")
            and lighting.brightness < 1)


class Lights:
    def __init__(self, player, animations: dict, lighting: Lighting | None = None,
                 pause_on_battery: bool = True, dark_when_away: bool = False,
                 changed: Callable[[], None] = lambda: None):
        self._player, self._animations = player, animations
        self.lighting = lighting  # the user's choice; None means never chosen
        self.error: str | None = None
        self._pause_on_battery, self._dark_when_away = pause_on_battery, dark_when_away
        self.plays_on_battery = False  # allowed by the user until the charger is connected
        self._conditions: set[str] = set()
        self._alert: Builtin | None = None
        self._game: Builtin | None = None
        self._covered: Builtin | Off | None = None  # by what, when the keyboard was last told
        self._playing: Animation | None = None  # None while the keyboard shows something by itself
        self._unsent = False  # the keyboard refused what it should be showing
        self._fallback: Builtin | None = None
        self._changed = changed  # called after a new try, which may have ended the error
        self._retry, self._pause = 0, 1

    @property
    def _covering(self) -> Builtin | Off | None:
        """What hides the user's choice for now."""
        return self._cover(self.lighting)

    def _cover(self, lighting: Lighting | None) -> Builtin | Off | None:
        away = self._conditions & {"idle", "locked"}
        if not self._game and isinstance(lighting, Animated) and lighting.id in self._animations and self._animations[lighting.id].live:
            away.discard("idle")
        if self._alert:
            return self._alert
        if self._dark_when_away and away:
            return Off() if lighting or self._fallback else None  # leave a keyboard alone that never showed anything of ours
        return self._game or (Off() if self._stops(lighting) else None)

    def _stops(self, lighting: Lighting | None) -> bool:
        """Is this an animation, while those stop to save the battery?"""
        return self._saves_battery and (imitated(lighting) or
                                        isinstance(lighting, Animated) and lighting.id in self._animations)

    @property
    def _saves_battery(self) -> bool:
        return "battery" in self._conditions and self._pause_on_battery and not self.plays_on_battery

    @property
    def paused(self) -> list[str]:
        if self._covered == Off() and self._stops(self.lighting) and not (
                self._dark_when_away and self._conditions & {"idle", "locked"}):
            return ["battery"]
        return self._pauses(self._playing)

    def _pauses(self, animation: Animation | None) -> list[str]:
        if animation is None:
            return []
        ignored = {"battery"} if not self._saves_battery else set()
        if animation.live:
            ignored.add("idle")  # listening to music is not being away
        if not animation.listens:
            ignored.add("unsure")
        return sorted(self._conditions - ignored)

    def set(self, lighting: Lighting) -> None:
        """The new choice. It waits while something covers it. Raises HardwareError and keeps the old one."""
        cover = self._cover(lighting)
        if cover is None:
            self._show(lighting)
            self._unsent = False
        else:
            self._check(lighting)
            if cover != self._covered or self._unsent:
                self._show(cover)
                self._unsent = False
        self.lighting, self._covered = lighting, cover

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
        self._alert = alert
        self._update()

    def set_game(self, game: Builtin | None) -> None:
        """The next picture of a game, or None when it ends."""
        self._game = game
        self._update()

    def _update(self) -> None:
        if self._covering != self._covered or self._unsent:
            self.resend()

    def set_condition(self, name: str, active: bool) -> None:
        """name is "battery", "idle", "locked", or "unsure" while nobody can say whether the screen is locked."""
        (self._conditions.add if active else self._conditions.discard)(name)
        if name == "battery" and not active:
            self.plays_on_battery = False
        self._update()
        self._player.set_paused(bool(self.paused))  # also when the keyboard refused to go dark

    def set_pause_on_battery(self, enabled: bool) -> None:
        self._pause_on_battery, self.plays_on_battery = enabled, False
        self._update()
        self._player.set_paused(bool(self.paused))

    def set_plays_on_battery(self, enabled: bool) -> None:
        self.plays_on_battery = enabled and "battery" in self._conditions
        self._update()
        self._player.set_paused(bool(self.paused))

    def set_dark_when_away(self, enabled: bool) -> None:
        self._dark_when_away = enabled
        self._update()

    def resend(self) -> None:
        """Show what belongs on the keyboard, at startup and after sleep. Failures go to error."""
        self._covered = self._covering
        lighting = self._covered or self.lighting or self._fallback
        self._unsent = False
        if lighting is None:
            self.error = None
            return
        try:
            self._show(lighting)
        except HardwareError as error:
            self.failed(str(error))
        else:
            if self._covered:
                self._fallback = PLAIN

    def _try_again(self) -> None:  # returns None, so it runs once
        self._retry, self._pause = 0, min(self._pause * 2, LONGEST_PAUSE_S)
        self.resend()
        self._changed()

    def failed(self, message: str) -> None:
        """The keyboard refused something, now or later, in an animation or a picture that had to wait."""
        self.error = message
        self._unsent = True
        if not self._retry:
            self._retry = GLib.timeout_add_seconds(self._pause, self._try_again)

    def _check(self, lighting: Lighting) -> None:
        if isinstance(lighting, Animated) and lighting.id not in self._animations:
            raise HardwareError(f"The saved animation {lighting.id!r} no longer exists")

    def _animation(self, lighting: Animated):
        animation = self._animations[lighting.id]
        return animation.recolor(lighting.colors) if lighting.colors and animation.recolor else animation

    def _show(self, lighting: Lighting) -> None:
        self._check(lighting)
        animation, brightness = None, 2
        match lighting:
            case Off():
                self._player.show(Builtin("static", BLACK))
            case Builtin(effect, colors, speed, dim) if imitated(lighting):
                animation, brightness = imitate(effect, colors, speed), dim
            case Builtin():
                self._player.show(lighting)
            case Animated():
                animation, brightness = self._animation(lighting), lighting.brightness
        if animation:
            self._player.play(animation, brightness, bool(self._pauses(animation)))
        self.error, self._playing = None, animation
        if self._retry:
            GLib.source_remove(self._retry)
        self._retry, self._pause = 0, 1
        self._player.set_paused(bool(self.paused))
