"""The rules of the games. Each turns key presses and seconds into colors for the four zones."""
import colorsys
import math
import random

from ..model import Colors
from ..service.animations import colors, mix

ZONE_KEYS = (  # as in packaging/typing/signifer-typing, which works without this app's files
    (1, *range(59, 63), 41, *range(2, 6), *range(15, 19), 58, *range(30, 33), 42, 44, 45, 86, 29, 125, 56),
    (*range(63, 69), *range(6, 11), *range(19, 24), *range(33, 38), *range(46, 52), 57, 100),
    (70, 87, 88, 99, 110, 111, *range(11, 15), *range(24, 29), *range(38, 41), 43, *range(52, 55), 97, 126, 127,
     103, 105, 106, 108),
    (102, 104, 107, 109, 55, 69, *range(71, 84), 96, 98))
# Key widths by row, close to the real 16-inch layout. Every row adds up to 19.
KEYS = ((1,) * 19, (1,) * 13 + (2,) + (1,) * 4, (1.5,) + (1,) * 12 + (1.5,) + (1,) * 4,
        (1.75,) + (1,) * 11 + (2.25,) + (1,) * 4, (2.25,) + (1,) * 10 + (2.75,) + (1,) * 4,
        (1, 1, 1, 1.25, 5.5, 1.25, 1, 1, 1, 1, 2, 1, 1))
UNITS = 19
MIDDLES = 2.5, 7.5, 12.5, 17  # of the four zones
ZONE = {key: zone for zone, keys in enumerate(ZONE_KEYS) for key in keys}
DARK = 0, 0, 0
RED = 255, 0, 0


class Chase:
    """One zone lights up and fades. Press a key there in time, and the next one is a little faster."""
    READY_S = 1
    GAP_S = .45  # between two lights, so that no hands can make it flash too often

    def __init__(self, chance=random):
        self._chance = chance
        self.score, self.over = 0, False
        self._zone, self._lit_at = chance.randrange(4), self.READY_S
        self._last, self._ended_at = None, 0.0  # the light before this one, and when it or the game ended

    @property
    def patience(self) -> float:
        """How long a light waits."""
        return max(.75, 2 * .96 ** self.score)

    def press(self, zone: int, now: float) -> None:
        self.advance(now)
        if self.over or now < self._lit_at:
            return
        if zone != self._zone:
            self._end(now)
            return
        self._last, self._ended_at = (self._zone, self._color()), now
        self.score += 1
        self._zone = self._chance.choice([z for z in range(4) if z != zone])
        self._lit_at = now + self.GAP_S

    def advance(self, now: float) -> None:
        if not self.over and now >= self._lit_at + self.patience:
            self._end(now)

    def _end(self, now):
        self.over, self._ended_at = True, now

    def _color(self):
        return [255 * c for c in colorsys.hsv_to_rgb(self.score * .382 % 1, .85, 1)]

    def colors(self, now: float) -> Colors:
        since = now - self._ended_at
        if self.over:
            return colors([mix(DARK, RED, min(since / .15, 1) * math.exp(-max(since - .15, 0) / .8))] * 4)
        zones = [DARK] * 4
        if now >= self._lit_at:
            zones[self._zone] = mix(self._color(), DARK, .75 * (now - self._lit_at) / self.patience)
        elif self._last:
            zone, color = self._last
            zones[zone] = mix(color, DARK, min(since / .2, 1))
        return colors(zones)


class Snake:
    """Moves from key to key, as if each had its own light. The edges are open: what leaves on one side returns
    on the other. A key is its row and its place in it."""
    HEAD, BODY, FOOD = (170, 255, 60), (0, 190, 50), (255, 80, 0)
    SMOOTH_S = .3  # how slowly a zone follows, so that no way of playing makes it flash too often

    def __init__(self, chance=random):
        self._chance = chance
        self.score, self.over = 0, False
        self.body = [(2, n) for n in (6, 5, 4)]  # the head first
        self._column = middle(self.body[0])  # where it goes up and down, also over keys that are wider
        self._direction, self._turns = (1, 0), []
        self._place_food()
        self._next_step = .5
        self._shown, self._shown_at = [DARK] * 4, 0.0

    @property
    def step_s(self) -> float:
        return max(.12, .24 * .97 ** self.score)

    def press(self, direction: tuple[int, int], now: float) -> None:
        """Two turns can wait, so that a quick corner is not lost."""
        self.advance(now)
        x, y = self._turns[-1] if self._turns else self._direction
        if len(self._turns) < 2 and direction not in ((x, y), (-x, -y)):
            self._turns.append(direction)

    def advance(self, now: float) -> None:
        while not self.over and now >= self._next_step:
            self._step()
            self._next_step += self.step_s

    def _step(self):
        if self._turns:
            self._direction = self._turns.pop(0)
        head = self._after(*self.body[0], *self._direction)
        eats = head == self.food
        if head in (self.body if eats else self.body[:-1]):  # the tail moves out of the way
            self.over = True
            return
        self.body.insert(0, head)
        if eats:
            self.score += 1
            self._place_food()
        else:
            self.body.pop()

    def _after(self, row, place, right, down):
        if right:
            key = row, (place + right) % len(KEYS[row])
            self._column = middle(key)
            return key
        row = (row + down) % len(KEYS)
        return row, next(n for n in range(len(KEYS[row])) if self._column < start((row, n + 1)))

    def _place_food(self):
        free = [(row, n) for row, keys in enumerate(KEYS) for n in range(len(keys)) if (row, n) not in self.body]
        self.food = self._chance.choice(free) if free else None
        self.over = not free

    def _blend(self) -> list:
        """The color for each zone from what is on its keys. More on them makes it brighter. A part of the snake
        between the middles of two zones counts for both, so each step shows."""
        weights = [[(3, self.FOOD)] if z == zone(self.food) else [] for z in range(4)]
        for n, key in enumerate(self.body):
            at = middle(key)
            for z, center in enumerate(MIDDLES):
                beside = MIDDLES[z - 1 if at < center else z + 1] if 0 < z + (at >= center) < 4 else None
                share = 1 if beside is None else max(0, 1 - abs(at - center) / abs(beside - center))
                weights[z].append((share * (1 if n else 3), self.BODY if n else self.HEAD))
        result = []
        for parts in weights:
            total = sum(weight for weight, _ in parts)
            light = (1 - math.exp(-total / 2)) / total if total else 0
            result.append([light * sum(weight * color[c] for weight, color in parts) for c in range(3)])
        return result

    def colors(self, now: float) -> Colors:
        wanted = [RED] * 4 if self.over else self._blend()
        follow = 1 - math.exp((self._shown_at - now) / self.SMOOTH_S)
        self._shown = [mix(*zones, follow) for zones in zip(self._shown, wanted)]
        self._shown_at = now
        return colors(self._shown)


def start(key: tuple[int, int]) -> float:
    """How far from the left the key begins, in units."""
    return sum(KEYS[key[0]][:key[1]])


def middle(key: tuple[int, int]) -> float:
    return start(key) + KEYS[key[0]][key[1]] / 2


def zone(key: tuple[int, int]) -> int:
    return min(int(middle(key) // 5), 3)
