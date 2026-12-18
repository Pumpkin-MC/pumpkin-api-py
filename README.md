# Pumpkin Plugin API for Python

This package provides everything needed to write a Pumpkin server plugin compiled to WebAssembly using Python.

## Script-style plugins

For small and large Python plugins, use the high-level API in `pumpkin_api.simple`.
A plugin is a normal Python module and a `metadata.yml` file.

```yaml
name: hello-plugin
version: "1.0.0"
author: you
description: A friendly hello plugin
```

```python
from pumpkin_api.simple import *

def on_load():
    log(INFO, "Loaded!")
    register_command(hello)
    listen(on_player_join)

def hello(sender):
    sender.send_message("Hello!", color="green")

def on_player_join(event):
    event.join_message = f"Welcome, {event.player.name}!"

def on_shutdown():
    log(INFO, "Unloading...")
```

Build from the directory containing `main.py` and `metadata.yml`:
```bash
pumpkin-plugin-build main -o hello.wasm
```

The metadata is validated and embedded at build time. All fields except the
module-derived name have defaults; use `authors: [Alice, Bob]` for multiple
authors. An optional `--metadata path/to/metadata.yml` overrides discovery.
The original `Plugin` class and generated bindings remain available through
`pumpkin_api` for existing plugins. If a legacy project already has its own metadata.yml, build it with `pumpkin-plugin-build main --legacy` to ignore that file.

### Commands, events and tasks

Register commands and listeners in `on_load`. Function names are used when
possible; `register_command("pythonhelp", hello)` overrides the name, and
`listen(EventType.PLAYER_JOIN, welcome)` overrides event inference.
Commands accept a first sender parameter (or no parameters).
Annotate the sender as `Player` to require a player. Access the server through
`player.server` on players received from callbacks or server lookups. Annotate
subsequent parameters for native command arguments. Strings are quotable,
integers are signed 32-bit, and Player arguments require exactly one resolved
player.

```python
def on_load():
    register_command(greet, aliases=["hi"], description="Greet a player")
    register_command(heal, default="op")
    repeat(1200, announce)

def greet(sender, target: Player, times: int):
    for _ in range(max(0, min(times, 5))):
        target.send_message(f"Hello from {sender.name}!")

def heal(player: Player):
    player.health = 20

def announce(server):
    server.broadcast(f"{len(server.players)} players online")
```

Commands registered without `permission=` or `default=` are usable by
everyone by default. The SDK registers an `"allow"` permission for them
under the plugin namespace. To restrict access, use `default="op"` (operator
level two or higher) or `default="deny"` (permission must be granted).
To use an existing permission, pass `permission="your:node"` instead of
`default=`. Use `register_permission` to define custom permissions.

Commands succeed with a return value of `None` or an explicit signed 32-bit
result. Unexpected command handler errors show a short message to the sender
and log the Python traceback on the server.

Listeners receive a Python view over the selected event data. Assign fields
directly to change them; `event.cancel()` sets the cancellation flag on
cancellable events. Blocking listeners commit changes when they return,
including in-place list edits like `event.commands.clear()` in a
`player_command_send` listener. Pumpkin determines which field changes take
effect. Nonblocking listeners cannot modify the event. The event and its
owned resources should not be retained after the callback. For complex event
records or WIT variants, use the underlying binding through `event.raw` and
manage the changes yourself instead of mixing raw and high-level event mutations.

`later(ticks, callback)` and `repeat(ticks, callback, delay=0)` return a
cancelable task. The callback accepts either no arguments or a `Server`.
Both synchronous and asynchronous callbacks are supported.

### Properties vs await

Properties are parameterless reads or assignments that complete immediately.
If an operation must wait on the server, it is an async method: call it with
`await` inside an `async def` function.

```python
async def heal(player: Player):
    player.health = 20
    if player.food < 20:
        await player.set_food(20)
```

Some reads also wait on the server, such as `await item.name()`.

### Player objects, menus and advanced access

```python
async def menu(player: Player):
    shop = Menu("Example", rows=3)
    diamond = Item("diamond")
    await diamond.rename("Example item")
    await shop.set(13, diamond)
    await shop.lock()
    await player.open_menu(shop)
```

Player, Sender, Server, World, Inventory, Item and Menu expose `raw` access
to the generated resource for features outside the high-level API. The
high-level inventory, equipment, menu and item-drop methods copy supplied
items, so the original Item remains reusable. Raw WIT calls and other
owned resources (such as menus opened for players) follow the host's
ownership rules. Use `from pumpkin_api import command, world, ...`
for the full original API. Lifecycle functions may optionally accept a
`Context`, whose `server` and `data_folder` properties provide host access.


### Grouped commands, autocomplete and permissions

Register a space-separated command path to add subcommands. Function defaults
make trailing arguments optional. Subcommand descriptions appear in the
root command's help, such as `/help warp`.

