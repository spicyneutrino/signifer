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


class Slither:
    """A snake on the four zones alone, in a line with a wall at each end. Zone n is at place n."""
    READY_S = .8
    TURN_S = .3  # between two turns, so that no hands can make it flash too often
    SMOOTH_S = .15
    HEAD, BODY, FOOD = (170, 255, 60), (0, 170, 40), (255, 80, 0)

    def __init__(self, chance=random):
        self._chance = chance
        self.score, self.over = 0, False
        self.head, self._way, self._wanted = 1.0, 1, 1
        self._trail = [(0.0, self.head)]  # how far it had come at each place, the oldest first
        self._now, self._turned_at = self.READY_S, 0.0
        self._shown, self._shown_at = [DARK] * 4, 0.0
        self._place_food()

    @property
    def speed(self) -> float:
        """Zones in a second."""
        return min(2, 1.3 * 1.05 ** self.score)

    @property
    def length(self) -> float:
        return min(3, .8 + .2 * self.score)

    @property
    def patience(self) -> float:
        """How long the food lasts."""
        return max(2.5, 6 * .95 ** self.score)

    def press(self, way: int, now: float) -> None:
        self.advance(now)
        self._wanted = way

    def advance(self, now: float) -> None:
        while not self.over and self._now < now:
            passed = min(now - self._now, .02)
            self._now += passed
            if self._wanted != self._way and self._now - self._turned_at >= self.TURN_S:
                self._way, self._turned_at = self._wanted, self._now
            self.head += self._way * self.speed * passed
            far = self._trail[-1][0] + self.speed * passed
            self._trail = [place for place in self._trail if place[0] > far - self.length] + [(far, self.head)]
            if abs(self.head - self.food) < .25:
                self.score += 1
                self._place_food()
            self.over = not -.7 < self.head < 3.7 or self._now - self._placed_at >= self.patience

    def _place_food(self):
        self.food = self._chance.choice([z for z in range(4) if z != round(self.head)])
        self._placed_at = self._now

    def _zone(self, z: int, now: float):
        far = self._trail[-1][0]
        body = max((1 - .85 * (far - at) / self.length) * max(0, 1 - abs(z - place)) for at, place in self._trail)
        head = max(0, 1 - abs(z - self.head))
        snake = mix(mix(DARK, self.BODY, body), self.HEAD, head ** 2)
        if z != self.food:
            return snake
        left = 1 - max(0, now - self._placed_at) / self.patience
        return mix(mix(DARK, self.FOOD, .2 + .8 * left), snake, head)

    def colors(self, now: float) -> Colors:
        wanted = [RED if self.over else self._zone(z, now) for z in range(4)]
        follow = 1 - math.exp((self._shown_at - now) / (.3 if self.over else self.SMOOTH_S))
        self._shown = [mix(*zones, follow) for zones in zip(self._shown, wanted)]
        self._shown_at = now
        return colors(self._shown)


class Snake:
    """On a board of one square for each key. The edges are open: what leaves on one side returns on the other."""
    WIDTH, HEIGHT = 19, 6
    SMOOTH_S = .3  # how slowly a zone follows the board, so that a snake on its edge does not make it flash

    def __init__(self, chance=random):
        self._chance = chance
        self.score, self.over = 0, False
        self.body = [(6 - n, 2) for n in range(3)]  # the head first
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
        (x, y), (dx, dy) = self.body[0], self._direction
        head = (x + dx) % self.WIDTH, (y + dy) % self.HEIGHT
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

    def _place_food(self):
        free = [(x, y) for x in range(self.WIDTH) for y in range(self.HEIGHT) if (x, y) not in self.body]
        self.food = self._chance.choice(free) if free else None
        self.over = not free

    def colors(self, now: float) -> Colors:
        """Green where the head is, dim green for the rest of the snake, orange for the food, yellow for both."""
        wanted = [RED] * 4
        if not self.over:
            body, head, food = {_zone(x) for x, _ in self.body}, _zone(self.body[0][0]), _zone(self.food[0])
            wanted = [(255 * (z == food), max(255 * (z == head), 90 * (z == food), 45 * (z in body)), 0)
                      for z in range(4)]
        follow = 1 - math.exp((self._shown_at - now) / self.SMOOTH_S)
        self._shown = [mix(*zones, follow) for zones in zip(self._shown, wanted)]
        self._shown_at = now
        return colors(self._shown)


def _zone(x: int) -> int:
    return min(x // 5, 3)
