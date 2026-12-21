"""Script-style Pumpkin plugins with optional sync and async callbacks."""

import inspect
import re
from dataclasses import fields, is_dataclass, replace
from functools import cache
from pathlib import Path
from typing import get_args, get_type_hints

from componentize_py_types import Err
from wit.exports.pumpkin.plugin_v0_2.metadata import PluginMetadata
from wit.imports.pumpkin.plugin_v0_2 import (
    command, event, inventory, item_stack, logging, player, scheduler, text, world,
)

from . import impl
from .commands import CommandRegistry, GreedyText
from .items import Enchantment, Inventory, Item, Menu, PlayerInventory, Screen
from .messaging import IPCError, dispatch_request, ipc_request, ipc_send
from .objects import (
    BlockFlags, BlockPosition, DamageType, Effect, Entity, EntityType,
    GameMode, LivingEntity, Mob, Particle, Player, Position, Sender, Server,
    Sound, SoundCategory, World,
)
from .permissions import Permission, PermissionLevel, make_permission, qualify_permission
from .persistence import Config, Storage
from .recipes import CookingType, RecipeCategory, Recipes, ingredient
from .values import enum_value, key, message

EventType = event.EventType
Priority = event.EventPriority
TRACE, DEBUG, INFO, WARN, ERROR = (
    logging.Level.TRACE,
    logging.Level.DEBUG,
    logging.Level.INFO,
    logging.Level.WARN,
    logging.Level.ERROR,
)


def log(level, value):
    logging.log(level, str(value))


class Context:
    def __init__(self, ctx):
        self.raw = ctx

    @property
    def server(self):
        return Server(self.raw.get_server())

    @property
    def data_folder(self):
        return Path(self.raw.get_data_folder())

    def config(self, defaults=None, *, filename="config.json", create=True):
        return Config(self.data_folder, filename, defaults, create=create)

    def storage(self, filename="data.json", *, defaults=None):
        return Storage(self.data_folder, filename, defaults)

    @property
    def recipes(self):
        return Recipes(self.raw.get_server().get_recipe_manager(), _script().namespace)

    async def reload_commands(self):
        await self.raw.reload_commands_for_everyone()

    def raw_command_handler(self, handler):
        return _during_load().register_command_handler(handler)

    def raw_suggestion_handler(self, handler):
        return _during_load().register_command_suggestion_handler(handler)

    def register_raw_command(self, cmd, *, permission):
        plugin = _during_load()
        plugin.raw_commands.append((cmd, qualify_permission(plugin.info.name, permission)))


@cache
def _event_fields(record_type):
    return get_type_hints(record_type)


class Event:
    """View of a single event record. Changes are committed by the listener."""

    def __init__(self, raw, server, kind, blocking):
        self._raw = raw
        self._server = server
        self._blocking = blocking
        getter = getattr(raw, "get_" + kind.name.lower())
        self._setter = getattr(raw, "set_" + kind.name.lower())
        self._data = getter()
        self._fields = _event_fields(type(self._data))
        self._field_copies = {}
        self._dirty = False
        self._closed = False

    @property
    def server(self):
        return self._server

    @property
    def raw(self):
        return self._raw

    def __getattr__(self, name):
        if name not in self._fields:
            raise AttributeError(name)
        if self._closed:
            raise RuntimeError("event callback has already finished")
        if name in self._field_copies:
            return self._field_copies[name]
        raw = getattr(self._data, name)
        if isinstance(raw, (list, tuple)) or is_dataclass(raw):
            value = _wrap(_copy_records(raw), self._server)
            self._field_copies[name] = value
            return value
        return _wrap(raw, self._server)

    def __setattr__(self, name, value):
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        if name not in self._fields:
            raise AttributeError(name)
        if self._closed:
            raise RuntimeError("event callback has already finished")
        if not self._blocking:
            raise RuntimeError("non-blocking listeners cannot modify events")
        annotation = self._fields[name]
        if isinstance(value, str) and (
            annotation is text.TextComponent or text.TextComponent in get_args(annotation)
        ):
            value = message(value)
        setattr(self._data, name, _unwrap(value))
        if self._field_copies.get(name) is not value:
            self._field_copies.pop(name, None)
        self._dirty = True

    def cancel(self):
        self.cancelled = True

    def _finish(self, *, commit):
        try:
            if not commit:
                return
            for name, value in self._field_copies.items():
                raw = _unwrap(value)
                if raw != getattr(self._data, name):
                    if not self._blocking:
                        raise RuntimeError("non-blocking listeners cannot modify events")
                    setattr(self._data, name, raw)
                    self._dirty = True
            if self._dirty:
                self._setter(self._data)
        finally:
            self._field_copies.clear()
            self._closed = True


