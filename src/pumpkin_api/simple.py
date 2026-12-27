"""Script-style Pumpkin plugins with optional sync and async callbacks."""

import inspect
from pathlib import Path

from wit.exports.pumpkin.plugin_v0_2.metadata import PluginMetadata
from wit.imports.pumpkin.plugin_v0_2 import logging

from . import impl
from .objects import (
    BlockFlags, BlockPosition, DamageType, Effect, Entity, EntityType,
    GameMode, LivingEntity, Mob, Particle, Player, Position, Sender, Server,
    Sound, SoundCategory, World,
)
from .values import enum_value, key, message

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


class ScriptPlugin(impl.Plugin):
    _is_script_plugin = True

    def __init__(self, module, metadata):
        super().__init__()
        self.module = module
        self.info = PluginMetadata(**metadata)

    def metadata(self):
        return self.info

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
        await self._lifecycle("on_load", ctx)

    async def on_unload(self, ctx):
        await self._lifecycle("on_unload", ctx)


def register_script(module, metadata):
    if impl._PLUGIN_INSTANCE is not None:
        raise ValueError("TOML script plugins cannot also call register_plugin")
    impl._PLUGIN_INSTANCE = ScriptPlugin(module, metadata)


__all__ = [
    "log", "TRACE", "DEBUG", "INFO", "WARN", "ERROR", "Context",
    "Player", "Sender", "Server", "World", "Position", "BlockPosition",
    "Entity", "LivingEntity", "Mob", "GameMode", "EntityType", "DamageType",
    "Effect", "BlockFlags", "Sound", "SoundCategory", "Particle",
    "key", "enum_value", "message",
]
