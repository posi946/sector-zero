# SECTOR ZERO

A complete first-person shooter that runs in your terminal. `fps.py` uses a
Wolfenstein-style raycaster to draw 3D walls, billboard enemies, pickups, a
weapon, and a minimap using only text characters.

## Run

```bash
python3 fps.py
```

Python 3.10+ is recommended. No packages or setup are required on macOS or
Linux. On Windows, run it in WSL or another terminal with Python `curses`
support. Use a terminal at least **80 columns by 24 rows** for the best view;
60x20 is the minimum.

## Controls

| Key | Action |
| --- | --- |
| `W` / `S` or Up / Down | Move forward / backward |
| `A` / `D` | Strafe left / right |
| Left / Right | Turn |
| Space | Fire |
| `R` | Reload |
| `M` | Toggle minimap |
| `P` | Pause / resume |
| `Q` | Quit |

Hold movement keys to keep moving. Keyboard repeat speed is controlled by your
terminal/OS settings.

## Mission

Survive increasingly large and dangerous enemy waves. Enemies pursue through
corridors, fire when they have line of sight, and become tougher each wave.

- The pistol deals 40 damage and holds 12 rounds.
- Firing with an empty magazine starts a reload automatically.
- Eliminated enemies can drop green `+` medkits or `=` ammunition.
- Clearing a wave awards bonus points and eight reserve rounds.
- Your best score is saved beside the game in `.sector_zero_highscore`.

Aim with the center crosshair. Walls stop both your shots and enemy fire, so
use corners as cover and keep moving when several enemies are nearby.

## Tests

```bash
python3 -m unittest -v test_fps.py
```

The tests cover map integrity, DDA raycasting, collision, line of sight,
hitscan combat, fire rate, reloading, enemy damage, pickups, and wave spawning.
The simulation is independent of curses; `TerminalRenderer` and the input loop
are the only terminal-specific parts.
