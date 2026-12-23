"""Settings on disk."""
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..model import Lighting, lighting_from_dict, lighting_to_dict


@dataclass
class Settings:
    lighting: Lighting | None = None  # None: never set by us, so leave the keyboard alone
    last_lit: Lighting | None = None  # what turning the backlight back on restores
    pause_on_battery: bool = True
    unknown: dict = field(default_factory=dict)  # written by a newer version; kept as is


def load(path: Path) -> Settings:
    """Missing file gives defaults. Raises ValueError when the file is damaged."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return Settings()
    if not isinstance(data, dict):
        raise ValueError("settings must be an object")
    lighting, last_lit = (value if value is None else lighting_from_dict(value)
                          for value in (data.pop("lighting", None), data.pop("last_lit", None)))
    pause = data.pop("pause_on_battery", True)
    if not isinstance(pause, bool):
        raise ValueError("pause_on_battery must be true or false")
    return Settings(lighting, last_lit, pause, data)


def set_aside(path: Path) -> Path:
    """Move a damaged file out of the way so the next save does not destroy it."""
    return path.replace(path.with_name(path.name + ".bad"))


def save(path: Path, settings: Settings) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {**settings.unknown,
            "lighting": settings.lighting and lighting_to_dict(settings.lighting),
            "last_lit": settings.last_lit and lighting_to_dict(settings.last_lit),
            "pause_on_battery": settings.pause_on_battery}
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as file:
            json.dump(data, file, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise
