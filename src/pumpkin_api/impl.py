# pumpkin-api-py: Pumpkin plugin API for Python

import inspect
import traceback
from typing import Awaitable, Callable, Dict, Optional, Type, TypedDict, TypeVar

import wit.exports.pumpkin.plugin_v0_2 as plugin_exports
from componentize_py_types import Err
from wit.exports.pumpkin.plugin_v0_2.metadata import PluginMetadata
from wit.imports.pumpkin.plugin_v0_2 import (
    command,
    context,
    event,
    gametest,
    scheduler,
    server,
    text,
    world,
)

import wit

T = TypeVar("T")
MaybeAwaitable = T | Awaitable[T]


class AiGoal(TypedDict):
    can_start: Callable[[server.Server, world.Entity], MaybeAwaitable[bool]]
    should_continue: Callable[[server.Server, world.Entity], MaybeAwaitable[bool]]
    start: Callable[[server.Server, world.Entity], MaybeAwaitable[None]]
    tick: Callable[[server.Server, world.Entity], MaybeAwaitable[None]]
    stop: Callable[[server.Server, world.Entity], MaybeAwaitable[None]]


EventHandler = Callable[[server.Server, event.Event], MaybeAwaitable[None]]
CommandHandler = Callable[
    [command.CommandSender, server.Server, command.ConsumedArgs],
    MaybeAwaitable[int],
]
CommandSuggestionHandler = Callable[
    [command.CommandSender, server.Server, command.SuggestionRequest],
    MaybeAwaitable[command.CommandSuggestions],
]
TaskHandler = Callable[[server.Server], MaybeAwaitable[None]]
ChunkGenerator = Callable[
    [world.GenerationPhase, world.ChunkBuffer],
    MaybeAwaitable[None],
]

_PLUGIN_INSTANCE: Optional["Plugin"] = None
_EVENT_HANDLERS: Dict[int, EventHandler] = {}
_COMMAND_HANDLERS: Dict[int, CommandHandler] = {}
_COMMAND_SUGGESTION_HANDLERS: Dict[int, CommandSuggestionHandler] = {}
_TASK_HANDLERS: Dict[int, TaskHandler] = {}
_AI_GOALS: Dict[int, AiGoal] = {}
_GENERATORS: Dict[int, ChunkGenerator] = {}

_NEXT_HANDLER_ID: int = 0


async def _maybe_await(value: MaybeAwaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value  # type: ignore[return-value]


def _exception_message(exc: Exception) -> str:
    if hasattr(exc, "value"):
        value = getattr(exc, "value")
        if value is not None:
            return str(value)
    message = str(exc)
    if message:
        return message
    return "".join(traceback.format_exception_only(type(exc), exc)).strip()


def _format_exception(exc: Exception) -> str:
    details = "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)
    ).strip()
    if details:
        return details
    return _exception_message(exc)


def _get_next_handler_id() -> int:
    global _NEXT_HANDLER_ID
    handler_id = _NEXT_HANDLER_ID
    _NEXT_HANDLER_ID += 1
    return handler_id


class Plugin:
    def __init__(self):
        self._pending_events = []

    def metadata(self) -> PluginMetadata:
        raise NotImplementedError

    def on_load(self, ctx: context.Context) -> MaybeAwaitable[None]:
        for event_type, handler, priority, blocking in self._pending_events:
            self.register_event(ctx, event_type, handler, priority, blocking)

    def on_unload(self, ctx: context.Context) -> MaybeAwaitable[None]:
        pass

    def register_event(
        self,
        ctx: context.Context,
        event_type: event.EventType,
        handler: EventHandler,
        priority=event.EventPriority.NORMAL,
        blocking=True,
    ):
        handler_id = _get_next_handler_id()
        _EVENT_HANDLERS[handler_id] = handler
        ctx.register_event(handler_id, event_type, priority, blocking)

    def register_command_handler(self, handler: CommandHandler) -> int:
        handler_id = _get_next_handler_id()
        _COMMAND_HANDLERS[handler_id] = handler
        return handler_id

    def register_command_suggestion_handler(
        self, handler: CommandSuggestionHandler
    ) -> int:
        handler_id = _get_next_handler_id()
        _COMMAND_SUGGESTION_HANDLERS[handler_id] = handler
        return handler_id

    async def register_command(
        self,
        ctx: context.Context,
        cmd: command.Command,
        handler: CommandHandler,
        suggestion_handler: Optional[CommandSuggestionHandler] = None,
        permission: str = "",
        extra_nodes: Optional[list[command.CommandNode]] = None,
    ):
        suggestion_id = None
        if suggestion_handler:
            suggestion_id = self.register_command_suggestion_handler(suggestion_handler)
        handler_id = self.register_command_handler(handler)
        cmd.execute_with_handler_id(handler_id)
        if extra_nodes:
            for node in extra_nodes:
                node.execute_with_handler_id(handler_id)
                if suggestion_id:
                    node.suggest_with_handler_id(suggestion_id)
        await ctx.register_command(cmd, permission)

    def register_ai_goal(self, goal: AiGoal) -> int:
        goal_id = _get_next_handler_id()
        _AI_GOALS[goal_id] = goal
        return goal_id

    def register_chunk_generator(self, generator: ChunkGenerator) -> int:
        generator_id = _get_next_handler_id()
        _GENERATORS[generator_id] = generator
        return generator_id

    def schedule_delayed_task(self, delay_ticks: int, handler: TaskHandler) -> int:
        handler_id = _get_next_handler_id()
        _TASK_HANDLERS[handler_id] = handler
        return scheduler.schedule_delayed_task(handler_id, delay_ticks)

    def schedule_repeating_task(
        self, delay_ticks: int, period_ticks: int, handler: TaskHandler
    ) -> int:
        handler_id = _get_next_handler_id()
        _TASK_HANDLERS[handler_id] = handler
        return scheduler.schedule_repeating_task(handler_id, delay_ticks, period_ticks)

    def event_handler(
        self,
        event_type: event.EventType,
        priority=event.EventPriority.NORMAL,
        blocking=True,
    ):
        def decorator(func: EventHandler) -> EventHandler:
            self._pending_events.append((event_type, func, priority, blocking))
            return func

        return decorator

    def handle_ipc_message(self, sender: str, message: bytes) -> MaybeAwaitable[bytes]:
        raise NotImplementedError


def register_plugin(plugin_class: Type[Plugin]):
    global _PLUGIN_INSTANCE
    if getattr(_PLUGIN_INSTANCE, "_is_script_plugin", False):
        raise ValueError("register_plugin cannot replace a script plugin")
    _PLUGIN_INSTANCE = plugin_class()


def _load_entrypoint(module_name, source):
    # The builder has selected an exact file and its package hierarchy. Use
    # private names for collisions with modules that have already been imported.
    import sys
    from importlib import import_module
    from importlib.machinery import ModuleSpec
    from importlib.util import spec_from_file_location

    parts = module_name.split(".")
    package_directory = source.parent
    if source.name == "__init__.py":
        package_directory = package_directory.parent

    directories = [package_directory, *package_directory.parents]
    directories = reversed(directories[:len(parts) - 1])
    packages = {}
    colliding_packages = []
    qualified_name = ""
    for part, directory in zip(parts[:-1], directories):
        name = qualified_name + part
        if name in sys.modules and str(directory) not in getattr(
            sys.modules[name], "__path__", ()
        ):
            colliding_packages.append(name)
            name = qualified_name + f"_pumpkin_entrypoint_{part}"
            while name in sys.modules:
                name += "_"
        packages[name] = directory
        qualified_name = name + "."

    module_name = qualified_name + parts[-1]
    if module_name in sys.modules:
        loaded = sys.modules[module_name]
        if getattr(loaded, "__file__", None) == str(source):
            return loaded
        if source.name == "__init__.py":
            colliding_packages.append(module_name)
        module_name = qualified_name + f"_pumpkin_entrypoint_{parts[-1]}"
        while module_name in sys.modules:
            module_name += "_"

    class EntrypointFinder:
        def find_spec(self, fullname, path=None, target=None):
            if fullname == module_name:
                return spec_from_file_location(fullname, source)
            if fullname in packages:
                directory = packages[fullname]
                initializer = directory / "__init__.py"
                if initializer.is_file():
                    return spec_from_file_location(fullname, initializer)
                spec = ModuleSpec(fullname, loader=None, is_package=True)
                spec.submodule_search_locations = [str(directory)]
                return spec
            return None

    finder = EntrypointFinder()
    sys.meta_path.insert(0, finder)
    try:
        return import_module(module_name)
    except ImportError as exc:
        for package_name in colliding_packages:
            if exc.name and (
                exc.name == package_name or exc.name.startswith(package_name + ".")
            ):
                raise ImportError(
                    f"Plugin package {package_name!r} conflicts with an imported Python module. "
                    "Use relative imports within the plugin package or rename it.",
                    name=exc.name,
                ) from exc
        raise
    finally:
        sys.meta_path.remove(finder)


