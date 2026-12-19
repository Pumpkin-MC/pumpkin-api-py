from pumpkin_api.simple import INFO, listen, log


def on_load(ctx):
    log(INFO, f"Python plugin loaded! Online players: {ctx.server.player_count}")
    listen(on_player_join)


def on_player_join(event):
    event.join_message = f"Welcome, {event.player.name}!"


def on_unload():
    log(INFO, "Python plugin unloaded!")
