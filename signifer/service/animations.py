"""Keyboard animations. Except in live.py and keys.py, each is a pure function from seconds to four zone colors, left to right."""
import colorsys
import math
import random
from collections.abc import Callable
from dataclasses import dataclass, replace

from ..model import Color, ColorPair, Colors, OwnAnimation, colors_at

_KNOTS = random.Random(16).choices([n / 255 for n in range(256)], k=4096)


@dataclass(frozen=True)
class Animation:
    id: str
    name: str
    fps: int
    render: Callable[[float], Colors]
    start: Callable[[], None] = lambda: None  # called when it begins to run
    stop: Callable[[], None] = lambda: None  # called when it no longer runs
    live: bool = False  # keeps going while you are away
    listens: bool = False  # hears sound or typing, so it needs an unlocked screen
    # Called after each picture. True if all that follow are the same until it calls what it is given.
    rest: Callable[[Callable[[], None]], bool] = lambda wake: False
    still: Colors | None = None  # shown while paused, instead of the last colors
    recolor: Callable[[ColorPair | Colors], "Animation"] | None = None  # the same with the colors in Animated
    # Given a change for single colors, the same render with each color changed before they mix.
    mixed: Callable[[Callable[[Color], Color]], Callable[[float], Colors]] | None = None


def own(animation: OwnAnimation) -> Animation:
    def mixed(change):
        frames = tuple(replace(frame, colors=tuple(map(change, frame.colors))) for frame in animation.frames)
        return lambda t: colors_at(frames, t)
    return Animation(animation.id, animation.name, 30, mixed(lambda color: color), mixed=mixed)


def colors(zones) -> Colors:
    return tuple(tuple(round(v) for v in zone) for zone in zones)


def mix(a, b, k):
    return [x + (y - x) * k for x, y in zip(a, b)]


def _noise(x: float, zone: int) -> float:
    """Smooth 0..1 noise. It turns only at whole x, so the speed of x limits the flashes per second."""
    i = math.floor(x)
    f = x - i
    a, b = (_KNOTS[(i + n + zone * 1000) % len(_KNOTS)] for n in (0, 1))
    return a + (b - a) * f * f * (3 - 2 * f)


def ripple(age: float, distance: float, rise_s=.08) -> float:
    """How strongly a wave shows this many zones from where it began: a quick rise, then a slow fall."""
    x = age - .12 * distance
    return 0 if x <= 0 else min(x / rise_s, 1) * math.exp(-max(x - rise_s, 0) / .3) * .85 ** distance


def _aurora(t):
    return colors([255 * c for c in colorsys.hsv_to_rgb(
        .45 + .18 * math.sin(t * .7 + z * .9), 1, .55 + .45 * math.sin(t * .9 + z * 1.3) ** 2)]
        for z in range(4))


def _candle(t):
    return colors(mix((0, 0, 0), (255, 90, 8), .45 + .55 * _noise(t * 4.5, z)) for z in range(4))


def _police(t):
    red, blue, off = (255, 0, 0), (0, 0, 255), (0, 0, 0)
    return (red, red, off, off) if int(t * 3) % 2 == 0 else (off, off, blue, blue)


def _sweep(t):
    p = 1.5 + 2 * math.sin(t * 2)
    return colors(mix((0, 0, 0), (0, 200, 255), max(0, 1 - abs(z - p))) for z in range(4))


_SUNSET = ((255, 150, 15), (255, 65, 0), (255, 15, 60), (95, 0, 150))


def _sunset(t):
    def sky(z):
        p = 1.5 + 1.05 * math.sin(t * .35) + (z - 1.5) * .3
        i = min(int(p), 2)
        return mix(_SUNSET[i], _SUNSET[i + 1], p - i)
    return colors(sky(z) for z in range(4))


def _ocean(t):
    def water(z):
        swell = .5 + .3 * math.sin(t * 1.5 - z * 1.1) + .2 * math.sin(t * .6 - z * .6)
        return mix((0, 20, 110), (90, 230, 255), swell ** 3)
    return colors(water(z) for z in range(4))


def _fire(t):
    def flame(z):
        heat = .65 * _noise(t * 2.5, z) + .35 * _noise(t * 4.5, z + 4)
        return 90 + 165 * heat ** .5, 150 * heat ** 2, 12 * heat ** 3
    return colors(flame(z) for z in range(4))


def _storm(t):
    slot, x = divmod(t, 5)
    strike = random.Random(int(slot))
    x -= strike.uniform(.5, 3.5)
    center = strike.uniform(0, 3)
    # One bolt is a flash and a weaker echo.
    bolt = max((k * math.exp(-(x - start) / .16) for start, k in ((0, 1), (.3, .6)) if x >= start), default=0)

    def cloud(z):
        sky = mix((2, 4, 22), (18, 28, 85), _noise(t * .6, z))
        return mix(sky, (225, 235, 255), bolt * max(.15, 1 - .4 * abs(z - center)))
    return colors(cloud(z) for z in range(4))


