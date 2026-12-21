import sys
import types
import unittest
from unittest.mock import Mock, patch

sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from pumpkin_api import simple as api
from wit.imports.pumpkin.plugin_v0_2 import common, player, text, world


class ObjectTests(unittest.IsolatedAsyncioTestCase):
    def test_context_server_and_players(self):
        raw = Mock()
        server = api.Context(raw).server
        self.assertIs(server.raw, raw.get_server.return_value)
        raw_player = Mock(spec=player.Player)
        server.raw.get_all_players.return_value = [raw_player]
        online_player, = server.players
        self.assertIs(online_player.raw, raw_player)
        self.assertIs(online_player.server, server)

    def test_player_max_health_can_be_set(self):
        raw = Mock(spec=player.Player)
        wrapped = api.Player(raw)
        wrapped.max_health = 32.5
        raw.set_max_health.assert_called_once_with(32.5)
        raw.set_health.assert_not_called()

    def test_player_styled_message(self):
        raw = Mock(spec=player.Player)
        component = Mock(spec=text.TextComponent)
        with patch.object(text.TextComponent, "text", return_value=component) as convert:
            api.Player(raw).send_message("Hello", color="green", bold=True)
            convert.assert_called_once_with("Hello")
        component.color_named.assert_called_once_with(common.NamedColor.GREEN)
        component.bold.assert_called_once_with(True)
        raw.send_system_message.assert_called_once_with(component, False)

    async def test_player_movement_and_effects(self):
        raw = Mock(spec=player.Player)
        p = api.Player(raw)
        raw.get_position.return_value = (-0.1, 65.5, 2)
        self.assertEqual(p.position.block(), (-1, 65, 2))
        self.assertEqual(p.position.distance((-0.1, 65.5, 3)), 1)
        await p.teleport((0, 64, 0))
        raw.teleport.assert_awaited_once_with((0, 64, 0), None, None, raw.get_world.return_value)
        await p.set_gamemode("creative")
        raw.set_gamemode.assert_awaited_once_with(api.GameMode.CREATIVE)
        await p.effect("speed", duration=40, amplifier=1)
        effect = raw.add_effect.await_args.args[0]
        self.assertEqual(effect.effect_type, api.Effect.SPEED)
        self.assertEqual(effect.duration, 40)
        self.assertEqual(effect.amplifier, 1)

        p.play_sound("entity.player.levelup", category="players")
        raw.play_custom_sound.assert_called_once_with(
            "minecraft:entity.player.levelup", api.SoundCategory.PLAYERS, 1.0, 1.0
        )
        p.play_sound(api.Sound.BLOCK_NOTE_BLOCK_PLING, position=(1, 2, 3))
        raw.play_sound_at.assert_called_once_with(
            (1, 2, 3), api.Sound.BLOCK_NOTE_BLOCK_PLING, api.SoundCategory.MASTER, 1.0, 1.0
        )
        p.spawn_particles("happy_villager", count=5, offset=(1, 0, 1))
        raw.spawn_particles.assert_called_once_with(
            api.Particle.HAPPY_VILLAGER, (-0.1, 65.5, 2), 5, (1, 0, 1), 0.0
        )
        with self.assertRaises(ValueError):
            p.spawn_particles("missing_particle")

    async def test_world_block_spawn_and_effects(self):
        raw = Mock(spec=world.World)
        wrapped = api.World(raw)
        await wrapped.set_block((-0.1, 63, 0), "stone")
        raw.set_block_by_name.assert_awaited_once_with(
            common.BlockPos(-1, 63, 0), "minecraft:stone",
            api.BlockFlags.NOTIFY_NEIGHBORS | api.BlockFlags.NOTIFY_LISTENERS,
        )
        with patch.object(world, "resolve_block_state", return_value=123) as resolve, patch.object(
            world, "get_block_properties", return_value=[("axis", "x")]
        ):
            self.assertTrue(await wrapped.set_block((0, 64, 0), "oak_log", properties={"axis": "x"}))
            resolve.assert_called_once_with("minecraft:oak_log", [("axis", "x")])
            raw.set_block_state.assert_awaited_once()
            self.assertFalse(await wrapped.set_block((0, 64, 0), "oak_log", properties={"axis": "bad"}))
            self.assertFalse(await wrapped.set_block((0, 64, 0), "oak_log", properties={"unknown": "x"}))
            raw.set_block_state.assert_awaited_once()
        with patch.object(world, "resolve_block_state", return_value=None):
            self.assertFalse(await wrapped.set_block((0, 64, 0), "missing", properties={}))

        entity = Mock(spec=world.Entity)
        raw.spawn_entity.return_value = entity
        spawned = await wrapped.spawn_entity("minecraft:zombie", (1, 2, 3))
        self.assertIs(spawned.raw, entity)
        raw.spawn_entity.assert_awaited_once_with(api.EntityType.ZOMBIE, (1, 2, 3))
        wrapped.spawn_particles("flame", (1, 2, 3), count=8, offset=(2, 1, 2), speed=0.1)
        raw.spawn_particle.assert_called_once_with(
            api.Particle.FLAME, (1, 2, 3), (2, 1, 2), 0.1, 8
        )
        wrapped.play_sound("block.note_block.pling", (1, 2, 3))
        raw.play_custom_sound.assert_called_once_with(
            "minecraft:block.note_block.pling", api.SoundCategory.MASTER, (1, 2, 3), 1.0, 1.0
        )

    async def test_entity_living_mob_views(self):
        raw = Mock(spec=world.Entity)
        raw.get_world.return_value = Mock(spec=world.World)
        raw.get_yaw.return_value = 90
        entity = api.Entity(raw)
        entity.glowing = True
        raw.set_glowing.assert_called_once_with(True)
        await entity.teleport((3, 4, 5), pitch=10)
        raw.teleport_with_rotation.assert_awaited_once_with(
            (3, 4, 5), 90, 10, raw.get_world.return_value
        )
        raw.as_living.return_value = None
        self.assertIsNone(entity.living)
        living = Mock(spec=world.LivingEntity)
        raw.as_living.return_value = living
        entity.living.health = 10
        living.set_health.assert_called_once_with(10)
        await entity.living.damage(2, "generic")
        living.damage.assert_awaited_once_with(2, api.DamageType.GENERIC)
        mob = Mock(spec=world.Mob)
        raw.as_mob.return_value = mob
        entity.mob.ai = False
        mob.set_ai_disabled.assert_called_once_with(True)
        entity.mob.navigate((1, 2, 3), speed=2)
        mob.navigate_to_pos.assert_called_once_with((1, 2, 3), 2)
