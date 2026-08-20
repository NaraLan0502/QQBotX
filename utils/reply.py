"""回复封装：文本 / Markdown / 富媒体 / 引用回复，兼容群聊、单聊、频道消息。

被动回复有效期：群 5 分钟/5 次，单聊 60 分钟/4 次（以 msg_id 传递）。
主动消息发送统一走 messaging.send_message（共享频控）。
"""

import logging

from botpy.message import C2CMessage, GroupMessage
from botpy.types.inline import Keyboard
from botpy.types.message import MarkdownPayload, Media, Reference

log = logging.getLogger(__name__)

# 群聊/单聊接口支持 msg_type；频道消息接口无此参数
_GROUP_LIKE = (GroupMessage, C2CMessage)


def _is_group_like(message) -> bool:
    return isinstance(message, _GROUP_LIKE)


async def _send(message, kwargs: dict, *, raise_on_error: bool = False):
    try:
        return await message.reply(**kwargs)
    except Exception:
        log.exception("回复消息失败: %s", message.id)
        if raise_on_error:
            raise
        return None


async def reply_text(message, text: str, *, raise_on_error: bool = False):
    """文本回复（msg_type=0）。"""
    if _is_group_like(message):
        return await _send(message, {"msg_type": 0, "content": text}, raise_on_error=raise_on_error)
    return await _send(message, {"content": text}, raise_on_error=raise_on_error)


async def reply_markdown(message, md: str):
    """Markdown 回复（msg_type=2，自定义模板）。"""
    payload = MarkdownPayload(content=md)
    if _is_group_like(message):
        return await _send(message, {"msg_type": 2, "markdown": payload})
    return await _send(message, {"markdown": payload})


async def reply_media(message, file_info: str):
    """富媒体回复（msg_type=7），file_info 由上传接口返回。"""
    payload = Media(file_info=file_info)
    if _is_group_like(message):
        return await _send(message, {"msg_type": 7, "media": payload})
    raise TypeError(f"不支持对 {type(message).__name__} 发送富媒体消息")


async def reply_with_keyboard(message, text: str, keyboard: Keyboard):
    """带键盘按钮的回复，仅群聊/单聊支持。"""
    if not _is_group_like(message):
        raise TypeError(f"不支持对 {type(message).__name__} 发送键盘消息")
    return await _send(message, {"msg_type": 0, "content": text, "keyboard": keyboard})


async def reply_reference(message, text: str):
    """引用回复：需使用 REFIDX 索引（来自事件 message_scene.ext），不能用普通消息 ID。

    参考 https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/type/message.html
    """
    ref_id = getattr(message, "ref_index", "") or ""
    if not ref_id:
        log.warning("消息事件无 message_scene 引用索引，退回普通回复")
        return await reply_text(message, text)

    reference = Reference(message_id=ref_id, ignore_get_message_error=True)
    if _is_group_like(message):
        return await _send(message, {"msg_type": 0, "content": text, "message_reference": reference})
    return await _send(message, {"content": text, "message_reference": reference})