def _heartbeat(t):
    def beat(z):
        outer = z in (0, 3)
        x = (t - .07 * outer) % 1.2
        pulse = math.exp(-((x - .3) / .11) ** 2) + .65 * math.exp(-((x - .65) / .13) ** 2)
        return mix((22, 0, 3), (255, 0, 25), min(1, pulse) * (.6 if outer else 1))
    return colors(beat(z) for z in range(4))


def _rain(t):
    slot = int(t / .8)
    drops = []
    for n in range(slot - 2, slot + 1):
        chance = random.Random(n)
        drops.append((n * .8 + chance.uniform(0, .2), chance.uniform(0, 3)))
    return colors(mix((0, 6, 40), (120, 220, 255), max(ripple(t - start, abs(z - at), .15) for start, at in drops))
                  for z in range(4))


def _comet(t):
    flight, x = divmod(t, 2.4)
    color = [255 * c for c in colorsys.hsv_to_rgb(flight * .382 % 1, .75, 1)]

    def tail(z):
        behind = x * 3.2 - .8 - z
        return max(0, 1 + behind / .8) if behind < 0 else math.exp(-behind / .9)
    return colors(mix((0, 0, 0), color, tail(z) * min(1, (2.4 - x) / .4)) for z in range(4))


def _neon(t):
    return colors(mix((255, 0, 140), (0, 210, 255), .5 + .5 * math.sin(t * .8 + z * 1.4)) for z in range(4))


def _lava(t):
    wax = (1.5 + 2 * math.sin(t * .37), .75), (1.5 + 1.9 * math.sin(t * .53 + 2), .55)

    def lamp(z):
        heat = sum(math.exp(-((z - at) / size) ** 2) for at, size in wax)
        edge = min(heat, 1)
        glow = mix((70, 0, 190), (255, 35, 0), edge * edge * (3 - 2 * edge))
        return mix(glow, (255, 170, 0), max(0, min(heat - .8, 1)))  # hottest where blobs meet
    return colors(lamp(z) for z in range(4))


def _fireflies(t):
    slot = int(t / 1.1)
    flies = []
    for n in range(slot - 2, slot + 1):
        chance = random.Random(n)
        x = (t - n * 1.1 - chance.uniform(0, .4)) / 1.8
        if 0 < x < 1:
            flies.append((chance.uniform(-.2, 3.2) + chance.uniform(-1, 1) * x, math.sin(math.pi * x) ** 2))

    def light(z):
        return max((glow * max(0, min(1.25 - abs(z - at), 1)) for at, glow in flies), default=0)
    return colors(mix((0, 12, 22), (190, 255, 20), light(z)) for z in range(4))


def _tide(t):
    x = t * .9
    edge = 1.5 + 2.1 * math.sin(x + .5 * math.sin(x)) + .25 * math.sin(t * 2.3)

    def shore(z):
        water = mix((0, 50, 170), (0, 160, 190), _noise(t * .9, z))
        ground = mix((255, 110, 10), water, max(0, min(edge - z + .5, 1)))
        return mix(ground, (190, 255, 240), .8 * math.exp(-((z - edge) / .45) ** 2))  # foam
    return colors(shore(z) for z in range(4))


ANIMATIONS = {a.id: a for a in (
    Animation("aurora", "Aurora", 20, _aurora),
    Animation("candle", "Candle", 30, _candle),
    Animation("police", "Police", 30, _police),  # changes rarely, but 30 keeps the beat even
    Animation("sweep", "Sweep", 30, _sweep),
    Animation("sunset", "Sunset", 15, _sunset),
    Animation("ocean", "Ocean", 30, _ocean),
    Animation("fire", "Fire", 30, _fire),
    Animation("storm", "Storm", 30, _storm),
    Animation("heartbeat", "Heartbeat", 30, _heartbeat),
    Animation("rain", "Rain", 30, _rain),
    Animation("comet", "Comet", 30, _comet),
    Animation("neon", "Neon", 20, _neon),
    Animation("lava", "Lava Lamp", 20, _lava),
    Animation("fireflies", "Fireflies", 30, _fireflies, still=_fireflies(1)),
    Animation("tide", "Tide", 30, _tide),
)}


def imitate(effect: str, chosen: Colors, speed: int) -> Animation | None:
    """Close to what the keyboard does by itself. It does not say how fast it goes. None if it stands still."""
    def turn(t):
        return t * speed / 8

    def rainbow(way, spread):
        return lambda t: colors([255 * c for c in colorsys.hsv_to_rgb((way * turn(t) + spread * z) % 1, 1, 1)]
                                for z in range(4))

    render = {"breath": lambda t: colors(
                  [c * (.5 + .5 * math.cos(2 * math.pi * turn(t))) for c in color] for color in chosen),
              "smooth": rainbow(1, 0), "wave-left": rainbow(1, .2), "wave-right": rainbow(-1, .2)}.get(effect)
    return render and Animation(effect, effect, 30, render)