def _copy_records(value):
    """Copy records and containers without cloning WIT resources."""
    if isinstance(value, list):
        return [_copy_records(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_copy_records(item) for item in value)
    if is_dataclass(value):
        return replace(value, **{
            field.name: _copy_records(getattr(value, field.name))
            for field in fields(value)
        })
    return value


def _wrap(value, server):
    if isinstance(value, player.Player):
        return Player(value, server)
    if isinstance(value, world.World):
        return World(value)
    if isinstance(value, world.Entity):
        return Entity(value)
    if isinstance(value, world.LivingEntity):
        return LivingEntity(value)
    if isinstance(value, world.Mob):
        return Mob(value)
    if isinstance(value, item_stack.ItemStack):
        return Item.from_raw(value)
    if isinstance(value, inventory.Inventory):
        return Inventory(value)
    if isinstance(value, inventory.PlayerInventory):
        return PlayerInventory(value)
    if isinstance(value, list):
        return [_wrap(item, server) for item in value]
    return value


def _unwrap(value):
    if isinstance(value, PlayerInventory):
        return value.specialized_raw
    if isinstance(value, (Player, World, Entity, LivingEntity, Mob, Item, Inventory)):
        return value.raw
    if isinstance(value, list):
        return [_unwrap(item) for item in value]
    return value


def _parameters(callback, *, arities, example):
    parameters = tuple(inspect.signature(callback).parameters.values())
    if any(param.kind not in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
           for param in parameters):
        problem = "must use positional parameters"
    elif any(param.default is not param.empty for param in parameters):
        problem = "cannot have default parameter values"
    elif len(parameters) not in arities:
        counts = " or ".join(map(str, arities))
        problem = f"must take {counts} positional argument(s)"
    else:
        return parameters
    name = getattr(callback, "__name__", type(callback).__name__)
    raise TypeError(f"{name} {problem}. Example: {example}")


def _script():
    plugin = impl._PLUGIN_INSTANCE
    if not isinstance(plugin, ScriptPlugin):
        raise RuntimeError("this function requires a script-style plugin")
    return plugin


def _during_load():
    plugin = _script()
    if not plugin.loading:
        raise RuntimeError("register commands, permissions and listeners in on_load")
    return plugin


def register_command(name_or_callback, callback=None, *, description="", aliases=(),
                     permission=None, default=None, bounds=None, suggestions=None):
    """Register a command or a space-separated subcommand path."""
    if callback is None:
        callback = name_or_callback
        name = callback.__name__.removeprefix("command_").replace("_", "-")
    else:
        name = name_or_callback
    _during_load().commands.add(
        name, callback, description=description, aliases=aliases,
        permission=permission, default=default, bounds=bounds, suggestions=suggestions
    )


def register_permission(node, description="", *, default="deny", children=None):
    plugin = _during_load()
    node = qualify_permission(plugin.info.name, node)
    if not node.startswith(plugin.info.name + ":"):
        raise ValueError("registered permission must use the plugin name as its namespace")
    definition = make_permission(node, description, default=default, children=children)
    if node in plugin.permissions:
        raise ValueError(f"permission already registered: {node}")
    plugin.permissions[node] = definition
    return node


def register_ipc(method, callback=None):
    if callback is None:
        callback = method
        method = callback.__name__
    if not isinstance(method, str) or not method:
        raise ValueError("IPC method must be a nonempty string")
    _parameters(callback, arities=(2,), example="def echo(sender, data):")
    plugin = _during_load()
    if method in plugin.ipc_routes:
        raise ValueError(f"duplicate IPC method: {method}")
    plugin.ipc_routes[method] = callback


def _event_type(name, member):
    kind = EventType.__members__.get(member)
    if kind is None:
        raise ValueError(
            f"Unknown event name {name!r}. Use EventType for valid names. "
            "For example, use on_player_join as a callback name or 'player_join' as an event name."
        )
    return kind


def listen(kind_or_callback, callback=None, *, priority=Priority.NORMAL, blocking=True):
    """Register a listener, optionally deriving the event from on_<event_name>."""
    if callback is None:
        callback = kind_or_callback
        name = callback.__name__
        if not name.startswith("on_"):
            raise ValueError(f"Cannot infer an event from {name!r}. Use on_player_join or specify an EventType.")
        kind = _event_type(name, name[3:].upper())
    else:
        kind = kind_or_callback
        if isinstance(kind, str):
            kind = _event_type(kind, kind.upper().replace("-", "_"))
    if not isinstance(kind, EventType):
        raise TypeError("expected an EventType")
    _parameters(callback, arities=(1,), example="def on_player_join(event):")
    _during_load().listeners.append((kind, callback, priority, blocking))


class Task:
    def __init__(self, task_id, handler_id):
        self.id = task_id
        self._handler_id = handler_id

    def cancel(self):
        if self._handler_id in impl._TASK_HANDLERS:
            scheduler.cancel_task(self.id)
            impl._TASK_HANDLERS.pop(self._handler_id, None)


def _schedule(delay, callback, period=None):
    if not isinstance(delay, int) or delay < 0:
        raise ValueError("delay must be a nonnegative number of ticks")
    if period is not None and (not isinstance(period, int) or period <= 0):
        raise ValueError("period must be a positive number of ticks")
    parameters = _parameters(callback, arities=(0, 1), example="def announce(server):")
    _script()
    handler_id = impl._get_next_handler_id()

    async def handle(raw_server):
        try:
            args = (Server(raw_server),) if parameters else ()
            await impl._maybe_await(callback(*args))
        finally:
            if period is None:
                impl._TASK_HANDLERS.pop(handler_id, None)

    impl._TASK_HANDLERS[handler_id] = handle
    try:
        task_id = (scheduler.schedule_delayed_task(handler_id, delay) if period is None
                   else scheduler.schedule_repeating_task(handler_id, delay, period))
    except Exception:
        impl._TASK_HANDLERS.pop(handler_id, None)
        raise
    return Task(task_id, handler_id)


def later(ticks, callback):
    return _schedule(ticks, callback)


def repeat(ticks, callback, *, delay=0):
    return _schedule(delay, callback, ticks)


class ScriptPlugin(impl.Plugin):
    _is_script_plugin = True

    def __init__(self, module, metadata):
        super().__init__()
        self.module = module
        self.info = PluginMetadata(**metadata)
        self.namespace = re.sub(r"[^a-z0-9_.-]", "-", self.info.name.lower())
        self.loading = False
        self.commands = CommandRegistry(self.info.name)
        self.raw_commands = []
        self.listeners = []
        self.permissions = {}
        self.ipc_routes = {}

    def metadata(self):
        return self.info

    def register_command_handler(self, handler):
        async def handle(sender, server, args):
            try:
                return await impl._maybe_await(handler(sender, server, args))
            except Exception as exc:
                if impl._is_command_error(exc):
                    raise
                details = impl._format_exception(exc)
                log(ERROR, f"Command handler {handler_id} failed:\n{details}")
                raise Err(command.CommandError_CommandFailed(
                    message("An internal error occurred while running this command.", color="red")
                )) from None

        handler_id = super().register_command_handler(handle)
        return handler_id

    async def _lifecycle(self, name, ctx):
        callback = getattr(self.module, name, None)
        if callback is None:
            return
        parameters = tuple(inspect.signature(callback).parameters.values())
        if len(parameters) > 1 or any(
            param.kind not in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
            or param.default is not param.empty
            for param in parameters
        ):
            raise TypeError(f"{name} accepts zero parameters or one required positional context")
        args = (Context(ctx),) if parameters else ()
        await impl._maybe_await(callback(*args))

    async def on_load(self, ctx):
        self.commands.clear()
        self.raw_commands.clear()
        self.listeners.clear()
        self.permissions.clear()
        self.ipc_routes.clear()
        self.loading = True
        try:
            await self._lifecycle("on_load", ctx)
        finally:
            self.loading = False
        self.commands.prepare_permissions(self.permissions)
        for definition in self.permissions.values():
            ctx.register_permission(definition)
        await self.commands.register(ctx, self)
        for cmd, permission in self.raw_commands:
            await ctx.register_command(cmd, permission)
        for kind, callback, priority, blocking in self.listeners:
            self._register_listener(ctx, kind, callback, priority, blocking)

    async def on_unload(self, ctx):
        await self._lifecycle("on_unload", ctx)

    async def handle_ipc_message(self, sender, payload):
        if self.ipc_routes:
            return await dispatch_request(self.ipc_routes, sender, payload, impl._maybe_await)
        callback = getattr(self.module, "on_ipc", None)
        if callback is None:
            raise Err("plugin has no IPC handler")
        result = await impl._maybe_await(callback(sender, payload))
        if not isinstance(result, bytes):
            raise TypeError("raw IPC handlers must return bytes")
        return result

    def _register_listener(self, ctx, kind, callback, priority, blocking):
        async def handle(raw_server, raw_event):
            wrapped = Event(raw_event, Server(raw_server), kind, blocking)
            try:
                await impl._maybe_await(callback(wrapped))
            except BaseException:
                wrapped._finish(commit=False)
                raise
            wrapped._finish(commit=True)

        self.register_event(ctx, kind, handle, priority, blocking)


def register_script(module, metadata):
    if impl._PLUGIN_INSTANCE is not None:
        raise ValueError("TOML script plugins cannot also call register_plugin")
    impl._PLUGIN_INSTANCE = ScriptPlugin(module, metadata)


__all__ = [
    "log", "TRACE", "DEBUG", "INFO", "WARN", "ERROR", "Context",
    "listen", "Event", "EventType", "Priority",
    "Player", "Sender", "Server", "World", "Position", "BlockPosition",
    "Entity", "LivingEntity", "Mob", "GameMode", "EntityType", "DamageType",
    "Effect", "BlockFlags", "Sound", "SoundCategory", "Particle",
    "key", "enum_value", "message",
    "register_command", "register_permission", "Permission", "PermissionLevel", "GreedyText",
    "Item", "Inventory", "PlayerInventory", "Menu", "Screen", "Enchantment",
    "Recipes", "RecipeCategory", "CookingType", "ingredient",
    "Config", "Storage", "Task", "later", "repeat",
    "IPCError", "register_ipc", "ipc_send", "ipc_request",
]
