#!/usr/bin/env python3
"""SECTOR ZERO — a wave-survival FPS played entirely in the terminal.

Run with:
    python3 fps.py

Controls:
    W / S or Up / Down    move forward / backward
    A / D                 strafe left / right
    Left / Right          turn
    Space                 fire
    R                     reload
    M                     toggle the minimap
    P                     pause / resume
    Q                     quit

Only the Python standard library is required. For the best experience, use a
terminal of at least 80x24 characters.
"""

from __future__ import annotations

import curses
import math
import os
import random
import time
from collections import deque
from dataclasses import dataclass


# ---------------------------------------------------------------------------
# Game data and pure logic (no curses required to simulate the game).
# ---------------------------------------------------------------------------

MAP_GRID = (
    "########################",
    "#......................#",
    "#..####.........####...#",
    "#..#...............#...#",
    "#..#..###.......#..#...#",
    "#.....#.........#......#",
    "#.....#.........#......#",
    "#......................#",
    "#.###..####...####..##.#",
    "#......................#",
    "#..##......#......##...#",
    "#..##..##..#..##.......#",
    "#......##.....##.......#",
    "#..###...........###...#",
    "#......................#",
    "#......................#",
    "########################",
)

MAP_WIDTH = len(MAP_GRID[0])
MAP_HEIGHT = len(MAP_GRID)
assert all(len(row) == MAP_WIDTH for row in MAP_GRID)

PLAYER_START = (1.5, 1.5, 0.0)
SPAWN_POINTS = (
    (20.5, 1.5),
    (11.5, 3.5),
    (2.5, 7.5),
    (20.5, 9.5),
    (8.5, 14.5),
    (18.5, 14.5),
    (12.5, 7.5),
    (5.5, 5.5),
    (17.5, 12.5),
)

FOV = math.radians(70)
TAN_HALF_FOV = math.tan(FOV / 2)
PLAYER_SPEED = 2.8
TURN_SPEED = 2.35
PLAYER_RADIUS = 0.19
ENEMY_RADIUS = 0.18
MAGAZINE_SIZE = 12
RELOAD_TIME = 1.15
SHOT_DELAY = 0.20
SHOT_DAMAGE = 40
MAX_DEPTH = 40.0
HIGHSCORE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), ".sector_zero_highscore"
)


def wrap_angle(angle: float) -> float:
    """Return an angle in [-pi, pi]."""
    return math.atan2(math.sin(angle), math.cos(angle))


def is_wall(x: float, y: float) -> bool:
    cell_x, cell_y = int(x), int(y)
    return not (0 <= cell_x < MAP_WIDTH and 0 <= cell_y < MAP_HEIGHT) or MAP_GRID[
        cell_y
    ][cell_x] == "#"


def can_occupy(x: float, y: float, radius: float = PLAYER_RADIUS) -> bool:
    """Check a circular actor against wall cells using eight sample points."""
    for offset_x, offset_y in (
        (-radius, -radius),
        (0, -radius),
        (radius, -radius),
        (-radius, 0),
        (radius, 0),
        (-radius, radius),
        (0, radius),
        (radius, radius),
    ):
        if is_wall(x + offset_x, y + offset_y):
            return False
    return True


@dataclass(frozen=True)
class RayHit:
    distance: float
    side: int  # 0 = vertical wall, 1 = horizontal wall
    cell_x: int
    cell_y: int
    wall_x: float


def cast_ray(x: float, y: float, angle: float, max_depth: float = MAX_DEPTH) -> RayHit:
    """Cast a ray through MAP_GRID with the digital differential analyzer."""
    ray_x, ray_y = math.cos(angle), math.sin(angle)
    cell_x, cell_y = int(x), int(y)
    delta_x = abs(1 / ray_x) if abs(ray_x) > 1e-12 else 1e30
    delta_y = abs(1 / ray_y) if abs(ray_y) > 1e-12 else 1e30

    if ray_x < 0:
        step_x = -1
        side_x = (x - cell_x) * delta_x
    else:
        step_x = 1
        side_x = (cell_x + 1 - x) * delta_x
    if ray_y < 0:
        step_y = -1
        side_y = (y - cell_y) * delta_y
    else:
        step_y = 1
        side_y = (cell_y + 1 - y) * delta_y

    distance = 0.0
    side = 0
    while distance <= max_depth:
        if side_x < side_y:
            distance = side_x
            side_x += delta_x
            cell_x += step_x
            side = 0
        else:
            distance = side_y
            side_y += delta_y
            cell_y += step_y
            side = 1

        if distance > max_depth:
            break
        if not (0 <= cell_x < MAP_WIDTH and 0 <= cell_y < MAP_HEIGHT):
            break
        if MAP_GRID[cell_y][cell_x] == "#":
            hit_coordinate = y + distance * ray_y if side == 0 else x + distance * ray_x
            return RayHit(distance, side, cell_x, cell_y, hit_coordinate % 1.0)

    return RayHit(max_depth, side, cell_x, cell_y, 0.0)


