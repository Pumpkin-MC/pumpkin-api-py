"""Regression coverage for the expanded high-level API."""

import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import sys
sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from componentize_py_types import Err, Ok
from pumpkin_api import impl, simple as api
from wit.imports.pumpkin.plugin_v0_2 import (
    common, event, gui, inventory, ipc, item_stack, player, text, world,
)


class ObjectTests(unittest.IsolatedAsyncioTestCase):
    async def test_player_movement_effects_and_inventory(self):
        raw = Mock(spec=player.Player)
        p = api.Player(raw)
        raw.get_position.return_value = (-0.1, 65.5, 2)
        self.assertEqual(p.position.block(), (-1, 65, 2))
        await p.set_gamemode("creative")
        raw.set_gamemode.assert_awaited_once_with(api.GameMode.CREATIVE)
        await p.effect("speed", duration=40, amplifier=1)
        effect = raw.add_effect.await_args.args[0]
        self.assertEqual(effect.effect_type, api.Effect.SPEED)
        self.assertEqual(effect.duration, 40)
        self.assertEqual(effect.amplifier, 1)

        raw.play_custom_sound.assert_not_called()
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

        player_inv = Mock(spec=inventory.PlayerInventory)
        player_inv.as_inventory.return_value = Mock(spec=inventory.Inventory)
        player_inv.give_item.return_value = None
        raw.get_inventory.return_value = player_inv
        item = api.Item.from_raw(Mock(spec=item_stack.ItemStack))
        self.assertIsNone(await p.give(item, drop_leftover=True))
        item.raw.clone.assert_awaited_once()
        player_inv.give_item.assert_awaited_once_with(item.raw.clone.return_value, True)

    async def test_world_block_spawn_and_effects(self):
        raw = Mock(spec=world.World)
        wrapped = api.World(raw)
        await wrapped.set_block((-0.1, 63, 0), "stone")
        raw.set_block_by_name.assert_awaited_once_with(
            common.BlockPos(-1, 63, 0), "minecraft:stone",
            api.BlockFlags.NOTIFY_NEIGHBORS | api.BlockFlags.NOTIFY_LISTENERS,
        )
        with patch.object(world, "resolve_block_state", return_value=123) as resolve:
            self.assertTrue(await wrapped.set_block((0, 64, 0), "oak_log", properties={"axis": "x"}))
            resolve.assert_called_once_with("minecraft:oak_log", [("axis", "x")])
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

    async def test_item_builder_and_menu_fill(self):
        stack = Mock(spec=item_stack.ItemStack)
        component = Mock(spec=text.TextComponent)
        first, second = Mock(spec=item_stack.ItemStack), Mock(spec=item_stack.ItemStack)
        with patch.object(item_stack, "ItemStack", return_value=stack) as ctor, patch.object(
            text.TextComponent, "text", return_value=component
        ):
            item = await api.Item.create("diamond", 2, name="Prize", lore=["Reward"],
                                         glint=True, unbreakable=True)
            ctor.assert_called_once_with("minecraft:diamond", 2)
            stack.set_custom_name.assert_awaited_once_with(component)
            stack.set_lore.assert_awaited_once_with([component])
            stack.set_unbreakable.assert_awaited_once_with(True)
            stack.set_enchantment_glint_override.assert_awaited_once_with(True)
            with patch.object(gui, "Gui", return_value=Mock(spec=gui.Gui)) as constructor:
                menu = api.Menu("Shop", rows=1)
                stack.clone.side_effect = [first, second]
                await menu.fill(item, slots=[0, 8])
                self.assertEqual(stack.clone.await_count, 2)
                self.assertEqual(menu.raw.set_item.await_args_list[0].args, (0, first))
                self.assertEqual(menu.raw.set_item.await_args_list[1].args, (8, second))
                constructor.assert_called_once_with(api.Screen.GENERIC_9X1, component)
                with self.assertRaises(IndexError):
                    await menu.set(9, item)
                await menu.lock()
                menu.raw.set_allow_grab_items.assert_awaited_once_with(False)
                menu.raw.set_allow_put_items.assert_awaited_once_with(False)

    async def test_set_lore_accepts_text_and_components_and_can_clear_lore(self):
        stack = Mock(spec=item_stack.ItemStack)
        item = api.Item.from_raw(stack)
        first, second = Mock(spec=text.TextComponent), Mock(spec=text.TextComponent)
        with patch.object(text.TextComponent, "text", return_value=first) as convert:
            self.assertIs(await item.set_lore("Reward", second), item)
            convert.assert_called_once_with("Reward")
        stack.set_lore.assert_awaited_once_with([first, second])

        stack.set_lore.reset_mock()
        self.assertIs(await item.set_lore(), item)
        stack.set_lore.assert_awaited_once_with([])

    async def test_lore_alias_warns_and_forwards(self):
        stack = Mock(spec=item_stack.ItemStack)
        item = api.Item.from_raw(stack)
        line = Mock(spec=text.TextComponent)
        with self.assertWarnsRegex(DeprecationWarning, r"Item\.set_lore"):
            self.assertIs(await item.lore(line), item)
        stack.set_lore.assert_awaited_once_with([line])

    async def test_inventory_count_leftovers_and_slots(self):
        raw = Mock(spec=inventory.Inventory)
        raw.get_size.return_value = 4
        raw.count_item.return_value = 8
        raw.contains_item.return_value = True
        raw.remove_by_id.return_value = 2
        inv = api.Inventory(raw)
        self.assertEqual(inv.count("diamond"), 8)
        self.assertIn("diamond", inv)
        self.assertEqual(await inv.remove("stone", 5), 2)
        raw.remove_by_id.assert_awaited_once_with("minecraft:stone", 5)
        with self.assertRaises(ValueError):
            await inv.set_all([None])
        await inv.set(-1, None)
        raw.set_item.assert_awaited_once_with(3, None)


