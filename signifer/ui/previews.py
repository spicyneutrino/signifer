"""What a lighting looks like while it moves, for pictures in the window. Nothing here reads the laptop."""
import colorsys
import math
from array import array

from ..model import Reading, own_animation_from_dict
from ..service.animations import ANIMATIONS, Animation, colors as whole, own as own_animation
from ..service.keys import typing
from ..service.live import RATE, ZONES, Levels, battery, temperature

TYPED = 1, 2, 0, 3, 1, 0, 2, 3, 2, 1  # the zones of the example, one key after another
KEY_S, TYPING_S, REST_S = .3, 6, 3


def preview(lighting: dict, own: dict[str, dict]) -> Animation | None:
    """None for a lighting that stands still or is unknown. Each call begins a new example."""
    if lighting["kind"] == "builtin":
        return _effect(**lighting)
    id = lighting.get("id")
    if id in own:
        return own_animation(own_animation_from_dict(own[id]))
    return ANIMATIONS.get(id) or _example(id, lighting.get("colors"))


def _effect(effect, colors: list, speed, **_) -> Animation | None:
    """Close to what the keyboard does by itself. It does not say how fast it goes."""
    def turn(t):
        return t * speed / 8

    def rainbow(way, spread):
        return lambda t: whole(_hue(way * turn(t) + spread * z) for z in range(4))

    render = {"breath": lambda t: whole(
                  [c * (.5 + .5 * math.cos(2 * math.pi * turn(t))) for c in color] for color in colors),
              "smooth": rainbow(1, 0), "wave-left": rainbow(1, .2), "wave-right": rainbow(-1, .2)}.get(effect)
    return render and Animation(effect, effect, 30, render)


def _hue(turn):
    return [255 * c for c in colorsys.hsv_to_rgb(turn % 1, 1, 1)]


class _Example:
    """Made-up typing, readings and sound, in place of the real ones."""
    failure = None

    def __init__(self):
        self.now = 0.0
        self._press = None
        self._keys = 0  # how many are done

    def clock(self):
        return self.now

    def start(self, press):
        self._press = press

    def stop(self):
        pass

    def read(self):
        return Reading(cpu_c=67 - 23 * math.cos(self.now / 3), battery_pct=52, charging=True)

    def sound(self):
        loud = [6000 * abs(math.sin(self.now * pace)) for pace in (5, 2.3, 3.1, 1.7)]
        return array("h", (round(sum(v * math.sin(2 * math.pi * hz * n / RATE) for v, (hz, _, _) in zip(loud, ZONES)))
                           for n in range(RATE // 30)))

    def go_to(self, seconds):
        per_burst = round(TYPING_S / KEY_S)
        while self._press:
            burst, key = divmod(self._keys, per_burst)
            at = .1 + burst * (TYPING_S + REST_S) + key * KEY_S
            if at > seconds:
                break
            self.now = at
            self._press(TYPED[self._keys % len(TYPED)], 3)
            self._keys += 1
        self.now = seconds


def _example(id, colors) -> Animation | None:
    example = _Example()
    levels = Levels(example.clock)

    def music(seconds):
        levels.hear(example.sound())
        return levels.render(seconds)
    found = {a.id: a for a in (temperature(example, example.clock), battery(example, example.clock),
                               Animation("music", "Music", 30, music), *typing(example, example.clock))}
    if id not in found:
        return None
    animation = found[id]
    if colors and animation.recolor:
        animation = animation.recolor(colors)
    animation.start()

    def render(seconds):
        example.go_to(seconds)
        return animation.render(seconds)
    return Animation(id, animation.name, animation.fps, render)
