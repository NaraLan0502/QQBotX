"""进程内多轮会话生命周期管理。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from enum import Enum, auto

from botpy.message import BaseMessage, C2CMessage, GroupMessage
from utils.reply import reply_text

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ConversationKey:
    """严格限定消息来源的会话键；不把该对象写入日志。"""

    kind: str
    scope: tuple[str, ...]

    @classmethod
    def from_message(cls, message: BaseMessage) -> "ConversationKey":
        author = getattr(message, "author", None)
        if isinstance(message, C2CMessage):
            user_openid = str(getattr(author, "user_openid", "") or "").strip()
            if not user_openid:
                raise ValueError("C2C 消息缺少 user_openid")
            return cls("c2c", (user_openid,))
        if isinstance(message, GroupMessage):
            group_openid = str(getattr(message, "group_openid", "") or "").strip()
            member_openid = str(getattr(author, "member_openid", "") or "").strip()
            if not group_openid:
                raise ValueError("群消息缺少 group_openid")
            if not member_openid:
                raise ValueError("群消息缺少 member_openid")
            return cls("group", (group_openid, member_openid))
        raise TypeError(f"不支持的多轮会话消息类型: {type(message).__name__}")


class ConversationStatus(Enum):
    REPLIED = auto()
    CANCELLED = auto()
    TIMED_OUT = auto()


@dataclass(frozen=True, slots=True)
class ConversationResult:
    status: ConversationStatus
    text: str = ""
    message: BaseMessage | None = None


class ConversationManager:
    """统一维护会话注册、消费、取消、超时、冲突和关闭。"""

    def __init__(self) -> None:
        self.__sessions: dict[ConversationKey, asyncio.Future[ConversationResult]] = {}

    @property
    def active_count(self) -> int:
        return sum(not future.done() for future in self.__sessions.values())

    def _register(self, message: BaseMessage) -> tuple[ConversationKey, asyncio.Future[ConversationResult]]:
        key = ConversationKey.from_message(message)
        previous = self.__sessions.get(key)
        if previous is not None and not previous.done():
            log.warning("会话冲突 type=%s active=%d", key.kind, self.active_count)
            raise RuntimeError("该消息来源已有进行中的多轮会话")
        future = asyncio.get_running_loop().create_future()
        self.__sessions[key] = future
        log.info("会话注册 type=%s active=%d", key.kind, self.active_count)
        return key, future

    async def _await_result(self, key, future, timeout: float) -> ConversationResult:
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            log.info("会话超时 type=%s active=%d", key.kind, self.active_count)
            return ConversationResult(ConversationStatus.TIMED_OUT)
        finally:
            if self.__sessions.get(key) is future:
                self.__sessions.pop(key, None)

    async def prompt(self, message: BaseMessage, text: str, timeout: float = 120) -> ConversationResult:
        """先注册再发送提示；发送失败时也会清理会话。"""
        key, future = self._register(message)
        try:
            await reply_text(message, text, raise_on_error=True)
        except BaseException:
            if self.__sessions.get(key) is future:
                self.__sessions.pop(key, None)
            if not future.done():
                future.cancel()
            log.warning("会话提示发送失败 type=%s active=%d", key.kind, self.active_count)
            raise
        return await self._await_result(key, future, timeout)

    async def wait(self, message: BaseMessage, timeout: float = 120) -> ConversationResult:
        key, future = self._register(message)
        return await self._await_result(key, future, timeout)

    def consume(self, message: BaseMessage) -> bool:
        key = ConversationKey.from_message(message)
        future = self.__sessions.get(key)
        if future is None or future.done():
            return False
        future.set_result(ConversationResult(
            ConversationStatus.REPLIED,
            text=(getattr(message, "content", "") or "").strip(),
            message=message,
        ))
        log.info("会话命中 type=%s active=%d", key.kind, self.active_count)
        return True

    def cancel(self, message: BaseMessage) -> bool:
        key = ConversationKey.from_message(message)
        future = self.__sessions.get(key)
        if future is None or future.done():
            return False
        future.set_result(ConversationResult(ConversationStatus.CANCELLED, message=message))
        log.info("会话取消 type=%s active=%d", key.kind, self.active_count)
        return True

    async def close(self) -> None:
        active = 0
        for future in tuple(self.__sessions.values()):
            if not future.done():
                future.set_result(ConversationResult(ConversationStatus.CANCELLED))
                active += 1
        self.__sessions.clear()
        if active:
            log.info("会话管理器关闭 cancelled=%d active=0", active)


conversations = ConversationManager()
