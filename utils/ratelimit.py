"""进程内频控：按 key 统计发送频率/次数，超限则拒绝。

官方主动消息频控（参考 QQ机器人.md）：
- 单聊：未认证 5qps/30qpm/日千条；认证 10qps/20qpm
- 群聊：未认证 30qpm；认证 60qpm；单关系 20qpm
被动回复本身有 5 分钟/5 次（群）、60 分钟/4 次（单聊）平台限制，这里主要防主动消息滥用。
"""

import logging
import time
from collections import defaultdict, deque
from threading import Lock

log = logging.getLogger(__name__)


class RateLimiter:
    def __init__(self):
        self._counters: dict[str, deque] = defaultdict(deque)
        self._lock = Lock()

    def _prune(self, key: str, window: float):
        cutoff = time.time() - window
        while self._counters[key] and self._counters[key][0] < cutoff:
            self._counters[key].popleft()

    def allow(self, key: str, limit: int, window: float) -> bool:
        """窗口内允许最多 limit 次，超限返回 False。"""
        with self._lock:
            self._prune(key, window)
            queue = self._counters[key]
            if len(queue) >= limit:
                log.warning("频控触发: 窗口=%.0fs 限制=%d", window, limit)
                return False
            queue.append(time.time())
            return True

    def remaining(self, key: str, limit: int, window: float) -> int:
        with self._lock:
            self._prune(key, window)
            return max(0, limit - len(self._counters[key]))


limiter = RateLimiter()
