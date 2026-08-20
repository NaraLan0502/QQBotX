"""发送核心：面向「目标 + 内容」的群聊/单聊消息发送。

事件处理器、外部 HTTP 接口（api_server.py）共用同一套逻辑与频控。

发送走主动消息（不带 msg_id），受官方频控约束：
- 单聊：未认证 5qps / 30qpm；单关系 20qpm；日 1000 条/用户
- 群聊：未认证 30qpm；单关系 20qpm；日 1000 条/群
（参考 QQ机器人.md「主动消息与被动消息」章节）

msg_id / event_id 为可选参数：携带后按被动回复计费（群 5 分钟/5 次，
单聊 60 分钟/4 次），不占主动频次，但有效期内发送次数受限。

富媒体（msg_type=7）支持远程 URL 直传与本地数据上传（分片），
先通过 media.upload 获取 file_info 再发送（见 utils/media.py）。
"""

import logging
from typing import Optional, Union

from botpy.api import message as botpy_message
from botpy.errors import AuthenticationFailedError, ForbiddenError, NotFoundError, ServerError
from botpy.types.inline import Keyboard

MarkdownPayload = botpy_message.MarkdownPayload
Media = botpy_message.Media

from utils.alert import notify
from utils import media
from utils.ratelimit import limiter

log = logging.getLogger(__name__)

# 主动消息频控（官方：单聊 5qps/30qpm，群聊未认证 30qpm，单关系 20qpm）
PROACTIVE_QPM = 30
PROACTIVE_RELATION_QPM = 20
PROACTIVE_DAILY = 1000  # 每条关系/群每日上限

# 频控 key 前缀
_RL_DAILY = "proactive:daily"
_RL_QPM = "proactive:qpm"
_RL_GLOBAL = "proactive:global"


class SendError(Exception):
    """发送失败（目标/参数/上游错误统一包装）。"""

    def __init__(self, message: str, code: int = 5001):
        super().__init__(message)
        self.code = code


def _target_key(chat_type: str, openid: str) -> str:
    return f"{chat_type}:{openid}"


def _rate_limit(chat_type: str, openid: str) -> None:
    key = _target_key(chat_type, openid)
    if not limiter.allow(f"{_RL_DAILY}:{key}", PROACTIVE_DAILY, 86400):
        log.warning("主动消息每日上限触发 type=%s", chat_type)
        raise SendError(f"该目标今日主动消息已达上限（{PROACTIVE_DAILY} 条）", 4291)
    if not limiter.allow(f"{_RL_QPM}:{key}", PROACTIVE_RELATION_QPM, 60):
        log.warning("主动消息单关系频控触发 type=%s", chat_type)
        raise SendError("该目标单关系频控触发（20qpm），请稍后再试", 4291)
    if not limiter.allow(_RL_GLOBAL, PROACTIVE_QPM, 60):
        log.warning("主动消息全局频控触发")
        raise SendError("机器人全局主动消息频控触发（30qpm），请稍后再试", 4291)


def _route(client, chat_type: str, openid: str):
    api = client.api
    if chat_type == "group":
        return api.post_group_message, {"group_openid": openid}
    if chat_type == "c2c":
        return api.post_c2c_message, {"openid": openid}
    raise SendError(f"未知 chat_type: {chat_type}", 4001)


def _check_business_error(result) -> None:
    """HTTP 200 但响应带非 0 code 时视为业务错误（如 openid 无效、频控等）。"""
    if isinstance(result, dict) and result.get("code") not in (None, 0):
        code = int(result.get("code"))
        msg = result.get("message") or result.get("msg") or "未知错误"
        log.warning("发送业务错误 code=%s", code)
        raise SendError(f"平台返回错误: {msg}", _map_business_code(code))


def _map_business_code(code: int) -> int:
    """上游业务错误码 → 接口错误码（参考 QQ 开放平台错误码文档）。"""
    mapping = {
        11255: 4041,   # 目标 openid 不存在或机器人未添加为好友（C2C）
        11264: 4041,   # 目标 openid 不存在或机器人未添加到群
        11263: 4041,   # 群不存在或机器人未入群
        11293: 4291,   # 主动消息频控触发
        11294: 4291,
        11295: 4001,   # 主动消息未获得授权
        11296: 4001,   # 主动消息不合法
        11297: 4291,   # 主动消息每日限额
        130004: 4011,  # access_token 无效
        130001: 5001,  # 接口调用失败
        130003: 4041,  # openid 无效
        130018: 4041,  # openid 无效
    }
    return mapping.get(code, 5001)


