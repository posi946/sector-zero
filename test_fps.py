import math
import unittest
from unittest.mock import patch

import fps


class MapAndRaycastTests(unittest.TestCase):
    def test_map_is_rectangular_and_spawn_points_are_open(self):
        self.assertTrue(all(len(row) == fps.MAP_WIDTH for row in fps.MAP_GRID))
        self.assertTrue(fps.can_occupy(*fps.PLAYER_START[:2]))
        for x, y in fps.SPAWN_POINTS:
            with self.subTest(point=(x, y)):
                self.assertTrue(fps.can_occupy(x, y, fps.ENEMY_RADIUS))

    def test_ray_hits_eastern_boundary(self):
        hit = fps.cast_ray(1.5, 1.5, 0)
        self.assertAlmostEqual(hit.distance, 21.5)
        self.assertEqual((hit.cell_x, hit.cell_y), (23, 1))
        self.assertEqual(hit.side, 0)

    def test_diagonal_ray_returns_a_finite_wall_hit(self):
        hit = fps.cast_ray(1.5, 1.5, math.pi / 4)
        self.assertGreater(hit.distance, 0)
        self.assertLess(hit.distance, fps.MAX_DEPTH)
        self.assertEqual(fps.MAP_GRID[hit.cell_y][hit.cell_x], "#")

    def test_walls_block_line_of_sight(self):
        self.assertFalse(fps.has_line_of_sight(1.5, 2.5, 8.5, 2.5))
        self.assertTrue(fps.has_line_of_sight(1.5, 1.5, 5.5, 1.5))


class MovementTests(unittest.TestCase):
    def setUp(self):
        self.game = fps.Game(seed=1)

    def test_player_cannot_move_through_wall(self):
        self.game.player.angle = -math.pi / 2
        original = (self.game.player.x, self.game.player.y)
        self.game.move(forward=1, strafe=0, dt=1)
        self.assertAlmostEqual(self.game.player.x, original[0])
        self.assertAlmostEqual(self.game.player.y, original[1])
        self.assertTrue(fps.can_occupy(self.game.player.x, self.game.player.y))

    def test_strafe_is_relative_to_view_direction(self):
        start_y = self.game.player.y
        self.game.player.angle = 0
        self.game.move(forward=0, strafe=1, dt=0.1)
        self.assertGreater(self.game.player.y, start_y)
        self.assertAlmostEqual(self.game.player.x, 1.5)

    def test_diagonal_input_is_normalized(self):
        self.game.player.x = 10.5
        self.game.player.y = 1.5
        self.game.player.angle = 0
        start_x = self.game.player.x
        self.game.move(forward=1, strafe=1, dt=0.1)
        moved_x = self.game.player.x - start_x
        self.assertAlmostEqual(moved_x, fps.PLAYER_SPEED * 0.1 / math.sqrt(2))


class CombatTests(unittest.TestCase):
    def setUp(self):
        self.game = fps.Game(seed=2)
        self.game.enemies = []
        self.game.between_waves = True
        self.game.wave_delay = 999

    def test_shot_kills_target_and_awards_score(self):
        enemy = fps.Enemy(3.5, 1.5, health=40)
        self.game.enemies = [enemy]
        fired = self.game.shoot()
        self.assertTrue(fired)
        self.assertEqual(self.game.player.ammo, fps.MAGAZINE_SIZE - 1)
        self.assertEqual(self.game.shots, 1)
        self.assertEqual(self.game.hits, 1)
        self.assertEqual(self.game.kills, 1)
        self.assertNotIn(enemy, self.game.enemies)
        self.assertGreater(self.game.score, 0)

    def test_wall_protects_target_from_hitscan(self):
        self.game.player.x, self.game.player.y, self.game.player.angle = 1.5, 2.5, 0
        enemy = fps.Enemy(8.5, 2.5, health=80)
        self.game.enemies = [enemy]
        self.assertTrue(self.game.shoot())
        self.assertEqual(enemy.health, 80)
        self.assertEqual(self.game.hits, 0)

    def test_nearest_visible_target_is_hit(self):
        near = fps.Enemy(3.5, 1.5, health=80)
        far = fps.Enemy(5.5, 1.5, health=80)
        self.game.enemies = [far, near]
        self.game.shoot()
        self.assertEqual(near.health, 40)
        self.assertEqual(far.health, 80)

    def test_fire_rate_limit(self):
        self.assertTrue(self.game.shoot())
        self.assertFalse(self.game.shoot())
        self.game.update(fps.SHOT_DELAY + 0.01)
        self.assertTrue(self.game.shoot())
        self.assertEqual(self.game.shots, 2)

    def test_reload_transfers_only_available_rounds(self):
        self.game.player.ammo = 2
        self.game.player.reserve = 9
        self.assertTrue(self.game.begin_reload())
        self.assertFalse(self.game.begin_reload())
        self.game.update(fps.RELOAD_TIME + 0.01)
        self.assertEqual(self.game.player.ammo, 11)
        self.assertEqual(self.game.player.reserve, 0)
        self.assertEqual(self.game.reloading, 0)

    def test_firing_empty_weapon_starts_reload(self):
        self.game.player.ammo = 0
        self.game.player.reserve = 5
        self.assertFalse(self.game.shoot())
        self.assertGreater(self.game.reloading, 0)
        self.assertEqual(self.game.shots, 0)

    def test_enemy_fire_can_end_game(self):
        self.game.player.health = 1
        enemy = fps.Enemy(2.5, 1.5, damage=7, cooldown=0)
        self.game.enemies = [enemy]
        with patch.object(self.game.rng, "random", return_value=0.0):
            self.game.update(0.01)
        self.assertEqual(self.game.player.health, 0)
        self.assertTrue(self.game.game_over)


