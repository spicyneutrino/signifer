"""Data shared by the service and the window. Everything crosses D-Bus as JSON."""
import re
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from shlex import quote

PROFILES = ("power-saver", "balanced", "performance")
BRIGHTNESS = (.1, .4, 1, 2)  # 1 and 2 are the keyboard's own levels, and the others a part of its lower one
LIMITS = ("ppt_pl1_spl", "ppt_pl2_sppt", "gpu_nv_ctgp", "cpu_temp", "gpu_temp")  # the firmware's names
EFFECTS = ("static", "breath", "smooth", "wave-left", "wave-right")

Color = tuple[int, int, int]
Colors = tuple[Color, Color, Color, Color]  # zones, left to right
ColorPair = tuple[Color, Color]  # the background, and what moves across it
MY_COLORS = ((0, 0, 90), (255, 120, 0))  # what My Ripple starts with
_APP = Path(__file__).parents[1]
# Where setup-*.sh are, for a command. A copy that was not installed has them elsewhere, and names the usual folder.
SCRIPTS = (quote(str(_APP)) if (_APP / "setup-advanced.sh").exists() and _APP != Path.home() / ".local/share/signifer"
           else "~/.local/share/signifer")
AUTO = "ripple-auto"  # the animation that keeps the four colors it was chosen on
NOT_TEXT = re.compile("[\0\ud800-\udfff]")  # JSON can hold these, but GTK cannot show them


class HardwareError(Exception):
    """A control is missing or refused the request. The message is shown to the user."""


@dataclass(frozen=True)
class Reading:
    """One look at the hardware. None means unavailable."""
    cpu_c: float | None = None
    fan_rpm: int | None = None
    battery_w: float | None = None  # always positive; see charging
    battery_pct: int | None = None
    battery_wh: float | None = None  # energy left; finer than the percentage
    battery_health_pct: float | None = None
    battery_cycles: int | None = None
    battery_minutes: int | None = None  # to empty, or to full when charging
    charging: bool | None = None
    on_ac: bool | None = None
    gpu_awake: bool | None = None
    firmware_profile: str | None = None  # the kernel's word, such as "low-power"


def _check_colors(colors, count=4):
    if len(colors) != count or any(len(c) != 3 for c in colors):
        raise ValueError(f"expected {count} RGB colors")
    if any(type(v) is not int or not 0 <= v <= 255 for c in colors for v in c):
        raise ValueError("color values must be whole numbers from 0 to 255")


def _check_brightness(value):
    if type(value) not in (int, float) or value not in BRIGHTNESS:
        raise ValueError(f"brightness must be one of {BRIGHTNESS}")


def _check_name(name, what):
    if not isinstance(name, str) or not name.strip() or len(name) > 40:
        raise ValueError(f"{what} needs a name of at most 40 characters")
    if NOT_TEXT.search(name):
        raise ValueError("a name has characters that cannot be shown")


@dataclass(frozen=True)
class Balance:
    """How to make the keyboard's lights look like the screen. Keyboards differ, so the user can adjust it."""
    on: bool = True
    warmth: int = 0  # -10 is the coolest white, 10 the warmest
    tint: int = 0  # -10 is the greenest, 10 the pinkest

    def __post_init__(self):
        if type(self.on) is not bool:
            raise ValueError("matching the screen must be on or off")
        if any(type(value) is not int or not -10 <= value <= 10 for value in (self.warmth, self.tint)):
            raise ValueError("warmth and tint must be whole numbers from -10 to 10")


def balance_from_dict(data: object) -> Balance:
    """Parse untrusted input. Raises ValueError. Use dataclasses.asdict for the way back."""
    try:
        return Balance(**data)
    except TypeError as error:
        raise ValueError(f"invalid color matching: {error}") from error


@dataclass(frozen=True)
class Off:
    pass


