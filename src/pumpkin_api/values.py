"""Conversions shared by high-level resources."""

from wit.imports.pumpkin.plugin_v0_2 import common, text


def key(value):
    if not isinstance(value, str) or not value:
        raise ValueError("expected a nonempty registry name")
    return value if ":" in value else "minecraft:" + value


def enum_value(enum, value):
    if isinstance(value, enum):
        return value
    if isinstance(value, str):
        name = value.removeprefix("minecraft:").upper().replace("-", "_").replace(".", "_")
        try:
            return enum[name]
        except KeyError:
            raise ValueError(f"unknown {enum.__name__}: {value}") from None
    raise TypeError(f"expected a {enum.__name__} or its name")


def message(value, *, color=None, bold=False):
    component = text.TextComponent.text(value) if isinstance(value, str) else value
    if color is not None:
        component.color_named(enum_value(common.NamedColor, color))
    if bold:
        component.bold(True)
    return component
