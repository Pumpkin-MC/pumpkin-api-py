"""Ownership regression tests for high-level item transfers."""

import sys
import types
import unittest
from unittest.mock import Mock, patch

sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from pumpkin_api import simple as api
from wit.imports.pumpkin.plugin_v0_2 import gui, inventory, text, world


class OwnedStack:
    def __init__(self, count=3):
        self.count = count
        self.moved = False
        self.clones = 0

    def check(self):
        if self.moved:
            raise RuntimeError("WIT resource was consumed")

    async def clone(self):
        self.check()
        self.clones += 1
        return OwnedStack(self.count)

    async def get_count(self):
        self.check()
        return self.count

    def consume(self):
        self.check()
        self.moved = True


def consume(stack):
    if stack is not None:
        stack.consume()


def consume_slot(slot, stack):
    consume(stack)


def consume_all(items):
    for stack in items:
        consume(stack)


class ItemOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_inventory_reuses_item_without_consuming_it(self):
        original = OwnedStack()
        item = api.Item.from_raw(original)
        raw = Mock(spec=inventory.Inventory)
        raw.get_size.return_value = 2
        raw.set_item.side_effect = consume_slot
        raw.set_all_items.side_effect = consume_all
        raw.add_item.side_effect = consume
        raw.add_items.side_effect = lambda stacks: consume_all(stacks) or []
        inv = api.Inventory(raw)
        await inv.set(0, item)
        await inv.set(1, item)
        await inv.set_all([item, item])
        await inv.add(item)
        await inv.add_all([item, item])
        self.assertEqual(await item.count(), 3)
        self.assertEqual(original.clones, 7)
        self.assertFalse(original.moved)

    async def test_menu_layout_and_fill_reuse_templates(self):
        original = OwnedStack()
        item = api.Item.from_raw(original)
        raw = Mock(spec=gui.Gui)
        raw.set_item.side_effect = consume_slot
        with patch.object(gui, "Gui", return_value=raw), patch.object(
            text.TextComponent, "text", return_value=Mock()
        ):
            menu = api.Menu("Test", rows=1)
            await menu.set_items({0: item, 1: item})
            await menu.fill(item, slots=[2, 3])
        self.assertEqual(original.clones, 4)
        self.assertEqual(await item.count(), 3)
        transferred = [call.args[1] for call in raw.set_item.await_args_list]
        self.assertEqual(len({id(stack) for stack in transferred}), 4)
        self.assertTrue(all(stack.moved for stack in transferred))

    async def test_player_inventory_equipment_and_drop_preserve_item(self):
        original = OwnedStack()
        item = api.Item.from_raw(original)
        player_inv = Mock(spec=inventory.PlayerInventory)
        player_inv.as_inventory.return_value = Mock(spec=inventory.Inventory)
        player_inv.set_main_hand.side_effect = consume
        player_inv.set_off_hand.side_effect = consume
        player_inv.set_armor_contents.side_effect = consume_all
        player_inv.give_item.side_effect = lambda stack, drop: consume(stack)
        inv = api.PlayerInventory(player_inv)
        await inv.set_main_hand(item)
        await inv.set_off_hand(item)
        await inv.set_armor([item, item, None, None])
        self.assertIsNone(await inv.give(item))

        living = Mock(spec=world.LivingEntity)
        living.set_equipment.side_effect = consume_slot
        await api.LivingEntity(living).set_equipment("main_hand", item)

        raw_world = Mock(spec=world.World)
        raw_world.drop_item.side_effect = consume_slot
        await api.World(raw_world).drop_item((1, 2, 3), item)
        self.assertEqual(original.clones, 7)
        self.assertEqual(await item.count(), 3)
        self.assertFalse(original.moved)


if __name__ == "__main__":
    unittest.main()
