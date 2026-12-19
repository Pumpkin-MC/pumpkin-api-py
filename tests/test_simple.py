import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

# Generated bindings use this runtime in Wasm; CPython tests mock host calls.
sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from componentize_py_types import Err
from pumpkin_api import impl
from pumpkin_api import simple
from pumpkin_plugin_build import main, read_metadata


class BuildTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.manifest = self.root / "plugin.toml"
        self.main_file = self.root / "main.py"
        self.main_file.touch()

    def test_metadata_defaults_and_author(self):
        self.manifest.write_text('author = "you"\n', encoding="utf-8")
        source, metadata = read_metadata(self.manifest)
        self.assertEqual(source, self.main_file)
        self.assertEqual(metadata, {
            "name": "main",
            "version": "0.1.0",
            "authors": ["you"],
            "description": "",
            "dependencies": [],
            "permissions": [],
        })

    def test_invalid_metadata(self):
        for content in (
            "name =",
            'descriptioin = "typo"',
            'author = "you"\nauthors = ["you"]',
            "author = 123",
            'entrypoint = "../main.py"',
            'entrypoint = "missing.py"',
            'permissions = "admin"',
            'name = ""',
        ):
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.manifest.write_text(content, encoding="utf-8")
                read_metadata(self.manifest)

    def test_build_entrypoints(self):
        nested = self.root / "src"
        nested.mkdir()
        (nested / "custom.py").touch()
        self.manifest.write_text('entrypoint = "src/custom.py"\n', encoding="utf-8")
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)

        def inspect_wrapper(**kwargs):
            wrapper = Path(kwargs["python_path"][-1]) / (kwargs["app_name"] + ".py")
            return wrapper.read_text(encoding="utf-8")

        for arguments, module, scripted in (
            ([], "custom", True),
            (["plugin.toml"], "custom", True),
            (["main.py"], "main", False),
            (["src/custom.py"], "custom", False),
            (["main"], "main", False),
        ):
            with (
                self.subTest(arguments=arguments),
                patch.object(sys, "argv", ["pumpkin-plugin-build", *arguments]),
                patch("pumpkin_plugin_build.componentize_py.componentize") as build,
            ):
                wrappers = []
                build.side_effect = lambda **kwargs: wrappers.append(inspect_wrapper(**kwargs))
                main()
                build.assert_called_once()
                body = wrappers[0]
                compile(body, "<wrapper>", "exec")
                if scripted:
                    self.assertIn(f"register_script(import_module({module!r}),", body)
                else:
                    self.assertIn(f"import {module}\n", body)
                    self.assertNotIn("register_script", body)
                self.assertEqual(build.call_args.kwargs["output_path"], "plugin.wasm")
                if module == "custom":
                    self.assertEqual(Path(build.call_args.kwargs["python_path"][0]), nested)

    def test_missing_default_manifest(self):
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.root)
        with (
            patch.object(sys, "argv", ["pumpkin-plugin-build"]),
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
            self.assertRaises(SystemExit) as error,
        ):
            main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn(
            "plugin.toml was not found; specify a TOML file or Python entrypoint",
            stderr.getvalue(),
        )


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch.object(impl, "_PLUGIN_INSTANCE", None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ctx = Mock()
        self.world = impl.WitWorldImpl()

    def register(self, **callbacks):
        simple.register_script(types.SimpleNamespace(**callbacks), {
            "name": "test-plugin",
            "version": "1.0.0",
            "authors": ["you"],
            "description": "",
            "dependencies": [],
            "permissions": [],
        })

    async def test_sync_load_and_async_unload(self):
        called = []

        def on_load():
            simple.log(simple.INFO, "Loaded")
            called.append("load")

        async def on_unload(ctx):
            self.assertIsInstance(ctx, simple.Context)
            self.assertEqual(ctx.data_folder, Path("plugins/test-plugin"))
            called.append("unload")

        self.ctx.get_data_folder.return_value = "plugins/test-plugin"
        self.register(on_load=on_load, on_unload=on_unload)
        with patch.object(simple.logging, "log") as log:
            await self.world.on_load(self.ctx)
            log.assert_called_once_with(simple.INFO, "Loaded")
        await self.world.on_unload(self.ctx)
        self.assertEqual(called, ["load", "unload"])
        metadata = impl.MetadataImpl().get_metadata()
        self.assertEqual(metadata.name, "test-plugin")
        self.assertEqual(metadata.authors, ["you"])

    async def test_optional_callbacks(self):
        self.register()
        await self.world.on_load(self.ctx)
        await self.world.on_unload(self.ctx)

    async def test_invalid_callback_signature(self):
        def on_load(*, ctx):
            self.fail("callback should not run")

        self.register(on_load=on_load)
        with self.assertRaisesRegex(Err, "on_load accepts zero parameters or one required positional context"):
            await self.world.on_load(self.ctx)

    def test_script_cannot_also_register_legacy_plugin(self):
        impl.register_plugin(impl.Plugin)
        with self.assertRaisesRegex(ValueError, "cannot also call register_plugin"):
            self.register()

    async def test_legacy_registration_cannot_replace_script_plugin(self):
        called = []

        def on_load():
            with self.assertRaisesRegex(ValueError, "cannot replace a script plugin"):
                impl.register_plugin(impl.Plugin)

        def on_unload():
            called.append("unload")

        self.register(on_load=on_load, on_unload=on_unload)
        instance = impl._PLUGIN_INSTANCE
        await self.world.on_load(self.ctx)
        self.assertIs(impl._PLUGIN_INSTANCE, instance)
        await self.world.on_unload(self.ctx)
        self.assertEqual(called, ["unload"])

    def test_legacy_plugin_can_be_registered_again(self):
        impl.register_plugin(impl.Plugin)
        first = impl._PLUGIN_INSTANCE
        impl.register_plugin(impl.Plugin)
        self.assertIsInstance(impl._PLUGIN_INSTANCE, impl.Plugin)
        self.assertIsNot(impl._PLUGIN_INSTANCE, first)
