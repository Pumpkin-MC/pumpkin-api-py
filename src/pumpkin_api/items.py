"""Items, inventories and inventory menus."""

import warnings

from wit.imports.pumpkin.plugin_v0_2 import enchantments, gui, item_stack, screens

from .values import enum_value, key, message

Enchantment = enchantments.Enchantment
Screen = screens.Screen


class Item:
    def __init__(self, item, count=1):
        self.raw = item_stack.ItemStack(key(item), count)

    @classmethod
    def from_raw(cls, raw):
        if raw is None:
            return None
        item = cls.__new__(cls)
        item.raw = raw
        return item

    @classmethod
    async def create(cls, item, count=1, *, name=None, lore=(), glint=None,
                     unbreakable=False, enchants=None):
        value = cls(item, count)
        if name is not None:
            await value.rename(name)
        if lore:
            await value.set_lore(*lore)
        if glint is not None:
            await value.glint(glint)
        if unbreakable:
            await value.unbreakable()
        if enchants:
            for enchantment, level in enchants.items():
                await value.enchant(enchantment, level)
        return value

    async def key(self):
        return await self.raw.get_registry_key()

    async def count(self):
        return await self.raw.get_count()

    async def set_count(self, count):
        await self.raw.set_count(count)
        return self

    async def max_count(self):
        return await self.raw.get_max_count()

    async def copy(self, *, count=None):
        value = await self.raw.clone() if count is None else await self.raw.with_count(count)
        return Item.from_raw(value)

    async def name(self):
        value = await self.raw.get_custom_name()
        return None if value is None else value.get_text()

    async def rename(self, name):
        await self.raw.set_custom_name(None if name is None else message(name))
        return self

    async def set_lore(self, *lines):
        await self.raw.set_lore([message(line) for line in lines])
        return self

    async def lore(self, *lines):
        warnings.warn("Item.lore() is deprecated; use Item.set_lore() instead.",
                      DeprecationWarning, stacklevel=2)
        return await self.set_lore(*lines)

    async def get_lore(self):
        return [line.get_text() for line in await self.raw.get_lore()]

    async def enchant(self, enchantment, level=1):
        await self.raw.add_enchantment(enum_value(Enchantment, enchantment), level)
        return self

    async def remove_enchantment(self, enchantment):
        await self.raw.remove_enchantment(enum_value(Enchantment, enchantment))
        return self

    async def enchantments(self):
        return {value.enchantment: value.level for value in await self.raw.get_enchantments()}

    async def glint(self, value=True):
        await self.raw.set_enchantment_glint_override(value)
        return self

    async def unbreakable(self, value=True):
        await self.raw.set_unbreakable(value)
        return self

    async def damage(self):
        return await self.raw.get_damage()

    async def set_damage(self, damage):
        await self.raw.set_damage(damage)
        return self

    async def has_tag(self, tag):
        return await self.raw.has_tag(tag)


async def _copy_raw(item):
    return None if item is None else await item.raw.clone()


class Inventory:
    def __init__(self, raw):
        self.raw = raw

    def __len__(self):
        return self.raw.get_size()

    def _slot(self, slot):
        size = len(self)
        if not isinstance(slot, int):
            raise TypeError("inventory slot must be an integer")
        if slot < 0:
            slot += size
        if not 0 <= slot < size:
            raise IndexError("inventory slot out of range")
        return slot

    def __getitem__(self, slot):
        return Item.from_raw(self.raw.get_item(self._slot(slot)))

    def __contains__(self, item):
        return self.raw.contains_item(key(item))

    @property
    def items(self):
        return [Item.from_raw(value) for value in self.raw.get_all_items()]

    @property
    def empty(self):
        return self.raw.is_empty()

    @property
    def first_empty(self):
        return self.raw.first_empty()

    def count(self, item):
        return self.raw.count_item(key(item))

    def find(self, item):
        return self.raw.first_by_id(key(item))

    async def set(self, slot, item):
        await self.raw.set_item(self._slot(slot), await _copy_raw(item))

    async def set_all(self, items):
        items = list(items)
        if len(items) != len(self):
            raise ValueError("provide one item or None per inventory slot")
        await self.raw.set_all_items([await _copy_raw(item) for item in items])

    async def take(self, slot):
        return Item.from_raw(await self.raw.remove_item(self._slot(slot)))

    async def add(self, item):
        """Return any stack that did not fit, or None."""
        return Item.from_raw(await self.raw.add_item(await item.raw.clone()))

    async def add_all(self, items):
        leftovers = await self.raw.add_items([await item.raw.clone() for item in items])
        return [Item.from_raw(item) for item in leftovers]

    async def remove(self, item, count):
        """Return the number of requested items that could not be removed."""
        return await self.raw.remove_by_id(key(item), count)

    async def remove_all(self, item):
        return await self.raw.remove_all_by_id(key(item))

    async def clear(self):
        await self.raw.clear()


