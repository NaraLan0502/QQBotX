"""事件入口路由：按事件类型分发到对应 handler。"""

import logging

from botpy.message import C2CMessage, GroupMessage

from handlers import c2c, group

log = logging.getLogger(__name__)


async def dispatch_group_at(client, message: GroupMessage):
    try:
        await group.on_message(client, message)
    except Exception:
        log.exception("群消息处理失败")


async def dispatch_c2c(client, message: C2CMessage):
    try:
        await c2c.on_message(client, message)
    except Exception:
        log.exception("C2C 消息处理失败")
