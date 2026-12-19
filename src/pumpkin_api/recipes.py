"""Recipe registration using familiar Minecraft identifiers."""

from collections.abc import Mapping
from math import isfinite
import re

from wit.imports.pumpkin.plugin_v0_2 import recipe

from .items import Item
from .values import enum_value, key

RecipeCategory = recipe.RecipeCategory
CookingType = recipe.CookingType

_IDENTIFIER = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")


def _identifier(name, namespace="minecraft"):
    if not isinstance(name, str) or not name:
        raise ValueError("recipe and item identifiers must be nonempty strings")
    value = name if ":" in name else f"{namespace}:{name}"
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"invalid Minecraft identifier: {value}")
    return value


def ingredient(value):
    if isinstance(value, str):
        if value.startswith("#"):
            return recipe.Ingredient_Tag(_identifier(value[1:]))
        return recipe.Ingredient_Item(_identifier(value))
    if isinstance(value, (list, tuple)) and value:
        return recipe.Ingredient_OneOf([_identifier(item) for item in value])
    if isinstance(value, (recipe.Ingredient_Item, recipe.Ingredient_Tag, recipe.Ingredient_OneOf)):
        return value
    raise ValueError("ingredient must be an item name, #tag, or nonempty list of item names")


def _category(value):
    return None if value is None else enum_value(RecipeCategory, value)


async def _output(name, count):
    if type(count) is not int or not 1 <= count <= 255:
        raise ValueError("recipe output count must be between 1 and 255")
    name = _identifier(name)
    if name == "minecraft:air":
        raise ValueError("recipe output cannot be air")
    item = Item(name, count)
    if key(await item.key()) != name:
        raise ValueError(f"unknown recipe output: {name}")
    if count > await item.max_count():
        raise ValueError("recipe output exceeds the item's maximum stack size")
    return item.raw


class Recipes:
    def __init__(self, raw, namespace):
        self.raw = raw
        self.namespace = namespace

    async def shaped(self, name, pattern, ingredients, output, *, count=1,
                     group=None, category=None, notification=True):
        if isinstance(pattern, str):
            raise ValueError("pattern must contain one to three rows")
        rows = list(pattern)
        if not 1 <= len(rows) <= 3 or any(not isinstance(row, str) for row in rows):
            raise ValueError("pattern must contain one to three rows")
        if not 1 <= len(rows[0]) <= 3 or any(len(row) != len(rows[0]) for row in rows):
            raise ValueError("pattern rows must have equal width, between one and three")
        symbols = set("".join(rows)) - {" "}
        if not symbols or not isinstance(ingredients, Mapping) or set(ingredients) != symbols:
            raise ValueError("provide one ingredient for each non-space pattern symbol")
        recipe_id = _identifier(name, self.namespace)
        mapped = [(symbol, ingredient(value)) for symbol, value in ingredients.items()]
        category = _category(category)
        result = await _output(output, count)
        await self.raw.register_shaped(
            recipe_id, recipe.ShapedRecipe(rows, mapped, result, group, category, notification)
        )

    async def shapeless(self, name, ingredients, output, *, count=1, group=None, category=None):
        if isinstance(ingredients, str):
            raise ValueError("ingredients must be a list")
        values = list(ingredients)
        if not 1 <= len(values) <= 9:
            raise ValueError("shapeless recipes require between one and nine ingredients")
        recipe_id = _identifier(name, self.namespace)
        mapped = [ingredient(value) for value in values]
        category = _category(category)
        await self.raw.register_shapeless(
            recipe_id, recipe.ShapelessRecipe(mapped, await _output(output, count), group, category)
        )

    async def cooking(self, name, source, output, *, station="smelting", count=1,
                      experience=0.0, ticks=None, group=None, category=None):
        station = enum_value(CookingType, station)
        if ticks is None:
            ticks = {
                CookingType.SMELTING: 200,
                CookingType.BLASTING: 100,
                CookingType.SMOKING: 100,
                CookingType.CAMPFIRE: 600,
            }[station]
        if type(ticks) is not int or not 1 <= ticks <= 2**31 - 1:
            raise ValueError("cooking time must be a positive signed 32-bit tick count")
        if not isfinite(experience) or not 0 <= experience <= 3.4028234663852886e38:
            raise ValueError("experience must be a finite nonnegative float32")
        recipe_id = _identifier(name, self.namespace)
        source = ingredient(source)
        category = _category(category)
        result = await _output(output, count)
        await self.raw.register_cooking(
            recipe_id, station,
            recipe.CookingRecipe(source, result, experience, ticks, group, category)
        )
