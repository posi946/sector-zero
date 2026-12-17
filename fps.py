#!/usr/bin/env python3
"""SECTOR ZERO — a wave-survival FPS played entirely in the terminal.

Run with:
    python3 fps.py            choose EASY or NORMAL at the title screen
    python3 fps.py easy       start directly on EASY

Controls:
    W / S or Up / Down    move forward / backward
    A / D                 strafe left / right
    Left / Right          turn
    Space                 fire
    R                     reload (EASY reloads for you)
    H                     help screen
    M                     toggle the minimap
    P                     pause / resume
    Q                     quit

EASY mode: fewer, slower enemies, aim assist, and auto-reload.

Only the Python standard library is required. For the best experience, use a
terminal of at least 80x24 characters.
"""

from __future__ import annotations

import curses
import math
import os
import random
import sys
import time
from collections import deque
from collections.abc import Callable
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


@dataclass(frozen=True)
class Difficulty:
    """Tuning knobs for one difficulty level. NORMAL keeps the original numbers."""

    key: str
    label: str
    wave_count: Callable[[int], int]
    enemy_health: Callable[[int], int]
    enemy_speed: Callable[[int], float]
    enemy_damage: Callable[[int], int]
    enemy_spawn_cooldown: tuple[float, float]
    shot_damage: int
    aim_radius: float
    aim_min_angle: float
    attack_range: float
    attack_cooldown: tuple[float, float]
    hit_chance: Callable[[float], float]
    drop_chance: float
    auto_reload: bool
    wave_message: str
    first_kill_message: str
    idle_message: str


NORMAL = Difficulty(
    key="normal",
    label="NORMAL",
    wave_count=lambda wave: min(2 + wave, len(SPAWN_POINTS)),
    enemy_health=lambda wave: 55 + min(45, (wave - 1) * 5),
    enemy_speed=lambda wave: min(1.65, 0.90 + wave * 0.08),
    enemy_damage=lambda wave: min(13, 6 + wave),
    enemy_spawn_cooldown=(0.7, 1.5),
    shot_damage=40,
    aim_radius=0.34,
    aim_min_angle=0.025,
    attack_range=8.5,
    attack_cooldown=(0.85, 1.35),
    hit_chance=lambda distance: max(0.25, 0.82 - distance * 0.065),
    drop_chance=0.34,
    auto_reload=False,
    wave_message="WAVE {wave} — {count} hostiles inbound",
    first_kill_message="Hostile neutralized +{reward}",
    idle_message="Clear the sector. Stay mobile.",
)

