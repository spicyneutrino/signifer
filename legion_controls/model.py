"""Data shared by the service and the window. Everything crosses D-Bus as JSON."""
from dataclasses import asdict, dataclass

PROFILES = ("power-saver", "balanced", "performance")
EFFECTS = ("static", "breath", "smooth", "wave-left", "wave-right")

Color = tuple[int, int, int]
Colors = tuple[Color, Color, Color, Color]  # zones, left to right


class HardwareError(Exception):
    """A control is missing or refused the request. The message is shown to the user."""


@dataclass(frozen=True)
class Reading:
    """One look at the hardware. None means unavailable."""
    cpu_c: float | None = None
    fan_rpm: int | None = None
    battery_w: float | None = None  # always positive; see charging
    battery_pct: int | None = None
    battery_health_pct: float | None = None
    battery_cycles: int | None = None
    battery_minutes: int | None = None  # to empty, or to full when charging
    charging: bool | None = None
    on_ac: bool | None = None
    gpu_awake: bool | None = None
    firmware_profile: str | None = None  # the kernel's word, such as "low-power"


@dataclass(frozen=True)
class Off:
    pass


@dataclass(frozen=True)
class Builtin:
    effect: str
    colors: Colors
    speed: int = 1  # 1..4
    brightness: int = 2  # 1..2

    def __post_init__(self):
        if self.effect not in EFFECTS:
            raise ValueError(f"unknown effect {self.effect!r}")
        if len(self.colors) != 4 or any(len(c) != 3 for c in self.colors):
            raise ValueError("expected four RGB colors")
        if any(type(v) is not int or not 0 <= v <= 255 for c in self.colors for v in c):
            raise ValueError("color values must be whole numbers from 0 to 255")
        if type(self.speed) is not int or self.speed not in range(1, 5):
            raise ValueError("speed must be 1 to 4")
        if type(self.brightness) is not int or self.brightness not in (1, 2):
            raise ValueError("brightness must be 1 or 2")


@dataclass(frozen=True)
class Animated:
    id: str
    brightness: int = 2  # 1..2

    def __post_init__(self):
        if not isinstance(self.id, str):
            raise ValueError("animation id must be text")
        if type(self.brightness) is not int or self.brightness not in (1, 2):
            raise ValueError("brightness must be 1 or 2")


Lighting = Off | Builtin | Animated
_KINDS = {"off": Off, "builtin": Builtin, "animated": Animated}


def lighting_to_dict(value: Lighting) -> dict:
    kind = next(k for k, cls in _KINDS.items() if type(value) is cls)
    return {"kind": kind, **asdict(value)}


def lighting_from_dict(data: object) -> Lighting:
    """Parse untrusted input. Raises ValueError."""
    try:
        fields = dict(data)
        cls = _KINDS[fields.pop("kind")]
        if cls is Builtin:
            fields["colors"] = tuple(tuple(c) for c in fields["colors"])
        return cls(**fields)
    except (KeyError, TypeError) as error:
        raise ValueError(f"invalid lighting: {error}") from error
