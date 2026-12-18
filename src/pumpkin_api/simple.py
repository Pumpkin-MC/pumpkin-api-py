"""Script-style Pumpkin plugins with optional sync and async callbacks."""

import inspect
import re
from pathlib import Path
from typing import get_args, get_type_hints

from componentize_py_types import Err, Ok
from wit.imports.pumpkin.plugin_v0_2 import (
    command, event, inventory, item_stack, logging, permission, player,
    scheduler, text, world,
)
from wit.exports.pumpkin.plugin_v0_2.metadata import PluginMetadata

from . import impl
from .items import Enchantment, Inventory, Item, Menu, PlayerInventory, Screen
from .objects import (
    BlockFlags, BlockPosition, DamageType, Effect, Entity, EntityType,
    GameMode, LivingEntity, Mob, Particle, Player, Position, Sender, Server,
    Sound, SoundCategory, World, message,
)
from .persistence import Config, Storage
from .messaging import IPCError, dispatch_request, ipc_request, ipc_send
from .recipes import CookingType, RecipeCategory, Recipes, ingredient

EventType = event.EventType
Priority = event.EventPriority
TRACE, DEBUG, INFO, WARN, ERROR = (
    logging.Level.TRACE, logging.Level.DEBUG, logging.Level.INFO,
    logging.Level.WARN, logging.Level.ERROR,
)


def log(level, value):
    logging.log(level, str(value))


class Context:
    def __init__(self, raw):
        self.raw = raw

    @property
    def server(self):
        return Server(self.raw.get_server())

    @property
    def data_folder(self):
        return Path(self.raw.get_data_folder())

    def config(self, defaults=None, *, filename="config.yml", create=True):
        return Config(self.data_folder, filename, defaults, create=create)

    def storage(self, filename="data.json", *, defaults=None):
        return Storage(self.data_folder, filename, defaults)

    @property
    def recipes(self):
        return Recipes(self.raw.get_server().get_recipe_manager(), _script().namespace)


class Event:
    """View of a single event record. Assignments are committed by the listener."""
    def __init__(self, raw, server, kind, blocking):
        self._raw = raw
        self._server = server
        self._blocking = blocking
        getter = getattr(raw, "get_" + kind.name.lower())
        self._setter = getattr(raw, "set_" + kind.name.lower())
        self._data = getter()
        self._fields = get_type_hints(type(self._data))
        self._dirty = False
        self._closed = False

    @property
    def server(self):
        return self._server

    @property
    def raw(self):
        """The original event resource for advanced users."""
        return self._raw

    def __getattr__(self, name):
        if name not in self._fields:
            raise AttributeError(name)
        if self._closed:
            raise RuntimeError("event callback has already finished")
        return _wrap(getattr(self._data, name), self._server)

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
        self._dirty = True

    def cancel(self):
        self.cancelled = True

    def _finish(self, *, commit):
        try:
            if self._dirty and commit:
                self._setter(self._data)
        finally:
            self._closed = True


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


_ARGUMENT_TYPES = {
    str: lambda: command.ArgumentType_String(command.StringType.QUOTABLE),
    int: lambda: command.ArgumentType_Integer((None, None)),
    float: lambda: command.ArgumentType_Double((None, None)),
    bool: command.ArgumentType_Bool,
    Player: command.ArgumentType_Players,
}


def _argument_value(args, name, annotation, server):
    value = args.get_value(name)
    if annotation is str and isinstance(value, command.Arg_Simple):
        return value.value
    if annotation is bool and isinstance(value, command.Arg_Bool):
        return value.value
    if isinstance(value, command.Arg_Num) and isinstance(value.value, Ok):
        number = value.value.value
        if annotation is int and isinstance(number, command.Number_Int32):
            return number.value
        if annotation is float and isinstance(number, command.Number_Float64):
            return number.value
    if annotation is Player and isinstance(value, command.Arg_Players):
        if len(value.value) == 1:
            return Player(value.value[0], server)
        raise Err(command.CommandError_CommandFailed(message("Select exactly one player.")))
    raise Err(command.CommandError_InvalidConsumption(name))


