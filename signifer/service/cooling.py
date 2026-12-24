"""Smart Cooling: switches to a cooler TuneD profile while the laptop is hot, then back.

`_want` is the user's mode and `_level` is how far we cool it. `_next` compares them with what is
really active and makes one switch at a time, so anything that changes meanwhile is picked up after it."""
import time
from collections.abc import Callable

from gi.repository import GLib

from .power import COOLING, HOT, WARM, Done

SAMPLE_S = 5
WARM_C, WARM_S = 85, 20
HOT_C, HOT_S = 92, 10
COOL_C, FIRST_WAIT_S, LONGEST_WAIT_S = 70, 120, 32 * 60
FORGET_S = 30 * 60  # without cooling, after which the wait is short again
PAUSE_S = 10 * 60
RETRY_S = 60
SLOW_S = 30  # the window gives up after 35

FIRMWARE = {"low-power": "power-saver", "balanced": "balanced", "performance": "performance"}
COOLING_FIRMWARE = {WARM: "performance", HOT: "balanced"}  # as power modes

SLOW = "The power mode is still changing. The system is busy, so this can take a while"
NO_SENSOR = "The CPU temperature cannot be read, so Smart Cooling is not working"
NOT_RESTORED = "Your power mode could not be restored. Trying again every minute, or choose a mode yourself"
NOT_COOLED = "Smart Cooling could not change the power mode. It will try again if the laptop stays hot"
NOT_SAVED = "Smart Cooling is waiting, because your power mode could not be saved to restore it later"
NOT_ADOPTED = "The mode chosen with Fn+Q could not be applied fully. Choose a mode in the app"


