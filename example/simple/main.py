from pumpkin_api.simple import *


def on_load():
    log(INFO, "Python plugin loaded!")
    register_command(hello, description="A simple hello command")
    listen(on_player_join)


def on_player_join(event):
    log(INFO, f"Player {event.player.name} joined!")


def hello(sender):
    sender.send_message("Hello from Python!")


def on_shutdown():
    log(INFO, "Unloading...")