def _parameters(callback):
    parameters = list(inspect.signature(callback).parameters.values())
    for param in parameters:
        if param.kind not in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD):
            raise TypeError("callbacks must use positional parameters")
        if param.default is not param.empty:
            raise TypeError("callback parameters cannot have defaults")
    return parameters


def _command_signature(callback):
    parameters = _parameters(callback)
    hints = get_type_hints(callback)
    player_only = bool(parameters and hints.get(parameters[0].name) is Player)
    arguments = []
    for param in parameters[1:]:
        annotation = hints.get(param.name)
        if annotation not in _ARGUMENT_TYPES:
            raise TypeError(f"unsupported command argument {param.name}; use str, int, float, bool or Player")
        arguments.append((param.name, annotation))
    return bool(parameters), player_only, arguments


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
                     permission=None, default="allow"):
    """Register /name with a callback; infer the name if only a function is supplied."""
    if callback is None:
        callback = name_or_callback
        name = callback.__name__.removeprefix("command_").replace("_", "-")
    else:
        name = name_or_callback
    names = [name, *aliases]
    if any(not isinstance(n, str) or not re.fullmatch(r"[a-z0-9_-]+", n) for n in names):
        raise ValueError("command names must contain lowercase letters, numbers, underscores or hyphens")
    signature = _command_signature(callback)
    plugin = _during_load()
    if any(n in plugin.command_names for n in names) or len(set(names)) != len(names):
        raise ValueError("duplicate command name or alias")
    plugin.command_names.update(names)
    if permission is None:
        permission = f"{plugin.namespace}:{name}"
        plugin.permissions.append((permission, description, default))
    plugin.commands.append((names, callback, description, permission, signature))


def register_permission(node, description="", *, default="deny"):
    _during_load().permissions.append((node, description, default))


def register_ipc(method, callback=None):
    if callback is None:
        callback = method
        method = callback.__name__
    if not isinstance(method, str) or not method:
        raise ValueError("IPC method must be a nonempty string")
    if len(_parameters(callback)) != 2:
        raise TypeError("IPC handlers must accept sender and data")
    plugin = _during_load()
    if method in plugin.ipc_routes:
        raise ValueError(f"duplicate IPC method: {method}")
    plugin.ipc_routes[method] = callback


def listen(kind_or_callback, callback=None, *, priority=Priority.NORMAL, blocking=True):
    """Register a listener, optionally deriving the event from on_<event_name>."""
    if callback is None:
        callback = kind_or_callback
        name = callback.__name__
        if not name.startswith("on_"):
            raise ValueError("use on_<event_name> or specify an EventType")
        kind = EventType[name[3:].upper()]
    else:
        kind = kind_or_callback
        if isinstance(kind, str):
            kind = EventType[kind.upper().replace("-", "_")]
    if not isinstance(kind, EventType):
        raise TypeError("expected an EventType")
    if len(_parameters(callback)) != 1:
        raise TypeError("event listeners must take one event parameter")
    _during_load().listeners.append((kind, callback, priority, blocking))


