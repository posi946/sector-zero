#!/usr/bin/env python3
"""Snake — a classic terminal game.

Controls:
  Arrow keys / WASD  steer
  p                  pause / resume
  q                  quit
  r                  restart (after game over)

A high score is saved to a `.snake_highscore` file next to this script.
"""

from __future__ import annotations

import curses
import os
import random
import time
from collections import deque

HIGHSCORE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".snake_highscore")


# ---------------------------------------------------------------------------
# Pure game logic (no curses) — unit-testable on its own.
# ---------------------------------------------------------------------------

DIRS = {
    "up": (0, -1),
    "down": (0, 1),
    "left": (-1, 0),
    "right": (1, 0),
}
OPPOSITE = {"up": "down", "down": "up", "left": "right", "right": "left"}


class Game:
    """Board is width x height cells. Snake is a deque of (x, y) tuples,
    head first. Food is an (x, y) tuple or None."""

    def __init__(self, width: int = 30, height: int = 20, seed: int | None = None):
        self.width = width
        self.height = height
        self.rng = random.Random(seed)
        cx, cy = width // 2, height // 2
        self.snake = deque([(cx, cy), (cx - 1, cy), (cx - 2, cy)])
        self.direction = "right"
        self.pending_direction = "right"
        self.score = 0
        self.food = None
        self.alive = True
        self.place_food()

    # -- food ---------------------------------------------------------------

    def place_food(self) -> None:
        occupied = set(self.snake)
        free = [
            (x, y)
            for x in range(self.width)
            for y in range(self.height)
            if (x, y) not in occupied
        ]
        self.food = self.rng.choice(free) if free else None

    # -- input ----------------------------------------------------------------

    def steer(self, direction: str) -> None:
        """Queue a direction change, ignoring reversals into the snake's neck."""
        if direction in DIRS and direction != OPPOSITE[self.direction]:
            self.pending_direction = direction

    # -- simulation -----------------------------------------------------------

    def tick(self) -> None:
        """Advance the game by one step. Mutates state; sets alive=False on death."""
        self.direction = self.pending_direction
        dx, dy = DIRS[self.direction]
        head = self.snake[0]
        new_head = (head[0] + dx, head[1] + dy)

        # Wall collision.
        if not (0 <= new_head[0] < self.width and 0 <= new_head[1] < self.height):
            self.alive = False
            return

        # Self collision. When not eating, the tail cell is vacated this
        # tick, so moving into it is allowed (classic rule).
        will_eat = new_head == self.food
        body = set(self.snake)
        if not will_eat:
            body.discard(self.snake[-1])
        if new_head in body:
            self.alive = False
            return

        self.snake.appendleft(new_head)
        if new_head == self.food:
            self.score += 1
            self.place_food()
        else:
            self.snake.pop()


# ---------------------------------------------------------------------------
# Curses front-end
# ---------------------------------------------------------------------------

SNAKE_HEAD = "@"
SNAKE_BODY = "o"
FOOD_CH = "*"
WALL = "#"
COLORS_ON = False


def cpair(n: int) -> int:
    """Color-pair attribute, or 0 when colors are unavailable."""
    return curses.color_pair(n) if COLORS_ON else 0


def load_highscore() -> int:
    try:
        with open(HIGHSCORE_FILE, "r", encoding="utf-8") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def save_highscore(score: int) -> None:
    try:
        with open(HIGHSCORE_FILE, "w", encoding="utf-8") as f:
            f.write(str(score))
    except OSError:
        pass


