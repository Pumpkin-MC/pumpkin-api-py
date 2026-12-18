from pumpkin_api.simple import *

config = None
homes = None


async def on_load(ctx):
    global config, homes
    config = ctx.config({"greeting": "Welcome!", "join_sound": "entity.player.levelup"})
    homes = ctx.storage("homes.json")
    register_command(greet, description="Greet a player", aliases=["hi"])
    register_command(sethome)
    register_command(home)
    register_command(heal, default="op")
    register_command(spawn_demo, default="op")
    register_command(menu)
    register_ipc(echo)
    listen(on_player_join)
    listen(on_block_break)
    repeat(1200, announce)
    await ctx.recipes.shaped(
        "extra_torches", ["C", "S"], {"C": "charcoal", "S": "stick"},
        "torch", count=5, category="misc"
    )


def greet(sender, target: Player, times: int):
    if not 1 <= times <= 5:
        sender.send_message("Choose between 1 and 5 greetings.", color="red")
        return 0
    for _ in range(times):
        target.send_message(f"Hello from {sender.name}!", color="green")


def on_player_join(event):
    event.player.send_message(config["greeting"], color="green")
    event.player.play_sound(config["join_sound"])
    event.player.spawn_particles("happy_villager", count=12, offset=(0.5, 1, 0.5))


def sethome(player: Player):
    homes[player.uuid] = {"world": player.world.name, "position": list(player.position)}
    homes.save()
    player.send_message("Home saved!")


async def home(sender):
    player = sender.player
    if player is None:
        return 0
    saved = homes.get(player.uuid)
    if saved is None:
        player.send_message("Set a home first.")
        return 0
    destination = sender.server.world(saved["world"])
    if destination is None:
        player.send_message("Your home world is unavailable.", color="red")
        return 0
    await player.teleport(saved["position"], world=destination)
    player.play_sound("entity.enderman.teleport")


def heal(player: Player):
    player.health = player.max_health
    player.send_message("Healed!")


async def spawn_demo(player: Player):
    entity = await player.world.spawn_entity("armor_stand", player.position.offset(x=2))
    entity.custom_name = "Example entity"
    entity.name_visible = True
    entity.glowing = True


async def menu(player: Player):
    shop = Menu("Example menu", rows=3)
    filler = await Item.create("gray_stained_glass_pane", name=" ")
    await shop.fill(filler)
    diamond = await Item.create("diamond", name="Example item", lore=["Hello from Python!"], glint=True)
    await shop.set(13, diamond)
    await shop.allow_items()
    await shop.open(player)


def on_block_break(event):
    if event.player is not None and event.player.position.y < 0:
        event.cancel()


def announce(server):
    server.broadcast(f"Players online: {server.player_count}")


def echo(sender, data):
    return {"sender": sender, "data": data}
