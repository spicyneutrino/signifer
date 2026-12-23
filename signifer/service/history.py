"""The last day's battery, power and temperature, the recent average power, and how much battery each sleep used."""
import time
from collections import deque
from collections.abc import Callable

from gi.repository import GLib

from ..model import Reading

DAY_S = 24 * 60 * 60
SAMPLE_S = 60
SETTLE_S = 3  # the battery can report old values just after waking
MIN_SLEEP_S = 10 * 60
KEPT_SLEEPS = 14
RECENT_S, MIN_RECENT_S = 10.5 * 60, 2.5 * 60  # the average covers 3 to 10 minutes; timers are not exact
NOISE_WH = 0.1  # a larger gain means the battery was charged


class History:
    """remember(sleeps) is called with every new sleep; each is a dict as in bus.py, newest last."""

    def __init__(self, sensors, power, sleeps: tuple[dict, ...], remember: Callable[[tuple[dict, ...]], None],
                 clock=time.time, awake=time.monotonic, running=lambda: time.clock_gettime(time.CLOCK_BOOTTIME)):
        self._sensors, self._power, self._sleeps, self._remember = sensors, power, sleeps, remember
        self._clock, self._awake, self._running = clock, awake, running
        self._temperature = deque(maxlen=DAY_S // SAMPLE_S)
        self._energy = deque()  # (time awake, Wh), only while steadily charging or on battery
        self._charging: bool | None = None  # what _energy is about
        self._before: tuple[float, Reading] | None = None  # the time slept since boot, and the values then
        self._woke: tuple[float, float] | None = None  # the time slept since boot, and when we noticed; until measured

    def start(self) -> None:
        self.sample()
        GLib.timeout_add_seconds(SAMPLE_S, lambda: self.sample() or True)

    def sample(self) -> None:
        slept, now, reading = self._slept(), self._clock(), self._sensors.read()
        if reading.cpu_c is not None:
            self._temperature.append([round(now), reading.cpu_c])
        if self._woke:
            return  # _measure still needs the values from before the sleep
        if self._before and slept - self._before[0] > 1:
            self._energy.clear()
            self._wait(slept)
        else:
            self._before = slept, reading
            self._follow_energy(reading)

    def report(self, done: Callable[[dict], None]) -> None:
        """done gets the History JSON in bus.py, with every remembered sleep."""
        def finish(battery, power):
            since = self._clock() - DAY_S
            level = self._sensors.read().battery_pct
            if battery and level is not None:  # UPower records only changes
                battery = [*battery, [round(self._clock()), level]]
            done({"battery": battery, "power": power,
                  "temperature": [point for point in self._temperature if point[0] >= since],
                  "sleeps": list(self._sleeps), "recent": self._recent()})
        self._power.get_history("charge", lambda battery: self._power.get_history(
            "rate", lambda power: finish(battery, power)))

    def _follow_energy(self, reading):
        # Plugged in without charging, the battery says nothing about the power used.
        steady = reading.charging is not None and reading.charging == reading.on_ac
        if not steady or reading.battery_wh is None or reading.charging != self._charging:
            self._energy.clear()
        self._charging = reading.charging
        if steady and reading.battery_wh is not None:
            now = self._awake()
            self._energy.append((now, reading.battery_wh))
            while now - self._energy[0][0] > RECENT_S:
                self._energy.popleft()

    def _recent(self) -> dict | None:
        """The average power from the change in energy, which single jumps in power cannot upset."""
        if not self._energy or (seconds := self._energy[-1][0] - self._energy[0][0]) < MIN_RECENT_S:
            return None
        gained = self._energy[-1][1] - self._energy[0][1]
        watts = round((gained if self._charging else -gained) * 3600 / seconds, 1)
        return {"charging": self._charging, "watts": watts, "minutes": round(seconds / 60)} if watts > 0 else None

    def _slept(self) -> float:
        return self._running() - self._awake()

    def _wait(self, slept):
        self._woke = slept, self._clock()
        GLib.timeout_add_seconds(SETTLE_S, self._measure)

    def _measure(self):
        slept, woke = self._slept(), self._woke
        if slept - woke[0] > 1:  # it slept again while we waited: count both as one
            return self._wait(slept)
        after = self._sensors.read()
        asleep, before = slept - self._before[0], self._before[1]
        self._before, self._woke = (slept, after), None
        if asleep >= MIN_SLEEP_S and (used := self._used(before, after, asleep)):
            sleep = {"start": round(woke[1] - asleep), "end": round(woke[1]), "asleep_s": round(asleep)} | used
            self._sleeps = (*self._sleeps, sleep)[-KEPT_SLEEPS:]
            self._remember(self._sleeps)

    @staticmethod
    def _used(before: Reading, after: Reading, asleep: float) -> dict | None:
        """None when it was charging or the battery cannot be read."""
        if any(r.on_ac is not False or r.charging or r.battery_wh is None for r in (before, after)) \
                or not before.battery_pct:
            return None
        lost = before.battery_wh - after.battery_wh
        if lost < -NOISE_WH:
            return None
        lost = max(0, lost)
        full = 100 * before.battery_wh / before.battery_pct  # approximate: the percentage is a whole number
        return {"lost_pct": round(100 * lost / full, 2) if full else 0, "watts": round(lost * 3600 / asleep, 2)}