@dataclass(frozen=True)
class Builtin:
    effect: str
    colors: Colors
    speed: int = 1  # 1..4
    brightness: float = 2  # one of BRIGHTNESS

    def __post_init__(self):
        if self.effect not in EFFECTS:
            raise ValueError(f"unknown effect {self.effect!r}")
        _check_colors(self.colors)
        if type(self.speed) is not int or self.speed not in range(1, 5):
            raise ValueError("speed must be 1 to 4")
        _check_brightness(self.brightness)


@dataclass(frozen=True)
class Animated:
    id: str
    brightness: float = 2  # one of BRIGHTNESS
    colors: ColorPair | Colors | None = None  # only for an animation that can be recolored

    def __post_init__(self):
        if not isinstance(self.id, str):
            raise ValueError("animation id must be text")
        if self.colors is not None:
            _check_colors(self.colors, 4 if self.id == AUTO else 2)
        _check_brightness(self.brightness)


Lighting = Off | Builtin | Animated
_KINDS = {"off": Off, "builtin": Builtin, "animated": Animated}


def lighting_to_dict(value: Lighting) -> dict:
    kind = next(k for k, cls in _KINDS.items() if type(value) is cls)
    return {"kind": kind, **{name: field for name, field in asdict(value).items() if field is not None}}


def lighting_from_dict(data: object) -> Lighting:
    """Parse untrusted input. Raises ValueError."""
    try:
        fields = dict(data)
        cls = _KINDS[fields.pop("kind")]
        if cls is Builtin or fields.get("colors") is not None:
            fields["colors"] = tuple(tuple(c) for c in fields["colors"])
        return cls(**fields)
    except (KeyError, TypeError) as error:
        raise ValueError(f"invalid lighting: {error}") from error


MAX_FRAMES, MIN_FRAME_MS, MAX_MS = 24, 200, 10_000  # 200 ms keeps flashing below three a second


@dataclass(frozen=True)
class Frame:
    """Shows its colors for hold_ms, then fades to the next frame over fade_ms."""
    colors: Colors
    hold_ms: int
    fade_ms: int

    def __post_init__(self):
        _check_colors(self.colors)
        if any(type(ms) is not int or not 0 <= ms <= MAX_MS for ms in (self.hold_ms, self.fade_ms)):
            raise ValueError("a frame's times must be 0 to 10 seconds")
        if self.hold_ms + self.fade_ms < MIN_FRAME_MS:
            raise ValueError("each frame must last at least 0.2 seconds")


@dataclass(frozen=True)
class OwnAnimation:
    """Made by the user. The frames repeat forever."""
    id: str  # starts with "my-", so it never clashes with an animation that comes with the app
    name: str
    frames: tuple[Frame, ...]

    def __post_init__(self):
        if not isinstance(self.id, str) or not re.fullmatch(r"my-[a-z0-9-]{1,40}", self.id):
            raise ValueError("an animation id starts with my- and uses lowercase letters, numbers and dashes")
        _check_name(self.name, "an animation")
        if not 1 <= len(self.frames) <= MAX_FRAMES:
            raise ValueError(f"an animation needs 1 to {MAX_FRAMES} frames")


def own_animation_from_dict(data: object) -> OwnAnimation:
    """Parse untrusted input. Raises ValueError. Use dataclasses.asdict for the way back."""
    try:
        values = dict(data)
        values["frames"] = tuple(
            Frame(**{**frame, "colors": tuple(map(tuple, frame["colors"]))}) for frame in values["frames"])
        return OwnAnimation(**values)
    except (KeyError, TypeError) as error:
        raise ValueError(f"invalid animation: {error}") from error


def colors_at(frames: tuple[Frame, ...], seconds: float) -> Colors:
    """What an animation made of frames shows after this many seconds."""
    left = seconds * 1000 % sum(f.hold_ms + f.fade_ms for f in frames)
    for index, frame in enumerate(frames):
        if left < frame.hold_ms:
            return frame.colors
        left -= frame.hold_ms
        if left < frame.fade_ms:
            following = frames[(index + 1) % len(frames)].colors
            return tuple(tuple(round(a + (b - a) * left / frame.fade_ms) for a, b in zip(*zones))
                         for zones in zip(frame.colors, following))
        left -= frame.fade_ms
    return frames[0].colors  # rounding at the very end


