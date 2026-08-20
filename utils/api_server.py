"""外部调用 HTTP 服务：对外暴露消息发送接口，供其他脚本调用。

运行在机器人进程内（与 WS 客户端同一 asyncio 事件循环），
直接复用 client.api（同 token 鉴权）与 messaging 频控。

接口一览（详见 docs/外部调用.md）：
  POST /api/v1/messages         # 通用入口（按 chat_type 路由）
  POST /api/v1/groups/{group_openid}/messages
  POST /api/v1/c2c/{user_openid}/messages
  GET  /api/v1/health

安全：默认只监听 127.0.0.1；配置 server.api.token 后要求
Authorization: Bearer <token>。
"""

import base64
import hmac
import json
import logging
import time
from typing import Optional

from aiohttp import web

from utils import messaging

log = logging.getLogger(__name__)

MAX_REQUEST_SIZE = 1 * 1024 * 1024  # 请求体上限 1MB

# 允许透传的字段（白名单，其余一律忽略）
_WHITELISTED_FIELDS = {
    "content", "msg_type", "msg_id", "event_id", "is_wakeup", "msg_seq",
    "media_url", "file_type", "file_name", "media_data",
    "markdown", "keyboard",
}

# 媒体类型：1 图片，2 视频，3 语音，4 文件
_VALID_FILE_TYPES = {1, 2, 3, 4}

# 消息体上限：需容纳 base64 编码的本地媒体（4/3 膨胀），预留到 260MB
MAX_REQUEST_SIZE = 260 * 1024 * 1024

# 接口错误码 → HTTP 状态码
_HTTP_BY_CODE = {4001: 400, 4011: 401, 4041: 404, 4291: 429, 5001: 500}


class ApiConfig:
    """server.api 配置段。"""

    def __init__(self, cfg: dict):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.host = str(cfg.get("host", "127.0.0.1"))
        self.port = int(cfg.get("port", 8500))
        self.token = str(cfg.get("token") or "")


def _json_error(status: int, code: int, message: str) -> web.Response:
    return web.json_response({"code": code, "message": message}, status=status)


def _auth_error() -> web.Response:
    return _json_error(401, 4011, "鉴权失败：token 无效")


def _check_auth(request: web.Request, api_cfg: ApiConfig) -> Optional[web.Response]:
    if not api_cfg.token:
        return None
    header = request.headers.get("Authorization", "")
    # 恒定时间比较，避免时序侧信道
    if not hmac.compare_digest(header, "Bearer " + api_cfg.token):
        return _auth_error()
    return None


async def _read_json(request: web.Request):
    """读请求体并解析 JSON，返回 (data, 错误响应)。"""
    try:
        body = await request.read()
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        return None, _json_error(400, 4001, "请求体必须是合法 JSON")
    if not isinstance(data, dict):
        return None, _json_error(400, 4001, "请求体必须是 JSON 对象")
    return data, None


def _validate_target(data: dict):
    """通用入口参数校验，返回 (chat_type, openid) 或错误响应。"""
    chat_type = data.get("chat_type")
    if chat_type not in ("group", "c2c"):
        return _json_error(400, 4001, "chat_type 必须为 group 或 c2c")

    openid = data.get("group_openid" if chat_type == "group" else "user_openid")
    if not openid or not str(openid).strip():
        key = "group_openid" if chat_type == "group" else "user_openid"
        return _json_error(400, 4001, f"{key} 不能为空")

    return chat_type, str(openid)


def _apply_msg_fallback(data: dict) -> None:
    """msg 字段回退：msg_type 缺省/0 且无 content 时用 msg 当文本内容。"""
    if data.get("msg_type", 0) == 0 and not data.get("content") and data.get("msg"):
        data["content"] = data["msg"]


