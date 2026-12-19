"""Permission definitions and conversions shared by the high-level API."""

from dataclasses import dataclass
from typing import Union

from wit.imports.pumpkin.plugin_v0_2 import permission

PermissionLevel = permission.PermissionLevel


def permission_level(value):
    if isinstance(value, PermissionLevel):
        return value
    if type(value) is int:
        try:
            return PermissionLevel(value)
        except ValueError:
            pass
    raise ValueError("permission level must be between 0 and 4")


def permission_default(value):
    if value == "allow" or value is True:
        return permission.PermissionDefault_Allow()
    if value == "deny" or value is False:
        return permission.PermissionDefault_Deny()
    if value == "op":
        return permission.PermissionDefault_Op(PermissionLevel.TWO)
    if isinstance(value, str):
        raise ValueError(f"Invalid permission default {value!r}: use 'allow', 'deny', 'op', or a level 0-4.")
    return permission.PermissionDefault_Op(permission_level(value))


def qualify_permission(namespace, node):
    if not isinstance(node, str) or not node:
        raise ValueError("permission node must be a nonempty name")
    if ":" not in node:
        node = f"{namespace}:{node}"
    owner, _, name = node.partition(":")
    if not owner or not name or any(ch.isspace() for ch in name):
        raise ValueError("permission node must have a namespace and a nonempty name without spaces")
    return node


def make_permission(node, description="", *, default="deny", children=None):
    owner = node.partition(":")[0]
    node = qualify_permission(owner, node)
    entries = []
    for name, value in (children or {}).items():
        name = qualify_permission(owner, name)
        if type(value) is not bool:
            raise TypeError("child permission values must be booleans")
        entries.append(permission.PermissionChild(name, value))
    return permission.Permission(node, description, permission_default(default), entries)


@dataclass(frozen=True)
class Permission:
    node: str
    description: str
    default: Union[str, PermissionLevel]
    children: dict[str, bool]

    @classmethod
    def from_raw(cls, raw):
        default = raw.default
        if isinstance(default, permission.PermissionDefault_Allow):
            default = "allow"
        elif isinstance(default, permission.PermissionDefault_Deny):
            default = "deny"
        else:
            default = default.value
        return cls(raw.node, raw.description, default, {child.node: child.value for child in raw.children})
