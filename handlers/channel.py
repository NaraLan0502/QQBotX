"""频道消息处理（按需启用：需在 config.yaml 打开对应 intents）。"""

import logging

from botpy.message import Message

from utils.reply import reply_text

log = logging.getLogger(__name__)


async def on_message(client, message: Message):
    log.info("收到频道消息（命令与多轮会话暂未接入）")
    prefix = client.config.get("behavior", {}).get("reply_prefix", "")
    #await reply_text(message, f"{prefix}已收到频道消息")