class Cooling:
    def __init__(self, power, sensors, changed: Callable[[], None],
                 remember: Callable[[str | None], bool], clock=time.monotonic):
        self._power, self._sensors, self._changed = power, sensors, changed
        self._remember, self._clock = remember, clock
        self._enabled = self._started = self._ready = False
        self.held_off = False  # while the user is asked to approve a mode of another kind
        self._timer = 0
        self._shown = None  # the state last announced

        self._want: str | None = None
        self._after_hold: str | None = None  # what comes back once another program no longer holds a mode
        self._level: str | None = None  # WARM or HOT
        self._remembered: str | None = None
        self._choice: tuple[str, Done] | None = None  # made in the app, not yet requested
        self._releasing: list[Done] = []

        self._switching: str | None = None  # the profile being applied now
        self._switch_started = self._retry_at = 0.0
        self._seen = (None, None)  # Power's profile and tuned at the last look
        self._matched = False  # the firmware has been seen in the mode the active profile sets

        self._since: dict[str, float] = {}  # when each condition began to hold
        self._wait = FIRST_WAIT_S
        self._stepped_down = False
        self._idle_since: float | None = None
        self._paused_until: float | None = None
        self._failure: str | None = None
        self._sensor_problem: str | None = None

    @property
    def base(self) -> str | None:
        """The mode the user chose, whatever cooling is doing."""
        return self._want if self._level or self._power.tuned in COOLING else self._power.profile

    @property
    def coming(self) -> str | None:
        """The mode on its way, even after `choose` has given up waiting for it."""
        if self._choice:
            return self._choice[0]
        return None if self._switching in COOLING else self._switching

    def state(self) -> dict:
        active = self._power.tuned if self._power.tuned in COOLING else None
        return {"supported": self._power.tuned is not None, "available": self._power.cooling_available,
                "enabled": self._enabled, "level": active and active.removeprefix("signifer-"),
                "paused": self._paused_until is not None,
                "problem": self._failure or self._sensor_problem}

    def start(self, remembered: str | None) -> None:
        """Undo cooling left by a crash, as soon as Power knows the active profile."""
        self._started, self._remembered = True, remembered
        self.power_changed()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._paused_until = self._sensor_problem = None
        if not enabled and self._power.tuned not in COOLING:
            self._failure = None
        self._since.clear()
        if enabled:
            self._next()
            self._notify()
        else:
            self.release()

    def choose(self, profile: str, done: Done) -> None:
        """Use the mode picked in the app. done is called within 30 s, even if the switch takes longer."""
        self._use(profile)
        self._paused_until = None
        self._choice = profile, _answer_in_time(done)
        self._next()
        self._notify()

    def release(self, done: Done = lambda error: None) -> None:
        """Restore the user's mode now. done is called once it is active, or could not be restored."""
        if self._level:
            self._lower(None)
        self._retry_at = 0.0
        self._releasing.append(done)
        self._next()
        self._notify()

    def power_source_changed(self) -> None:
        self.release()

    def power_changed(self) -> None:
        if not self._ready:
            self._begin()
        profile, tuned = self._power.profile, self._power.tuned
        new = profile is not None and profile != self._seen[0]
        if new or tuned != self._seen[1]:
            self._matched = False
            self._since.pop("drift", None)
        self._seen = profile, tuned
        if self._power.holds:
            self._after_hold = self._power.lasting_profile
        if self._ready:
            busy = self._switching or self._level or tuned in COOLING
            if new and (self._want is None or self._power.holds or profile == self._after_hold):
                self._want = self.coming or profile  # nobody chose a mode that is only held, or one that comes back
                self._after_hold = self._after_hold if self._power.holds else None
            elif new and profile != self._switching and (busy or profile != self._want):
                self._picked_elsewhere(profile)
            elif self._level and not self._switching and tuned is not None and tuned not in COOLING:
                self._picked_elsewhere(self._want)
        self._next()
        self._notify()

    def tick(self) -> bool:
        """One look at the temperature. The timer calls this every 5 s."""
        if self._switching:
            if self._clock() - self._switch_started >= SLOW_S:
                self._failure = SLOW
        elif self._enabled and not self.held_off:
            self._sample(self._sensors.read(), self._clock())
        self._next()
        self._notify()
        return True

    # Decisions

    def _begin(self):
        tuned = self._power.tuned
        if not self._started or tuned is None:
            return
        if self._power.profile is None and not self._power.ready and tuned not in COOLING:
            return  # the first mode it names is no new choice
        self._ready = True
        self._seen = self._power.profile, tuned
        if self._switching or self._choice:
            return
        self._want = self._power.profile
        if tuned in COOLING:
            self._want = self._remembered or "balanced"
            self._note(self._want)

    def _sample(self, reading, now):
        if self._paused_until is not None and now >= self._paused_until:
            self._paused_until = None
        cpu = reading.cpu_c
        self._sensor_problem = NO_SENSOR if cpu is None else None
        if cpu is None and self._level:
            return self._lower(None)

        if reading.firmware_profile is not None:
            mode = FIRMWARE.get(reading.firmware_profile)
            expected = COOLING_FIRMWARE.get(self._power.tuned) or self._power.profile
            if mode is None or expected and mode != expected:
                self._since = {k: v for k, v in self._since.items() if k == "drift"}
                # tuned-ppd usually follows Fn+Q itself, so give it one sample to do so.
                if self._held("drift", mode is not None and self._matched, SAMPLE_S, now):
                    self._picked_elsewhere(mode)
                return
            self._matched = True
            self._since.pop("drift", None)

        if cpu is None or self._paused_until is not None:
            return self._since.clear()
        hot = self._held("hot", cpu >= HOT_C, HOT_S, now)
        warm = self._held("warm", cpu >= WARM_C, WARM_S, now)
        cool = self._held("cool", cpu < COOL_C, self._wait, now)
        if cpu < COOL_C and self._power.tuned not in COOLING:
            self._failure = None
        base = self.base
        can_heat = self._power.cooling_available and now >= self._retry_at
        if hot and can_heat and self._level != HOT and base in ("balanced", "performance"):
            # Warm costs little speed and is often enough, so Performance tries it first.
            self._raise(WARM if base == "performance" and not self._level else HOT, now)
        elif warm and can_heat and not self._level and base == "performance":
            self._raise(WARM, now)
        elif cool and self._level:
            self._lower(WARM if self._level == HOT and base == "performance" else None)

    def _held(self, name, holds, seconds, now) -> bool:
        if not holds:
            self._since.pop(name, None)
            return False
        return now - self._since.setdefault(name, now) >= seconds

    def _raise(self, level, now):
        self._want = self._power.lasting_profile or self.base
        if not self._note(self._want):  # a crash would leave the laptop cooled
            self._note(None)
            self._failure, self._retry_at = NOT_SAVED, now + RETRY_S
            return
        if not self._level and self._idle_since is not None and now - self._idle_since >= FORGET_S:
            self._wait = FIRST_WAIT_S
        elif self._stepped_down:
            self._wait = min(self._wait * 2, LONGEST_WAIT_S)
        self._stepped_down = False
        self._level = level
        self._since.clear()

    def _lower(self, level):
        self._level, self._stepped_down = level, True
        if not level:
            self._idle_since = self._clock()
        self._since.clear()

    def _use(self, profile):
        """The user chose this mode, so stop cooling and forget the waits."""
        self._want, self._level, self._after_hold = profile, None, None
        self._wait, self._stepped_down = FIRST_WAIT_S, False
        self._since.clear()
        if self._remembered:
            self._note(profile)
        if self._choice:  # replaced before it was requested
            done, self._choice = self._choice[1], None
            done(None)

    def _picked_elsewhere(self, profile):
        self._use(profile)
        if self._enabled:
            self._paused_until = self._clock() + PAUSE_S

    # Switching

    def _next(self):
        if not self._switching:
            tuned, profile, target, done = self._power.tuned, self._power.profile, None, None
            if self._choice:
                (target, done), self._choice = self._choice, None
            elif self._level:
                target = self._level if tuned not in (None, self._level) else None
            elif tuned in COOLING:
                target = self._want or "balanced"
            elif self._ready and self._want and profile not in (None, self._want):
                target = self._want
            if target is None:
                if self._ready and tuned is not None and not self._level:
                    self._note(None)
                    if self._failure == NOT_RESTORED:
                        self._failure = None
                # Without TuneD, a mode that is still to be restored stays where it is.
                self._released(NOT_RESTORED if self._remembered and tuned is None else None)
            elif done or self._clock() >= self._retry_at:
                self._switch(target, done)
        self._run_timer()

    def _switch(self, target, done):
        def finish(error):
            self._switching = None
            self._since.clear()
            # Not if another mode, picked meanwhile, is still on its way.
            self._matched = not error and target == (
                self._power.tuned if target in COOLING else self._power.profile)
            self._retry_at = self._clock() + RETRY_S if error else 0.0
            self._failure = None
            if error:
                self._failed(target, done)
            if done:
                done(error)
            if error:
                self._released(error)
            self.power_changed()
        self._switching, self._switch_started = target, self._clock()
        (self._power.set_tuned if target in COOLING else self._power.set_profile)(target, finish)

    def _failed(self, target, done):
        if self._power.tuned in COOLING:
            self._level = self._level and self._power.tuned
            self._failure = NOT_COOLED if self._level else NOT_RESTORED
            return
        self._level = None
        if target in COOLING:
            self._failure = NOT_COOLED
        elif not self._remembered and self._want == target and not self._choice:
            self._want = self._power.profile
            if not done:
                self._failure = NOT_ADOPTED
        elif self._remembered:
            self._failure = NOT_RESTORED

    def _released(self, error):
        waiting, self._releasing = self._releasing, []
        for done in waiting:
            done(error)

    def _note(self, base) -> bool:
        """Whether it is saved."""
        if base == self._remembered:
            return True
        self._remembered = base
        return self._remember(base)

    def _run_timer(self):
        # Also runs while a mode still has to be restored, so a failure is tried again.
        needed = self._enabled or self._power.tuned in COOLING
        if needed and not self._timer:
            self._timer = GLib.timeout_add_seconds(SAMPLE_S, self.tick)
        elif not needed and self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _notify(self):
        state = self.state(), self.base
        if state != self._shown:
            self._shown = state
            self._changed()


def _answer_in_time(done: Done) -> Done:
    def answer(error):
        nonlocal timer
        if timer:
            GLib.source_remove(timer)
            timer = 0
            done(error)
    timer = GLib.timeout_add_seconds(SLOW_S, answer, SLOW)
    return answer
