"""Decides when the keyboard should warn the user."""
import time
from collections.abc import Callable, Collection

from ..model import Builtin, Reading

LOW_BATTERY = Builtin("breath", ((255, 0, 0),) * 4)
HOT = Builtin("static", ((255, 90, 0),) * 4)
CHARGED = Builtin("breath", ((0, 255, 0),) * 4)


class Alerts:
    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._low = self._hot = False
        self._hot_since: float | None = None
        self._charging: bool | None = None  # last known
        self._charged_until = float("-inf")

    def update(self, reading: Reading, enabled: Collection[str]) -> Builtin | None:
        """The strongest alert now. An alert that is off forgets what it saw."""
        now = self._clock()
        percent, cpu = reading.battery_pct, reading.cpu_c

        if "low_battery" not in enabled:
            self._low = False
        elif self._low:
            self._low = not (reading.on_ac or (percent is not None and percent > 20))
        else:
            self._low = reading.on_ac is False and percent is not None and percent <= 15

        if "hot" not in enabled:
            self._hot, self._hot_since = False, None
        elif self._hot:
            self._hot, self._hot_since = cpu is None or cpu >= 85, None
        elif cpu is None or cpu < 95:
            self._hot_since = None  # a gap is not proof that it stayed hot
        else:
            if self._hot_since is None:
                self._hot_since = now
            self._hot = now - self._hot_since >= 10

        if "charged" not in enabled or reading.on_ac is False:
            self._charging, self._charged_until = None, float("-inf")
        elif reading.charging is not None and reading.on_ac is not None:
            if self._charging and not reading.charging and reading.on_ac:
                self._charged_until = now + 10
            self._charging = reading.charging

        if self._low:
            return LOW_BATTERY
        if self._hot:
            return HOT
        return CHARGED if now < self._charged_until else None