def has_line_of_sight(x1: float, y1: float, x2: float, y2: float) -> bool:
    distance = math.hypot(x2 - x1, y2 - y1)
    if distance < 0.01:
        return True
    angle = math.atan2(y2 - y1, x2 - x1)
    return cast_ray(x1, y1, angle, distance + 0.05).distance >= distance - 0.08


@dataclass
class Player:
    x: float
    y: float
    angle: float
    health: int = 100
    ammo: int = MAGAZINE_SIZE
    reserve: int = 48


@dataclass
class Enemy:
    x: float
    y: float
    health: int = 55
    speed: float = 1.0
    damage: int = 7
    cooldown: float = 1.0
    hit_flash: float = 0.0
    attack_flash: float = 0.0


@dataclass
class Pickup:
    x: float
    y: float
    kind: str  # "med" or "ammo"


class Game:
    """Complete game simulation. Rendering and keyboard input live below."""

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.player = Player(*PLAYER_START)
        self.enemies: list[Enemy] = []
        self.pickups: list[Pickup] = []
        self.wave = 0
        self.score = 0
        self.kills = 0
        self.shots = 0
        self.hits = 0
        self.elapsed = 0.0
        self.game_over = False
        self.shot_cooldown = 0.0
        self.reloading = 0.0
        self.muzzle_flash = 0.0
        self.damage_flash = 0.0
        self.message = ""
        self.message_time = 0.0
        self.between_waves = False
        self.wave_delay = 0.0
        self.spawn_wave()

    @property
    def accuracy(self) -> int:
        return round(100 * self.hits / self.shots) if self.shots else 0

    def set_message(self, text: str, duration: float = 1.8) -> None:
        self.message = text
        self.message_time = duration

    def spawn_wave(self) -> None:
        self.wave += 1
        self.between_waves = False
        count = min(2 + self.wave, len(SPAWN_POINTS))
        candidates = [
            point
            for point in SPAWN_POINTS
            if math.hypot(point[0] - self.player.x, point[1] - self.player.y) > 5.0
        ]
        self.rng.shuffle(candidates)
        while len(candidates) < count:
            candidates.append(self.rng.choice(SPAWN_POINTS))

        health = 55 + min(45, (self.wave - 1) * 5)
        speed = min(1.65, 0.90 + self.wave * 0.08)
        damage = min(13, 6 + self.wave)
        for x, y in candidates[:count]:
            self.enemies.append(
                Enemy(
                    x,
                    y,
                    health=health,
                    speed=speed,
                    damage=damage,
                    cooldown=self.rng.uniform(0.7, 1.5),
                )
            )
        self.set_message(f"WAVE {self.wave} — {count} hostiles inbound", 2.4)

    def rotate(self, amount: float) -> None:
        self.player.angle = wrap_angle(self.player.angle + amount)

    def move(self, forward: float, strafe: float, dt: float) -> None:
        if not forward and not strafe:
            return
        length = math.hypot(forward, strafe)
        forward, strafe = forward / length, strafe / length
        angle = self.player.angle
        dx = (
            math.cos(angle) * forward
            + math.cos(angle + math.pi / 2) * strafe
        ) * PLAYER_SPEED * dt
        dy = (
            math.sin(angle) * forward
            + math.sin(angle + math.pi / 2) * strafe
        ) * PLAYER_SPEED * dt
        if can_occupy(self.player.x + dx, self.player.y):
            self.player.x += dx
        if can_occupy(self.player.x, self.player.y + dy):
            self.player.y += dy

    def begin_reload(self) -> bool:
        if (
            self.game_over
            or self.reloading > 0
            or self.player.ammo >= MAGAZINE_SIZE
            or self.player.reserve <= 0
        ):
            return False
        self.reloading = RELOAD_TIME
        self.set_message("Reloading…", RELOAD_TIME)
        return True

    def _finish_reload(self) -> None:
        needed = MAGAZINE_SIZE - self.player.ammo
        loaded = min(needed, self.player.reserve)
        self.player.ammo += loaded
        self.player.reserve -= loaded
        self.set_message(f"Loaded {loaded} rounds", 0.8)

    def shoot(self) -> bool:
        """Fire one hitscan round. Returns True only when a round is fired."""
        if self.game_over or self.reloading > 0 or self.shot_cooldown > 0:
            return False
        if self.player.ammo <= 0:
            self.begin_reload()
            return False

        self.player.ammo -= 1
        self.shots += 1
        self.shot_cooldown = SHOT_DELAY
        self.muzzle_flash = 0.09

        target: Enemy | None = None
        target_distance = float("inf")
        for enemy in self.enemies:
            dx, dy = enemy.x - self.player.x, enemy.y - self.player.y
            distance = math.hypot(dx, dy)
            relative = wrap_angle(math.atan2(dy, dx) - self.player.angle)
            tolerance = max(0.025, math.atan2(0.34, distance))
            if (
                abs(relative) <= tolerance
                and distance < target_distance
                and has_line_of_sight(self.player.x, self.player.y, enemy.x, enemy.y)
            ):
                target = enemy
                target_distance = distance

        if target is None:
            return True

        self.hits += 1
        target.health -= SHOT_DAMAGE
        target.hit_flash = 0.13
        if target.health <= 0:
            self.enemies.remove(target)
            self.kills += 1
            reward = 100 + (self.wave - 1) * 15
            self.score += reward
            self._drop_pickup(target.x, target.y)
            if not self.enemies:
                self.between_waves = True
                self.wave_delay = 2.6
                bonus = self.wave * 100
                self.score += bonus
                self.player.reserve += 8
                self.set_message(
                    f"Sector clear! +{bonus} · +8 reserve · next wave in 3", 2.5
                )
            else:
                self.set_message(f"Hostile neutralized +{reward}", 1.0)
        return True

    def _drop_pickup(self, x: float, y: float) -> None:
        if self.rng.random() > 0.34:
            return
        kind = "med" if self.player.health < 65 and self.rng.random() < 0.55 else "ammo"
        self.pickups.append(Pickup(x, y, kind))

    def _flow_field(self) -> dict[tuple[int, int], int]:
        """Breadth-first distances to the player, used for pursuit around walls."""
        start = (int(self.player.x), int(self.player.y))
        distances = {start: 0}
        queue = deque([start])
        while queue:
            x, y = queue.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                cell = (x + dx, y + dy)
                if (
                    cell not in distances
                    and 0 <= cell[0] < MAP_WIDTH
                    and 0 <= cell[1] < MAP_HEIGHT
                    and MAP_GRID[cell[1]][cell[0]] != "#"
                ):
                    distances[cell] = distances[(x, y)] + 1
                    queue.append(cell)
        return distances

    def _path_direction(self, enemy: Enemy, flow: dict[tuple[int, int], int]) -> tuple[float, float]:
        cell = (int(enemy.x), int(enemy.y))
        current = flow.get(cell)
        if current is None:
            return 0.0, 0.0
        choices = []
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            neighbor = (cell[0] + dx, cell[1] + dy)
            if flow.get(neighbor, current + 1) < current:
                choices.append(neighbor)
        if not choices:
            return 0.0, 0.0
        target = self.rng.choice(choices)
        dx, dy = target[0] + 0.5 - enemy.x, target[1] + 0.5 - enemy.y
        length = math.hypot(dx, dy)
        return (dx / length, dy / length) if length else (0.0, 0.0)

    def _move_enemy(self, enemy: Enemy, dx: float, dy: float, dt: float) -> None:
        if not dx and not dy:
            return
        step = enemy.speed * dt
        next_x, next_y = enemy.x + dx * step, enemy.y + dy * step
        if can_occupy(next_x, enemy.y, ENEMY_RADIUS) and math.hypot(
            next_x - self.player.x, enemy.y - self.player.y
        ) > 0.48:
            enemy.x = next_x
        if can_occupy(enemy.x, next_y, ENEMY_RADIUS) and math.hypot(
            enemy.x - self.player.x, next_y - self.player.y
        ) > 0.48:
            enemy.y = next_y

    def _enemy_attack(self, enemy: Enemy, distance: float) -> None:
        enemy.cooldown = self.rng.uniform(0.85, 1.35)
        enemy.attack_flash = 0.14
        hit_chance = max(0.25, 0.82 - distance * 0.065)
        if self.rng.random() >= hit_chance:
            return
        self.player.health = max(0, self.player.health - enemy.damage)
        self.damage_flash = 0.22
        if self.player.health <= 0:
            self.game_over = True
            self.set_message("SIGNAL LOST", 10.0)
        else:
            self.set_message(f"Taking fire! Armor integrity {self.player.health}%", 0.8)

    def _update_enemies(self, dt: float) -> None:
        flow = self._flow_field()
        for enemy in list(self.enemies):
            enemy.hit_flash = max(0.0, enemy.hit_flash - dt)
            enemy.attack_flash = max(0.0, enemy.attack_flash - dt)
            enemy.cooldown = max(0.0, enemy.cooldown - dt)
            dx, dy = self.player.x - enemy.x, self.player.y - enemy.y
            distance = math.hypot(dx, dy)
            visible = has_line_of_sight(enemy.x, enemy.y, self.player.x, self.player.y)

            if visible:
                direction_x, direction_y = (dx / distance, dy / distance) if distance else (0, 0)
            else:
                direction_x, direction_y = self._path_direction(enemy, flow)
            if not visible or distance > 1.35:
                self._move_enemy(enemy, direction_x, direction_y, dt)

            if visible and distance <= 8.5 and enemy.cooldown <= 0:
                self._enemy_attack(enemy, distance)
                if self.game_over:
                    break

    def _collect_pickups(self) -> None:
        remaining = []
        for pickup in self.pickups:
            if math.hypot(pickup.x - self.player.x, pickup.y - self.player.y) >= 0.58:
                remaining.append(pickup)
            elif pickup.kind == "med" and self.player.health < 100:
                self.player.health = min(100, self.player.health + 30)
                self.set_message("Medkit acquired +30 armor", 1.2)
            elif pickup.kind == "ammo":
                self.player.reserve += 18
                self.set_message("Ammunition acquired +18", 1.2)
            else:
                remaining.append(pickup)
        self.pickups = remaining

    def update(self, dt: float) -> None:
        if self.game_over or dt <= 0:
            return
        self.elapsed += dt
        self.shot_cooldown = max(0.0, self.shot_cooldown - dt)
        self.muzzle_flash = max(0.0, self.muzzle_flash - dt)
        self.damage_flash = max(0.0, self.damage_flash - dt)
        self.message_time = max(0.0, self.message_time - dt)

        if self.reloading > 0:
            self.reloading = max(0.0, self.reloading - dt)
            if self.reloading == 0:
                self._finish_reload()

        if self.between_waves:
            self.wave_delay -= dt
            if self.wave_delay <= 0:
                self.spawn_wave()

        self._update_enemies(dt)
        self._collect_pickups()