class PlayerInventory(Inventory):
    def __init__(self, raw):
        self.specialized_raw = raw
        super().__init__(raw.as_inventory())

    @property
    def main_hand(self):
        return Item.from_raw(self.specialized_raw.get_main_hand())

    async def set_main_hand(self, item):
        await self.specialized_raw.set_main_hand(await _copy_raw(item))

    @property
    def off_hand(self):
        return Item.from_raw(self.specialized_raw.get_off_hand())

    async def set_off_hand(self, item):
        await self.specialized_raw.set_off_hand(await _copy_raw(item))

    @property
    def selected_slot(self):
        return self.specialized_raw.get_selected_slot()

    @selected_slot.setter
    def selected_slot(self, slot):
        if not 0 <= slot < 9:
            raise IndexError("hotbar slot must be between 0 and 8")
        self.specialized_raw.set_selected_slot(slot)

    @property
    def armor(self):
        return [Item.from_raw(item) for item in self.specialized_raw.get_armor_contents()]

    async def set_armor(self, items):
        items = list(items)
        if len(items) != 4:
            raise ValueError("provide four armor slots, including None for empty slots")
        await self.specialized_raw.set_armor_contents([await _copy_raw(item) for item in items])

    async def give(self, item, *, drop_leftover=False):
        return Item.from_raw(await self.specialized_raw.give_item(await item.raw.clone(), drop_leftover))

    async def clear_armor(self):
        await self.specialized_raw.clear_armor()

    async def clear_all(self):
        await self.specialized_raw.clear_all()


class Menu:
    def __init__(self, title, *, rows=3):
        if not 1 <= rows <= 6:
            raise ValueError("menu rows must be between 1 and 6")
        self.raw = gui.Gui(Screen[f"GENERIC_9X{rows}"], message(title))
        self._size = rows * 9

    @classmethod
    def for_screen(cls, title, screen):
        menu = cls.__new__(cls)
        menu.raw = gui.Gui(enum_value(Screen, screen), message(title))
        menu._size = None
        return menu

    async def size(self):
        if self._size is None:
            self._size = await self.raw.get_size()
        return self._size

    async def _slot(self, slot):
        if not isinstance(slot, int) or not 0 <= slot < await self.size():
            raise IndexError("menu slot out of range")
        return slot

    async def get(self, slot):
        return Item.from_raw(await self.raw.get_item(await self._slot(slot)))

    async def set(self, slot, item):
        slot = await self._slot(slot)
        if item is None:
            await (await self.raw.get_inventory()).set_item(slot, None)
        else:
            await self.raw.set_item(slot, await item.raw.clone())

    async def set_items(self, slots):
        for slot in slots:
            await self._slot(slot)
        for slot, item in slots.items():
            await self.set(slot, item)

    async def fill(self, item, *, slots=None):
        slots = list(range(await self.size()) if slots is None else slots)
        for slot in slots:
            await self._slot(slot)
        for slot in slots:
            await self.set(slot, item)

    async def clear(self):
        await self.raw.clear_items()

    async def allow_items(self, *, take=True, put=True):
        await self.raw.set_allow_grab_items(take)
        await self.raw.set_allow_put_items(put)

    async def lock(self):
        await self.allow_items(take=False, put=False)

    async def open(self, player):
        await player.open_menu(self)