class PickupAndWaveTests(unittest.TestCase):
    def setUp(self):
        self.game = fps.Game(seed=3)
        self.game.enemies = []
        self.game.between_waves = True
        self.game.wave_delay = 999

    def test_medkit_heals_without_exceeding_maximum(self):
        self.game.player.health = 85
        self.game.pickups = [fps.Pickup(self.game.player.x, self.game.player.y, "med")]
        self.game.update(0.01)
        self.assertEqual(self.game.player.health, 100)
        self.assertEqual(self.game.pickups, [])

    def test_full_health_leaves_medkit_in_world(self):
        self.game.pickups = [fps.Pickup(self.game.player.x, self.game.player.y, "med")]
        self.game.update(0.01)
        self.assertEqual(len(self.game.pickups), 1)

    def test_ammo_pickup_adds_reserve(self):
        reserve = self.game.player.reserve
        self.game.pickups = [fps.Pickup(self.game.player.x, self.game.player.y, "ammo")]
        self.game.update(0.01)
        self.assertEqual(self.game.player.reserve, reserve + 18)
        self.assertEqual(self.game.pickups, [])

    def test_next_wave_spawns_after_clear_delay(self):
        old_wave = self.game.wave
        self.game.wave_delay = 0.01
        self.game.update(0.02)
        self.assertEqual(self.game.wave, old_wave + 1)
        self.assertFalse(self.game.between_waves)
        self.assertEqual(len(self.game.enemies), min(2 + self.game.wave, len(fps.SPAWN_POINTS)))


class EasyModeTests(unittest.TestCase):
    def test_first_easy_wave_is_a_single_enemy(self):
        game = fps.Game(seed=5, difficulty=fps.EASY)
        self.assertEqual(game.wave, 1)
        self.assertEqual(len(game.enemies), 1)

    def test_easy_waves_grow_more_slowly(self):
        game = fps.Game(seed=6, difficulty=fps.EASY)
        game.enemies = []
        game.wave = 4
        game.spawn_wave()  # wave becomes 5 -> min(1 + 5 // 2, 9) = 3
        self.assertEqual(len(game.enemies), 3)

    def test_easy_auto_reloads_when_magazine_empty(self):
        game = fps.Game(seed=5, difficulty=fps.EASY)
        game.enemies = []
        game.between_waves = True
        game.wave_delay = 999
        game.player.ammo = 0
        game.player.reserve = 12
        game.update(0.01)
        self.assertGreater(game.reloading, 0)
        game.update(fps.RELOAD_TIME + 0.01)
        self.assertEqual(game.player.ammo, fps.MAGAZINE_SIZE)
        self.assertEqual(game.player.reserve, 0)

    def test_normal_does_not_auto_reload(self):
        game = fps.Game(seed=5)
        game.enemies = []
        game.between_waves = True
        game.wave_delay = 999
        game.player.ammo = 0
        game.player.reserve = 12
        game.update(0.01)
        self.assertEqual(game.reloading, 0)

    def test_aim_assist_hits_slightly_off_center_enemy(self):
        distance, offset = 6.0, 0.08
        game = fps.Game(seed=7, difficulty=fps.EASY)
        game.enemies = []
        game.between_waves = True
        game.wave_delay = 999
        game.player.x, game.player.y, game.player.angle = 1.5, 1.5, 0.0
        enemy = fps.Enemy(
            1.5 + distance * math.cos(offset),
            1.5 + distance * math.sin(offset),
            health=200,
        )
        game.enemies = [enemy]
        self.assertTrue(game.shoot())
        self.assertEqual(game.hits, 1)

        normal = fps.Game(seed=7)
        normal.enemies = []
        normal.between_waves = True
        normal.wave_delay = 999
        normal.player.x, normal.player.y, normal.player.angle = 1.5, 1.5, 0.0
        target = fps.Enemy(enemy.x, enemy.y, health=200)
        normal.enemies = [target]
        normal.shoot()
        self.assertEqual(normal.hits, 0)

    def test_aim_target_reports_lockable_enemy(self):
        game = fps.Game(seed=8, difficulty=fps.EASY)
        game.enemies = []
        game.between_waves = True
        game.wave_delay = 999
        enemy = fps.Enemy(3.5, 1.5, health=80)
        game.enemies = [enemy]
        self.assertIs(game.aim_target(), enemy)


class RendererTests(unittest.TestCase):
    def test_minimap_enemy_uses_player_centered_coordinates(self):
        game = fps.Game(seed=4)
        game.enemies = [fps.Enemy(game.player.x + 1, game.player.y)]
        cells = [[(" ", 0) for _ in range(40)] for _ in range(20)]
        fps.TerminalRenderer(None)._draw_minimap(cells, game)
        positions = {
            char: (x, y)
            for y, row in enumerate(cells)
            for x, (char, _) in enumerate(row)
            if char in ("@", "E")
        }
        self.assertIn("@", positions)
        self.assertIn("E", positions)
        self.assertEqual(positions["E"], (positions["@"][0] + 1, positions["@"][1]))


if __name__ == "__main__":
    unittest.main()