# ---------------------------------------------------------------------------
# Curses renderer.
# ---------------------------------------------------------------------------

COLORS_ON = False
WALL_COLOR = 1
ENEMY_COLOR = 2
PICKUP_COLOR = 3
HUD_COLOR = 4
DANGER_COLOR = 5
WEAPON_COLOR = 6
MAP_COLOR = 7

ENEMY_SPRITE = (
    "  ,-.  ",
    " /o o\\ ",
    " | ^ | ",
    " \\_-_/ ",
    " /|_|\\ ",
    "/ | | \\",
    "  | |  ",
    " /   \\ ",
    "/_/ \\_\\",
)
MED_SPRITE = (" + ", "+++", " + ")
AMMO_SPRITE = ("___", "|=|", "|_|")
WEAPON_SPRITE = (
    "       ||       ",
    "    ___||___    ",
    "   /   ||   \\   ",
    "  /____||____\\  ",
    "      /  \\      ",
    "     /____\\     ",
)


def cpair(number: int) -> int:
    return curses.color_pair(number) if COLORS_ON else 0


def init_colors() -> None:
    global COLORS_ON
    if not curses.has_colors():
        return
    try:
        curses.start_color()
        try:
            curses.use_default_colors()
            background = -1
        except curses.error:
            background = curses.COLOR_BLACK
        for number, foreground in (
            (WALL_COLOR, curses.COLOR_CYAN),
            (ENEMY_COLOR, curses.COLOR_RED),
            (PICKUP_COLOR, curses.COLOR_GREEN),
            (HUD_COLOR, curses.COLOR_YELLOW),
            (DANGER_COLOR, curses.COLOR_RED),
            (WEAPON_COLOR, curses.COLOR_WHITE),
            (MAP_COLOR, curses.COLOR_CYAN),
        ):
            curses.init_pair(number, foreground, background)
        COLORS_ON = True
    except curses.error:
        COLORS_ON = False