def _build_kwargs(data: dict):
    """提取发送参数，返回 (kwargs, 错误响应)。"""
    kwargs = {}
    for field in _WHITELISTED_FIELDS:
        if field in data:
            kwargs[field] = data[field]

    msg_type = kwargs.get("msg_type", 0)
    if not isinstance(msg_type, int) or msg_type not in (0, 2, 7):
        return None, _json_error(400, 4001, "msg_type 仅支持 0(文本) / 2(Markdown) / 7(富媒体)")

    file_type = kwargs.get("file_type", 0)
    if isinstance(file_type, str) and file_type.strip().isdigit():
        file_type = int(file_type)
        kwargs["file_type"] = file_type
    if file_type not in (0, *_VALID_FILE_TYPES):
        return None, _json_error(400, 4001, "file_type 仅支持 1(图片) / 2(视频) / 3(语音) / 4(文件)")

    if msg_type == 0:
        content = kwargs.get("content")
        if not content or not str(content).strip():
            return None, _json_error(400, 4001, "msg_type=0 时 content 不能为空")
        kwargs["content"] = str(content)
    elif msg_type == 2:
        markdown = kwargs.get("markdown")
        if isinstance(markdown, str):
            kwargs["markdown"] = {"content": markdown}
        elif not isinstance(markdown, dict):
            return None, _json_error(400, 4001, "msg_type=2 时需提供 markdown 字符串或对象")
    else:  # msg_type == 7
        media_url = kwargs.get("media_url")
        media_data = kwargs.get("media_data")
        if not media_url and not media_data:
            return None, _json_error(400, 4001, "msg_type=7 时需提供 media_url（远程资源）或 media_data（base64 本地数据）")
        if media_url and media_data:
            return None, _json_error(400, 4001, "media_url 与 media_data 不能同时提供")
        if media_data:
            try:
                kwargs["media_data"] = base64.b64decode(media_data, validate=True)
            except (ValueError, TypeError):
                return None, _json_error(400, 4001, "media_data 必须是合法的 base64 字符串")
            if not kwargs["media_data"]:
                return None, _json_error(400, 4001, "media_data 解码后为空")
            kwargs.pop("media_url", None)
        else:
            kwargs.pop("media_data", None)
            kwargs.pop("content", None)

    if kwargs.get("msg_id") and kwargs.get("event_id"):
        return None, _json_error(400, 4001, "msg_id 与 event_id 不能同时使用")

    if "is_wakeup" in kwargs and not isinstance(kwargs["is_wakeup"], bool):
        kwargs["is_wakeup"] = bool(kwargs["is_wakeup"])

    return kwargs, None


async def _do_send(client, chat_type: str, openid: str, kwargs: dict) -> web.Response:
    try:
        result = await messaging.send_message(client, chat_type, openid, **kwargs)
    except messaging.SendError as e:
        status = _HTTP_BY_CODE.get(e.code, 400)
        return _json_error(status, e.code, str(e))
    except Exception as e:
        log.exception("接口发送异常")
        return _json_error(500, 5001, f"服务器内部错误: {e}")
    return web.json_response(result)


def _register_routes(app: web.Application, client, api_cfg: ApiConfig):
    async def handle_messages(request: web.Request):
        if (err := _check_auth(request, api_cfg)) is not None:
            return err
        data, err = await _read_json(request)
        if err is not None:
            return err
        target = _validate_target(data)
        if isinstance(target, web.Response):
            return target
        chat_type, openid = target

        _apply_msg_fallback(data)
        kwargs, err = _build_kwargs(data)
        if err is not None:
            return err
        return await _do_send(client, chat_type, openid, kwargs)

    async def handle_group_messages(request: web.Request):
        if (err := _check_auth(request, api_cfg)) is not None:
            return err
        data, err = await _read_json(request)
        if err is not None:
            return err
        openid = request.match_info.get("group_openid", "")
        if not openid:
            return _json_error(400, 4001, "路径缺少 group_openid")

        _apply_msg_fallback(data)
        kwargs, err = _build_kwargs(data)
        if err is not None:
            return err
        return await _do_send(client, "group", openid, kwargs)

    async def handle_c2c_messages(request: web.Request):
        if (err := _check_auth(request, api_cfg)) is not None:
            return err
        data, err = await _read_json(request)
        if err is not None:
            return err
        openid = request.match_info.get("user_openid", "")
        if not openid:
            return _json_error(400, 4001, "路径缺少 user_openid")

        _apply_msg_fallback(data)
        kwargs, err = _build_kwargs(data)
        if err is not None:
            return err
        return await _do_send(client, "c2c", openid, kwargs)

    async def handle_health(request: web.Request):
        return web.json_response({"status": "ok", "time": int(time.time())})

    app.router.add_post("/api/v1/messages", handle_messages)
    app.router.add_post("/api/v1/groups/{group_openid}/messages", handle_group_messages)
    app.router.add_post("/api/v1/c2c/{user_openid}/messages", handle_c2c_messages)
    app.router.add_get("/api/v1/health", handle_health)


async def start_api_server(client, config: dict) -> Optional[web.AppRunner]:
    """按 server.api 配置启动 HTTP 服务；未启用时返回 None。"""
    api_cfg = ApiConfig(config.get("server") or {})
    if not api_cfg.enabled:
        log.info("外部调用接口未启用（server.api.enabled=false）")
        return None

    app = web.Application(client_max_size=MAX_REQUEST_SIZE)
    _register_routes(app, client, api_cfg)

    # handle_signals=False：信号/关闭由主流程（client.run）统一处理，Windows 上 add_signal_handler 不可靠
    runner = web.AppRunner(app, handle_signals=False)
    await runner.setup()
    site = web.TCPSite(runner, api_cfg.host, api_cfg.port)
    await site.start()
    log.info("外部调用接口已启动: http://%s:%s （token 鉴权: %s）",
             api_cfg.host, api_cfg.port, "开启" if api_cfg.token else "关闭")
    return runner


async def close_api_server(runner: Optional[web.AppRunner]) -> None:
    if runner is not None:
        await runner.cleanup()
