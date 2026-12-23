"""Read-only values from /sys. Never opens a GPU device file, which would wake the GPU."""
from collections.abc import Callable
from pathlib import Path

from ..model import Reading

CPU_LABELS = (("coretemp", "Package id 0"), ("k10temp", "Tctl"))  # Intel and AMD


def _text(path: Path) -> str | None:
    try:
        return path.read_text().strip() or None
    except (OSError, ValueError):
        return None


def _int(path: Path) -> int | None:
    try:
        return int(_text(path) or "")
    except ValueError:
        return None


class Sensors:
    def __init__(self, root: Path = Path("/")):
        self._sys = root / "sys"
        self._found: dict[tuple, Path] = {}  # searching costs far more than reading

    def read(self) -> Reading:
        return Reading(cpu_c=self._cpu_c(), fan_rpm=self._fan_rpm(), on_ac=self._on_ac(),
                       gpu_awake=self._gpu_awake(),
                       firmware_profile=_text(self._sys / "firmware/acpi/platform_profile"),
                       **self._battery())

    def _find(self, pattern: str, matches: Callable[[Path], bool], *what: str) -> Path | None:
        """The first match. Remembered, but checked every time, because device numbers can change."""
        known = self._found.get((pattern, *what))
        if known and matches(known):
            return known
        found = next(filter(matches, self._sys.glob(pattern)), None)
        if found:
            self._found[pattern, *what] = found
        return found

    def _supply(self, kind: str) -> Path | None:
        # Scope "Device" marks the battery of a mouse or headset.
        found = self._find("class/power_supply/*/type",
                           lambda f: _text(f) == kind and _text(f.parent / "scope") != "Device", kind)
        return found and found.parent

    def _cpu_c(self) -> float | None:
        label = self._find("class/hwmon/*/temp*_label",
                           lambda f: (_text(f.parent / "name"), _text(f)) in CPU_LABELS)
        value = _int(label.with_name(label.name.replace("_label", "_input"))) if label else None
        return None if value is None else value / 1000

    def _fan_rpm(self) -> int | None:
        name = self._find("class/hwmon/*/name", lambda f: _text(f) == "acpi_fan")
        return _int(name.with_name("fan1_input")) if name else None

    def _on_ac(self) -> bool | None:
        supply = self._supply("Mains")
        online = _int(supply / "online") if supply else None
        return None if online is None else bool(online)

    def _gpu_awake(self) -> bool | None:
        device = self._find("bus/pci/devices/*", lambda d: _text(d / "vendor") == "0x10de" and (
            _text(d / "class") or "").startswith("0x03"))
        status = _text(device / "power/runtime_status") if device else None
        return None if status is None else status != "suspended"

    def _battery(self) -> dict:
        if not (battery := self._supply("Battery")):
            return {}
        now, full, design, power = (_int(battery / name) for name in
                                    ("energy_now", "energy_full", "energy_full_design", "power_now"))
        status = _text(battery / "status")
        # With the charge limit on, the battery never gets full, so there is no time to promise.
        limited = "[Long_Life]" in (_text(battery / "charge_types") or "")
        remaining = None
        if status == "Discharging":
            remaining = now
        elif status == "Charging" and not limited and None not in (now, full):
            remaining = max(0, full - now)
        return {
            "battery_w": None if power is None else abs(power) / 1e6,
            "battery_wh": None if now is None else now / 1e6,
            "battery_pct": _int(battery / "capacity"),
            "battery_health_pct": round(100 * full / design, 1) if full is not None and design else None,
            "battery_cycles": _int(battery / "cycle_count"),
            "battery_minutes": round(60 * remaining / abs(power)) if remaining is not None and power else None,
            "charging": None if status in (None, "Unknown") else status == "Charging",
        }