def _handle_sdk_error(e: Exception, chat_type: str, openid: str) -> "SendError":
    """SDK 按 HTTP 状态码抛错（ServerError 兜底），从消息文本中提取上游业务码。"""
    import re

    msg = str(e) or ""
    # vendored SDK 异常消息格式：[业务code] 描述（见 botpy/http.py 补丁）
    match = re.search(r"\[(\d+)\]", msg)
    if match:
        code = int(match.group(1))
        if code == 11255:  # 目标不存在/已注销/未添加为好友
            return SendError(f"目标不存在或机器人未添加为好友/未入群（{msg}）", 4041)
        if code in (11263, 11264, 130003, 130018):
            return SendError(f"目标 openid 无效（{msg}）", 4041)
        if code in (11293, 11294, 11297):
            return SendError(f"主动消息频控触发（{msg}）", 4291)
        if code in (11295, 11296):
            return SendError(f"主动消息未获授权/不合法（{msg}）", 4001)
        if code == 130004:
            return SendError(f"access_token 无效（{msg}）", 4011)
    return SendError(f"平台返回错误: {e}", 5001)


async def send_message(
    client,
    chat_type: str,
    openid: str,
    content: Optional[str] = None,
    msg_type: int = 0,
    *,
    media_url: Optional[str] = None,
    media_data: Optional[bytes] = None,
    file_type: int = 0,
    file_name: str = "",
    msg_id: Optional[str] = None,
    event_id: Optional[str] = None,
    is_wakeup: bool = False,
    msg_seq: Optional[int] = None,
    markdown: Optional[Union[str, dict]] = None,
    keyboard: Optional[Keyboard] = None,
) -> Optional[dict]:
    """发送群聊/单聊消息。成功返回 SDK 消息字典，失败抛 SendError。

    参数与官方接口对齐：msg_type 0=文本、2=Markdown、7=富媒体（需 media_url
    或 media_data，二者取一；file_type/file_name 可选，类型缺省按后缀/文件头
    推断）。不带 msg_id/event_id 时按主动消息发送（走频控）；携带时按被动回复
    计费，占用平台「限时有限次」名额但不占主动频控。
    """
    if chat_type not in ("group", "c2c"):
        raise SendError(f"未知 chat_type: {chat_type}", 4001)
    if not openid or not str(openid).strip():
        raise SendError(f"{chat_type} 目标 openid 为空", 4001)
    if media_url is not None and media_data is not None:
        raise SendError("media_url 与 media_data 不能同时提供", 4001)

    post, route_kwargs = _route(client, chat_type, openid)

    kwargs: dict = {"msg_type": msg_type, "content": content}
    if msg_id is not None:
        kwargs["msg_id"] = msg_id
        if msg_seq is not None:
            kwargs["msg_seq"] = msg_seq
    elif event_id is not None:
        kwargs["event_id"] = event_id
    if is_wakeup:
        kwargs["is_wakeup"] = True
    if markdown is not None:
        kwargs["markdown"] = markdown if isinstance(markdown, dict) else MarkdownPayload(content=markdown)
    if keyboard is not None:
        kwargs["keyboard"] = keyboard

    if media_url is not None or media_data is not None:
        try:
            file_info = await media.upload(
                client.api, chat_type, openid,
                url=media_url, data=media_data, file_name=file_name, file_type=file_type,
            )
        except media.MediaUploadError as e:
            raise SendError(str(e), 5001) from None
        kwargs["media"] = Media(file_info=file_info)

    if not msg_id and not event_id:
        _rate_limit(chat_type, openid)

    try:
        result = await post(**route_kwargs, **kwargs)
        if result is None:
            raise SendError("发送失败：上游无响应", 5001)
        _check_business_error(result)
        return result
    except SendError:
        raise
    except NotFoundError as e:
        log.warning("发送目标不存在 type=%s error=%s", chat_type, type(e).__name__)
        raise SendError(f"目标不存在或机器人未添加（{e}）", 4041) from None
    except (ServerError, AuthenticationFailedError, ForbiddenError) as e:
        log.warning("发送上游错误 type=%s error=%s", chat_type, type(e).__name__)
        raise _handle_sdk_error(e, chat_type, openid) from None
    except Exception as e:
        log.error("发送消息异常 type=%s error=%s", chat_type, type(e).__name__)
        notify("[QQBot] 主动消息发送异常", f"error={type(e).__name__}\ntype={chat_type}", client.config)
        raise SendError(f"发送异常: {e}", 5001) from None


async def send_text(client, chat_type: str, openid: str, text: str, **kwargs) -> Optional[dict]:
    return await send_message(client, chat_type, openid, text, 0, **kwargs)


async def send_markdown(client, chat_type: str, openid: str, md: str, **kwargs) -> Optional[dict]:
    return await send_message(client, chat_type, openid, None, 2, markdown=md, **kwargs)


async def send_media(client, chat_type: str, openid: str, media_url: str, **kwargs) -> Optional[dict]:
    return await send_message(client, chat_type, openid, None, 7, media_url=media_url, **kwargs)
