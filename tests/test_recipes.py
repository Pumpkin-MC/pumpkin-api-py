"""Recipe builder regressions against generated WIT values."""

import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from pumpkin_api import simple as api
from wit.imports.pumpkin.plugin_v0_2 import recipe


class RecipeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = Mock(spec=recipe.RecipeManager)
        self.recipes = api.Recipes(self.manager, "test-plugin")
        self.item = Mock(key=AsyncMock(return_value="torch"), max_count=AsyncMock(return_value=64))
        self.builder = patch("pumpkin_api.recipes.Item", return_value=self.item)
        self.constructor = self.builder.start()
        self.addCleanup(self.builder.stop)

    async def test_shaped_recipe_with_tags(self):
        await self.recipes.shaped(
            "torches", ["C", "S"], {"C": ["coal", "charcoal"], "S": "#minecraft:logs"},
            "torch", count=5, category="misc"
        )
        recipe_id, data = self.manager.register_shaped.await_args.args
        self.assertEqual(recipe_id, "test-plugin:torches")
        self.assertEqual(data.pattern, ["C", "S"])
        self.assertEqual(data.key, [
            ("C", recipe.Ingredient_OneOf(["minecraft:coal", "minecraft:charcoal"])),
            ("S", recipe.Ingredient_Tag("minecraft:logs")),
        ])
        self.assertEqual(data.category, recipe.RecipeCategory.MISC)
        self.assertIs(data.output, self.item.raw)
        self.constructor.assert_called_once_with("minecraft:torch", 5)

    async def test_shapeless_and_cooking_station_defaults(self):
        await self.recipes.shapeless("other:torches", ["coal", "stick"], "torch")
        recipe_id, data = self.manager.register_shapeless.await_args.args
        self.assertEqual(recipe_id, "other:torches")
        self.assertEqual(data.ingredients, [
            recipe.Ingredient_Item("minecraft:coal"),
            recipe.Ingredient_Item("minecraft:stick"),
        ])
        await self.recipes.cooking("test", "stick", "torch", station="blasting", experience=0.5)
        recipe_id, station, data = self.manager.register_cooking.await_args.args
        self.assertEqual(recipe_id, "test-plugin:test")
        self.assertEqual(station, recipe.CookingType.BLASTING)
        self.assertEqual(data.cooking_time, 100)
        self.assertEqual(data.experience, 0.5)

    async def test_invalid_recipe_rejected_before_registration(self):
        for pattern, ingredients in (
            (["XX", "X"], {"X": "coal"}),
            (["X"], {"Y": "coal"}),
            ([" "], {}),
        ):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                await self.recipes.shaped("invalid", pattern, ingredients, "torch")
        with self.assertRaises(ValueError):
            await self.recipes.shapeless("invalid", ["coal"] * 10, "torch")
        with self.assertRaises(ValueError):
            await self.recipes.cooking("invalid", "stick", "torch", ticks=2**31)
        with self.assertRaises(ValueError):
            await self.recipes.cooking("invalid", "stick", "torch", experience=float("nan"))
        self.manager.register_shaped.assert_not_awaited()
        self.manager.register_shapeless.assert_not_awaited()
        self.manager.register_cooking.assert_not_awaited()
        self.constructor.assert_not_called()

    async def test_unknown_output_and_stack_limit(self):
        self.item.key.return_value = "air"
        with self.assertRaisesRegex(ValueError, "unknown recipe output"):
            await self.recipes.shapeless("invalid", ["coal"], "torch")
        self.item.key.return_value = "torch"
        with self.assertRaisesRegex(ValueError, "maximum stack size"):
            await self.recipes.shapeless("invalid", ["coal"], "torch", count=65)
        self.manager.register_shapeless.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
