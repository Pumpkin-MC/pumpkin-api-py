"""JSON requests and raw messages between plugins."""

import json

from componentize_py_types import Err, Ok
from wit.imports.pumpkin.plugin_v0_2 import ipc


class IPCError(RuntimeError):
    pass


async def ipc_send(recipient, payload):
    """Send bytes using Pumpkin's IPC interface and return raw response bytes."""
    if not isinstance(payload, bytes):
        raise TypeError("IPC payload must be bytes")
    try:
        result = await ipc.send_ipc_message(recipient, payload)
    except Err as exc:
        raise IPCError(f"could not reach plugin {recipient}") from exc
    if isinstance(result, Err):
        raise IPCError(str(result.value))
    if not isinstance(result, Ok):
        raise IPCError("unexpected IPC result")
    return result.value


async def ipc_request(recipient, method, data=None):
    if not isinstance(method, str) or not method:
        raise ValueError("IPC method must be a nonempty string")
    request = json.dumps({"method": method, "data": data}, allow_nan=False).encode("utf-8")
    response = await ipc_send(recipient, request)
    try:
        return json.loads(response)
    except (ValueError, UnicodeError) as exc:
        raise IPCError("plugin returned an invalid JSON response") from exc


async def dispatch_request(routes, sender, payload, maybe_await):
    try:
        request = json.loads(payload)
    except (ValueError, UnicodeError) as exc:
        raise Err("invalid IPC JSON request") from exc
    if not isinstance(request, dict) or not isinstance(request.get("method"), str):
        raise Err("IPC request must specify a method")
    method = request["method"]
    if method not in routes:
        raise Err(f"unknown IPC method: {method}")
    value = await maybe_await(routes[method](sender, request.get("data")))
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
