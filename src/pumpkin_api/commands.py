"""Function-based command registration, arguments, groups and suggestions."""

import inspect
import math
import re
from dataclasses import dataclass, field
from typing import get_args, get_origin, get_type_hints

from componentize_py_types import Err, Ok
from wit.imports.pumpkin.plugin_v0_2 import command, permission

from . import impl
from .objects import BlockPosition, GameMode, Player, Position, Sender, Server
from .permissions import make_permission, qualify_permission
from .values import message


class GreedyText(str):
    """A command argument consuming the rest of the input."""


@dataclass
class _Argument:
    name: str
    annotation: object
    optional: bool
    limits: tuple = (None, None)

    def native_type(self):
        annotation = self.annotation
        if annotation is str:
            return command.ArgumentType_String(command.StringType.QUOTABLE)
        if annotation is GreedyText:
            return command.ArgumentType_String(command.StringType.GREEDY)
        if annotation is int:
            return command.ArgumentType_Integer(self.limits)
        if annotation is float:
            return command.ArgumentType_Double(self.limits)
        return _ARGUMENT_TYPES[annotation]()

    def consume(self, args, server):
        value = args.get_value(self.name)
        annotation = self.annotation
        if annotation in (str, GreedyText) and isinstance(value, (command.Arg_Simple, command.Arg_Msg)):
            return annotation(value.value)
        if annotation is bool and isinstance(value, command.Arg_Bool):
            return value.value
        if isinstance(value, command.Arg_Num) and isinstance(value.value, Ok):
            number = value.value.value
            if annotation is int and isinstance(number, command.Number_Int32):
                return number.value
            if annotation is float and isinstance(number, command.Number_Float64):
                return number.value
        if annotation in (Player, list[Player]) and isinstance(value, command.Arg_Players):
            if annotation == list[Player]:
                return [Player(raw, server) for raw in value.value]
            if len(value.value) == 1:
                return Player(value.value[0], server)
            raise Err(command.CommandError_CommandFailed(message("Select exactly one player.")))
        if annotation is Position and isinstance(value, command.Arg_Pos3d):
            return Position(*value.value)
        if annotation is BlockPosition and isinstance(value, command.Arg_BlockPos):
            return BlockPosition(value.value.x, value.value.y, value.value.z)
        if annotation is GameMode and isinstance(value, command.Arg_Gamemode):
            return value.value
        raise Err(command.CommandError_InvalidConsumption(self.name))


_ARGUMENT_TYPES = {
    bool: command.ArgumentType_Bool,
    Player: command.ArgumentType_Players,
    list[Player]: command.ArgumentType_Players,
    Position: command.ArgumentType_Position3d,
    BlockPosition: command.ArgumentType_BlockPos,
    GameMode: command.ArgumentType_Gamemode,
}


def _signature(callback, bounds):
    params = list(inspect.signature(callback).parameters.values())
    if any(p.kind not in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params):
        raise TypeError("command callbacks must use positional parameters")
    if params and params[0].default is not inspect.Parameter.empty:
        raise TypeError("the command sender cannot have a default")
    annotations = get_type_hints(callback)
    player_only = bool(params and annotations.get(params[0].name) is Player)
    arguments = []
    for index, param in enumerate(params[1:]):
        annotation = annotations.get(param.name, inspect.Parameter.empty)
        if annotation is inspect.Parameter.empty:
            raise TypeError(
                f"Command callback {callback.__name__!r} needs a type annotation for "
                f"{param.name!r}, for example {param.name}: str. Supported types: "
                "str, GreedyText, int, float, bool, Player, list[Player], Position, "
                "BlockPosition, and GameMode."
            )
        if get_origin(annotation) is list and get_args(annotation) == (Player,):
            annotation = list[Player]
        if annotation not in (str, GreedyText, int, float) and annotation not in _ARGUMENT_TYPES:
            raise TypeError(f"unsupported command argument {param.name}: {annotation}")
        if annotation is GreedyText and index != len(params) - 2:
            raise TypeError("GreedyText must be the final command argument")
        limits = bounds.get(param.name, (None, None))
        if param.name in bounds:
            if annotation not in (int, float) or len(limits) != 2:
                raise ValueError("bounds require an integer or float argument and a (minimum, maximum) pair")
            lo, hi = limits
            for value in (lo, hi):
                if value is None:
                    continue
                if annotation is int and (type(value) is not int or not -(2**31) <= value < 2**31):
                    raise ValueError("integer bounds must be signed 32-bit integers")
                if annotation is float and (type(value) not in (int, float) or not math.isfinite(value)):
                    raise ValueError("float bounds must be finite numbers")
            if lo is not None and hi is not None and lo > hi:
                raise ValueError("minimum command argument must be <= maximum")
        arguments.append(_Argument(param.name, annotation, param.default is not param.empty, tuple(limits)))
    if set(bounds) - {arg.name for arg in arguments}:
        raise ValueError("bounds reference an unknown command argument")
    return bool(params), player_only, arguments


