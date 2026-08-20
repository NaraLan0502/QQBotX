"""群聊 @ 机器人消息处理。"""

import logging

from botpy.message import GroupMessage

from commands import route_message

log = logging.getLogger(__name__)


async def on_message(client, message: GroupMessage):
    log.info("收到群聊消息")
    prefix = client.config.get("behavior", {}).get("command_prefix", "/")
    await route_message(client, message, prefix)
