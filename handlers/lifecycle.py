"""生命周期事件处理：进群/退群/加好友/删好友、主动消息接受/拒绝。

事件对象见 server/botpy/manage.py：
- GroupManageEvent: group_openid / op_member_openid（操作者 openid）
- C2CManageEvent: openid

注意：C2C 场景无法主动发消息给拒绝过机器人的用户，进群事件里 op_member_openid
为操作者，可用于后续识别。
"""

import logging

from botpy.manage import C2CManageEvent, GroupManageEvent

log = logging.getLogger(__name__)


async def on_group_add_robot(client, event: GroupManageEvent):
    log.info("收到进群事件:%s",event.group_openid)


async def on_group_del_robot(client, event: GroupManageEvent):
    log.info("收到退群事件:%s",event.group_openid)


async def on_group_msg_receive(client, event: GroupManageEvent):
    log.info("收到群主动消息开启事件")


async def on_group_msg_reject(client, event: GroupManageEvent):
    log.info("收到群主动消息拒绝事件")


async def on_friend_add(client, event: C2CManageEvent):
    log.info("收到加好友事件:%s",event.openid)


async def on_friend_del(client, event: C2CManageEvent):
    log.info("收到删好友事件:%s",event.openid)


async def on_c2c_msg_receive(client, event: C2CManageEvent):
    log.info("收到单聊主动消息开启事件")


async def on_c2c_msg_reject(client, event: C2CManageEvent):
    log.info("收到单聊主动消息拒绝事件")
