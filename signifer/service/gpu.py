"""Which apps hold the NVIDIA GPU. Reads only link names, because opening the device would wake it."""
import os
import re
from pathlib import Path

from gi.repository import GioUnix

# GNOME itself holds the GPU for the whole session and cannot be closed, so naming it helps nobody.
DESKTOP = ("gnome-shell", "Xwayland", "xdg-desktop-por")  # the kernel cuts names to 15 characters
# systemd's unit for an app, such as app-flatpak-org.mozilla.firefox-123.scope
APP_UNIT = re.compile(r"/(?:app-(?:flatpak-|gnome-)?|dbus-:[\d.]+-)([^/]+?)[-@]\w+\.(?:scope|service)(?:/|$)", re.M)


def gpu_users(root: Path = Path("/")) -> list[str]:
    """Names of this user's apps that have the GPU open. Other users' processes cannot be read."""
    devices = {"/dev/nvidia0"} | {f"/dev/dri/{vendor.parent.parent.name}"
                                  for vendor in root.glob("sys/class/drm/renderD*/device/vendor")
                                  if vendor.read_text().strip() == "0x10de"}
    names = set()
    for process in root.glob("proc/[0-9]*"):
        try:
            if any(_target(fd) in devices for fd in os.scandir(process / "fd")):
                names.add(_name(process))
        except OSError:  # ended, or not ours
            continue
    return sorted(names - {None}, key=str.casefold)


def _target(fd: os.DirEntry) -> str | None:
    try:
        return os.readlink(fd.path)
    except OSError:  # closed in the meantime
        return None


def _name(process: Path) -> str | None:
    """The app's name in GNOME, or else the process name. None for the desktop itself."""
    name = (process / "comm").read_text(errors="replace").strip()
    if name in DESKTOP:
        return None
    if unit := APP_UNIT.search((process / "cgroup").read_text(errors="replace")):
        return app_name(unit[1].replace(r"\x2d", "-")) or name
    return name


def app_name(app_id: str) -> str | None:
    try:
        return GioUnix.DesktopAppInfo.new(app_id + ".desktop").get_name()
    except TypeError:  # PyGObject's answer when there is no such app
        return None
