"""指令白名单：scope 解析与匹配（user_openid / group_openid / global）。"""

import logging

from botpy.message import C2CMessage, GroupMessage

log = logging.getLogger(__name__)

_GLOBAL = ("global", "*")

_SCOPE_TYPES = ("user", "group")
_TYPE_ALIASES = {"u": "user", "g": "group"}


def parse_scope(scope: str) -> tuple[str, str]:
    """解析单个 scope 字符串为 (type, openid)。

    global 返回 ("global", "")；user:/group: 需带 openid；type 支持别名 u:/g:。
    """
    text = (scope or "").strip()
    if not text:
        raise ValueError("scope 不能为空")
    if text in _GLOBAL:
        return ("global", "")

    type_name, sep, openid = text.partition(":")
    type_name = type_name.strip().lower()
    if not sep or not openid.strip():
        raise ValueError(f"scope {text!r} 缺少 openid，格式应为 user:<openid> 或 group:<openid>")

    type_name = _TYPE_ALIASES.get(type_name, type_name)
    if type_name not in _SCOPE_TYPES:
        raise ValueError(f"scope {text!r} 类型未知，仅支持 user/group/global")
    return (type_name, openid.strip())


def parse_allow(allow) -> frozenset[tuple[str, str]]:
    """解析白名单配置为 scope 集合；None 视为 global（全部可用）。"""
    items = ["global"] if allow is None else allow
    if isinstance(items, str):
        raise ValueError("allow 应为列表，如 allow=['user:xxx', 'group:yyy']")

    scopes = set()
    for item in items:
        scope = parse_scope(item)
        if scope in scopes:
            raise ValueError(f"allow 存在重复 scope: {item!r}")
        scopes.add(scope)

    if not scopes:
        log.warning("allow=[] 表示无人可用（严格白名单且名单为空），请确认这是有意的")

    return frozenset(scopes)


def scopes_for(message) -> set[tuple[str, str]]:
    """推导消息对应的 scope 集合：群消息 = group(群)，单聊 = user(本人)。"""
    author = getattr(message, "author", None)
    if isinstance(message, GroupMessage):
        return {("group", message.group_openid)}
    if isinstance(message, C2CMessage):
        return {("user", getattr(author, "user_openid", ""))}
    return set()


def is_allowed(allow: frozenset[tuple[str, str]], message) -> bool:
    """global 存在即放行；否则按消息推导的 scope 与白名单求交集。"""
    if ("global", "") in allow:
        return True
    return bool(scopes_for(message) & allow)
