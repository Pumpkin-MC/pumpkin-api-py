from pumpkin_api.simple import INFO, log


def on_load():
    log(INFO, "Python plugin loaded!")


def on_unload():
    log(INFO, "Python plugin unloaded!")
