"""Settings only root can change. Reads them from /sys, and changes them with a helper that pkexec runs."""
from collections.abc import Callable
from pathlib import Path

from gi.repository import Gio, GLib

from ..model import LIMITS

HELPER = "/usr/local/libexec/signifer-helper"
MODEL = "83DG"  # the only one the helper accepts
MODES = ("max-power", "custom")
SWITCHES = ("fast_charging", "fn_lock", "usb_charging")

Done = Callable[[str | None], None]  # receives an error message, or None on success


class Advanced:
    def __init__(self, root: Path = Path("/"), command: tuple[str, ...] = ("/usr/bin/pkexec", HELPER)):
        self._sys, self._command = root / "sys", command
        self._running: Gio.Subprocess | None = None

    @property
    def busy(self) -> bool:
        """The helper is running, or asks for the password."""
        return self._running is not None

    def state(self) -> dict:
        mode = _text(self._sys / "firmware/acpi/platform_profile")
        charging = _text(next(self._sys.glob("class/power_supply/BAT*/charge_types"), None))
        switches = self._sys / "bus/platform/drivers/ideapad_acpi"
        return {"supported": _text(self._sys / "class/dmi/id/product_name") == MODEL,
                "available": Path(self._command[-1]).exists(),
                "mode": mode if mode in MODES else None,
                "limits": {name: limit for name in LIMITS if (limit := self._limit(name))},
                "fast_charging": None if charging is None or "Fast" not in charging else "[Fast]" in charging,
                **{name: _switch(_text(next(switches.glob(f"VPC*/{name}"), None)))
                   for name in ("fn_lock", "usb_charging")}}

    def change(self, data: object, done: Done) -> None:
        """data is {"reset": true}, {"mode": ..., "limits": {name: number}} or {switch: bool}."""
        given = arguments(data)
        if self._running:
            return done("Another change is still waiting for a password")

        def finish(process, result):
            self._running = None
            try:
                _, _, problem = process.communicate_utf8_finish(result)
            except GLib.Error as error:
                return done(error.message)
            code = process.get_exit_status() if process.get_if_exited() else 1
            if code in (126, 127):  # pkexec's own, when the user cancels or is not allowed
                return done("The change was not approved")
            done((problem.strip() or "The setting could not be changed") if code else None)
        try:
            self._running = Gio.Subprocess.new([*self._command, *given], Gio.SubprocessFlags.STDERR_PIPE)
        except GLib.Error as error:
            return done(error.message)
        self._running.communicate_utf8_async(None, None, finish)

    def _limit(self, name) -> dict | None:
        folder = self._sys / "class/firmware-attributes/lenovo-wmi-other-0/attributes" / name
        texts = [_text(folder / f"{kind}_value") for kind in ("current", "default", "min", "max")]
        if not all(text and text.isdigit() for text in texts):
            return None
        return dict(zip(("value", "default", "min", "max"), map(int, texts)))


def arguments(data: object) -> list[str]:
    """For the helper, which checks everything again. Raises ValueError."""
    match data:
        case {"reset": True, **rest} if not rest:
            return ["reset"]
        case {"mode": "max-power", **rest} if not rest:
            return ["mode=max-power"]
        case {"mode": "custom", "limits": dict(limits), **rest} if not rest and limits.keys() <= set(LIMITS) and all(
                type(value) is int for value in limits.values()):
            return ["mode=custom", *(f"{name}={value}" for name, value in limits.items())]
        case dict() if len(data) == 1:
            (name, value), = data.items()
            if name in SWITCHES and type(value) is bool:
                return [f"{name}={int(value)}"]
    raise ValueError("unknown advanced setting")


def _text(path: Path | None) -> str | None:
    try:
        return path.read_text().strip() if path else None
    except (OSError, UnicodeDecodeError):
        return None


def _switch(text):
    return None if text not in ("0", "1") else text == "1"
