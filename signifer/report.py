"""What this laptop has and what Signifer found on it, for people to share. It leaves out what can tell who owns it:
user and computer names, serial numbers, paths, scene names, and error texts, which can contain them."""
import os
import platform
import re
from pathlib import Path

from . import __version__
from .service.advanced import SWITCHES, Advanced

READINGS = {"cpu_c": "CPU temperature", "fan_rpm": "fan speed", "battery_pct": "battery level",
            "battery_w": "battery power", "battery_health_pct": "battery health", "battery_cycles": "charge cycles",
            "firmware_profile": "power mode in use"}


def report(state: dict | None, root: Path = Path("/")) -> str:
    """state is None when the service cannot be reached."""
    def text(path):
        try:
            return (root / path).read_text().strip() or "unknown"
        except (OSError, UnicodeDecodeError):
            return "unknown"

    try:
        system = platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        system = "unknown"
    dmi, usb = "sys/class/dmi/id", "sys/bus/usb/devices"
    lights = sorted(f"048d:{text(path.with_name('idProduct'))}" for path in (root / usb).glob("*/idVendor")
                    if text(path) == "048d")
    limits = sorted(path.name for path in (root / "sys/class/firmware-attributes").glob(
        "lenovo-wmi-other*/attributes/*") if path.is_dir())
    advanced = Advanced(root).state()
    lines = [
        f"Signifer: {__version__}",
        f"Laptop: {text(f'{dmi}/sys_vendor')} {text(f'{dmi}/product_version')} ({text(f'{dmi}/product_name')})",
        f"BIOS: {text(f'{dmi}/bios_version')}",
        f"System: {system}",
        # A kernel someone built can have their name after the number.
        f"Kernel: {re.match(r'[0-9.]*', platform.release())[0].rstrip('.') or 'unknown'}",
        f"Desktop: {os.environ.get('XDG_CURRENT_DESKTOP', 'unknown')}",
        f"USB lighting parts: {_list(lights)}",
        f"Firmware power modes: {text('sys/firmware/acpi/platform_profile_choices')}",
        f"Firmware limits: {_list(limits)}",
        f"Firmware switches: {_list(name for name in SWITCHES if advanced[name] is not None)}",
    ]
    if state is None:
        return "\n".join([*lines, "Background service: not reachable"])
    reading, cooling = state["reading"], state["cooling"]
    return "\n".join([
        *lines,
        f"Keyboard Signifer can light: {'found' if state['keyboard'] else 'not found'}",
        f"Power modes: {'unavailable' if 'power' in state['errors'] else _list(state['profiles'])}",
        f"TuneD: {'found' if cooling['supported'] else 'not found'}",
        f"Smart Cooling: {'set up' if cooling['available'] else 'not set up'}",
        f"Charge limit: {'not found' if state['charge_limit'] is None else 'found'}",
        f"Refresh rates: {_list(map(str, state['refresh_rates']))}",
        f"Readings found: {_list(name for key, name in READINGS.items() if reading[key] is not None)}",
        f"Readings missing: {_list(name for key, name in READINGS.items() if reading[key] is None)}",
        f"Parts with a problem now: {_list(sorted(state['errors']))}",
    ])


def _list(names) -> str:
    return ", ".join(names) or "none"
