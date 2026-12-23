"""Applies the scene of the strongest rule that holds, and undoes it afterwards."""
from collections.abc import Callable, Iterable
from dataclasses import replace

from ..model import TRIGGERS, Rule, Scene

_VALUES = ("profile", "refresh_hz", "lighting", "charge_limit")
_NO_RULE = Scene("your-settings", "Your settings")


class Automation:
    def __init__(self, apply: Callable[[Scene], None], current: Callable[[], Scene],
                 held: tuple[Scene, Scene] | None = None):
        self._apply, self._current = apply, current
        # The active rule's scene as applied, and the user's own values. None when no rule is active.
        # Up to date when apply runs. Saving it lets a restart still undo the scene.
        self.held = held
        self._holding: set[str] = set()
        self._scene_id: str | None = ""  # matches no scene, so the first update always acts

    def update(self, rules: Iterable[Rule], scenes: Iterable[Scene], facts: dict) -> str | None:
        """The active trigger. facts: on_ac, battery_pct, game, time ("HH:MM"); None is unknown."""
        rules, by_id = list(rules), {scene.id: scene for scene in scenes}
        self._holding = {rule.trigger for rule in rules if self._holds(rule, facts)}
        winner = min((r for r in rules if r.trigger in self._holding and r.scene in by_id),
                     key=lambda r: TRIGGERS.index(r.trigger), default=None)
        scene = by_id[winner.scene] if winner else None
        # Two rules may share a scene. Then nothing changes, and the user's changes stay.
        if (scene and scene.id) != self._scene_id:
            self._scene_id = scene and scene.id
            self._switch(scene)
        return winner and winner.trigger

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

    def _switch(self, scene: Scene | None) -> None:
        now = self._current()
        applied, own = self.held or (_NO_RULE, _NO_RULE)
        users, undo = {}, {}
        for name in _VALUES:
            value = getattr(now, name)
            untouched = value is not None and value == getattr(applied, name)
            # A value that is no longer what the rule set was changed by the user, so it is theirs.
            users[name] = getattr(own, name) if untouched or value is None else value
            if untouched and users[name] != value and getattr(scene, name, None) is None:
                undo[name] = users[name]
        self.held = scene and (scene, replace(_NO_RULE, **users))
        if scene or undo:
            self._apply(replace(scene or _NO_RULE, **undo))
