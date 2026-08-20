"""BotClient 子类：注册事件方法，分发到 events 路由。"""

import logging

import botpy
from botpy.manage import C2CManageEvent, GroupManageEvent
from botpy.message import C2CMessage, GroupMessage

from commands import conversations
from events import dispatch_c2c, dispatch_group_at
from handlers import lifecycle
from utils import alert

log = logging.getLogger(__name__)


class BotClient(botpy.Client):
    def __init__(self, config: dict, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.config = config

    async def on_ready(self):
        # on_ready 也会在重连后触发，取消断线期间遗留的进程内会话。
        await conversations.close()
        robot = getattr(self, "robot", None) or {}
        log.info("机器人 %s 已上线", getattr(robot, "name", "未知"))

    async def on_group_at_message_create(self, message: GroupMessage):
        await dispatch_group_at(self, message)

    async def on_c2c_message_create(self, message: C2CMessage):
        await dispatch_c2c(self, message)

    # ---- 生命周期事件（public_messages intent，1<<25）----
    async def on_group_add_robot(self, event: GroupManageEvent):
        await lifecycle.on_group_add_robot(self, event)

    async def on_group_del_robot(self, event: GroupManageEvent):
        await lifecycle.on_group_del_robot(self, event)

    async def on_group_msg_receive(self, event: GroupManageEvent):
        await lifecycle.on_group_msg_receive(self, event)

    async def on_group_msg_reject(self, event: GroupManageEvent):
        await lifecycle.on_group_msg_reject(self, event)

    async def on_friend_add(self, event: C2CManageEvent):
        await lifecycle.on_friend_add(self, event)

    async def on_friend_del(self, event: C2CManageEvent):
        await lifecycle.on_friend_del(self, event)

    async def on_c2c_msg_receive(self, event: C2CManageEvent):
        await lifecycle.on_c2c_msg_receive(self, event)

    async def on_c2c_msg_reject(self, event: C2CManageEvent):
        await lifecycle.on_c2c_msg_reject(self, event)

    async def on_error(self, event_method: str, *args, **kwargs):
        detail = f"事件: {event_method}\n{alert.format_traceback()}"
        alert.notify(f"[QQBot] 事件 {event_method} 处理异常", detail, self.config)
        log.exception("事件 %s 处理异常", event_method)
