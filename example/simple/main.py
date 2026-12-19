from pumpkin_api.simple import INFO, log


def on_load(ctx):
    log(INFO, f"Python plugin loaded! Online players: {ctx.server.player_count}")


def on_unload():
    log(INFO, "Python plugin unloaded!")
