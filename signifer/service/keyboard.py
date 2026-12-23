"""The four-zone keyboard: message format and hidraw access."""
import fcntl
import os
from pathlib import Path

from ..model import Builtin, HardwareError

# 4-zone keyboards that take the same message. Only c994 has been tried on a real laptop.
PRODUCTS = ("C955", "C963", "C965", "C973", "C975", "C983", "C984", "C985", "C993", "C994", "C995")
_EFFECT_CODES = {"static": 1, "breath": 3, "wave-left": 4, "wave-right": 4, "smooth": 6}


def encode(lighting: Builtin) -> bytes:
    message, part = bytearray(33), min(lighting.brightness, 1)
    message[:5] = (0xCC, 0x16, _EFFECT_CODES[lighting.effect], lighting.speed, max(int(lighting.brightness), 1))
    match lighting.effect:
        case "static" | "breath": message[5:17] = (round(v * part) for color in lighting.colors for v in color)
        case "wave-right": message[18] = 1
        case "wave-left": message[19] = 1
    return bytes(message)


def _set_feature(size: int) -> int:
    """HIDIOCSFEATURE(size) from linux/hidraw.h"""
    return 3 << 30 | size << 16 | ord("H") << 8 | 0x06


class Keyboard:
    def __init__(self, root: Path = Path("/")):
        self._root = root
        self._fd: int | None = None

    def found(self) -> bool:
        try:
            return self._fd is not None or bool(self._find())
        except OSError:
            return False

    def send(self, message: bytes) -> None:
        try:
            self._write(message)
        except OSError:
            self._close()  # the device gets a new node when it reconnects, for example after sleep
            try:
                self._write(message)
            except FileNotFoundError as error:
                raise HardwareError("The keyboard lighting was not found.") from error
            except PermissionError as error:
                raise HardwareError("No permission to control the keyboard lighting.") from error
            except OSError as error:
                self._close()
                raise HardwareError(f"The keyboard did not accept the lighting ({error.strerror}).") from error

    def _write(self, message: bytes) -> None:
        if self._fd is None:
            self._fd = os.open(self._find(), os.O_WRONLY)  # reading would show key presses
        fcntl.ioctl(self._fd, _set_feature(len(message)), message)

    def _find(self) -> Path:
        for node in sorted((self._root / "sys/class/hidraw").glob("hidraw*")):
            # The keyboard has several interfaces; only the lighting one has this descriptor.
            uevent = (node / "device/uevent").read_text()
            if any(f"0000048D:0000{product}" in uevent for product in PRODUCTS) and \
                    bytes.fromhex("0689ff09cc") in (node / "device/report_descriptor").read_bytes():
                return self._root / "dev" / node.name
        raise FileNotFoundError

    def _close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
