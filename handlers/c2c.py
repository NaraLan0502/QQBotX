"""单聊（C2C）消息处理。"""

import logging

from botpy.message import C2CMessage

from commands import route_message

log = logging.getLogger(__name__)


async def on_message(client, message: C2CMessage):
    log.info("收到单聊消息")
    prefix = client.config.get("behavior", {}).get("command_prefix", "/")
    await route_message(client, message, prefix)