@dataclass(frozen=True)
class Scene:
    """Settings applied together. None means leave that one alone."""
    id: str
    name: str
    profile: str | None = None
    refresh_hz: int | None = None
    lighting: Lighting | None = None
    charge_limit: bool | None = None
    limits: dict[str, int] | None = None  # by names from LIMITS; only when the user picks the scene, never by a rule

    def __post_init__(self):
        if not isinstance(self.id, str) or not re.fullmatch(r"[a-z0-9-]{1,40}", self.id):
            raise ValueError("a scene id uses lowercase letters, numbers and dashes")
        _check_name(self.name, "a scene")
        if self.profile is not None and self.profile not in PROFILES:
            raise ValueError(f"unknown power mode {self.profile!r}")
        if self.refresh_hz is not None and (type(self.refresh_hz) is not int or not 1 <= self.refresh_hz <= 1000):
            raise ValueError("refresh rate must be a whole number")
        if self.charge_limit is not None and type(self.charge_limit) is not bool:
            raise ValueError("charge limit must be true or false")
        if self.limits is not None and not (isinstance(self.limits, dict) and self.limits and all(
                name in LIMITS and type(value) is int and value > 0 for name, value in self.limits.items())):
            raise ValueError("CPU and GPU limits must be known names with whole numbers")


TRIGGERS = ("game", "battery_below", "time", "battery", "ac")  # strongest first


@dataclass(frozen=True)
class Rule:
    """While the trigger holds, use the scene. At most one rule per trigger."""
    trigger: str
    scene: str
    percent: int | None = None  # battery_below only
    start: str | None = None  # time only, "HH:MM"; end before start runs past midnight
    end: str | None = None

    def __post_init__(self):
        if self.trigger not in TRIGGERS:
            raise ValueError(f"unknown trigger {self.trigger!r}")
        if not isinstance(self.scene, str):
            raise ValueError("a rule needs a scene")
        if self.trigger == "battery_below" and (type(self.percent) is not int or not 1 <= self.percent <= 99):
            raise ValueError("battery level must be 1 to 99")
        if self.trigger == "time" and (self.start == self.end or not all(
                isinstance(t, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) for t in (self.start, self.end))):
            raise ValueError("a time rule needs a different start and end, as HH:MM")


ALERTS = ("low_battery", "hot", "charged")


def scene_to_dict(scene: Scene) -> dict:
    data = {f.name: getattr(scene, f.name) for f in fields(scene)}
    return {**data, "lighting": scene.lighting and lighting_to_dict(scene.lighting)}


def scene_from_dict(data: object) -> Scene:
    """Parse untrusted input. Raises ValueError."""
    try:
        values = dict(data)
        if values.get("lighting") is not None:
            values["lighting"] = lighting_from_dict(values["lighting"])
        return Scene(**values)
    except TypeError as error:
        raise ValueError(f"invalid scene: {error}") from error


def rule_from_dict(data: object) -> Rule:
    """Parse untrusted input. Raises ValueError. Use dataclasses.asdict for the way back."""
    try:
        return Rule(**dict(data))
    except TypeError as error:
        raise ValueError(f"invalid rule: {error}") from error


_WHITE = ((255, 255, 255),) * 4
STARTING_SCENES = (
    Scene("travel", "Travel", "power-saver", 60, Off()),
    Scene("work", "Work", "balanced", 165, Builtin("static", _WHITE, brightness=1)),
    Scene("gaming", "Gaming", "performance", 165, Animated("aurora")),
    Scene("night", "Night", "power-saver", 60, Builtin("static", ((255, 90, 8),) * 4, brightness=1)),
)