class StorageTests(unittest.TestCase):
    def test_config_defaults_and_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = api.Config(folder, defaults={"greeting": "Hello", "nested": {"a": 1}})
            self.assertTrue(cfg.path.is_file())
            cfg["nested"]["b"] = 2
            cfg.save()
            loaded = api.Config(folder, defaults={"nested": {"a": 99, "c": 3}})
            self.assertEqual(loaded["nested"], {"a": 1, "b": 2, "c": 3})
            cfg["greeting"] = "Hi"
            cfg.save()
            loaded.reload()
            self.assertEqual(loaded["greeting"], "Hi")

    def test_storage_file_survives_encoding_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            store = api.Storage(folder)
            store["count"] = 7
            store.save()
            original = store.path.read_bytes()
            store["bad"] = object()
            with self.assertRaises(TypeError):
                store.save()
            self.assertEqual(store.path.read_bytes(), original)
            self.assertEqual(api.Storage(folder)["count"], 7)
            self.assertEqual(len(list(Path(folder).iterdir())), 1)

    def test_invalid_filename_and_malformed_data(self):
        with tempfile.TemporaryDirectory() as folder:
            for filename in ("../outside.json", "nested/data.json", r"C:\outside.json", ".."):
                with self.subTest(filename=filename), self.assertRaises(ValueError):
                    api.Storage(folder, filename)
            store = api.Storage(folder)
            store["count"] = 7
            store.path.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                store.reload()
            self.assertEqual(store["count"], 7)


class MessagingTests(unittest.IsolatedAsyncioTestCase):
    async def test_json_request_and_error(self):
        with patch.object(ipc, "send_ipc_message", new_callable=AsyncMock) as send:
            send.return_value = Ok(b'{"ok": true}')
            self.assertEqual(await api.ipc_request("target", "hello", 4), {"ok": True})
            send.assert_awaited_once_with("target", b'{"method": "hello", "data": 4}')
            send.return_value = Err("unknown IPC method")
            with self.assertRaisesRegex(api.IPCError, "unknown IPC method"):
                await api.ipc_request("target", "hello")
            send.side_effect = Err(None)
            with self.assertRaisesRegex(api.IPCError, "could not reach"):
                await api.ipc_request("target", "hello")

    async def test_registered_ipc_routes(self):
        previous = impl._PLUGIN_INSTANCE
        def echo(sender, data):
            return {"sender": sender, "data": data}
        def load():
            api.register_ipc(echo)
        try:
            impl._PLUGIN_INSTANCE = None
            api.register_script(types.SimpleNamespace(on_load=load), {
                "name": "test", "version": "0.1.0", "description": "",
                "authors": [], "dependencies": [], "permissions": [],
            })
            plugin = impl._PLUGIN_INSTANCE
            await plugin.on_load(Mock())
            result = await plugin.handle_ipc_message("other", b'{"method":"echo","data":42}')
            self.assertEqual(result, b'{"sender": "other", "data": 42}')
            with self.assertRaises(Err):
                await plugin.handle_ipc_message("other", b'{"method":"missing"}')
        finally:
            impl._PLUGIN_INSTANCE = previous


if __name__ == "__main__":
    unittest.main()
