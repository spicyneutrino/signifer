"""Settings on disk."""
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..model import Lighting, lighting_from_dict, lighting_to_dict


@dataclass
class Settings:
    lighting: Lighting | None = None  # None: never set by us, so leave the keyboard alone
    pause_on_battery: bool = True


def load(path: Path) -> Settings:
    """Missing file gives defaults. Raises ValueError when the file is damaged."""
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return Settings()
    if not isinstance(data, dict):
        raise ValueError("settings must be an object")
    lighting, pause = data.get("lighting"), data.get("pause_on_battery", True)
    if not isinstance(pause, bool):
        raise ValueError("pause_on_battery must be true or false")
    return Settings(lighting_from_dict(lighting) if lighting is not None else None, pause)


def save(path: Path, settings: Settings) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"lighting": settings.lighting and lighting_to_dict(settings.lighting),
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
