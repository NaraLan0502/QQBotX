"""APScheduler 兼容工厂；不会在导入阶段创建或启动全局任务。"""

from apscheduler.schedulers.asyncio import AsyncIOScheduler


def create_scheduler(*, event_loop=None, timezone="Asia/Shanghai", job_defaults=None):
    """创建未启动的 Scheduler，由宿主负责 start/shutdown 生命周期。"""
    options = {"event_loop": event_loop, "timezone": timezone}
    if job_defaults is not None:
        options["job_defaults"] = job_defaults
    return AsyncIOScheduler(**options)


__all__ = ["create_scheduler"]
