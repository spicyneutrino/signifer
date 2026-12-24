"""Applies the scene of the strongest rule that holds, and undoes it afterwards."""
import time
from collections.abc import Callable, Iterable
from dataclasses import replace

from ..model import TRIGGERS, Rule, Scene
from .cooling import RETRY_S

_VALUES = ("profile", "refresh_hz", "lighting", "charge_limit")
# While another program holds a mode, the lid is closed, or UPower restarts.
_CAN_WAIT = ("profile", "refresh_hz", "charge_limit")
_NO_RULE = Scene("your-settings", "Your settings")

Done = Callable[[str | None], None]


class Automation:
    def __init__(self, apply: Callable[[Scene, Done], None], current: Callable[[], Scene],
                 held: tuple[Scene, Scene] | None = None, save: Callable[[], bool] = lambda: True):
        self._apply, self._current, self._save = apply, current, save
        # What the rule set, without values the user has changed since, and the user's own values.
        # Kept until everything is undone, and saved, so that a restart can still undo it.
        self.held = held
        self._holding: set[str] = set()
        self._scene_id = held and held[0].id
        self._undoing = False
        self._undo_at = 0.0  # not again before this, because TuneD crashes after about 85 switches
        self._after_undo: list[Done] = []
        self._seen: set[str] = set()  # the values that were in place after the rule set them
        self._different: set[str] = set()  # the values that were not what the rule set, at the last look
        # The rate has no value while the lid is closed. Opening it or logging in may reset the rate.
        self._screen_gone = held is not None
        # What the rule sets as soon as the user's own value is known.
        self.due = {name for name in _CAN_WAIT if held and getattr(held[1], name) is None}
        self._scene: Scene | None = None  # the active one, as it is defined now

    def update(self, rules: Iterable[Rule], scenes: Iterable[Scene], facts: dict) -> str | None:
        """The active trigger. facts: on_ac, battery_pct, game, time ("HH:MM"); None is unknown."""
        rules, by_id = list(rules), {scene.id: scene for scene in scenes}
        self._holding = {rule.trigger for rule in rules if self._holds(rule, facts)}
        winner = min((r for r in rules if r.trigger in self._holding and r.scene in by_id),
                     key=lambda r: TRIGGERS.index(r.trigger), default=None)
        scene = self._scene = by_id[winner.scene] if winner else None
        if scene is None:
            self.undo()
        # Two rules may share a scene. Then nothing changes, and the user's changes stay.
        elif scene.id != self._scene_id:
            self._scene_id = scene.id
            if not self._start(scene):
                self.undo()  # the last rule is over all the same. The next look tries to start this one again.
        else:
            self._catch_up(scene)
        return winner and winner.trigger

    def see(self, now: Scene) -> None:
        """Remember which of the rule's values are in place."""
        if self.held:
            self._seen |= {name for name in _VALUES if None is not getattr(self.held[0], name) == getattr(now, name)}

    def notice(self, now: Scene) -> None:
        """Give up what someone else has changed, for good, once two looks agree. None in now cannot be judged."""
        self.see(now)
        different = set()
        for name in _VALUES if self.held else ():
            (applied, own), value = self.held, getattr(now, name)
            was = getattr(applied, name)
            if None in (was, value) or value == was:
                continue
            # The user's own value, before the rule's was ever there, only means that the rule could not set it.
            if name in self._seen or value != getattr(own, name):
                if name in self._different:
                    self.claim(**{name: value})
                different.add(name)
        self._different = different

    def holds(self, now: Scene) -> list[str]:
        """The names of the values in the active scene that it set and that are really there now."""
        if not self.held or not self._scene:
            return []
        # held also has values that an older scene left and that wait to be given back.
        return [name for name in _VALUES if None is not getattr(self._scene, name)
                == getattr(self.held[0], name) == getattr(now, name)]

    def claim(self, **values) -> None:
        """The user chose these values, so they stay when the rule ends."""
        if self.held:
            applied, own = self.held
            self.held = replace(applied, **dict.fromkeys(values)), replace(own, **values)
            self.due = self.due - values.keys()

    def undo(self, then: Done | None = None) -> None:
        """Give back what the rule changed. Call again until held is None: a failure is tried again."""
        self._scene_id = None
        if then:
            self._after_undo.append(then)
        if self._undoing or not then and time.monotonic() < self._undo_at:
            return

        def done(error):
            self._undoing = False
            self._undo_at = time.monotonic() + RETRY_S if error else 0.0
            if not error and self._scene_id is None and self._to_undo() == ({}, False):
                self.held = None
            waiting, self._after_undo = self._after_undo, []
            for then in waiting:
                then(error)
        values, _unknown = self._to_undo()
        if values:
            self._undoing = True
            self._apply(replace(_NO_RULE, **values), done)
        else:
            done(None)

    def _to_undo(self) -> tuple[dict, bool]:
        """The user's values to give back, and whether some cannot be judged yet."""
        if not self.held:
            return {}, False
        (applied, own), now, values, unknown = self.held, self._current(), {}, False
        for name in _VALUES:
            was, users, value = getattr(applied, name), getattr(own, name), getattr(now, name)
            if None in (was, users) or was == users:
                continue
            if value is None:
                unknown = True  # for example the refresh rate with the lid closed
            elif value == was:
                values[name] = users
        return values, unknown

    def _start(self, scene: Scene) -> bool:
        """False if the user's own values could not be saved. Then nothing changes."""
        now, before = self._current(), self.held
        applied, own = before or (_NO_RULE, _NO_RULE)
        due = {name for name in _CAN_WAIT if getattr(now, name) is None is not getattr(scene, name)}
        users, undo, left = {}, {}, {}
        for name in _VALUES:
            value, was = getattr(now, name), getattr(applied, name)
            untouched = value is None or value == was
            # A value that is no longer what the rule set was changed by the user, so it is theirs.
            users[name] = getattr(own, name) if untouched else value
            if was is not None and value == was != users[name] and getattr(scene, name) is None:
                undo[name] = users[name]
            if untouched and getattr(scene, name) is None:
                left[name] = was  # until it is given back
        left |= {name: getattr(applied, name) for name in due}
        self.held = replace(scene, **left), replace(_NO_RULE, **users)
        if not self._save():
            self.held = before
            return False
        self._seen, self._different = set(), set()
        self.due, self._undo_at = due, 0.0
        self._screen_gone = now.refresh_hz is None

        def done(error):
            if not self.held or self._scene_id != scene.id:
                return
            (new, users), now = self.held, self._current()
            if error:  # what the last rule set may still be there, and is not the user's
                again = {name: was for name in _VALUES if getattr(new, name) is not None
                         and None is not (was := getattr(applied, name)) == getattr(now, name)}
            else:
                again = {name: None for name, value in undo.items() if value == getattr(now, name)}
            self.held = replace(new, **again), users
        self._apply(replace(scene, **undo, **dict.fromkeys(due)), done)
        return True

    def _catch_up(self, scene: Scene) -> None:
        """Set the values that had to wait, and the rate again if closing the lid or logging out reset it."""
        now, gone = self._current(), self._screen_gone
        self._screen_gone = now.refresh_hz is None
        if self._screen_gone:
            self._seen.discard("refresh_hz")
        if not self.held:
            return
        before = applied, own = self.held
        values = {name: getattr(scene, name) for name in self.due
                  if None not in (getattr(scene, name), getattr(now, name))}
        if values:
            users = {name: getattr(now, name) for name in values
                     if getattr(own, name) is None or getattr(now, name) != getattr(applied, name)}
            self.held = replace(applied, **values), replace(own, **users)
            if not self._save():
                self.held, self._screen_gone = before, gone
                return
            self.due = self.due - values.keys()
        if gone and scene.refresh_hz and None is not applied.refresh_hz != own.refresh_hz == now.refresh_hz:
            values.setdefault("refresh_hz", applied.refresh_hz)
        if values:
            self._apply(replace(_NO_RULE, name=scene.name, **values), lambda _error: None)

    def _holds(self, rule: Rule, facts: dict) -> bool:
        held = rule.trigger in self._holding
        fact = facts[{"battery_below": "battery_pct", "battery": "on_ac", "ac": "on_ac"}.get(
            rule.trigger, rule.trigger)]
        if fact is None:
            return held
        match rule.trigger:
            case "battery_below":
                return fact < min(100, rule.percent + (3 if held else 0))
            case "time" if rule.start < rule.end:
                return rule.start <= fact < rule.end
            case "time":
                return fact >= rule.start or fact < rule.end
            case "battery":
                return not fact
            case _:
                return fact
