"""插件加载契约与安全控制台输出。"""

from __future__ import annotations

import logging
import re
from types import ModuleType

log = logging.getLogger("commands.plugins")
AVAILABLE_CONTEXT = frozenset({"client", "message", "args", "prefix", "user_id"})
_SAFE_EVENTS = frozenset({"loaded", "context_unavailable", "identity_missing", "identity_invalid"})
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_IDENTIFIER_FIELDS = frozenset({"message_type", "missing_field", "invalid_field"})
_IDENTIFIER_LIST_FIELDS = frozenset({"missing", "required_context"})
_COUNT_FIELDS = frozenset({"count", "active_count"})


def plugin_console(plugin_name: str, level: int | str, event: str, **metadata) -> None:
    """统一插件日志入口；只接受安全事件码和非原始值白名单。"""
    numeric_level = getattr(logging, level.upper(), logging.INFO) if isinstance(level, str) else level
    safe: dict[str, object] = {}
    for key, value in metadata.items():
        if key in _IDENTIFIER_FIELDS and isinstance(value, str) and _IDENTIFIER.fullmatch(value):
            safe[key] = value
        elif key in _IDENTIFIER_LIST_FIELDS and isinstance(value, (list, tuple, set, frozenset)):
            identifiers = [item for item in value if isinstance(item, str) and _IDENTIFIER.fullmatch(item)]
            safe[key] = sorted(identifiers)[:20]
        elif key in _COUNT_FIELDS and isinstance(value, int) and not isinstance(value, bool):
            safe[key] = value
    suffix = " ".join(f"{key}={value!r}" for key, value in sorted(safe.items()))
    safe_name = plugin_name if _IDENTIFIER.fullmatch(plugin_name) else "unknown-plugin"
    safe_event = event if event in _SAFE_EVENTS else "custom_event"
    log.log(numeric_level, "[%s] %s%s", safe_name, safe_event, f" {suffix}" if suffix else "")


def report_plugin_contract(module: ModuleType) -> None:
    plugin_name = str(getattr(module, "PLUGIN_NAME", module.__name__))
    required = frozenset(getattr(module, "REQUIRED_CONTEXT", ()))
    missing = required - AVAILABLE_CONTEXT
    if missing:
        plugin_console(plugin_name, logging.ERROR, "context_unavailable", missing=sorted(missing))
    else:
        plugin_console(plugin_name, logging.INFO, "loaded", required_context=sorted(required))
