from pumpkin_api.simple import *

warps = None


def on_load(ctx):
    global warps
    warps = ctx.storage("warps.json")
    if not warps.path.exists():
        with warps.edit():
            warps["spawn"] = {"world": "minecraft:overworld", "position": [0, 80, 0]}
    register_permission("use", default="allow")
    register_permission("manage", default="op", children={"use": True})
    register_command("warp", warp, aliases=["w"], permission="use",
                     suggestions={"name": suggest_warps})
    register_command("warp set", set_warp, permission="manage")
    register_command("warp delete", delete_warp, permission="manage",
                     suggestions={"name": suggest_warps})
    register_command(announce, default="op")
    register_command(speed, bounds={"level": (1, 5)})


def suggest_warps(player, partial):
    return warps.keys()


async def warp(player: Player, name: str = "spawn"):
    destination = warps.get(name)
    if destination is None:
        player.send_message("Unknown warp.", color="red")
        return 0
    world = player.server.world(destination["world"])
    if world is None:
        player.send_message("The warp world is unavailable.")
        return 0
    await player.teleport(destination["position"], world=world)


def set_warp(player: Player, name: str):
    with warps.edit():
        warps[name] = {"world": player.world.name, "position": list(player.position)}
    player.send_message(f"Saved warp {name}!", color="green")


def delete_warp(player: Player, name: str):
    if name in warps:
        with warps.edit():
            del warps[name]
        player.send_message(f"Deleted warp {name}.")


def announce(sender, message: GreedyText):
    sender.server.broadcast(message, color="gold")


async def speed(player: Player, level: int = 1):
    await player.effect("speed", duration=200, amplifier=level - 1)