def _permission_default(default):
    if default == "allow":
        return permission.PermissionDefault_Allow()
    if default == "deny":
        return permission.PermissionDefault_Deny()
    if default == "op":
        return permission.PermissionDefault_Op(permission.PermissionLevel.TWO)
    raise ValueError("permission default must be allow, deny or op")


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
    parameters = _parameters(callback)
    if len(parameters) > 1:
        raise TypeError("a task accepts zero parameters or a server")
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
    def __init__(self, module, metadata):
        super().__init__()
        self.module = module
        self.info = PluginMetadata(**metadata)
        self.namespace = re.sub(r"[^a-z0-9_.-]", "-", self.info.name.lower())
        self.loading = False
        self.commands = []
        self.command_names = set()
        self.listeners = []
        self.permissions = []
        self.ipc_routes = {}

    def metadata(self):
        return self.info

    async def _lifecycle(self, name, ctx):
        callback = getattr(self.module, name, None)
        if callback is not None:
            params = _parameters(callback)
            if len(params) > 1:
                raise TypeError(f"{name} accepts zero parameters or a context")
            await impl._maybe_await(callback(*((Context(ctx),) if params else ())))

    async def on_load(self, ctx):
        self.commands.clear()
        self.command_names.clear()
        self.listeners.clear()
        self.permissions.clear()
        self.ipc_routes.clear()
        self.loading = True
        try:
            await self._lifecycle("on_load", ctx)
        finally:
            self.loading = False
        for node, description, default in self.permissions:
            ctx.register_permission(permission.Permission(
                node, description, _permission_default(default), []
            ))
        for names, callback, description, perm, signature in self.commands:
            await self._register_command(ctx, names, callback, description, perm, signature)
        for kind, callback, priority, blocking in self.listeners:
            self._register_listener(ctx, kind, callback, priority, blocking)

    async def on_unload(self, ctx):
        await self._lifecycle("on_shutdown", ctx)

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

    async def _register_command(self, ctx, names, callback, description, perm, signature):
        accepts_sender, player_only, arguments = signature

        async def handle(raw_sender, raw_server, args):
            server = Server(raw_server)
            sender = Sender(raw_sender, server)
            if player_only:
                target = sender.player
                if target is None:
                    raise Err(command.CommandError_CommandFailed(message("Only players can use this command.")))
                sender = target
            values = [sender] if accepts_sender else []
            values.extend(_argument_value(args, name, annotation, server) for name, annotation in arguments)
            result = await impl._maybe_await(callback(*values))
            if result is None:
                return 1
            if not isinstance(result, int) or not -(2**31) <= result < 2**31:
                raise TypeError("command handlers must return None or a signed 32-bit integer")
            return result

        handler_id = self.register_command_handler(handle)
        cmd = command.Command(names, description)
        if arguments:
            node = None
            for name, annotation in reversed(arguments):
                parent = command.CommandNode.argument(name, _ARGUMENT_TYPES[annotation]())
                if node is None:
                    parent.execute_with_handler_id(handler_id)
                else:
                    parent.then(node)
                node = parent
            cmd.then(node)
        else:
            cmd.execute_with_handler_id(handler_id)
        try:
            await ctx.register_command(cmd, perm)
        except Exception:
            impl._COMMAND_HANDLERS.pop(handler_id, None)
            raise

    def _register_listener(self, ctx, kind, callback, priority, blocking):
        async def handle(raw_server, raw_event):
            wrapped = Event(raw_event, Server(raw_server), kind, blocking)
            try:
                await impl._maybe_await(callback(wrapped))
            except Exception:
                wrapped._finish(commit=False)
                raise
            wrapped._finish(commit=True)

        self.register_event(ctx, kind, handle, priority, blocking)


def register_script(module, metadata):
    if impl._PLUGIN_INSTANCE is not None:
        raise ValueError("metadata.yml script plugins cannot also call register_plugin")
    impl._PLUGIN_INSTANCE = ScriptPlugin(module, metadata)


__all__ = [
    "log", "TRACE", "DEBUG", "INFO", "WARN", "ERROR",
    "register_command", "register_permission", "listen", "EventType", "Priority",
    "later", "repeat", "Task", "Context", "Event", "Player", "Sender",
    "Server", "World", "Position", "BlockPosition", "Entity", "LivingEntity", "Mob",
    "Item", "Inventory", "PlayerInventory", "Menu", "message", "GameMode",
    "EntityType", "DamageType", "Effect", "BlockFlags", "Sound", "SoundCategory",
    "Particle", "Enchantment", "Screen", "Config", "Storage", "IPCError",
    "register_ipc", "ipc_send", "ipc_request",
    "Recipes", "RecipeCategory", "CookingType", "ingredient",
]
