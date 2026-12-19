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
