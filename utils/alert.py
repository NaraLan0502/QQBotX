"""统一告警通知：多渠道推送（SMTP 邮件 / 企业微信 webhook）。

渠道类实现 Channel 基类的两个方法（is_enabled / send）后注册进 _CHANNELS，
notify() 会遍历所有已启用渠道各发一次。发送失败一律不抛异常（仅日志），
不影响主流程。渠道配置来自 config.yaml 的 channels 段：

    channels:
      smtp:
        enabled: false
        host: "smtp.example.com"
        port: 465
        ssl: true
        user: ""
        password: ""
        from: ""
        to: ""
      wecom:
        enabled: false
        webhook_url: "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx"
"""

import base64
import hashlib
import json
import logging
import smtplib
import traceback
import urllib.request
from email.header import Header
from email.mime.text import MIMEText

log = logging.getLogger(__name__)


class Channel:
    """通知渠道基类。"""

    def is_enabled(self, config: dict) -> bool:
        raise NotImplementedError

    def send(self, config: dict, subject: str, detail: str, image: bytes | None = None) -> None:
        raise NotImplementedError


class SmtpChannel(Channel):
    """SMTP 邮件渠道。"""

    def is_enabled(self, config: dict) -> bool:
        cfg = config.get("smtp") or {}
        return bool(cfg.get("enabled") and cfg.get("host") and cfg.get("to"))

    def send(self, config: dict, subject: str, detail: str, image: bytes | None = None) -> None:
        cfg = config.get("smtp") or {}
        msg = MIMEText(detail or subject, "plain", "utf-8")
        msg["Subject"] = Header(subject, "utf-8")
        msg["From"] = cfg["from"] or cfg["user"]
        msg["To"] = cfg["to"]
        with smtplib.SMTP(cfg["host"], cfg.get("port", 465), timeout=10) as server:
            if cfg.get("ssl", True):
                server.starttls()
            if cfg.get("user"):
                server.login(cfg["user"], cfg["password"])
            server.send_message(msg)
        log.info("告警邮件已发送: %s", subject)


class WechatWorkBot(Channel):
    """企业微信机器人 webhook 渠道。"""

    _SEND_TIMEOUT = 5
    _MAX_TEXT_BYTES = 2048                     # text 消息 content 上限（字节）
    _MAX_IMAGE_BYTES = 2 * 1024 * 1024         # 图片上限（base64 编码前）

    def is_enabled(self, config: dict) -> bool:
        cfg = config.get("wecom") or {}
        return bool(cfg.get("enabled") and cfg.get("webhook_url"))

    def send(self, config: dict, subject: str, detail: str, image: bytes | None = None) -> None:
        cfg = config.get("wecom") or {}
        url = cfg["webhook_url"]
        if image is not None and self._is_image(image):
            self._send_image(url, image)
        else:
            content = ("%s\n%s" % (subject, detail)).strip()
            if content:
                self._send_text(url, content)

    def _post_json(self, url, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/json"}, method="POST")
        # 禁代理直连，避免系统代理干扰
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        opener.open(req, timeout=self._SEND_TIMEOUT).read()

    def _send_text(self, url, content):
        if isinstance(content, str):
            content = content.encode("utf-8")
        if len(content) > self._MAX_TEXT_BYTES:
            content = content[:self._MAX_TEXT_BYTES]
        self._post_json(url, {
            "msgtype": "text",
            "text": {"content": content.decode("utf-8", "ignore")},
        })

    def _send_image(self, url, data):
        if len(data) > self._MAX_IMAGE_BYTES:
            return False
        self._post_json(url, {
            "msgtype": "image",
            "image": {
                "base64": base64.b64encode(data).decode("ascii"),
                "md5": hashlib.md5(data).hexdigest(),
            },
        })
        return True

    @staticmethod
    def _is_image(data):
        """JPG/PNG 头字节校验（企微仅支持这两种格式）。"""
        return (isinstance(data, bytes) and len(data) >= 8 and
                (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"))


# 渠道注册表：新增渠道（如钉钉/飞书）在此追加
_CHANNELS: list[Channel] = [SmtpChannel(), WechatWorkBot()]


def notify(subject: str, detail: str = "", config: dict | None = None, image: bytes | None = None) -> None:
    """统一告警通知：写告警日志 + 遍历所有已启用渠道发送。失败不抛异常。"""
    log.error("【告警】%s\n%s", subject, detail)

    for channel in _CHANNELS:
        try:
            if channel.is_enabled(config or {}):
                channel.send(config or {}, subject, detail, image)
        except Exception:
            log.exception("告警渠道 %s 发送失败", channel.__class__.__name__)


def format_traceback() -> str:
    return traceback.format_exc()