@wit.guest
class WitWorldImpl(wit.WorldExports):
    def init_plugin(self) -> None:
        pass

    async def on_load(self, context: context.Context) -> None:
        if _PLUGIN_INSTANCE:
            try:
                # In WIT, on-load returns result<_, string>
                # componentize-py handles this by expecting None or raising Err
                await _maybe_await(_PLUGIN_INSTANCE.on_load(context))
            except Err as e:
                raise Err(_exception_message(e))
            except Exception as e:
                raise Err(_format_exception(e))

    async def on_unload(self, context: context.Context) -> None:
        if _PLUGIN_INSTANCE:
            try:
                await _maybe_await(_PLUGIN_INSTANCE.on_unload(context))
            except Err as e:
                raise Err(_exception_message(e))
            except Exception as e:
                raise Err(_format_exception(e))

    async def handle_event(
        self, event_id: int, server: server.Server, event: event.Event
    ):
        if event_id in _EVENT_HANDLERS:
            await _maybe_await(_EVENT_HANDLERS[event_id](server, event))

    async def handle_command(
        self,
        command_id: int,
        sender: command.CommandSender,
        server: server.Server,
        args: command.ConsumedArgs,
    ) -> int:
        if command_id in _COMMAND_HANDLERS:
            try:
                return await _maybe_await(
                    _COMMAND_HANDLERS[command_id](sender, server, args)
                )
            except Exception as e:
                if hasattr(e, "value") and isinstance(
                    e.value,
                    (
                        command.CommandError_InvalidConsumption,
                        command.CommandError_InvalidRequirement,
                        command.CommandError_PermissionDenied,
                        command.CommandError_CommandFailed,
                    ),
                ):
                    raise e
                raise Err(
                    command.CommandError_CommandFailed(
                        text.TextComponent.text(_format_exception(e))
                    )
                )

        raise Err(
            command.CommandError_CommandFailed(
                text.TextComponent.text(
                    f"no handler registered for command id {command_id}"
                )
            )
        )

    async def handle_command_suggestion(
        self,
        handler_id: int,
        sender: command.CommandSender,
        server: server.Server,
        request: command.SuggestionRequest,
    ) -> command.CommandSuggestions:
        if handler_id in _COMMAND_SUGGESTION_HANDLERS:
            return await _maybe_await(
                _COMMAND_SUGGESTION_HANDLERS[handler_id](sender, server, request)
            )

        raise Exception(f"No suggestion handler registered for ID {handler_id}")

    async def handle_task(self, handler_id: int, server: server.Server) -> None:
        if handler_id in _TASK_HANDLERS:
            await _maybe_await(_TASK_HANDLERS[handler_id](server))

    async def handle_ipc_message(self, sender: str, message: bytes) -> bytes:
        if _PLUGIN_INSTANCE:
            try:
                return await _maybe_await(
                    _PLUGIN_INSTANCE.handle_ipc_message(sender, message)
                )
            except Err as e:
                raise Err(_exception_message(e))
            except Exception as e:
                raise Err(_format_exception(e))

        raise Err("Internal error: No plugin instance available?")

    async def handle_ai_goal_can_start(
        self, goal_id: int, server: server.Server, entity: world.Entity
    ) -> bool:
        if goal_id in _AI_GOALS:
            return await _maybe_await(_AI_GOALS[goal_id]["can_start"](server, entity))

        raise Exception(f"No AI goal registered for ID {goal_id}")

    async def handle_ai_goal_should_continue(
        self, goal_id: int, server: server.Server, entity: world.Entity
    ) -> bool:
        if goal_id in _AI_GOALS:
            return await _maybe_await(
                _AI_GOALS[goal_id]["should_continue"](server, entity)
            )

        raise Exception(f"No AI goal registered for ID {goal_id}")

    async def handle_ai_goal_start(
        self, goal_id: int, server: server.Server, entity: world.Entity
    ) -> None:
        if goal_id in _AI_GOALS:
            await _maybe_await(_AI_GOALS[goal_id]["start"](server, entity))
            return
        raise Exception(f"No AI goal registered for ID {goal_id}")

    async def handle_ai_goal_tick(
        self, goal_id: int, server: server.Server, entity: world.Entity
    ) -> None:
        if goal_id in _AI_GOALS:
            await _maybe_await(_AI_GOALS[goal_id]["tick"](server, entity))
            return
        raise Exception(f"No AI goal registered for ID {goal_id}")

    async def handle_ai_goal_stop(
        self, goal_id: int, server: server.Server, entity: world.Entity
    ) -> None:
        if goal_id in _AI_GOALS:
            await _maybe_await(_AI_GOALS[goal_id]["stop"](server, entity))
            return
        raise Exception(f"No AI goal registered for ID {goal_id}")

    async def handle_generate_phase(
        self,
        generator_id: int,
        phase: world.GenerationPhase,
        chunk: world.ChunkBuffer,
    ) -> None:
        if generator_id in _GENERATORS:
            await _maybe_await(_GENERATORS[generator_id](phase, chunk))
            return
        raise Exception(f"No generator registered for ID {generator_id}")


@plugin_exports.metadata.guest
class MetadataImpl(plugin_exports.Metadata):
    def get_metadata(self) -> PluginMetadata:
        if _PLUGIN_INSTANCE:
            return _PLUGIN_INSTANCE.metadata()
        return PluginMetadata("unknown", "0.0.0", [], "No metadata", [], [])


@plugin_exports.gametest_callbacks.guest
class GametestCallbacksImpl(plugin_exports.GametestCallbacks):
    async def invoke_async_test(
        self,
        callback: gametest.AsyncTestCallbackId,
        test: gametest.Test,
    ) -> None:
        raise NotImplementedError

    def invoke_block_predicate(
        self,
        callback: gametest.BlockPredicateCallbackId,
        permutation: world.BlockState,
    ) -> bool:
        raise NotImplementedError

    def invoke_entity_predicate(
        self,
        callback: gametest.EntityPredicateCallbackId,
        entity: world.Entity,
    ) -> bool:
        raise NotImplementedError

    def invoke_test(
        self,
        callback: gametest.TestCallbackId,
        test: gametest.Test,
    ) -> None:
        raise NotImplementedError

    def invoke_void(self, callback: gametest.VoidCallbackId) -> None:
        raise NotImplementedError
