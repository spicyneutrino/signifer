"""Read-only values from /sys. Never opens a GPU device file, which would wake the GPU."""
from pathlib import Path

from ..model import Reading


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

    def read(self) -> Reading:
        return Reading(cpu_c=self._cpu_c(), fan_rpm=self._fan_rpm(), on_ac=self._on_ac(),
                       gpu_awake=self._gpu_awake(),
                       firmware_profile=_text(self._sys / "firmware/acpi/platform_profile"),
                       **self._battery())

    def _hwmon(self, name: str) -> Path | None:
        return next((f.parent for f in self._sys.glob("class/hwmon/*/name") if _text(f) == name), None)

    def _supply(self, kind: str) -> Path | None:
        # Scope "Device" marks the battery of a mouse or headset.
        return next((f.parent for f in self._sys.glob("class/power_supply/*/type")
                     if _text(f) == kind and _text(f.parent / "scope") != "Device"), None)

    def _cpu_c(self) -> float | None:
        if not (chip := self._hwmon("coretemp")):
            return None
        for label in chip.glob("temp*_label"):
            if _text(label) == "Package id 0":
                value = _int(chip / label.name.replace("_label", "_input"))
                return None if value is None else value / 1000
        return None

    def _fan_rpm(self) -> int | None:
        chip = self._hwmon("acpi_fan")
        return _int(chip / "fan1_input") if chip else None

    def _on_ac(self) -> bool | None:
        supply = self._supply("Mains")
        online = _int(supply / "online") if supply else None
        return None if online is None else bool(online)

    def _gpu_awake(self) -> bool | None:
        for device in self._sys.glob("bus/pci/devices/*"):
            if _text(device / "vendor") == "0x10de" and (_text(device / "class") or "").startswith("0x03"):
                status = _text(device / "power/runtime_status")
                return None if status is None else status != "suspended"
        return None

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
