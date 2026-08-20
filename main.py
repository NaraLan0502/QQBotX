"""QQ 机器人服务端入口：读配置 → 构建 Intents → 启动 WebSocket 长连接 + 外部调用 HTTP 服务。"""

import asyncio
import logging
import os
import sys

from botpy import Client, Intents
from botpy.ext.cog_yaml import read

from bot import BotClient
from commands import conversations, initialize_plugins, loaded_plugins
from utils import api_server
from utils.plugin_scheduler import PluginScheduler

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")


def _reconfigure_std_stream(stream):
    """Windows 控制台默认 GBK 编码，botpy 日志含 ANSI 颜色码会输出乱码，统一重配为 UTF-8。"""
    if stream is None:
        return
    try:
        import io

        if not isinstance(stream, io.TextIOWrapper):
            return
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (ValueError, AttributeError, OSError):
        pass


def setup_logging(cfg: dict) -> None:
    level = getattr(logging, (cfg.get("logging") or {}).get("level", "INFO").upper(), logging.INFO)
    handlers = [logging.StreamHandler()]
    save_path = (cfg.get("logging") or {}).get("save_path") or ""
    if save_path:
        path = save_path if os.path.isabs(save_path) else os.path.join(BASE_DIR, save_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        handlers.append(logging.FileHandler(path, encoding="utf-8"))

    # botpy 在导入时已调用 basicConfig（root 已有 handler），这里 force=True 覆盖，避免本服务日志被过滤
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def build_intents(cfg: dict) -> Intents:
    enabled = (cfg.get("intents") or {}).items()
    return Intents(**{name: bool(value) for name, value in enabled})


def main() -> None:
    _reconfigure_std_stream(sys.stdout)
    _reconfigure_std_stream(sys.stderr)
    cfg = read(CONFIG_PATH)
    setup_logging(cfg)

    if not cfg.get("appid") or cfg.get("appid") == "your_appid":
        raise SystemExit("config.yaml 未填写真实 appid/secret，请先在 QQ 开放平台申请后填入")

    mode = cfg.get("mode") or {}
    if mode.get("type", "websocket") != "websocket":
        raise SystemExit(f"暂不支持接入模式: {mode.get('type')}")

    initialize_plugins((cfg.get("behavior") or {}).get("command_prefix", "/"))

    intents = build_intents(cfg)
    timeout = (cfg.get("connection") or {}).get("timeout", 10)

    client = BotClient(cfg, intents=intents, timeout=timeout, is_sandbox=bool(mode.get("is_sandbox")))

    # HTTP 服务与 WS 长连接共用同一事件循环（client 创建时绑定），先起 HTTP 再跑 WS
    api_runner = None
    plugin_scheduler = PluginScheduler(cfg, loaded_plugins(), loop=client.loop)
    try:
        client.loop.run_until_complete(plugin_scheduler.start())
        api_runner = client.loop.run_until_complete(api_server.start_api_server(client, cfg))
        client.run(appid=str(cfg["appid"]), secret=str(cfg["secret"]))
    finally:
        client.loop.run_until_complete(plugin_scheduler.stop())
        client.loop.run_until_complete(conversations.close())
        if api_runner is not None:
            client.loop.run_until_complete(api_server.close_api_server(api_runner))


if __name__ == "__main__":
    main()
