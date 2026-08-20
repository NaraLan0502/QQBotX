"""指令注册、插件加载与统一文本路由。"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from dataclasses import dataclass
from enum import Enum, auto
from types import ModuleType
from typing import Awaitable, Callable

from botpy.message import BaseMessage, C2CMessage, GroupMessage
from commands.conversation import (
    ConversationKey, ConversationManager, ConversationResult, ConversationStatus, conversations,
)
from commands.permissions import is_allowed, parse_allow
from commands.plugin_runtime import report_plugin_contract
from utils.reply import reply_text

log = logging.getLogger(__name__)
CommandHandler = Callable[[object, BaseMessage, str], Awaitable[None]]
_registry: dict[str, tuple[CommandHandler, str, frozenset]] = {}
_loaded_plugins: list[ModuleType] = []


class RouteStatus(Enum):
    CONVERSATION = auto()
    CANCELLED = auto()
    COMMAND = auto()
    PREFIX_ONLY = auto()
    UNKNOWN_COMMAND = auto()
    UNHANDLED = auto()


@dataclass(frozen=True, slots=True)
class RouteResult:
    status: RouteStatus
    command: str = ""


def command(name: str, help_text: str = "", allow=None):
    """注册前缀指令；allow 支持 user/group/global scope。"""
    def decorator(func: CommandHandler) -> CommandHandler:
        _registry[name] = (func, help_text, parse_allow(allow))
        return func
    return decorator


async def route_message(client, message: BaseMessage, prefix: str) -> RouteResult:
    """唯一文本路由：精确取消 → 会话 → 前缀/命令 → 普通文本。"""
    
    content = (message.content or "").strip()
    cancel_command = f"{prefix}取消" if prefix else ""
    if cancel_command and content == cancel_command:
        cancelled = conversations.cancel(message)
        await reply_text(message, "已取消当前操作" if cancelled else "当前没有进行中的操作")
        return RouteResult(RouteStatus.CANCELLED)

    if conversations.consume(message):
        return RouteResult(RouteStatus.CONVERSATION)
    if not prefix or not content.startswith(prefix):
        return RouteResult(RouteStatus.UNHANDLED)

    command_text = content[len(prefix):].strip()
    if not command_text:
        return RouteResult(RouteStatus.PREFIX_ONLY)
    parts = command_text.split(maxsplit=1)
    name = parts[0]
    args = parts[1] if len(parts) > 1 else ""
    handler, _, allow = _registry.get(name, (None, "", frozenset()))
    if handler is None:
        await reply_text(message, f"{prefix}未知指令，发 {prefix}help 查看可用指令")
        return RouteResult(RouteStatus.UNKNOWN_COMMAND, name)
    if not is_allowed(allow, message):
        log.info("指令被白名单拦截 command=%s", name)
        return RouteResult(RouteStatus.COMMAND, name)

    if isinstance(message, C2CMessage):
        log.info("指令命中 %s , 来源: %s", name, message.author.user_openid)
    elif isinstance(message, GroupMessage):
        log.info("指令命中 %s , 来源: %s@%s", name, message.group_openid ,message.author.member_openid)
    try:
        await handler(client, message, args)
    except Exception as exc:
        detailed = bool((getattr(client, "config", {}) or {}).get("logging", {}).get("detailed_diagnostics"))
        if detailed:
            if isinstance(message, C2CMessage):
                log.exception("指令处理失败 %s , 来源: %s", name, message.author.user_openid)
            elif isinstance(message, GroupMessage):
                log.exception("指令处理失败 %s , 来源: %s@%s", name, message.group_openid ,message.author.member_openid)
        else:
            if isinstance(message, C2CMessage):
                log.error("指令处理失败 %s error=%s , 来源: %s", name, type(exc).__name__, message.author.user_openid)
            elif isinstance(message, GroupMessage):
                log.error("指令处理失败 %s error=%s , 来源: %s@%s", name, type(exc).__name__, message.group_openid ,message.author.member_openid)
    return RouteResult(RouteStatus.COMMAND, name)


def help_text(prefix: str, message=None) -> str:
    lines = ["可用指令："]
    for name, (_, text, allow) in sorted(_registry.items()):
        if message is not None and not is_allowed(allow, message):
            continue
        lines.append(f"  {prefix}{name}  -  {text}")
    return "\n".join(lines)


def _load_plugins() -> None:
    for info in pkgutil.iter_modules(__path__):
        if info.name in {"conversation", "permissions", "plugin_runtime"}:
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        _loaded_plugins.append(module)
        if hasattr(module, "PLUGIN_NAME") or hasattr(module, "REQUIRED_CONTEXT"):
            report_plugin_contract(module)


def loaded_plugins() -> tuple[ModuleType, ...]:
    """返回已导入插件模块，供宿主级生命周期服务使用。"""
    return tuple(_loaded_plugins)


def initialize_plugins(prefix: str) -> None:
    """向已加载插件发送启动通知。插件可在此同步初始化本地配置。"""
    if not isinstance(prefix, str):
        raise TypeError("插件启动前缀必须是字符串")
    for module in _loaded_plugins:
        startup = getattr(module, "on_startup", None)
        if startup is not None:
            if not callable(startup):
                raise TypeError(f"插件 {module.__name__} 的 on_startup 必须是可调用对象")
            startup(prefix)


_load_plugins()

__all__ = [
    "ConversationKey", "ConversationManager", "ConversationResult", "ConversationStatus",
    "RouteResult", "RouteStatus", "command", "conversations", "help_text", "initialize_plugins",
    "loaded_plugins",
    "route_message",
]
