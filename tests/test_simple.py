import importlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

# Generated bindings use this runtime in Wasm; CPython tests mock host calls.
sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from componentize_py_types import Err, Ok
from pumpkin_api import impl
from pumpkin_api import simple
from pumpkin_plugin_build import main, read_metadata
from wit.imports.pumpkin.plugin_v0_2 import (
    command, common, event, item_stack, permission, player, scheduler, text,
)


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
        handlers = patch.object(impl, "_EVENT_HANDLERS", {})
        handlers.start()
        self.addCleanup(handlers.stop)
        for name in ("_COMMAND_HANDLERS", "_COMMAND_SUGGESTION_HANDLERS", "_TASK_HANDLERS"):
            handler_table = patch.object(impl, name, {})
            handler_table.start()
            self.addCleanup(handler_table.stop)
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

    async def load_listener(self, callback, *args, **options):
        def on_load():
            simple.listen(*args, callback, **options)
            self.ctx.register_event.assert_not_called()

        self.register(on_load=on_load)
        await self.world.on_load(self.ctx)
        self.ctx.register_event.assert_called_once()
        return self.ctx.register_event.call_args.args[0]

    async def test_event_writes_back_once(self):
        raw_player = Mock(spec=player.Player)
        raw_player.get_name.return_value = "Alice"
        previous = Mock(spec=text.TextComponent)
        replacement = Mock(spec=text.TextComponent)
        data = event.PlayerJoinEvent(raw_player, previous, False)
        raw_event = Mock(get_player_join=Mock(return_value=data))
        raw_server = Mock()

        def on_player_join(evt):
            self.assertIs(evt.raw, raw_event)
            self.assertIs(evt.server.raw, raw_server)
            self.assertEqual(evt.player.name, "Alice")
            self.assertIs(evt.player.server, evt.server)
            evt.join_message = "Welcome"
            evt.cancel()

        handler_id = await self.load_listener(on_player_join, priority=simple.Priority.LOW)
        self.ctx.register_event.assert_called_once_with(
            handler_id, simple.EventType.PLAYER_JOIN, simple.Priority.LOW, True
        )
        with patch.object(text.TextComponent, "text", return_value=replacement) as convert:
            await self.world.handle_event(handler_id, raw_server, raw_event)
            convert.assert_called_once_with("Welcome")
        raw_event.get_player_join.assert_called_once_with()
        raw_event.set_player_join.assert_called_once_with(data)
        self.assertIs(data.join_message, replacement)
        self.assertTrue(data.cancelled)

    async def test_event_list_mutations_write_back_once(self):
        original, added, extra = (Mock(spec=player.Player) for _ in range(3))
        data = event.PlayerChatEvent(Mock(spec=player.Player), "Hello", [original], None, False)
        raw_event = Mock(get_player_chat=Mock(return_value=data))

        async def callback(evt):
            recipients = evt.recipients
            self.assertIs(recipients[0].raw, original)
            recipients.append(simple.Player(added))
            self.assertEqual([p.raw for p in evt.recipients], [original, added])
            evt.recipients += [simple.Player(extra)]
            del recipients[0]
            raw_event.set_player_chat.assert_not_called()

        handler_id = await self.load_listener(callback, "player-chat")
        await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_player_chat.assert_called_once_with(data)
        self.assertEqual(data.recipients, [added, extra])

    def test_nested_event_record_mutation(self):
        for blocking in (True, False):
            with self.subTest(blocking=blocking):
                position = common.BlockPos(1, 2, 3)
                data = event.BlockFertilizeEvent(
                    common.BlockPos(0, 0, 0), Mock(), None, [(position, 5)], False
                )
                raw = Mock(get_block_fertilize=Mock(return_value=data))
                wrapped = simple.Event(raw, None, simple.EventType.BLOCK_FERTILIZE, blocking)
                wrapped.changed_blocks[0][0].x = 7
                self.assertEqual(position.x, 1)
                if blocking:
                    wrapped._finish(commit=True)
                    raw.set_block_fertilize.assert_called_once_with(data)
                    self.assertEqual(data.changed_blocks[0][0].x, 7)
                else:
                    with self.assertRaisesRegex(RuntimeError, "non-blocking"):
                        wrapped._finish(commit=True)
                    raw.set_block_fertilize.assert_not_called()
                    self.assertEqual(data.changed_blocks[0][0].x, 1)

    async def test_blocking_event_writes_back_record_edits(self):
        position = common.BlockPos(1, 2, 3)
        data = event.BlockBreakEvent(Mock(), None, "minecraft:stone", position, 0, True, False)
        raw_event = Mock(get_block_break=Mock(return_value=data))

        def on_block_break(evt):
            evt.block_pos.x = 5
            self.assertEqual(evt.block_pos.x, 5)
            self.assertEqual(position.x, 1)
            raw_event.set_block_break.assert_not_called()

        handler_id = await self.load_listener(on_block_break)
        await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_block_break.assert_called_once_with(data)
        self.assertEqual(data.block_pos, common.BlockPos(5, 2, 3))

    async def test_nonblocking_event_rejects_record_edits(self):
        position = common.BlockPos(1, 2, 3)
        data = event.BlockBreakEvent(Mock(), None, "minecraft:stone", position, 0, True, False)
        raw_event = Mock(get_block_break=Mock(return_value=data))

        def on_block_break(evt):
            evt.block_pos.x = 5

        handler_id = await self.load_listener(on_block_break, blocking=False)
        with self.assertRaisesRegex(RuntimeError, "non-blocking listeners cannot modify events"):
            await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_block_break.assert_not_called()
        self.assertEqual(data.block_pos, common.BlockPos(1, 2, 3))

    async def test_nonblocking_event_cannot_modify(self):
        data = event.PlayerJoinEvent(Mock(spec=player.Player), Mock(spec=text.TextComponent), False)
        raw_event = Mock(get_player_join=Mock(return_value=data))

        def on_player_join(evt):
            evt.cancel()

        handler_id = await self.load_listener(on_player_join, blocking=False)
        with self.assertRaisesRegex(RuntimeError, "non-blocking"):
            await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_player_join.assert_not_called()
        self.assertFalse(data.cancelled)

    async def test_nonblocking_event_cannot_modify_a_list(self):
        recipient = Mock(spec=player.Player)
        data = event.PlayerChatEvent(Mock(spec=player.Player), "Hello", [recipient], None, False)
        raw_event = Mock(get_player_chat=Mock(return_value=data))

        def on_player_chat(evt):
            evt.recipients.clear()

        handler_id = await self.load_listener(on_player_chat, blocking=False)
        with self.assertRaisesRegex(RuntimeError, "non-blocking listeners cannot modify events"):
            await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_player_chat.assert_not_called()
        self.assertEqual(data.recipients, [recipient])

    async def test_failing_listener_discards_list_mutations(self):
        recipient = Mock(spec=player.Player)
        data = event.PlayerChatEvent(Mock(spec=player.Player), "Hello", [recipient], None, False)
        raw_event = Mock(get_player_chat=Mock(return_value=data))
        captured = []

        def on_player_chat(evt):
            captured.append(evt)
            evt.recipients.clear()
            raise ValueError("failed")

        handler_id = await self.load_listener(on_player_chat)
        with self.assertRaisesRegex(ValueError, "failed"):
            await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_player_chat.assert_not_called()
        self.assertEqual(data.recipients, [recipient])
        with self.assertRaisesRegex(RuntimeError, "event callback has already finished"):
            self.assertEqual(captured[0].recipients, [])

    async def test_read_only_listener_avoids_writeback(self):
        recipient = Mock(spec=player.Player)
        data = event.PlayerChatEvent(Mock(spec=player.Player), "Hello", [recipient], None, False)
        raw_event = Mock(get_player_chat=Mock(return_value=data))

        def on_player_chat(evt):
            self.assertEqual([p.raw for p in evt.recipients], [recipient])

        handler_id = await self.load_listener(on_player_chat)
        await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_player_chat.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "register commands, permissions and listeners in on_load"):
            simple.listen(on_player_chat)

    async def test_inventory_event_wraps_and_writes_back_items(self):
        stack = Mock(spec=item_stack.ItemStack)
        data = event.InventoryClickEvent(
            Mock(spec=player.Player), None, common.ClickType.LEFT, 0, 0, stack, None, 0, False
        )
        raw_event = Mock(get_inventory_click=Mock(return_value=data))

        def on_inventory_click(evt):
            self.assertIsInstance(evt.clicked_item, simple.Item)
            self.assertIs(evt.clicked_item.raw, stack)
            evt.cursor = evt.clicked_item

        handler_id = await self.load_listener(on_inventory_click)
        await self.world.handle_event(handler_id, Mock(), raw_event)
        raw_event.set_inventory_click.assert_called_once_with(data)
        self.assertIs(data.cursor, stack)

    async def test_context_recipes_uses_plugin_namespace(self):
        def on_load(ctx):
            recipes = ctx.recipes
            self.assertIsInstance(recipes, simple.Recipes)
            self.assertEqual(recipes.namespace, "test-plugin")
            self.assertIs(recipes.raw, self.ctx.get_server.return_value.get_recipe_manager.return_value)

        self.register(on_load=on_load)
        await self.world.on_load(self.ctx)

    async def test_simple_command_and_lifecycle(self):
        called = []

        def hello(sender):
            called.append(sender.name)

        def on_load():
            simple.register_command(hello, aliases=["hi"])

        def on_unload():
            called.append("unload")

        self.register(on_load=on_load, on_unload=on_unload)
        self.ctx.register_command = AsyncMock()
        with patch.object(command, "Command") as constructor:
            await self.world.on_load(self.ctx)
            constructor.assert_called_once_with(["hello", "hi"], "")
            self.ctx.register_command.assert_awaited_once_with(constructor.return_value, "test-plugin:hello")
            self.ctx.register_permission.assert_called_once()
            definition = self.ctx.register_permission.call_args.args[0]
            self.assertEqual(definition.node, "test-plugin:hello")
            self.assertIsInstance(definition.default, permission.PermissionDefault_Allow)
            handler_id = constructor.return_value.execute_with_handler_id.call_args.args[0]
            sender = Mock(get_name=Mock(return_value="Console"))
            self.assertEqual(await self.world.handle_command(handler_id, sender, Mock(), Mock()), 1)
        await self.world.on_unload(self.ctx)
        self.assertEqual(called, ["Console", "unload"])

    async def test_arguments_and_player_sender(self):
        called = []

        async def greet(sender: simple.Player, count: int, target: simple.Player):
            self.assertIs(sender.server, target.server)
            self.assertIsInstance(sender.server, simple.Server)
            called.append((sender.name, count, target.name))
            return 3

        self.register(on_load=lambda: simple.register_command("greet", greet, default="op"))
        source = Mock(spec=player.Player)
        source.get_name.return_value = "Alice"
        target = Mock(spec=player.Player)
        target.get_name.return_value = "Bob"
        args = Mock()
        args.get_value.side_effect = {
            "count": command.Arg_Num(Ok(command.Number_Int32(2))),
            "target": command.Arg_Players([target]),
        }.__getitem__
        sender = Mock(as_player=Mock(return_value=source))
        self.ctx.register_command = AsyncMock()
        with patch.object(command, "Command"), patch.object(command, "CommandNode") as nodes:
            await self.world.on_load(self.ctx)
            self.assertEqual(nodes.argument.call_count, 2)
            handler_id = nodes.argument.return_value.execute_with_handler_id.call_args.args[0]
            self.assertEqual(await self.world.handle_command(handler_id, sender, Mock(), args), 3)
            self.assertEqual(called, [("Alice", 2, "Bob")])
            sender.as_player.return_value = None
            with patch.object(text.TextComponent, "text") as component, self.assertRaises(Err) as error:
                await self.world.handle_command(handler_id, sender, Mock(), args)
            component.assert_called_once_with("Only players can use this command.")
            self.assertIsInstance(error.exception.value, command.CommandError_CommandFailed)

    def test_every_event_has_a_generated_access_pair(self):
        for kind in simple.EventType:
            name = kind.name.lower()
            with self.subTest(kind=kind):
                self.assertTrue(hasattr(event.Event, "get_" + name))
                self.assertTrue(hasattr(event.Event, "set_" + name))

    def test_invalid_task_signatures_name_callback_and_example(self):
        def keyword_only(*, server):
            pass

        def with_default(server=None):
            pass

        with self.assertRaisesRegex(TypeError, r"keyword_only.*positional.*def announce\(server\):"):
            simple.later(20, keyword_only)
        with self.assertRaisesRegex(TypeError, r"with_default.*default.*def announce\(server\):"):
            simple.repeat(20, with_default)

    def test_invalid_ipc_signatures_name_callback_and_example(self):
        def keyword_only(sender, *, data):
            pass

        def with_default(sender, data=None):
            pass

        for callback, reason in ((keyword_only, "positional"), (with_default, "default")):
            with self.subTest(callback=callback):
                with self.assertRaisesRegex(
                    TypeError, rf"{callback.__name__}.*{reason}.*def echo\(sender, data\):"
                ):
                    simple.register_ipc(callback)

    def test_unknown_event_names_suggest_a_valid_example(self):
        def on_player_jojn(event):
            pass

        with self.assertRaisesRegex(ValueError, "on_player_jojn.*on_player_join"):
            simple.listen(on_player_jojn)
        with self.assertRaisesRegex(ValueError, "player-jojn.*on_player_join"):
            simple.listen("player-jojn", on_player_jojn)

    def test_invalid_listener_signatures_name_callback_and_example(self):
        def keyword_only(*, event):
            pass

        def with_default(event=None):
            pass

        for callback, reason in ((keyword_only, "positional"), (with_default, "default")):
            with self.subTest(callback=callback):
                with self.assertRaisesRegex(
                    TypeError, rf"{callback.__name__}.*{reason}.*def on_player_join\(event\):"
                ):
                    simple.listen("player_join", callback)

    def test_events_resolve_type_hints_once_per_record_type(self):
        simple._event_fields.cache_clear()
        self.addCleanup(simple._event_fields.cache_clear)
        join = event.PlayerJoinEvent(Mock(spec=player.Player), Mock(spec=text.TextComponent), False)
        raw = Mock(get_player_join=Mock(return_value=join))
        with patch.object(simple, "get_type_hints", wraps=simple.get_type_hints) as resolve:
            for _ in range(2):
                wrapped = simple.Event(raw, None, simple.EventType.PLAYER_JOIN, True)
                self.assertFalse(wrapped.cancelled)
            resolve.assert_called_once_with(event.PlayerJoinEvent)

    async def test_tasks_cleanup_and_cancel(self):
        self.register()
        callback = Mock()
        with patch.object(scheduler, "schedule_delayed_task", return_value=9) as schedule:
            task = simple.later(20, lambda: callback())
            handler_id = schedule.call_args.args[0]
            schedule.assert_called_once_with(handler_id, 20)
            await self.world.handle_task(handler_id, Mock())
            callback.assert_called_once_with()
            self.assertEqual(impl._TASK_HANDLERS, {})
            self.assertEqual(task.id, 9)
        with patch.object(scheduler, "schedule_repeating_task", return_value=10) as schedule, patch.object(
            scheduler, "cancel_task"
        ) as cancel:
            task = simple.repeat(20, lambda: callback(), delay=3)
            schedule.assert_called_once_with(schedule.call_args.args[0], 3, 20)
            task.cancel()
            cancel.assert_called_once_with(10)
            self.assertEqual(impl._TASK_HANDLERS, {})
