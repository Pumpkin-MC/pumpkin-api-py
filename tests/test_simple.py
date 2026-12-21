import importlib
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

    def build(self, *arguments):
        # Run the generated wrapper through Python's import machinery. WIT
        # bindings are mocked, but entrypoint selection and imports are real.
        namespace = {}

        def execute_wrapper(**kwargs):
            wrapper = Path(kwargs["python_path"][0]) / (kwargs["app_name"] + ".py")
            namespace["__file__"] = str(wrapper.resolve())
            paths = [str(Path(path).resolve()) for path in kwargs["python_path"]]
            with (
                patch.object(sys, "path", [*paths, *sys.path]),
                patch.dict(sys.modules),
            ):
                importlib.invalidate_caches()
                exec(compile(wrapper.read_text(encoding="utf-8"), str(wrapper), "exec"), namespace)

        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with (
                patch.object(sys, "argv", ["pumpkin-plugin-build", *arguments]),
                patch.object(impl, "_PLUGIN_INSTANCE", None),
                patch("pumpkin_plugin_build.componentize_py.componentize", side_effect=execute_wrapper) as build,
            ):
                main()
                build.assert_called_once()
                self.assertEqual(build.call_args.kwargs["output_path"], "plugin.wasm")
                return namespace, impl._PLUGIN_INSTANCE
        finally:
            os.chdir(previous)

    def test_build_entrypoints(self):
        nested = self.root / "src"
        nested.mkdir()
        custom = nested / "custom.py"
        custom.touch()
        self.manifest.write_text('entrypoint = "src/custom.py"\n', encoding="utf-8")

        for arguments, source, scripted in (
            ([], custom, True),
            (["plugin.toml"], custom, True),
            (["main.py"], self.main_file, False),
            (["src/custom.py"], custom, False),
            (["main"], self.main_file, False),
        ):
            with self.subTest(arguments=arguments):
                namespace, plugin = self.build(*arguments)
                if scripted:
                    self.assertIsInstance(plugin, simple.ScriptPlugin)
                    imported = plugin.module
                else:
                    self.assertIsNone(plugin)
                    imported = namespace["main"] if arguments == ["main"] else namespace["plugin"]
                self.assertEqual(Path(imported.__file__).resolve(), source)

    def test_legacy_module_names_with_file_suffixes(self):
        package = self.root / "legacy_package"
        package.mkdir()
        (package / "__init__.py").touch()
        for name in ("py", "toml"):
            with self.subTest(name=name):
                (package / f"{name}.py").write_text("VALUE = 42\n", encoding="utf-8")
                namespace, plugin = self.build(f"legacy_package.{name}")
                self.assertIsNone(plugin)
                imported = getattr(namespace["legacy_package"], name)
                self.assertEqual(imported.VALUE, 42)

    def test_entrypoint_file_takes_precedence_over_package(self):
        selected = self.root / "selected.py"
        selected.write_text("VALUE = 42\n", encoding="utf-8")
        shadow = self.root / "selected"
        shadow.mkdir()
        (shadow / "__init__.py").write_text("raise AssertionError('wrong entrypoint')\n", encoding="utf-8")
        self.manifest.write_text('entrypoint = "selected.py"\n', encoding="utf-8")
        for arguments in ([], ["selected.py"]):
            with self.subTest(arguments=arguments):
                namespace, _ = self.build(*arguments)
                self.assertEqual(namespace["plugin"].VALUE, 42)
                self.assertEqual(Path(namespace["plugin"].__file__).resolve(), selected)

    def test_entrypoint_file_takes_precedence_over_cached_module(self):
        selected = self.root / "pathlib.py"
        selected.write_text("VALUE = 42\n", encoding="utf-8")
        self.manifest.write_text('entrypoint = "pathlib.py"\n', encoding="utf-8")
        standard_library = sys.modules["pathlib"]
        namespace, _ = self.build()
        self.assertEqual(namespace["plugin"].VALUE, 42)
        self.assertEqual(Path(namespace["plugin"].__file__).resolve(), selected)
        self.assertIs(sys.modules["pathlib"], standard_library)

    def test_cached_parent_collision_preserves_relative_imports(self):
        for package_name, regular in (("pathlib", True), ("unittest", False)):
            with self.subTest(package=package_name):
                package = self.root / package_name
                package.mkdir()
                if regular:
                    (package / "__init__.py").write_text("INITIALIZED = True\n", encoding="utf-8")
                (package / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
                entrypoint = package / "entry.py"
                source = "from .helper import VALUE\n"
                if regular:
                    source += "from . import INITIALIZED\nassert INITIALIZED\n"
                entrypoint.write_text(source, encoding="utf-8")
                self.manifest.write_text(f'entrypoint = "{package_name}/entry.py"\n', encoding="utf-8")
                cached = sys.modules[package_name]
                namespace, _ = self.build()
                imported = namespace["plugin"]
                self.assertEqual(imported.VALUE, 42)
                self.assertEqual(Path(imported.__file__).resolve(), package / "entry.py")
                self.assertIs(sys.modules[package_name], cached)

    def test_cached_parent_absolute_import_has_actionable_error(self):
        package = self.root / "pathlib"
        package.mkdir()
        (package / "__init__.py").touch()
        (package / "plugin_helper.py").touch()
        cached = sys.modules["pathlib"]
        for filename in ("entry.py", "__init__.py"):
            self.manifest.write_text(f'entrypoint = "pathlib/{filename}"\n', encoding="utf-8")
            for statement in ("import pathlib.plugin_helper", "from pathlib import plugin_helper"):
                with self.subTest(filename=filename, statement=statement):
                    (package / filename).write_text(statement + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(ImportError, r"pathlib.*relative imports.*rename"):
                        self.build()
                    self.assertIs(sys.modules["pathlib"], cached)

        (package / "__init__.py").write_text("import missing_plugin_dependency\n", encoding="utf-8")
        with self.assertRaises(ModuleNotFoundError) as error:
            self.build()
        self.assertEqual(error.exception.name, "missing_plugin_dependency")

    def test_entrypoint_named_after_parent_package(self):
        package = self.root / "same_name"
        package.mkdir()
        (package / "__init__.py").touch()
        (package / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
        (package / "same_name.py").write_text(
            "from .helper import VALUE\n", encoding="utf-8"
        )
        self.manifest.write_text('entrypoint = "same_name/same_name.py"\n', encoding="utf-8")
        namespace, _ = self.build()
        self.assertEqual(namespace["plugin"].VALUE, 42)
        self.assertEqual(namespace["plugin"].__package__, "same_name")

    def test_nested_entrypoint_package_imports(self):
        for package_name, regular in (("regular_package", True), ("namespace_package", False)):
            package = self.root / package_name
            package.mkdir()
            if regular:
                (package / "__init__.py").touch()
            (package / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
            entrypoint = package / "entry.py"
            entrypoint.write_text("from .helper import VALUE\n", encoding="utf-8")
            self.manifest.write_text(f'entrypoint = "{package_name}/entry.py"\n', encoding="utf-8")
            for arguments in ([], [f"{package_name}/entry.py"], [str(entrypoint)]):
                with self.subTest(arguments=arguments, package=package_name):
                    namespace, _ = self.build(*arguments)
                    imported = namespace["plugin"]
                    self.assertEqual(imported.VALUE, 42)
                    self.assertEqual(imported.__package__, package_name)
                    self.assertEqual(Path(imported.__file__).resolve(), entrypoint)

    def test_mixed_namespace_and_regular_package_imports(self):
        parent = self.root / "namespace_parent"
        package = parent / "regular_child"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (parent / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
        entrypoint = package / "entry.py"
        entrypoint.write_text("from ..helper import VALUE\n", encoding="utf-8")
        self.manifest.write_text('entrypoint = "namespace_parent/regular_child/entry.py"\n', encoding="utf-8")
        namespace, _ = self.build()
        self.assertEqual(namespace["plugin"].VALUE, 42)
        self.assertEqual(namespace["plugin"].__package__, "namespace_parent.regular_child")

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
            self.assertEqual(ctx.data_folder, Path("data"))
            called.append("unload")

        self.ctx.get_data_folder.return_value = "data"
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
