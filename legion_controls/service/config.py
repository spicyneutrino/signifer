"""Settings on disk."""
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..model import (ALERTS, PROFILES, STARTING_SCENES, Lighting, Rule, Scene, lighting_from_dict,
                     lighting_to_dict, rule_from_dict, scene_from_dict, scene_to_dict)


@dataclass
class Settings:
    lighting: Lighting | None = None  # None: never set by us, so leave the keyboard alone
    last_lit: Lighting | None = None  # what turning the backlight back on restores
    pause_on_battery: bool = True
    cooling: bool = False
    cooling_base: str | None = None  # the user's mode while cooling is active, to undo it after a crash
    scenes: tuple[Scene, ...] = STARTING_SCENES
    rules: tuple[Rule, ...] = ()
    held: tuple[Scene, Scene] | None = None  # the active rule's scene and the user's own values
    alerts: tuple[str, ...] = ()
    charge_full_once: bool = False
    unknown: dict = field(default_factory=dict)  # written by a newer version; kept as is


def scenes_from(data: object) -> tuple[Scene, ...]:
    """Parse untrusted input. Raises ValueError."""
    scenes = tuple(map(scene_from_dict, _list(data)))
    if len({scene.id for scene in scenes}) != len(scenes):
        raise ValueError("two scenes have the same id")
    return scenes


def rules_from(data: object) -> tuple[Rule, ...]:
    """Parse untrusted input. Raises ValueError."""
    rules = tuple(map(rule_from_dict, _list(data)))
    if len({rule.trigger for rule in rules}) != len(rules):
        raise ValueError("only one rule per trigger")
    return rules


def alerts_from(data: object) -> tuple[str, ...]:
    """Parse untrusted input. Raises ValueError."""
    if any(name not in ALERTS for name in _list(data)):
        raise ValueError("unknown alert")
    return tuple(name for name in ALERTS if name in data)


def _list(data):
    if not isinstance(data, list):
        raise ValueError("expected a list")
    return data


def _optional(parse):
    return lambda value: None if value is None else parse(value)


def _bool(value):
    if not isinstance(value, bool):
        raise ValueError("expected true or false")
    return value


def _profile(value):
    if value not in PROFILES:
        raise ValueError(f"unknown power mode {value!r}")
    return value


def _held(value):
    applied, own = map(scene_from_dict, _list(value))  # their ids may be equal
    return applied, own


def _scenes(scenes):
    return [scene_to_dict(scene) for scene in scenes]


_FIELDS = {  # name: (parse, write)
    "lighting": (_optional(lighting_from_dict), _optional(lighting_to_dict)),
    "last_lit": (_optional(lighting_from_dict), _optional(lighting_to_dict)),
    "pause_on_battery": (_bool, _bool),
    "cooling": (_bool, _bool),
    "cooling_base": (_optional(_profile), _optional(_profile)),
    "scenes": (scenes_from, _scenes),
    "rules": (rules_from, lambda rules: [asdict(rule) for rule in rules]),
    "held": (_optional(_held), _optional(_scenes)),
    "alerts": (alerts_from, list),
    "charge_full_once": (_bool, _bool),
}


def load(path: Path) -> Settings:
    """Missing file gives defaults. Raises ValueError when the file is damaged."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return Settings()
    if not isinstance(data, dict):
        raise ValueError("settings must be an object")
    known = {name: parse(data.pop(name)) for name, (parse, _) in _FIELDS.items() if name in data}
    return Settings(**known, unknown=data)


def set_aside(path: Path) -> Path:
    """Move a damaged file out of the way so the next save does not destroy it."""
    return path.replace(path.with_name(path.name + ".bad"))


def dump(settings: Settings) -> str:
    return json.dumps(settings.unknown | {name: write(getattr(settings, name))
                                          for name, (_, write) in _FIELDS.items()}, indent=2)


def save(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