```python
def on_load():
    register_permission("use", default="allow")
    register_permission("manage", default=PermissionLevel.THREE,
                        children={"use": True})

    register_command("warp", warp, aliases=["w"], permission="use",
                     suggestions={"name": ["spawn", "shop"]})
    register_command("warp set", set_warp, permission="manage")
    register_command(speed, bounds={"level": (1, 5)})
    register_command(announce, default="op")

def warp(player: Player, name: str = "spawn"):
    player.send_message(f"Warp: {name}")

def set_warp(player: Player, name: str):
    player.send_message(f"Saved {name}")

async def speed(player: Player, level: int = 1):
    await player.effect("speed", amplifier=level - 1)

def announce(sender, message: GreedyText):
    sender.server.broadcast(message)
```

A suggestion provider can also be a function receiving the sender and the
partially typed argument. It may be async and returns strings. Player-only
commands receive a Player in their suggestion functions as well. The SDK
filters and quotes suggestions for the native string parser.

Supported argument annotations include `str`, `GreedyText`, `int`, `float`,
`bool`, `Player`, `list[Player]`, `Position`, `BlockPosition` and `GameMode`.
GreedyText consumes the remaining input and must be the last argument.
Use `bounds={"amount": (1, 64)}` to limit numeric arguments.
Register a command group by using the same root name for all paths. Aliases
can only be set on the root command and apply to the entire group. Pumpkin enforces the root permission on the
command tree. Subcommand permissions are checked on execution and when
providing custom suggestions. The host currently exposes no implemented
per-node requirement callback, so restricted literal subcommands can still
appear in the client's command tree.

Permission registration uses the exact plugin metadata name as its
namespace, including capital letters. Short names in `register_permission`
and `register_command(permission=...)` are qualified automatically.
Fully qualified existing permission nodes can also be referenced.
Use `"allow"`, `"deny"`, `"op"` (level two), a boolean, or a permission
level from zero to four as the default. The optional children mapping
defines inherited allow/deny entries.

For an online player, use:

```python
player.grant_permission("WarpExample:manage")
player.deny_permission("WarpExample:manage")
player.unset_permission("WarpExample:manage")
allowed = await player.has_permission("WarpExample:manage")
override = player.permission_override("WarpExample:manage")
```

The override is True, False or None (no explicit override).
`player.permission_level` reports the operator level, and
`await player.set_permission_level(2)` changes it. Server permission
definitions are available in `server.permissions`. When needed,
`await ctx.reload_commands()` refreshes the online players' command trees.

### Mixing with the original API

The original `pumpkin_api` imports and `Plugin` class are unchanged.
You can access the generated bindings in a script-style plugin directly.
For a raw command node, use the context's raw handler registration methods
to obtain the handler IDs and queue the native command via `ctx.register_raw_command`.

```python
from pumpkin_api.simple import *
from pumpkin_api import command


def on_load(ctx):
    register_command(hello)
    register_permission("rawhello", default="allow")
    cmd = command.Command(["rawhello"], "Raw binding example")
    cmd.execute_with_handler_id(ctx.raw_command_handler(raw_hello))
    ctx.register_raw_command(cmd, permission="rawhello")


def hello(sender):
    sender.send_message("Hello from the high-level API!")


def raw_hello(sender, server, args):
    sender.send_message(message("Hello from the raw binding!"))
    return 1

```

Raw callbacks use the original WIT resource types and ownership rules.
Use `ctx.raw_suggestion_handler(callback)` to attach a native suggestion
provider to a command node.


### Players, entities and worlds

```python
def on_player_join(event):
    player = event.player
    player.title("Welcome!", "Enjoy your stay")
    player.play_sound("entity.player.levelup")
    player.spawn_particles("happy_villager", count=10)
    player.health = player.max_health

async def build(player: Player):
    world = player.world
    await world.set_block(player.position.offset(y=-1), "stone")
    entity = await world.spawn_entity("armor_stand", player.position.offset(x=2))
    entity.custom_name = "A friendly welcome"
    entity.name_visible = True
    entity.glowing = True
```

Players expose movement, health, food, experience, abilities, game mode,
permissions, status effects, messages, titles, inventories and teleportation.
Set a player's maximum health with `player.max_health = 40`.
Position tuples have `x`, `y`, `z`, `offset` and `distance` helpers.
`Position.block()` and world block operations floor coordinates, including
negative coordinates.

Worlds expose blocks, weather, time, spawn points, entity queries, spawning,
item drops, sounds and particles. Read block properties through
`world.block(position).properties`; set properties through
`await world.set_block(position, "oak_log", properties={"axis": "x"})`.
Block placement returns False when the supplied block or state is unknown.
`entity.living` and `entity.mob` return the corresponding resource view
when available, or None. Use these views for health, equipment, AI, targeting
and navigation. `entity.nearby(distance)` queries a box extending that
distance along each axis.

Sound names accept Minecraft registry identifiers, including custom sounds.
For built-in sounds use `Sound` values, e.g. `Sound.BLOCK_NOTE_BLOCK_PLING`.
Sound categories, particles, game modes, entity types, effects and
enchantments accept their corresponding enums or string names. Effect
duration is measured in ticks, with amplifier 0 representing the first level.
Player particle effects target a single client; world effects are broadcast
by the host to the appropriate players.

