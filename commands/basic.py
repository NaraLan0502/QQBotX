"""基础指令：help / ping。"""

from commands import command, help_text
from utils.reply import reply_text


@command("help", "显示指令帮助", allow=["global"])
async def help_(client, message, args):
    prefix = client.config.get("behavior", {}).get("command_prefix", "/")
    await reply_text(message, help_text(prefix, message))


""" @command("ping", "心跳检查", allow=["user:4E2F71A3CBC1B5D9066ED7C476C4754D"])
async def ping(client, message, args):
    await reply_text(message, "pong") """

""" @command("test", "测试", allow=["global"])
async def test(client, message, args):
    await reply_text(message, "test") """
