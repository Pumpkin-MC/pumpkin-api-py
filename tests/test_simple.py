"""Exercise the SDK with generated WIT types and mocked host imports."""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

# The runtime is provided by componentize-py inside Wasm; imports alone need a stub
# when testing the generated host interfaces on CPython.
sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from componentize_py_types import Err, Ok
from pumpkin_api import impl
from pumpkin_api import simple as api
from pumpkin_plugin_build import read_metadata, _build_entrypoint_wrapper
from wit.imports.pumpkin.plugin_v0_2 import command, event, player, text, scheduler


METADATA = {
    "name": "test-plugin", "version": "1.0.0", "authors": ["you"],
    "description": "", "dependencies": [], "permissions": [],
}


class MetadataTests(unittest.TestCase):
    def test_metadata_defaults_and_author(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "metadata.yml"
            path.write_text('author: Rennex\nversion: "1.0.0"\n', encoding="utf-8")
            value = read_metadata(path, "test")
            self.assertEqual(value["name"], "test")
            self.assertEqual(value["authors"], ["Rennex"])
            self.assertEqual(value["dependencies"], [])
            wrapper = _build_entrypoint_wrapper("example.main", directory, value)
            body = (Path(directory) / (wrapper + ".py")).read_text()
            compile(body, wrapper, "exec")
            self.assertIn("register_script(_app,", body)

    def test_invalid_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "metadata.yml"
            for content in ("descriptioin: typo", "permissions: admin", "author: 123"):
                path.write_text(content, encoding="utf-8")
                with self.subTest(content=content), self.assertRaises(ValueError):
                    read_metadata(path, "test")


class ScriptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        impl._PLUGIN_INSTANCE = None
        impl._COMMAND_HANDLERS.clear()
        impl._EVENT_HANDLERS.clear()
        impl._TASK_HANDLERS.clear()

    def tearDown(self):
        impl._PLUGIN_INSTANCE = None
        impl._COMMAND_HANDLERS.clear()
        impl._EVENT_HANDLERS.clear()
        impl._TASK_HANDLERS.clear()

    def plugin(self, **callbacks):
        api.register_script(types.SimpleNamespace(**callbacks), METADATA)
        return impl._PLUGIN_INSTANCE

    async def test_simple_command_and_lifecycle(self):
        called = []
        def hello(sender):
            called.append(sender.name)
        def load():
            api.register_command(hello, aliases=["hi"])
        def shutdown():
            called.append("shutdown")
        plugin = self.plugin(on_load=load, on_shutdown=shutdown)
        ctx = Mock(register_command=AsyncMock())
        with patch.object(command, "Command") as constructor:
            await plugin.on_load(ctx)
            constructor.assert_called_once_with(["hello", "hi"], "")
            handler = next(iter(impl._COMMAND_HANDLERS.values()))
            self.assertEqual(await handler(Mock(get_name=Mock(return_value="Console")), Mock(), Mock()), 1)
            ctx.register_command.assert_awaited_once_with(constructor.return_value, "test-plugin:hello")
            ctx.register_permission.assert_called_once()
        await plugin.on_unload(ctx)
        self.assertEqual(called, ["Console", "shutdown"])

    async def test_arguments_and_player_sender(self):
        called = []
        async def greet(sender: api.Player, count: int, target: api.Player):
            self.assertIs(sender.server, target.server)
            self.assertIsInstance(sender.server, api.Server)
            called.append((sender.name, count, target.name))
            return 3
        def load():
            api.register_command("greet", greet, default="op")
        plugin = self.plugin(on_load=load)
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
        ctx = Mock(register_command=AsyncMock())
        with patch.object(command, "Command"), patch.object(command, "CommandNode") as nodes:
            await plugin.on_load(ctx)
            self.assertEqual(nodes.argument.call_count, 2)
            handler = next(iter(impl._COMMAND_HANDLERS.values()))
            self.assertEqual(await handler(sender, Mock(), args), 3)
            self.assertEqual(called, [("Alice", 2, "Bob")])
            sender.as_player.return_value = None
            with patch.object(text.TextComponent, "text", return_value=Mock()), self.assertRaises(Err):
                await handler(sender, Mock(), args)

    async def test_event_writes_back_once(self):
        raw_player = Mock(spec=player.Player)
        raw_player.get_name.return_value = "Alice"
        previous = Mock(spec=text.TextComponent)
        replacement = Mock(spec=text.TextComponent)
        data = event.PlayerJoinEvent(raw_player, previous, False)
        raw_event = Mock(get_player_join=Mock(return_value=data))
        def on_player_join(evt):
            self.assertEqual(evt.player.name, "Alice")
            self.assertIs(evt.player.server, evt.server)
            evt.join_message = "Welcome"
            evt.cancel()
        def load():
            api.listen(on_player_join)
        plugin = self.plugin(on_load=load)
        ctx = Mock()
        await plugin.on_load(ctx)
        with patch.object(text.TextComponent, "text", return_value=replacement) as convert:
            handler = next(iter(impl._EVENT_HANDLERS.values()))
            await handler(Mock(), raw_event)
            convert.assert_called_once_with("Welcome")
        raw_event.set_player_join.assert_called_once_with(data)
        self.assertIs(data.join_message, replacement)
        self.assertTrue(data.cancelled)

    async def test_event_list_mutations_write_back_once(self):
        original, added, extra = (Mock(spec=player.Player) for _ in range(3))
        data = event.PlayerChatEvent(Mock(spec=player.Player), "Hello", [original], None, False)
        raw_event = Mock(get_player_chat=Mock(return_value=data))

        async def on_player_chat(evt):
            recipients = evt.recipients
            self.assertIs(recipients[0].raw, original)
            recipients.append(api.Player(added))
            self.assertEqual([p.raw for p in evt.recipients], [original, added])
            evt.recipients += [api.Player(extra)]
            del recipients[0]
            raw_event.set_player_chat.assert_not_called()

        plugin = self.plugin(on_load=lambda: api.listen(on_player_chat))
        await plugin.on_load(Mock())
        await next(iter(impl._EVENT_HANDLERS.values()))(Mock(), raw_event)
        raw_event.set_player_chat.assert_called_once_with(data)
        self.assertEqual(data.recipients, [added, extra])

    async def test_nonblocking_event_cannot_modify(self):
        raw_event = Mock(get_player_join=Mock(return_value=event.PlayerJoinEvent(
            Mock(spec=player.Player), Mock(spec=text.TextComponent), False
        )))
        def on_player_join(evt):
            evt.cancel()
        plugin = self.plugin(on_load=lambda: api.listen(on_player_join, blocking=False))
        await plugin.on_load(Mock())
        handler = next(iter(impl._EVENT_HANDLERS.values()))
        with self.assertRaises(RuntimeError):
            await handler(Mock(), raw_event)
        raw_event.set_player_join.assert_not_called()

    async def test_nonblocking_event_cannot_modify_a_list(self):
        data = event.PlayerCommandSendEvent(Mock(spec=player.Player), ["home"])
        raw_event = Mock(get_player_command_send=Mock(return_value=data))

        def on_player_command_send(evt):
            evt.commands.clear()

        plugin = self.plugin(on_load=lambda: api.listen(on_player_command_send, blocking=False))
        await plugin.on_load(Mock())
        with self.assertRaisesRegex(RuntimeError, "non-blocking listeners cannot modify events"):
            await next(iter(impl._EVENT_HANDLERS.values()))(Mock(), raw_event)
        raw_event.set_player_command_send.assert_not_called()
        self.assertEqual(data.commands, ["home"])

    async def test_failing_listener_discards_list_mutations(self):
        data = event.PlayerCommandSendEvent(Mock(spec=player.Player), ["home"])
        raw_event = Mock(get_player_command_send=Mock(return_value=data))

        def on_player_command_send(evt):
            evt.commands.clear()
            raise ValueError("failed")

        plugin = self.plugin(on_load=lambda: api.listen(on_player_command_send))
        await plugin.on_load(Mock())
        with self.assertRaisesRegex(ValueError, "failed"):
            await next(iter(impl._EVENT_HANDLERS.values()))(Mock(), raw_event)
        raw_event.set_player_command_send.assert_not_called()
        self.assertEqual(data.commands, ["home"])

    async def test_read_only_listener_avoids_writeback(self):
        data = event.PlayerCommandSendEvent(Mock(spec=player.Player), ["home"])
        raw_event = Mock(get_player_command_send=Mock(return_value=data))

        def on_player_command_send(evt):
            self.assertEqual(evt.commands, ["home"])

        plugin = self.plugin(on_load=lambda: api.listen(on_player_command_send))
        await plugin.on_load(Mock())
        await next(iter(impl._EVENT_HANDLERS.values()))(Mock(), raw_event)
        raw_event.set_player_command_send.assert_not_called()

    async def test_tasks_cleanup_and_cancel(self):
        self.plugin()
        callback = Mock()
        with patch.object(scheduler, "schedule_delayed_task", return_value=9):
            task = api.later(20, lambda: callback())
            await next(iter(impl._TASK_HANDLERS.values()))(Mock())
            callback.assert_called_once()
            self.assertEqual(impl._TASK_HANDLERS, {})
            self.assertEqual(task.id, 9)
        with patch.object(scheduler, "schedule_repeating_task", return_value=10), patch.object(
            scheduler, "cancel_task"
        ) as cancel:
            repeat = api.repeat(20, lambda: None)
            repeat.cancel()
            cancel.assert_called_once_with(10)
            self.assertEqual(impl._TASK_HANDLERS, {})

    def test_every_event_has_a_generated_access_pair(self):
        for kind in event.EventType:
            name = kind.name.lower()
            with self.subTest(kind=kind):
                self.assertTrue(hasattr(event.Event, "get_" + name))
                self.assertTrue(hasattr(event.Event, "set_" + name))

    def test_inventory_iteration_ends_at_size(self):
        raw = Mock(get_size=Mock(return_value=2), get_item=Mock(return_value=None))
        wrapped = api.Inventory(raw)
        self.assertEqual(list(wrapped), [None, None])
        self.assertIsNone(wrapped[-1])
        with self.assertRaises(IndexError):
            wrapped[2]

    def test_player_max_health_can_be_set(self):
        raw = Mock(spec=player.Player)
        wrapped = api.Player(raw)
        wrapped.max_health = 32.5
        raw.set_max_health.assert_called_once_with(32.5)
        raw.set_health.assert_not_called()

    async def test_player_inventory_and_messages(self):
        raw_player = Mock(spec=player.Player)
        component = Mock(spec=text.TextComponent)
        with patch.object(text.TextComponent, "text", return_value=component):
            wrapped = api.Player(raw_player)
            wrapped.send_message("Hello", color="green", bold=True)
            component.bold.assert_called_once_with(True)
            raw_player.send_system_message.assert_called_once_with(component, False)
        raw_player.get_position.return_value = (1, 2, 3)
        self.assertEqual(wrapped.position.distance((1, 2, 4)), 1)
        await wrapped.teleport((0, 64, 0))
        raw_player.teleport.assert_awaited_once_with((0, 64, 0), None, None, raw_player.get_world.return_value)


if __name__ == "__main__":
    unittest.main()
