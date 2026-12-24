"""Applies the scene of the strongest rule that holds, and undoes it afterwards."""
from collections.abc import Callable, Iterable
from dataclasses import replace

from ..model import TRIGGERS, Rule, Scene

_VALUES = ("profile", "refresh_hz", "lighting", "charge_limit")
_NO_RULE = Scene("your-settings", "Your settings")

Done = Callable[[str | None], None]


class Automation:
    def __init__(self, apply: Callable[[Scene, Done], None], current: Callable[[], Scene],
                 held: tuple[Scene, Scene] | None = None):
        self._apply, self._current = apply, current
        # What the rule set, without values the user has changed since, and the user's own values.
        # Kept until everything is undone, and saved, so that a restart can still undo it.
        self.held = held
        self._holding: set[str] = set()
        self._scene_id = held and held[0].id
        self._restarted = held is not None
        self._undoing = False
        self._scene: Scene | None = None  # the active one, as it is defined now

    def update(self, rules: Iterable[Rule], scenes: Iterable[Scene], facts: dict) -> str | None:
        """The active trigger. facts: on_ac, battery_pct, game, time ("HH:MM"); None is unknown."""
        rules, by_id = list(rules), {scene.id: scene for scene in scenes}
        self._holding = {rule.trigger for rule in rules if self._holds(rule, facts)}
        winner = min((r for r in rules if r.trigger in self._holding and r.scene in by_id),
                     key=lambda r: TRIGGERS.index(r.trigger), default=None)
        scene = self._scene = by_id[winner.scene] if winner else None
        restarted, self._restarted = self._restarted, False
        if scene is None:
            self.undo()
        # Two rules may share a scene. Then nothing changes, and the user's changes stay.
        elif scene.id != self._scene_id:
            self._scene_id = scene.id
            self._start(scene)
        elif restarted:
            self._refresh_again(scene)
        return winner and winner.trigger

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

    def undo(self, then: Done = lambda _error: None) -> None:
        """Give back what the rule changed. Call again until held is None: a failure is tried again."""
        self._scene_id = None
        values, unknown = ({}, True) if self._undoing else self._to_undo()
        if values:
            def done(error):
                self._undoing = False
                if not error and self._scene_id is None and self._to_undo() == ({}, False):
                    self.held = None
                then(error)
            self._undoing = True
            self._apply(replace(_NO_RULE, **values), done)
        else:
            if not unknown:
                self.held = None
            then(None)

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

    def _start(self, scene: Scene) -> None:
        now = self._current()
        applied, own = self.held or (_NO_RULE, _NO_RULE)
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
        self.held = replace(scene, **left), replace(_NO_RULE, **users)

        def done(error):
            if not self.held or self._scene_id != scene.id:
                return
            new, users = self.held
            if error:  # what the last rule set may still be there, and is not the user's
                now = self._current()
                again = {name: was for name in _VALUES if getattr(new, name) is not None
                         and None is not (was := getattr(applied, name)) == getattr(now, name)}
            else:
                again = dict.fromkeys(undo)
            self.held = replace(new, **again), users
        self._apply(replace(scene, **undo), done)

    def _refresh_again(self, scene: Scene) -> None:
        # Logging out resets the refresh rate, and nothing else.
        applied, own = self.held
        if scene.refresh_hz and None is not applied.refresh_hz != own.refresh_hz == self._current().refresh_hz:
            self._apply(replace(_NO_RULE, refresh_hz=applied.refresh_hz), lambda _error: None)

    def _holds(self, rule: Rule, facts: dict) -> bool:
        held = rule.trigger in self._holding
        fact = facts[{"battery_below": "battery_pct", "battery": "on_ac", "ac": "on_ac"}.get(
            rule.trigger, rule.trigger)]
        if fact is None:
            return held
        match rule.trigger:
            case "battery_below":
                return fact < rule.percent + (3 if held else 0)
            case "time" if rule.start < rule.end:
                return rule.start <= fact < rule.end
            case "time":
                return fact >= rule.start or fact < rule.end
            case "battery":
                return not fact
            case _:
                return fact