@dataclass
class _Route:
    callback: object
    description: str
    permission: str
    automatic_permission: object
    signature: tuple
    suggestions: dict


@dataclass
class _Group:
    root: str
    aliases: list = field(default_factory=list)
    routes: dict = field(default_factory=dict)


class CommandRegistry:
    def __init__(self, namespace):
        self.namespace = namespace
        self.groups = {}

    def clear(self):
        self.groups.clear()

    def add(self, name, callback, *, description="", aliases=(), permission=None,
            default=None, bounds=None, suggestions=None):
        if not isinstance(name, str):
            raise TypeError("command path must be a string")
        path = tuple(name.split())
        if isinstance(aliases, str):
            aliases = [aliases]
        aliases = list(aliases)
        if not path or any(not isinstance(n, str) or not re.fullmatch(r"[a-z0-9_-]+", n)
                           for n in [*path, *aliases]):
            raise ValueError("command names must contain lowercase letters, numbers, underscores or hyphens")
        root, tail = path[0], path[1:]
        if tail and aliases:
            raise ValueError("aliases can only be set on the root command")
        if permission is not None and default is not None:
            raise ValueError("default only applies to automatic permissions; set it in register_permission")
        existing = self.groups.get(root)
        if existing is not None and tail in existing.routes:
            raise ValueError("duplicate command path")
        if root in aliases or len(set(aliases)) != len(aliases):
            raise ValueError("duplicate command name or alias")
        for other_root, group in self.groups.items():
            if other_root != root and set([root, *aliases]) & {other_root, *group.aliases}:
                raise ValueError("duplicate command name or alias")

        signature = _signature(callback, bounds or {})
        if existing is not None:
            for other_tail, other_route in existing.routes.items():
                for prefix, arguments, descendant in (
                    (tail, signature[2], other_tail),
                    (other_tail, other_route.signature[2], tail),
                ):
                    if (arguments and len(descendant) > len(prefix)
                            and descendant[:len(prefix)] == prefix
                            and descendant[len(prefix)] == arguments[0].name):
                        raise ValueError(
                            f"subcommand conflicts with argument name: {arguments[0].name}"
                        )
        providers = {}
        arg_names = {arg.name for arg in signature[2]}
        for argument, provider in (suggestions or {}).items():
            if argument not in arg_names:
                raise ValueError(f"suggestions reference unknown argument: {argument}")
            if callable(provider):
                providers[argument] = provider
            else:
                if isinstance(provider, str):
                    provider = [provider]
                providers[argument] = tuple(provider)
                if not all(isinstance(value, str) for value in providers[argument]):
                    raise TypeError("command suggestions must be strings")

        automatic = None
        if permission is None:
            permission = f"{self.namespace}:{'.'.join(path)}"
            automatic = make_permission(permission, description,
                                        default="allow" if default is None else default)
        else:
            permission = qualify_permission(self.namespace, permission)
        group = self.groups.setdefault(root, _Group(root))
        group.aliases.extend(alias for alias in aliases if alias not in group.aliases)
        group.routes[tail] = _Route(callback, description, permission, automatic, signature, providers)

    def prepare_permissions(self, permissions):
        for group in self.groups.values():
            if () not in group.routes:
                node = f"{self.namespace}:{group.root}"
                permissions.setdefault(node, make_permission(node, default="allow"))
            for route in group.routes.values():
                if route.automatic_permission is not None:
                    permissions.setdefault(route.permission, route.automatic_permission)

        public_permissions = {
            node for node, definition in permissions.items()
            if isinstance(definition.default, permission.PermissionDefault_Allow)
        }
        for group in self.groups.values():
            root_route = group.routes.get(())
            root_permission = root_route.permission if root_route else f"{self.namespace}:{group.root}"
            if root_permission in public_permissions:
                continue
            for path, route in group.routes.items():
                if path and route.permission in public_permissions:
                    command_path = " ".join((group.root, *path))
                    raise ValueError(
                        f"/{command_path} is public, but /{group.root} requires permission. "
                        "Make the root public or give the subcommand a restricted permission."
                    )

    async def register(self, ctx, plugin):
        for group in self.groups.values():
            root_route = group.routes.get(())
            permission = root_route.permission if root_route else f"{self.namespace}:{group.root}"
            descriptions = [root_route.description] if root_route and root_route.description else []
            for path, route in group.routes.items():
                if path and route.description:
                    command_path = " ".join((group.root, *path))
                    descriptions.append(f"/{command_path} - {route.description}")
            ids = []
            suggestion_ids = []
            try:
                cmd = command.Command([group.root, *group.aliases], "\n".join(descriptions))
                self._populate(cmd, group, (), permission, plugin, ids, suggestion_ids)
                await ctx.register_command(cmd, permission)
            except Exception:
                for handler_id in ids:
                    impl._COMMAND_HANDLERS.pop(handler_id, None)
                for handler_id in suggestion_ids:
                    impl._COMMAND_SUGGESTION_HANDLERS.pop(handler_id, None)
                raise

    def _populate(self, parent, group, prefix, root_permission, plugin, ids, suggestion_ids):
        route = group.routes.get(prefix)
        if route:
            self._attach(parent, route, 0, root_permission, plugin, ids, suggestion_ids)
        children = dict.fromkeys(path[len(prefix)] for path in group.routes
                                 if len(path) > len(prefix) and path[:len(prefix)] == prefix)
        for name in children:
            child = command.CommandNode.literal(name)
            self._populate(child, group, (*prefix, name), root_permission, plugin, ids, suggestion_ids)
            parent.then(child)

    def _attach(self, node, route, count, root_permission, plugin, ids, suggestion_ids):
        args = route.signature[2]
        if count == len(args) or args[count].optional:
            handler_id = plugin.register_command_handler(
                self._handler(route, count, root_permission)
            )
            ids.append(handler_id)
            node.execute_with_handler_id(handler_id)
        if count == len(args):
            return
        argument = args[count]
        child = command.CommandNode.argument(argument.name, argument.native_type())
        if argument.name in route.suggestions:
            handler_id = plugin.register_command_suggestion_handler(
                self._suggest(route, argument, root_permission)
            )
            suggestion_ids.append(handler_id)
            child.suggest_with_handler_id(handler_id)
        self._attach(child, route, count + 1, root_permission, plugin, ids, suggestion_ids)
        node.then(child)

    @staticmethod
    def _handler(route, count, root_permission):
        accepts_sender, player_only, arguments = route.signature

        async def handle(raw_sender, raw_server, args):
            if route.permission != root_permission and not await raw_sender.has_permission(route.permission):
                raise Err(command.CommandError_PermissionDenied())
            server = Server(raw_server)
            sender = Sender(raw_sender, server)
            if player_only:
                sender = sender.player
                if sender is None:
                    raise Err(command.CommandError_CommandFailed(message("Only players can use this command.")))
            values = [sender] if accepts_sender else []
            values.extend(argument.consume(args, server) for argument in arguments[:count])
            result = await impl._maybe_await(route.callback(*values))
            if result is None:
                return 1
            if not isinstance(result, int) or not -(2**31) <= result < 2**31:
                raise TypeError("command handlers must return None or a signed 32-bit integer")
            return result

        return handle

    @staticmethod
    def _suggest(route, argument, root_permission):
        provider = route.suggestions[argument.name]
        player_only = route.signature[1]

        async def suggest(raw_sender, raw_server, request):
            values = []
            permitted = route.permission == root_permission or await raw_sender.has_permission(route.permission)
            sender = Sender(raw_sender, Server(raw_server))
            if player_only:
                sender = sender.player
                permitted = permitted and sender is not None
            if permitted:
                partial = request.remaining
                prefix = partial[1:] if partial.startswith(('"', "'")) else partial
                options = await impl._maybe_await(provider(sender, prefix)) if callable(provider) else provider
                if options is None:
                    options = ()
                elif isinstance(options, str):
                    options = (options,)
                seen = set()
                for value in options:
                    if not isinstance(value, str):
                        raise TypeError("command suggestions must be strings")
                    if value in seen or not value.casefold().startswith(prefix.casefold()):
                        continue
                    seen.add(value)
                    if argument.annotation is str and not re.fullmatch(r"[a-zA-Z0-9_+.-]+", value):
                        value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
                    values.append(command.CommandSuggestion(value, None))
            return command.CommandSuggestions(request.start, max(0, request.cursor - request.start), values)

        return suggest
