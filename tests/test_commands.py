"""Command tree and permission regression tests using generated WIT types."""

import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.modules.setdefault("componentize_py_runtime", types.ModuleType("componentize_py_runtime"))

from componentize_py_types import Err, Ok
from pumpkin_api import impl, simple as api
from wit.imports.pumpkin.plugin_v0_2 import command, common, logging, permission, player, server, text


class Node:
    def __init__(self, name, argument_type=None):
        self.name = name
        self.argument_type = argument_type
        self.children = {}
        self.handler = None
        self.suggestion = None

    @classmethod
    def argument(cls, name, argument_type):
        return cls(name, argument_type)

    @classmethod
    def literal(cls, name):
        return cls(name)

    def execute_with_handler_id(self, handler):
        self.handler = handler

    def suggest_with_handler_id(self, handler):
        self.suggestion = handler

    def then(self, child):
        if child.name in self.children:
            raise AssertionError("duplicate native node")
        self.children[child.name] = child


class Root(Node):
    def __init__(self, names, description):
        super().__init__(names[0])
        self.names = names
        self.description = description


class CommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.previous = impl._PLUGIN_INSTANCE
        impl._PLUGIN_INSTANCE = None
        impl._COMMAND_HANDLERS.clear()
        impl._COMMAND_SUGGESTION_HANDLERS.clear()
        self.addCleanup(setattr, impl, "_PLUGIN_INSTANCE", self.previous)
        self.addCleanup(impl._COMMAND_HANDLERS.clear)
        self.addCleanup(impl._COMMAND_SUGGESTION_HANDLERS.clear)
        self.ctx = Mock(register_command=AsyncMock())
        self.raw_player = Mock(spec=player.Player)
        self.sender = Mock(spec=command.CommandSender)
        self.sender.as_player.return_value = self.raw_player
        self.sender.has_permission.return_value = True
        self.raw_server = Mock(spec=server.Server)

    async def register(self, callback, *, name="HomePlugin"):
        api.register_script(types.SimpleNamespace(on_load=callback), {
            "name": name, "version": "1.0.0", "description": "",
            "authors": [], "dependencies": [], "permissions": [],
        })
        with patch.object(command, "Command", Root), patch.object(command, "CommandNode", Node):
            await impl._PLUGIN_INSTANCE.on_load(self.ctx)
        return {call.args[0].name: call.args[0] for call in self.ctx.register_command.await_args_list}

    async def dispatch(self, node, **arguments):
        consumed = Mock(get_value=Mock(side_effect=arguments.__getitem__))
        return await impl.WitWorldImpl().handle_command(node.handler, self.sender, self.raw_server, consumed)

    async def test_subcommands_optional_arguments_and_permissions(self):
        calls = []
        def home(p: api.Player, name: str = "spawn"):
            calls.append(("home", name))
        def sethome(p: api.Player, name: str):
            calls.append(("set", name))
        def load():
            self.assertEqual(api.register_permission("use", default="allow"), "HomePlugin:use")
            api.register_permission("manage", default=api.PermissionLevel.THREE, children={"use": True})
            api.register_command("home", home, aliases=["h"], permission="use",
                                 suggestions={"name": ["spawn", "base", "big home"]})
            api.register_command("home set", sethome, permission="manage")
        roots = await self.register(load)
        root = roots["home"]
        self.assertEqual(root.names, ["home", "h"])
        self.assertEqual(self.ctx.register_command.await_args.args[1], "HomePlugin:use")
        registered = {call.args[0].node: call.args[0] for call in self.ctx.register_permission.call_args_list}
        self.assertEqual(registered["HomePlugin:manage"].default.value, api.PermissionLevel.THREE)
        self.assertEqual(registered["HomePlugin:manage"].children,
                         [permission.PermissionChild("HomePlugin:use", True)])
        self.assertEqual(await self.dispatch(root), 1)
        self.assertEqual(await self.dispatch(root.children["name"], name=command.Arg_Simple("base")), 1)
        branch = root.children["set"].children["name"]
        self.sender.has_permission.return_value = False
        with self.assertRaises(Err) as error:
            await self.dispatch(branch, name=command.Arg_Simple("secret"))
        self.assertIsInstance(error.exception.value, command.CommandError_PermissionDenied)
        self.sender.has_permission.assert_awaited_with("HomePlugin:manage")
        self.sender.has_permission.return_value = True
        await self.dispatch(branch, name=command.Arg_Simple("secret"))
        self.assertEqual(calls, [("home", "spawn"), ("home", "base"), ("set", "secret")])
        request = command.SuggestionRequest("home b", 6, 5, "b")
        result = await impl._COMMAND_SUGGESTION_HANDLERS[root.children["name"].suggestion](
            self.sender, self.raw_server, request
        )
        self.assertEqual([value.value for value in result.values], ["base", '"big home"'])

    async def test_subcommand_only_root_and_dynamic_suggestions(self):
        observed = []
        def names(p, partial):
            observed.append((p.server.raw, partial))
            return ["alpha", "apple", "banana", "apple"]
        def setwarp(p: api.Player, name: str):
            pass
        def load():
            api.register_command("tools warp set", setwarp, default="op",
                                 suggestions={"name": names})
        root = (await self.register(load))["tools"]
        self.assertIsNone(root.handler)
        self.assertEqual(root.names, ["tools"])
        definitions = {call.args[0].node: call.args[0] for call in self.ctx.register_permission.call_args_list}
        self.assertIsInstance(definitions["HomePlugin:tools"].default, permission.PermissionDefault_Allow)
        self.assertIsInstance(definitions["HomePlugin:tools.warp.set"].default, permission.PermissionDefault_Op)
        node = root.children["warp"].children["set"].children["name"]
        handler = impl._COMMAND_SUGGESTION_HANDLERS[node.suggestion]
        request = command.SuggestionRequest("tools warp set a", 16, 15, "a")
        self.sender.has_permission.return_value = False
        self.assertEqual((await handler(self.sender, self.raw_server, request)).values, [])
        self.sender.has_permission.return_value = True
        results = await handler(self.sender, self.raw_server, request)
        self.assertEqual([value.value for value in results.values], ["alpha", "apple"])
        self.assertEqual(observed, [(self.raw_server, "a")])

    async def test_public_subcommand_rejected_under_restricted_root(self):
        for root_options, child_options in (
            ({"default": "op"}, {}),
            ({"default": "deny"}, {"default": "allow"}),
            ({"permission": "other:manage"}, {"permission": "public"}),
        ):
            with self.subTest(root=root_options, child=child_options), patch.object(
                impl, "_PLUGIN_INSTANCE", None
            ):
                def load():
                    api.register_command("warp list", lambda: None, **child_options)
                    api.register_command("warp", lambda: None, **root_options)
                    api.register_permission("public", default="allow")

                with self.assertRaisesRegex(ValueError, "/warp list is public, but /warp requires permission"):
                    await self.register(load)
                self.ctx.register_permission.assert_not_called()
                self.ctx.register_command.assert_not_awaited()

    async def test_subcommand_descriptions_are_in_root_help(self):
        def load():
            api.register_permission("manage", default="op")
            api.register_command("warp", lambda: None, description="Travel to saved places")
            api.register_command("warp set", lambda: None, description="Save a place", permission="manage")
            api.register_command("warp set public", lambda: None, description="Save a shared place")
            api.register_command("warp list", lambda: None)
            api.register_command("home set", lambda: None, description="Set your home")
            api.register_command("home list", lambda: None, description="List your homes")

        roots = await self.register(load)
        self.assertEqual(roots["warp"].description, "Travel to saved places\n"
                         "/warp set - Save a place\n"
                         "/warp set public - Save a shared place")
        self.assertEqual(roots["home"].description, "/home set - Set your home\n"
                         "/home list - List your homes")

    async def test_typed_arguments_and_numeric_bounds(self):
        calls = []
        def move(p: api.Player, where: api.Position, targets: list[api.Player],
                 level: int = 1, words: api.GreedyText = ""):
            calls.append((where, targets, level, words))
        def load():
            api.register_command(move, bounds={"level": (1, 5)})
        root = (await self.register(load, name="Mixed Case"))["move"]
        definition = self.ctx.register_permission.call_args.args[0]
        self.assertEqual(definition.node, "Mixed Case:move")
        where = root.children["where"]
        targets = where.children["targets"]
        level = targets.children["level"]
        words = level.children["words"]
        self.assertIsInstance(where.argument_type, command.ArgumentType_Position3d)
        self.assertIsInstance(targets.argument_type, command.ArgumentType_Players)
        self.assertEqual(level.argument_type.value, (1, 5))
        self.assertEqual(words.argument_type.value, command.StringType.GREEDY)
        arguments = {"where": command.Arg_Pos3d((1, 2, 3)), "targets": command.Arg_Players([self.raw_player])}
        await self.dispatch(targets, **arguments)
        await self.dispatch(words, **arguments, level=command.Arg_Num(Ok(command.Number_Int32(3))),
                            words=command.Arg_Simple("hello there"))
        self.assertEqual(calls[0][0], api.Position(1, 2, 3))
        self.assertEqual(calls[0][1][0].raw, self.raw_player)
        self.assertEqual(calls[0][2:], (1, ""))
        self.assertEqual(calls[1][2:], (3, "hello there"))

    async def test_high_level_and_raw_commands_can_coexist(self):
        calls = []
        def hello(sender):
            calls.append("high-level")
        def raw_hello(sender, server, args):
            self.assertIs(sender, self.sender)
            self.assertIs(server, self.raw_server)
            calls.append("raw")
            return 1
        def load(ctx):
            api.register_command(hello)
            api.register_permission("raw", default="allow")
            cmd = command.Command(["rawhello"], "Native")
            cmd.execute_with_handler_id(ctx.raw_command_handler(raw_hello))
            ctx.register_raw_command(cmd, permission="raw")
        roots = await self.register(load)
        await self.dispatch(roots["hello"])
        await self.dispatch(roots["rawhello"])
        self.assertEqual(calls, ["high-level", "raw"])
        self.assertEqual(self.ctx.register_command.await_args_list[-1].args[1], "HomePlugin:raw")
        self.assertEqual(self.ctx.mock_calls[0][0], "register_permission")

    async def test_unexpected_command_errors_log_tracebacks_and_keep_usage_errors(self):
        def broken():
            raise RuntimeError("private details")

        def greet(sender, target: api.Player):
            pass

        def load():
            api.register_command(broken)
            api.register_command(greet)

        roots = await self.register(load)
        with patch.object(logging, "log") as log, patch.object(text.TextComponent, "text") as component:
            with self.assertRaises(Err) as error:
                await self.dispatch(roots["broken"])
            self.assertIs(error.exception.value.value, component.return_value)
            component.assert_called_once_with("An internal error occurred while running this command.")
            component.return_value.color_named.assert_called_once_with(common.NamedColor.RED)
            log.assert_called_once()
            level, details = log.call_args.args
            self.assertIs(level, logging.Level.ERROR)
            self.assertIn("Traceback (most recent call last):", details)
            self.assertIn("RuntimeError: private details", details)

            log.reset_mock()
            component.reset_mock()
            with self.assertRaises(Err) as error:
                await self.dispatch(roots["greet"].children["target"], target=command.Arg_Players([]))
            self.assertIsInstance(error.exception.value, command.CommandError_CommandFailed)
            component.assert_called_once_with("Select exactly one player.")
            log.assert_not_called()

    async def test_legacy_command_errors_still_return_the_traceback(self):
        def broken(sender, server, args):
            raise RuntimeError("legacy details")

        impl.register_plugin(impl.Plugin)
        root = Root(["broken"], "Legacy")
        await impl._PLUGIN_INSTANCE.register_command(self.ctx, root, broken)
        with patch.object(logging, "log") as log, patch.object(text.TextComponent, "text") as component:
            with self.assertRaises(Err) as error:
                await self.dispatch(root)
            self.assertIsInstance(error.exception.value, command.CommandError_CommandFailed)
            self.assertIs(error.exception.value.value, component.return_value)
            component.assert_called_once()
            details = component.call_args.args[0]
            self.assertIn("Traceback (most recent call last):", details)
            self.assertIn("RuntimeError: legacy details", details)
            component.return_value.color_named.assert_not_called()
            log.assert_not_called()

    async def test_literal_argument_name_conflict(self):
        def route(sender, target: str):
            pass

        def literal(sender):
            pass

        def load():
            for first, second in (
                (("tool", route), ("tool target", literal)),
                (("other target", literal), ("other", route)),
                (("group nested", route), ("group nested target", literal)),
            ):
                api.register_command(*first)
                with self.assertRaisesRegex(ValueError, "conflicts with argument name: target"):
                    api.register_command(*second)

        await self.register(load)

    async def test_missing_argument_annotation_suggests_a_type(self):
        def greet(sender, name):
            pass

        with self.assertRaisesRegex(
            TypeError, r"greet.*type annotation.*'name'.*name: str.*Supported types:"
        ):
            await self.register(lambda: api.register_command(greet))

    async def test_invalid_permission_default_lists_choices(self):
        with self.assertRaisesRegex(ValueError, r"'ops'.*'allow'.*'deny'.*'op'.*0-4"):
            await self.register(lambda: api.register_permission("manage", default="ops"))

    async def test_invalid_declarations(self):
        def foo(p, num: int):
            pass
        def greedy(p, text: api.GreedyText, other: str):
            pass
        def load():
            with self.assertRaises(ValueError):
                api.register_command("foo", foo, bounds={"num": (5, 1)})
            with self.assertRaises(ValueError):
                api.register_command("foo", foo, suggestions={"unknown": []})
            with self.assertRaises(TypeError):
                api.register_command(greedy)
            with self.assertRaises(ValueError):
                api.register_permission("foreign:admin")
            api.register_command("foo", foo, aliases=["f"])
            with self.assertRaises(ValueError):
                api.register_command("foo", foo)
            with self.assertRaises(ValueError):
                api.register_command("f", foo)
            with self.assertRaises(ValueError):
                api.register_command("foo bar", foo, aliases=["fb"])
            with self.assertRaises(ValueError):
                api.register_command("baz", foo, permission="manage", default="op")
        await self.register(load)


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_player_sender_and_registry(self):
        raw = Mock(spec=player.Player)
        p = api.Player(raw)
        p.grant_permission("HomePlugin:manage")
        raw.set_permission.assert_called_with("HomePlugin:manage", True)
        p.deny_permission("HomePlugin:manage")
        raw.set_permission.assert_called_with("HomePlugin:manage", False)
        p.unset_permission("HomePlugin:manage")
        raw.unset_permission.assert_called_once_with("HomePlugin:manage")
        raw.has_permission_set.return_value = None
        self.assertIsNone(p.permission_override("HomePlugin:manage"))
        raw.get_permission_level.return_value = api.PermissionLevel.THREE
        self.assertEqual(p.permission_level, 3)
        await p.set_permission_level(2)
        raw.set_permission_level.assert_awaited_once_with(api.PermissionLevel.TWO)
        with self.assertRaises(ValueError):
            await p.set_permission_level(7)

        raw_sender = Mock(spec=command.CommandSender)
        sender = api.Sender(raw_sender, Mock())
        await sender.has_permission("HomePlugin:manage")
        raw_sender.has_permission.assert_awaited_once_with("HomePlugin:manage")
        sender.has_permission_level(api.PermissionLevel.THREE)
        raw_sender.has_permission_level.assert_called_once_with(command.PermissionLevel.THREE)
        raw_server = Mock(spec=server.Server)
        raw_server.get_all_permissions.return_value = [
            permission.Permission("HomePlugin:manage", "Manage homes",
                                  permission.PermissionDefault_Op(api.PermissionLevel.THREE),
                                  [permission.PermissionChild("HomePlugin:use", True)])
        ]
        info = api.Server(raw_server).permissions["HomePlugin:manage"]
        self.assertEqual(info.default, api.PermissionLevel.THREE)
        self.assertEqual(info.children, {"HomePlugin:use": True})


if __name__ == "__main__":
    unittest.main()