### Configuration and storage

Use the plugin context to load a YAML configuration and a JSON data store.

```yaml
permissions:
  - fs.write.data
```

```python
config = None
homes = None

def on_load(ctx):
    global config, homes
    config = ctx.config({"greeting": "Hello!"})
    homes = ctx.storage("homes.json")
    register_command(sethome)

def sethome(player: Player):
    homes[player.uuid] = list(player.position)
    homes.save()
    player.send_message(config["greeting"])
```

Both objects are mutable mappings. Access values by key, use `get` for
optional values and `save()` after edits. `reload()` loads disk contents and
merges missing default keys recursively. Configuration is created on first
load by default; pass `create=False` to use defaults in memory. Pumpkin must
grant `fs.write.data` for saving, or `fs.read.data` for read-only loading.
Files are confined to the plugin's data folder and saves replace the file
only after serialization and writing succeed. Keep one mapping instance per
file to avoid overwriting changes from another instance.

### Inter-plugin communication

```python
def on_load():
    register_ipc(echo)

def echo(sender, data):
    return {"plugin": sender, "value": data}

async def query(sender):
    result = await ipc_request("other-plugin", "echo", {"count": 3})
    sender.send_message(str(result))
```

Handlers receive the sending plugin's name and a decoded JSON value. Return
a serializable value, or use an async handler for host operations. Unknown
methods and remote errors raise `IPCError` at the caller. For binary
protocols use `ipc_send(recipient, bytes)` and implement
`on_ipc(sender, payload)` returning bytes in the receiving plugin, without
registered JSON routes.

### Items, inventories and GUI layouts

```python
async def menu(player: Player):
    shop = Menu("Items", rows=3)
    filler = await Item.create("gray_stained_glass_pane", name=" ")
    await shop.fill(filler)
    reward = await Item.create("diamond", 3, name="Reward", glint=True)
    await reward.set_lore("A shiny reward")
    await shop.set(13, reward)
    await shop.lock()
    await shop.open(player)
```

Use `inventory[slot]`, `len(inventory)`, membership (`"diamond" in inventory`),
`inventory.count("diamond")`, `await inventory.set(slot, item)` and
`await inventory.take(slot)`. `await player.give(item)` returns leftovers
instead of discarding them; set `drop_leftover=True` to drop extras.
Player inventories also expose main/off-hand, armor and selected hotbar slots.
Items support names, lore, enchantments, durability, tags, glint and copies.
Item transfer methods preserve the original Item by copying it before passing it to the host. `Menu.fill()` copies it into each target slot. Menus support
chest sizes from one to six rows and other native screens through
`Menu.for_screen(title, screen)`.

Inventory interaction events can be registered with
`listen(on_inventory_click)` and `listen(on_inventory_close)`.
The current WIT inventory-click event supplies the screen type, slot and
item but no unique GUI instance identifier. Automatic per-menu click
routing needs reliable instance identity from the host. Use explicit event
listeners for click handling.


### Recipes

Register recipes during plugin load via the recipe manager.

```python
async def on_load(ctx):
    await ctx.recipes.shaped(
        "extra_torches",
        ["C", "S"],
        {"C": ["coal", "charcoal"], "S": "stick"},
        "torch",
        count=5,
    )

    await ctx.recipes.shapeless(
        "bread_from_wheat",
        ["wheat", "wheat", "wheat"],
        "bread",
    )

    await ctx.recipes.cooking(
        "roasted_potato", "potato", "baked_potato",
        station="smoking", ticks=100, experience=0.35,
    )
```

A recipe name without a namespace uses the plugin's name. Item identifiers
without a namespace use Minecraft's namespace. Ingredients accept item names,
`"#minecraft:logs"` style tags and lists of alternative items. Shaped
patterns use spaces for empty slots and one ingredient per non-space
character. Cooking stations are smelting, blasting, smoking and campfire.
Recipe IDs and output sizes are validated before registration. The current
host supports an item type and amount as the recipe output; custom item
components require additional host support.


## Low-level API quick start

1. Install `pumpkin-api-py`:

```bash
pip install pumpkin-api-py
```

2. Create your plugin (`main.py`):

```python
from pumpkin_api import Plugin, context, logging, metadata, register_plugin

PluginMetadata = metadata.PluginMetadata

class MyPlugin(Plugin):
    def metadata(self) -> PluginMetadata:
        return PluginMetadata(
            name="my-python-plugin",
            version="0.1.0",
            authors=["you"],
            description="An example python plugin.",
            dependencies=[],
            permissions=[]
        )

    def on_load(self, ctx: context.Context) -> None:
        logging.log(logging.Level.INFO, "Python plugin loaded!")

register_plugin(MyPlugin)
```

3. Build your plugin into a WebAssembly component:

```bash
pumpkin-plugin-build main -o my_plugin.wasm
```