class TerminalRenderer:
    def __init__(self, screen):
        self.screen = screen
        self.show_map = True

    @staticmethod
    def _put(cells, x: int, y: int, char: str, attr: int = 0) -> None:
        if 0 <= y < len(cells) and 0 <= x < len(cells[0]):
            cells[y][x] = (char, attr)

    def _text(self, cells, x: int, y: int, text: str, attr: int = 0) -> None:
        for offset, char in enumerate(text):
            self._put(cells, x + offset, y, char, attr)

    def _stamp(self, cells, left: int, top: int, pattern, attr: int) -> None:
        for row, line in enumerate(pattern):
            for column, char in enumerate(line):
                if char != " ":
                    self._put(cells, left + column, top + row, char, attr)

    def _draw_sprite(
        self,
        cells,
        depths,
        game: Game,
        obj,
        kind: str,
        view_height: int,
        horizon: int,
    ) -> None:
        width = len(cells[0])
        dx, dy = obj.x - game.player.x, obj.y - game.player.y
        distance = math.hypot(dx, dy)
        relative = wrap_angle(math.atan2(dy, dx) - game.player.angle)
        depth = distance * math.cos(relative)
        if depth <= 0.12 or abs(relative) > FOV * 0.72:
            return

        center_x = int((0.5 + math.tan(relative) / (2 * TAN_HALF_FOV)) * (width - 1))
        wall_size = view_height / depth
        if kind == "enemy":
            sprite_height = max(1, int(wall_size * 0.86))
            sprite_width = max(1, int(sprite_height * 0.68))
            pattern = ENEMY_SPRITE
        else:
            sprite_height = max(1, int(wall_size * 0.30))
            sprite_width = max(1, int(sprite_height * 1.15))
            pattern = MED_SPRITE if obj.kind == "med" else AMMO_SPRITE
        bottom = int(horizon + wall_size * 0.5)
        top = bottom - sprite_height
        left = center_x - sprite_width // 2

        if kind == "enemy":
            attr = cpair(ENEMY_COLOR) | curses.A_BOLD
            if obj.hit_flash > 0:
                attr = cpair(WEAPON_COLOR) | curses.A_REVERSE
            elif obj.attack_flash > 0:
                attr = cpair(HUD_COLOR) | curses.A_BOLD
        else:
            attr = cpair(PICKUP_COLOR) | curses.A_BOLD

        for screen_x in range(max(0, left), min(width, left + sprite_width)):
            if depth > depths[screen_x] + 0.10:
                continue
            source_x = min(
                len(pattern[0]) - 1,
                int((screen_x - left) / sprite_width * len(pattern[0])),
            )
            for screen_y in range(max(0, top), min(view_height, top + sprite_height)):
                source_y = min(
                    len(pattern) - 1,
                    int((screen_y - top) / sprite_height * len(pattern)),
                )
                char = pattern[source_y][source_x]
                if sprite_height <= 2 and kind == "enemy":
                    char = "@"
                elif sprite_height == 1 and kind != "enemy":
                    char = "+" if obj.kind == "med" else "="
                if char != " ":
                    self._put(cells, screen_x, screen_y, char, attr)

    def _draw_minimap(self, cells, game: Game) -> None:
        height, width = len(cells), len(cells[0])
        radius_x, radius_y = 7, 4
        map_width, map_height = radius_x * 2 + 1, radius_y * 2 + 1
        left = width - map_width - 3
        top = 1
        if left < 1 or top + map_height + 2 >= height:
            return
        border = "+" + "-" * map_width + "+"
        self._text(cells, left - 1, top - 1, border, cpair(MAP_COLOR))
        for row in range(map_height):
            map_y = int(game.player.y) + row - radius_y
            self._put(cells, left - 1, top + row, "|", cpair(MAP_COLOR))
            self._put(cells, left + map_width, top + row, "|", cpair(MAP_COLOR))
            for column in range(map_width):
                map_x = int(game.player.x) + column - radius_x
                char = " "
                attr = cpair(MAP_COLOR) | curses.A_DIM
                if 0 <= map_x < MAP_WIDTH and 0 <= map_y < MAP_HEIGHT:
                    if MAP_GRID[map_y][map_x] == "#":
                        char = "#"
                    else:
                        char = "."
                self._put(cells, left + column, top + row, char, attr)
        self._text(cells, left - 1, top + map_height, border, cpair(MAP_COLOR))

        for enemy in game.enemies:
            x = left + radius_x + int(enemy.x) - int(game.player.x)
            y = top + radius_y + int(enemy.y) - int(game.player.y)
            if left <= x < left + map_width and top <= y < top + map_height:
                self._put(cells, x, y, "E", cpair(ENEMY_COLOR) | curses.A_BOLD)
        for pickup in game.pickups:
            x = left + radius_x + int(pickup.x) - int(game.player.x)
            y = top + radius_y + int(pickup.y) - int(game.player.y)
            if left <= x < left + map_width and top <= y < top + map_height:
                char = "+" if pickup.kind == "med" else "="
                self._put(cells, x, y, char, cpair(PICKUP_COLOR) | curses.A_BOLD)
        self._put(
            cells,
            left + radius_x,
            top + radius_y,
            "@",
            cpair(HUD_COLOR) | curses.A_BOLD,
        )

    def _emit(self, cells) -> None:
        for y, row in enumerate(cells):
            start = 0
            while start < len(row):
                attr = row[start][1]
                end = start + 1
                while end < len(row) and row[end][1] == attr:
                    end += 1
                text = "".join(char for char, _ in row[start:end])
                try:
                    self.screen.addstr(y, start, text, attr)
                except curses.error:
                    pass
                start = end

    def render(self, game: Game, highscore: int, paused: bool = False) -> bool:
        self.screen.erase()
        height, width = self.screen.getmaxyx()
        if width < 60 or height < 20:
            lines = (
                "SECTOR ZERO",
                "Terminal too small.",
                f"Need at least 60x20; current size is {width}x{height}.",
                "Resize the terminal, or press Q to quit.",
            )
            for index, line in enumerate(lines):
                try:
                    self.screen.addstr(1 + index, 1, line[: max(0, width - 2)])
                except curses.error:
                    pass
            self.screen.refresh()
            return False

        view_height = height - 4
        horizon = view_height // 2
        cells = [[(" ", 0) for _ in range(width)] for _ in range(height)]
        depths = [MAX_DEPTH] * width
        wall_shades = "#%O+=-."
        player = game.player

        for x in range(width):
            camera = 2 * x / max(1, width - 1) - 1
            ray_angle = player.angle + math.atan(camera * TAN_HALF_FOV)
            hit = cast_ray(player.x, player.y, ray_angle)
            corrected = max(0.025, hit.distance * math.cos(ray_angle - player.angle))
            depths[x] = corrected
            wall_height = min(view_height * 4, int(view_height / corrected))
            top = horizon - wall_height // 2
            bottom = horizon + wall_height // 2
            shade = wall_shades[min(len(wall_shades) - 1, int(corrected / 1.65))]
            wall_attr = cpair(WALL_COLOR)
            if corrected < 2.0:
                wall_attr |= curses.A_BOLD
            elif corrected > 5.5 or hit.side:
                wall_attr |= curses.A_DIM

            for y in range(view_height):
                if top <= y <= bottom:
                    self._put(cells, x, y, shade, wall_attr)
                elif y > horizon:
                    strength = (y - horizon) / max(1, view_height - horizon)
                    if strength > 0.72 and (x + y * 2) % 5 == 0:
                        self._put(cells, x, y, ":", curses.A_DIM)
                    elif strength > 0.40 and (x + y) % 7 == 0:
                        self._put(cells, x, y, ".", curses.A_DIM)

        objects = [(enemy, "enemy") for enemy in game.enemies]
        objects.extend((pickup, "pickup") for pickup in game.pickups)
        objects.sort(
            key=lambda item: math.hypot(
                item[0].x - player.x, item[0].y - player.y
            ),
            reverse=True,
        )
        for obj, kind in objects:
            self._draw_sprite(cells, depths, game, obj, kind, view_height, horizon)

        crosshair_attr = cpair(HUD_COLOR) | curses.A_BOLD
        self._put(cells, width // 2, horizon, "+", crosshair_attr)
        self._put(cells, width // 2 - 2, horizon, "-", crosshair_attr | curses.A_DIM)
        self._put(cells, width // 2 + 2, horizon, "-", crosshair_attr | curses.A_DIM)

        weapon_top = view_height - len(WEAPON_SPRITE) + (2 if game.reloading else 0)
        self._stamp(
            cells,
            width // 2 - len(WEAPON_SPRITE[0]) // 2,
            weapon_top,
            WEAPON_SPRITE,
            cpair(WEAPON_COLOR) | curses.A_BOLD,
        )
        if game.muzzle_flash:
            flash = "\\*/*" if int(game.elapsed * 60) % 2 else "*+***"
            self._text(cells, width // 2 - 2, weapon_top - 1, flash, cpair(HUD_COLOR) | curses.A_BOLD)

        if game.damage_flash:
            warning = "!!! TAKING FIRE !!!"
            self._text(
                cells,
                (width - len(warning)) // 2,
                1,
                warning,
                cpair(DANGER_COLOR) | curses.A_BOLD | curses.A_REVERSE,
            )
        if self.show_map:
            self._draw_minimap(cells, game)

        hp = max(0, player.health)
        hp_blocks = round(hp / 10)
        hp_bar = "|" * hp_blocks + "." * (10 - hp_blocks)
        status = (
            f" ARMOR [{hp_bar}] {hp:3d}%   AMMO {player.ammo:02d}/{player.reserve:02d}"
            f"   WAVE {game.wave:02d}   SCORE {game.score:06d} "
        )
        detail = (
            f" HOSTILES {len(game.enemies):02d}   KILLS {game.kills:03d}"
            f"   ACCURACY {game.accuracy:02d}%   BEST {max(highscore, game.score):06d} "
        )
        if game.reloading:
            progress = 1 - game.reloading / RELOAD_TIME
            filled = round(progress * 20)
            message = "RELOADING [" + "=" * filled + "-" * (20 - filled) + "]"
        elif game.message_time > 0:
            message = game.message
        else:
            message = "Clear the sector. Stay mobile."
        controls = " WASD move  arrows turn  SPACE fire  R reload  M map  P pause  Q quit "

        self._text(cells, 0, view_height, "=" * width, cpair(WALL_COLOR) | curses.A_DIM)
        self._text(cells, 0, view_height + 1, status[:width], cpair(HUD_COLOR) | curses.A_BOLD)
        self._text(cells, 0, view_height + 2, detail[:width], curses.A_DIM)
        message_x = max(0, (width - len(message)) // 2)
        message_attr = cpair(DANGER_COLOR) | curses.A_BOLD if game.damage_flash else curses.A_BOLD
        self._text(cells, message_x, view_height - 1, message[:width], message_attr)
        self._text(cells, 0, height - 1, controls[:width], curses.A_DIM)

        if paused:
            text = " PAUSED — press P to resume "
            self._text(
                cells,
                max(0, (width - len(text)) // 2),
                max(0, horizon - 1),
                text,
                curses.A_REVERSE | curses.A_BOLD,
            )

        self._emit(cells)
        self.screen.refresh()
        return True


# ---------------------------------------------------------------------------
# Screens and input loop.
# ---------------------------------------------------------------------------


def load_highscore() -> int:
    try:
        with open(HIGHSCORE_FILE, "r", encoding="utf-8") as handle:
            return max(0, int(handle.read().strip() or 0))
    except (OSError, ValueError):
        return 0


def save_highscore(score: int) -> None:
    try:
        with open(HIGHSCORE_FILE, "w", encoding="utf-8") as handle:
            handle.write(str(score))
    except OSError:
        pass


def _center_lines(screen, lines, start_y: int | None = None) -> None:
    screen.erase()
    height, width = screen.getmaxyx()
    if start_y is None:
        start_y = max(0, (height - len(lines)) // 2)
    for index, entry in enumerate(lines):
        text, attr = entry if isinstance(entry, tuple) else (entry, 0)
        try:
            screen.addstr(
                start_y + index,
                max(0, (width - len(text)) // 2),
                text[: max(0, width - 1)],
                attr,
            )
        except curses.error:
            pass
    screen.refresh()


def title_screen(screen) -> bool:
    screen.nodelay(False)
    while True:
        _center_lines(
            screen,
            [
                ("S E C T O R   Z E R O", curses.A_BOLD),
                ("A TERMINAL RAYCAST FPS", cpair(HUD_COLOR) | curses.A_BOLD),
                "",
                "The station is overrun. Survive the waves.",
                "",
                "W/S move    A/D strafe    LEFT/RIGHT turn",
                "SPACE fire  R reload      M minimap",
                "P pause     Q quit",
                "",
                ("Green + = medkit    Green = = ammunition", cpair(PICKUP_COLOR)),
                "",
                ("PRESS ENTER TO DEPLOY", curses.A_BOLD | curses.A_REVERSE),
                "Q to quit · best played at 80x24 or larger",
            ],
        )
        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return False
        if key in (curses.KEY_ENTER, 10, 13, ord(" ")):
            return True


def game_over_screen(screen, game: Game, highscore: int) -> bool:
    """Return True for restart, False for quit."""
    screen.nodelay(False)
    while True:
        _center_lines(
            screen,
            [
                ("S I G N A L   L O S T", cpair(DANGER_COLOR) | curses.A_BOLD),
                "",
                f"FINAL SCORE  {game.score:06d}",
                f"BEST SCORE   {highscore:06d}",
                f"WAVE         {game.wave}",
                f"KILLS        {game.kills}",
                f"ACCURACY     {game.accuracy}%",
                "",
                ("R — REDEPLOY", curses.A_BOLD),
                ("Q — ABANDON MISSION", curses.A_BOLD),
            ],
        )
        key = screen.getch()
        if key in (ord("r"), ord("R")):
            return True
        if key in (ord("q"), ord("Q")):
            return False


def run_round(screen, highscore: int) -> tuple[Game, bool]:
    """Run one life. Returns (game, quit_requested)."""
    game = Game()
    renderer = TerminalRenderer(screen)
    screen.keypad(True)
    screen.nodelay(True)
    paused = False
    held: dict[str, float] = {}
    last_time = time.monotonic()

    while True:
        frame_start = time.monotonic()
        dt = min(0.06, max(0.0, frame_start - last_time))
        last_time = frame_start
        quit_requested = False

        while True:
            key = screen.getch()
            if key == -1:
                break
            if key in (ord("q"), ord("Q")):
                quit_requested = True
            elif key in (ord("p"), ord("P")):
                paused = not paused
                held.clear()
            elif key in (ord("m"), ord("M")):
                renderer.show_map = not renderer.show_map
            elif key == curses.KEY_RESIZE:
                screen.clear()
            elif not paused and key in (ord("r"), ord("R")):
                game.begin_reload()
            elif not paused and key == ord(" "):
                game.shoot()
            elif not paused:
                action = {
                    ord("w"): "forward",
                    ord("W"): "forward",
                    curses.KEY_UP: "forward",
                    ord("s"): "backward",
                    ord("S"): "backward",
                    curses.KEY_DOWN: "backward",
                    ord("a"): "left",
                    ord("A"): "left",
                    ord("d"): "right",
                    ord("D"): "right",
                    curses.KEY_LEFT: "turn_left",
                    curses.KEY_RIGHT: "turn_right",
                }.get(key)
                if action:
                    held[action] = frame_start + 0.14

        size_ok = renderer.render(game, highscore, paused)
        if quit_requested:
            return game, True
        if game.game_over:
            return game, False

        if not paused and size_ok:
            active = lambda action: held.get(action, 0.0) > frame_start
            turn = int(active("turn_right")) - int(active("turn_left"))
            forward = int(active("forward")) - int(active("backward"))
            strafe = int(active("right")) - int(active("left"))
            game.rotate(turn * TURN_SPEED * dt)
            game.move(forward, strafe, dt)
            game.update(dt)

        remaining = 1 / 30 - (time.monotonic() - frame_start)
        if remaining > 0:
            time.sleep(remaining)


def main(screen) -> None:
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    screen.keypad(True)
    init_colors()
    highscore = load_highscore()
    if not title_screen(screen):
        return

    while True:
        game, quit_requested = run_round(screen, highscore)
        if game.score > highscore:
            highscore = game.score
            save_highscore(highscore)
        if quit_requested or not game_over_screen(screen, game, highscore):
            return


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
    except curses.error:
        print("SECTOR ZERO needs an interactive terminal. Run: python3 fps.py")