def draw(screen, game: Game, highscore: int, paused: bool) -> None:
    screen.erase()
    h, w = game.height, game.width

    # Border.
    for x in range(w + 2):
        screen.addch(0, x, ord(WALL))
        screen.addch(h + 1, x, ord(WALL))
    for y in range(h + 2):
        screen.addch(y, 0, ord(WALL))
        screen.addch(y, w + 1, ord(WALL))

    # Title bar.
    title = f" SNAKE  score: {game.score}  best: {highscore} "
    screen.addstr(0, max(1, (w + 2 - len(title)) // 2), title, curses.A_BOLD)

    # Food.
    if game.food:
        screen.addch(game.food[1] + 1, game.food[0] + 1, ord(FOOD_CH), cpair(3) | curses.A_BOLD)

    # Snake.
    for i, (x, y) in enumerate(game.snake):
        ch = SNAKE_HEAD if i == 0 else SNAKE_BODY
        pair = 2 if i == 0 else 1
        attr = cpair(pair) | (curses.A_BOLD if i == 0 else 0)
        screen.addch(y + 1, x + 1, ord(ch), attr)

    # Footer hints.
    hint = "arrows/wasd: move   p: pause   q: quit"
    screen.addstr(h + 2, 1, hint)

    if paused:
        msg = " PAUSED — press p to resume "
        screen.addstr(h // 2, max(1, (w + 2 - len(msg)) // 2), msg, curses.A_REVERSE)

    screen.refresh()


def game_over_screen(screen, score: int, highscore: int) -> str | None:
    screen.nodelay(False)
    lines = [
        "  GAME OVER  ",
        f"  score: {score}",
        f"  best:  {highscore}",
        "  press r to restart, q to quit",
    ]
    h, w = screen.getmaxyx()
    start_y = max(0, h // 2 - len(lines) // 2)
    for i, line in enumerate(lines):
        try:
            screen.addstr(start_y + i, max(0, (w - len(line)) // 2), line, curses.A_BOLD)
        except curses.error:
            pass
    screen.refresh()
    while True:
        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return None
        if key in (ord("r"), ord("R")):
            return "restart"


def init_colors() -> None:
    global COLORS_ON
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_GREEN, -1)   # snake
        curses.init_pair(2, curses.COLOR_YELLOW, -1)  # snake head
        curses.init_pair(3, curses.COLOR_RED, -1)     # food
        COLORS_ON = True


KEYMAP = {
    curses.KEY_UP: "up",
    curses.KEY_DOWN: "down",
    curses.KEY_LEFT: "left",
    curses.KEY_RIGHT: "right",
    ord("w"): "up",
    ord("s"): "down",
    ord("a"): "left",
    ord("d"): "right",
    ord("W"): "up",
    ord("S"): "down",
    ord("A"): "left",
    ord("D"): "right",
}


def run_round(screen, highscore: int) -> tuple[bool, int, int]:
    """Play one round. Returns (quit_requested, score, new_highscore)."""
    h, w = screen.getmaxyx()
    board_w = max(10, min(40, w - 2))
    board_h = max(8, min(24, h - 3))

    game = Game(board_w, board_h)
    paused = False
    base_delay = 0.12

    while game.alive:
        draw(screen, game, max(highscore, game.score), paused)
        screen.nodelay(True)
        key = screen.getch()
        screen.nodelay(False)

        # Drain the input queue so controls feel responsive.
        while key != -1:
            if key in (ord("q"), ord("Q")):
                return True, game.score, highscore
            if key in (ord("p"), ord("P")):
                paused = not paused
            elif key in KEYMAP and not paused:
                game.steer(KEYMAP[key])
            if paused:
                break
            screen.nodelay(True)
            key = screen.getch()
            screen.nodelay(False)

        if paused:
            time.sleep(0.05)
            continue

        # Speed up slightly as the snake grows.
        delay = max(0.05, base_delay - game.score * 0.003)
        game.tick()
        time.sleep(delay)

    new_high = max(highscore, game.score)
    if game.score > highscore:
        save_highscore(game.score)
    return False, game.score, new_high


def main(stdscr) -> None:
    curses.curs_set(0)
    stdscr.keypad(True)
    init_colors()

    highscore = load_highscore()
    while True:
        stdscr.clear()
        h, w = stdscr.getmaxyx()
        title_lines = [
            "S N A K E",
            "",
            f"high score: {highscore}",
            "",
            "press any key to start...",
            "q quits",
        ]
        for i, line in enumerate(title_lines):
            stdscr.addstr(max(0, h // 2 - 3 + i), max(0, (w - len(line)) // 2), line, curses.A_BOLD)
        stdscr.refresh()
        stdscr.nodelay(False)
        key = stdscr.getch()
        if key in (ord("q"), ord("Q")):
            break

        quit_requested, score, highscore = run_round(stdscr, highscore)
        if quit_requested:
            break
        if game_over_screen(stdscr, score, highscore) != "restart":
            break


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