EASY = Difficulty(
    key="easy",
    label="EASY",
    wave_count=lambda wave: min(1 + wave // 2, len(SPAWN_POINTS)),
    enemy_health=lambda wave: 50 + min(50, (wave - 1) * 6),
    enemy_speed=lambda wave: min(1.0, 0.50 + wave * 0.06),
    enemy_damage=lambda wave: min(8, 3 + wave // 2),
    enemy_spawn_cooldown=(1.2, 2.0),
    shot_damage=45,
    aim_radius=0.60,
    aim_min_angle=0.07,
    attack_range=6.5,
    attack_cooldown=(1.3, 2.0),
    hit_chance=lambda distance: max(0.12, 0.50 - distance * 0.045),
    drop_chance=0.55,
    auto_reload=True,
    wave_message="WAVE {wave} — {count} enemies incoming!",
    first_kill_message="Enemy down! +{reward}",
    idle_message="Find the red enemies. The + in the middle is your aim.",
)

DIFFICULTIES = {"easy": EASY, "normal": NORMAL}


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

    def __init__(self, seed: int | None = None, difficulty: Difficulty = NORMAL):
        self.rng = random.Random(seed)
        self.difficulty = difficulty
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
        difficulty = self.difficulty
        count = min(difficulty.wave_count(self.wave), len(SPAWN_POINTS))
        candidates = [
            point
            for point in SPAWN_POINTS
            if math.hypot(point[0] - self.player.x, point[1] - self.player.y) > 5.0
        ]
        self.rng.shuffle(candidates)
        while len(candidates) < count:
            candidates.append(self.rng.choice(SPAWN_POINTS))

        health = difficulty.enemy_health(self.wave)
        speed = difficulty.enemy_speed(self.wave)
        damage = difficulty.enemy_damage(self.wave)
        for x, y in candidates[:count]:
            self.enemies.append(
                Enemy(
                    x,
                    y,
                    health=health,
                    speed=speed,
                    damage=damage,
                    cooldown=self.rng.uniform(*difficulty.enemy_spawn_cooldown),
                )
            )
        noun = "enemy" if count == 1 else "enemies"
        if self.wave == 1 and difficulty.auto_reload:
            self.set_message(
                f"WAVE 1 — {count} {noun}! Turn with LEFT/RIGHT, aim the + at it, "
                "press SPACE",
                4.0,
            )
        else:
            self.set_message(
                difficulty.wave_message.format(wave=self.wave, count=count), 2.4
            )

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

        target = self._find_target()
        if target is None:
            return True

        self.hits += 1
        target.health -= self.difficulty.shot_damage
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
                message = (
                    self.difficulty.first_kill_message.format(reward=reward)
                    if self.kills == 1
                    else f"Hostile neutralized +{reward}"
                )
                self.set_message(message, 1.2)
        return True

    def _find_target(self) -> Enemy | None:
        """Nearest enemy inside the aim cone with a clear shot."""
        difficulty = self.difficulty
        target: Enemy | None = None
        target_distance = float("inf")
        for enemy in self.enemies:
            dx, dy = enemy.x - self.player.x, enemy.y - self.player.y
            distance = math.hypot(dx, dy)
            relative = wrap_angle(math.atan2(dy, dx) - self.player.angle)
            tolerance = max(
                difficulty.aim_min_angle,
                math.atan2(difficulty.aim_radius, distance),
            )
            if (
                abs(relative) <= tolerance
                and distance < target_distance
                and has_line_of_sight(self.player.x, self.player.y, enemy.x, enemy.y)
            ):
                target = enemy
                target_distance = distance
        return target

    def aim_target(self) -> Enemy | None:
        """The enemy the next shot would hit — the renderer highlights it."""
        if self.game_over:
            return None
        return self._find_target()

    def _drop_pickup(self, x: float, y: float) -> None:
        if self.rng.random() > self.difficulty.drop_chance:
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
        difficulty = self.difficulty
        enemy.cooldown = self.rng.uniform(*difficulty.attack_cooldown)
        enemy.attack_flash = 0.14
        hit_chance = difficulty.hit_chance(distance)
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

            if visible and distance <= self.difficulty.attack_range and enemy.cooldown <= 0:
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
        elif (
            self.difficulty.auto_reload
            and self.player.ammo == 0
            and self.player.reserve > 0
        ):
            self.begin_reload()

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
        aimed=None,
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

        if kind == "enemy" and obj is aimed:
            marker_y = top - 1
            if 1 <= marker_y < view_height:
                self._put(
                    cells,
                    center_x,
                    marker_y,
                    "!",
                    cpair(DANGER_COLOR) | curses.A_BOLD | curses.A_REVERSE,
                )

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
        if width < 56 or height < 16:
            lines = (
                "SECTOR ZERO needs a bigger window.",
                f"Your terminal is {width}x{height}; the game needs at least 56x16.",
                "Terminal.app: press Cmd and - to shrink the text, or drag the",
                "window's corner to make it wider. The game then appears here.",
                "Press Q to quit.",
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
        aimed = game.aim_target()
        for obj, kind in objects:
            self._draw_sprite(
                cells, depths, game, obj, kind, view_height, horizon, aimed
            )

        # Edge arrows pointing at enemies outside the field of view.
        for enemy in game.enemies:
            dx, dy = enemy.x - player.x, enemy.y - player.y
            distance = math.hypot(dx, dy)
            relative = wrap_angle(math.atan2(dy, dx) - player.angle)
            if distance < 15.0 and abs(relative) > FOV * 0.55:
                arrow = ">" if relative > 0 else "<"
                edge_x = width - 2 if relative > 0 else 1
                self._put(
                    cells,
                    edge_x,
                    horizon,
                    arrow,
                    cpair(ENEMY_COLOR) | curses.A_BOLD | curses.A_REVERSE,
                )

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
            f"   H = HELP   MODE {game.difficulty.label} "
        )
        if game.reloading:
            progress = 1 - game.reloading / RELOAD_TIME
            filled = round(progress * 20)
            message = "RELOADING [" + "=" * filled + "-" * (20 - filled) + "]"
        elif game.message_time > 0:
            message = game.message
        else:
            message = game.difficulty.idle_message
        if width >= 74:
            controls = (
                " WASD/arrows move  SPACE fire  H help  M map  P pause  Q quit "
                if game.difficulty.auto_reload
                else " WASD/arrows move  SPACE fire  R reload  H help  M map  P pause  Q quit "
            )
        else:
            controls = " arrows move  SPACE fire  H help  Q quit "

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


def title_screen(screen, default: str = "easy") -> tuple[bool, Difficulty]:
    """Show the title. Returns (start_game, difficulty)."""
    selected = DIFFICULTIES.get(default, EASY)
    screen.nodelay(False)
    while True:
        _center_lines(
            screen,
            [
                ("S E C T O R   Z E R O", curses.A_BOLD),
                ("A TERMINAL SHOOTER — SIMPLE TO LEARN", cpair(HUD_COLOR) | curses.A_BOLD),
                "",
                "Red enemies walk toward you. Shoot them before they",
                "shoot you. Clear waves to score points.",
                "",
                "  Move:  W / S or Up / Down      Turn:  Left / Right arrows",
                "  Shoot: SPACE      Help: H at any time",
                "",
                ("CHOOSE A DIFFICULTY  (press 1 or 2)", curses.A_BOLD),
                (
                    f"{'>' if selected is EASY else ' '} [1] EASY    slower enemies,"
                    " aim assist, auto-reload",
                    curses.A_BOLD if selected is EASY else 0,
                ),
                (
                    f"{'>' if selected is NORMAL else ' '} [2] NORMAL  the original"
                    " challenge",
                    curses.A_BOLD if selected is NORMAL else 0,
                ),
                "",
                ("PRESS ENTER TO START", curses.A_BOLD | curses.A_REVERSE),
                "Q to quit · best played at 80x24 or larger",
            ],
        )
        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return False, selected
        if key in (ord("1"), ord("e"), ord("E")):
            selected = EASY
        elif key in (ord("2"), ord("n"), ord("N")):
            selected = NORMAL
        elif key in (
            curses.KEY_ENTER,
            10,
            13,
            ord(" "),
            ord("w"),
            ord("W"),
            ord("a"),
            ord("A"),
            ord("s"),
            ord("S"),
            curses.KEY_UP,
            curses.KEY_DOWN,
            curses.KEY_LEFT,
            curses.KEY_RIGHT,
        ):
            return True, selected


def help_screen(screen) -> str:
    """Full-screen how-to-play. Returns "resume" or "quit"."""
    screen.nodelay(False)
    while True:
        _center_lines(
            screen,
            [
                ("H O W   T O   P L A Y", curses.A_BOLD | curses.A_REVERSE),
                "",
                "You are inside a station. Red enemies walk toward you.",
                "Shoot them before they shoot you. Clear waves to score.",
                "",
                "THE VIEW",
                "  The yellow + in the middle is your aim.",
                "  A red ! above an enemy = your next shot will hit it.",
                "  Red < or > at a screen edge = enemy on that side.",
                "  Corner map: @ is you, E is an enemy.",
                "",
                "CONTROLS",
                "  W or Up = forward     S or Down = backward",
                "  A / D = strafe        Left / Right = turn",
                "  Space = shoot         R = reload (EASY does it for you)",
                "  M = map   P = pause   Q = quit",
                "",
                "PICKUPS",
                "  Green + = medkit (+30 armor)   Green = = ammo (+18)",
                "",
                ("Press H or ENTER to keep playing", curses.A_BOLD),
                "Q quits the game",
            ],
        )
        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return "quit"
        if key in (ord("h"), ord("H"), 27, curses.KEY_ENTER, 10, 13, ord(" ")):
            return "resume"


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
                f"MODE         {game.difficulty.label}",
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


def run_round(screen, highscore: int, difficulty: Difficulty) -> tuple[Game, bool]:
    """Run one life. Returns (game, quit_requested)."""
    game = Game(difficulty=difficulty)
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
            elif key in (ord("h"), ord("H"), ord("?")):
                if help_screen(screen) == "quit":
                    quit_requested = True
                held.clear()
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
    default_difficulty = "easy"
    for argument in sys.argv[1:]:
        if argument.lower() in ("easy", "1"):
            default_difficulty = "easy"
        elif argument.lower() in ("normal", "2"):
            default_difficulty = "normal"
    started, difficulty = title_screen(screen, default_difficulty)
    if not started:
        return

    while True:
        game, quit_requested = run_round(screen, highscore, difficulty)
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
