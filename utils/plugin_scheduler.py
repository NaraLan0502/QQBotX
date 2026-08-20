"""插件定时任务调度与安全的 Python 子进程执行。"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Iterable, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

log = logging.getLogger("utils.plugin_scheduler")

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_DEFAULT_TIMEZONE = "Asia/Shanghai"
_DEFAULT_MAX_RUNTIME = 300
_DEFAULT_MISFIRE_GRACE = 300
_MAX_ARGS = 32


class ScheduleConfigError(ValueError):
    """插件定时任务声明无效。"""


@dataclass(frozen=True, slots=True)
class PluginScheduleSpec:
    """经过校验后可交给 APScheduler 的插件任务描述。"""

    plugin_name: str
    schedule_id: str
    script_path: Path
    plugin_root: Path
    trigger: CronTrigger
    args: tuple[str, ...]
    timeout_seconds: float
    misfire_grace_time: int

    @property
    def job_id(self) -> str:
        return f"{self.plugin_name}:{self.schedule_id}"


def _plugin_name(module: ModuleType) -> str:
    value = getattr(module, "PLUGIN_NAME", module.__name__.rsplit(".", 1)[-1])
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ScheduleConfigError("PLUGIN_NAME 必须是合法标识符")
    return value


def _as_module_path(module: ModuleType) -> tuple[Path, Path]:
    module_file = getattr(module, "__file__", None)
    if not isinstance(module_file, str):
        raise ScheduleConfigError("插件缺少 __file__，不能定位插件目录")
    module_path = Path(module_file).resolve()
    if module_path.name != "__init__.py":
        raise ScheduleConfigError("定时任务只允许目录型插件")
    return module_path, module_path.parent


def _as_timezone(value: object, default: ZoneInfo) -> ZoneInfo:
    if value is None or value == "":
        return default
    if not isinstance(value, str):
        raise ScheduleConfigError("timezone 必须是字符串")
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleConfigError("timezone 无效") from exc


def _as_timeout(value: object, maximum: float) -> float:
    if value is None:
        return maximum
    if isinstance(value, bool):
        raise ScheduleConfigError("timeout_seconds 必须是正数")
    try:
        timeout = float(value)
    except (TypeError, ValueError) as exc:
        raise ScheduleConfigError("timeout_seconds 必须是正数") from exc
    if timeout <= 0 or timeout > maximum:
        raise ScheduleConfigError("timeout_seconds 超出允许范围")
    return timeout


def _as_args(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > _MAX_ARGS:
        raise ScheduleConfigError("args 必须是不超过 32 项的字符串列表")
    if not all(isinstance(item, str) for item in value):
        raise ScheduleConfigError("args 必须是不超过 32 项的字符串列表")
    return tuple(value)


def _resolve_script(script: object, plugin_root: Path) -> Path:
    if not isinstance(script, str) or not script.strip():
        raise ScheduleConfigError("script 必须是相对路径")
    candidate = Path(script)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ScheduleConfigError("script 必须位于插件目录内")
    if candidate.suffix.lower() != ".py":
        raise ScheduleConfigError("script 必须是 .py 文件")
    resolved = (plugin_root / candidate).resolve()
    try:
        resolved.relative_to(plugin_root)
    except ValueError as exc:
        raise ScheduleConfigError("script 必须位于插件目录内") from exc
    if not resolved.is_file():
        raise ScheduleConfigError("script 文件不存在")
    return resolved


def _as_misfire_grace(value: object, default: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ScheduleConfigError("misfire_grace_time_seconds 必须是正整数")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ScheduleConfigError("misfire_grace_time_seconds 必须是正整数") from exc
    if result <= 0:
        raise ScheduleConfigError("misfire_grace_time_seconds 必须是正整数")
    return result


def collect_schedule_specs(
    plugins: Iterable[ModuleType],
    config: dict | None = None,
) -> tuple[PluginScheduleSpec, ...]:
    """读取并校验插件的 SCHEDULES；单个错误只跳过对应插件任务。"""
    scheduler_cfg = (config or {}).get("scheduler") or {}
    try:
        default_timezone = ZoneInfo(str(scheduler_cfg.get("timezone", _DEFAULT_TIMEZONE)))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleConfigError("scheduler.timezone 无效") from exc

    maximum = scheduler_cfg.get("max_runtime_seconds", _DEFAULT_MAX_RUNTIME)
    try:
        maximum = float(maximum)
    except (TypeError, ValueError) as exc:
        raise ScheduleConfigError("scheduler.max_runtime_seconds 必须是正数") from exc
    if maximum <= 0:
        raise ScheduleConfigError("scheduler.max_runtime_seconds 必须是正数")

    try:
        default_misfire = int(
            scheduler_cfg.get("misfire_grace_time_seconds", _DEFAULT_MISFIRE_GRACE)
        )
    except (TypeError, ValueError) as exc:
        raise ScheduleConfigError("scheduler.misfire_grace_time_seconds 必须是正整数") from exc
    if default_misfire <= 0:
        raise ScheduleConfigError("scheduler.misfire_grace_time_seconds 必须是正整数")

    specs: list[PluginScheduleSpec] = []
    for module in plugins:
        declarations = getattr(module, "SCHEDULES", None)
        if declarations is None:
            continue
        try:
            plugin_name = _plugin_name(module)
            _, plugin_root = _as_module_path(module)
            if not isinstance(declarations, (list, tuple)):
                raise ScheduleConfigError("SCHEDULES 必须是列表")
            seen_ids: set[str] = set()
            plugin_specs: list[PluginScheduleSpec] = []
            for declaration in declarations:
                if not isinstance(declaration, dict):
                    raise ScheduleConfigError("每个任务声明必须是字典")
                schedule_id = declaration.get("id")
                if not isinstance(schedule_id, str) or not _IDENTIFIER.fullmatch(schedule_id):
                    raise ScheduleConfigError("id 必须是合法标识符")
                if schedule_id in seen_ids:
                    raise ScheduleConfigError("id 不能重复")
                seen_ids.add(schedule_id)
                enabled = declaration.get("enabled", True)
                if not isinstance(enabled, bool):
                    raise ScheduleConfigError("enabled 必须是布尔值")
                if not enabled:
                    continue
                if declaration.get("trigger") != "cron":
                    raise ScheduleConfigError("trigger 目前只支持 cron")
                expression = declaration.get("expression")
                if not isinstance(expression, str) or not expression.strip():
                    raise ScheduleConfigError("expression 必须是五段式 Cron 字符串")
                timezone = _as_timezone(declaration.get("timezone"), default_timezone)
                try:
                    trigger = CronTrigger.from_crontab(expression, timezone=timezone)
                except (ValueError, TypeError) as exc:
                    raise ScheduleConfigError("expression 不是有效的五段式 Cron") from exc
                script_path = _resolve_script(declaration.get("script"), plugin_root)
                plugin_specs.append(
                    PluginScheduleSpec(
                        plugin_name=plugin_name,
                        schedule_id=schedule_id,
                        script_path=script_path,
                        plugin_root=plugin_root,
                        trigger=trigger,
                        args=_as_args(declaration.get("args")),
                        timeout_seconds=_as_timeout(
                            declaration.get("timeout_seconds"), maximum
                        ),
                        misfire_grace_time=_as_misfire_grace(
                            declaration.get("misfire_grace_time_seconds"), default_misfire
                        ),
                    )
                )
            specs.extend(plugin_specs)
        except ScheduleConfigError as exc:
            name = getattr(module, "__name__", "unknown-plugin")
            log.error("plugin schedule disabled plugin=%s error=%s", name, str(exc))
    return tuple(specs)


class PluginScheduler:
    """宿主级唯一调度器，负责插件任务注册及子进程生命周期。"""

    def __init__(self, config: dict | None, plugins: Iterable[ModuleType], loop=None):
        self.config = config or {}
        self.plugins = tuple(plugins)
        self.loop = loop
        self._scheduler: AsyncIOScheduler | None = None
        self._running_tasks: set[asyncio.Task] = set()
        self._stopping = False

    @property
    def enabled(self) -> bool:
        return (self.config.get("scheduler") or {}).get("enabled", False) is True

    @property
    def registered_job_ids(self) -> tuple[str, ...]:
        if self._scheduler is None:
            return ()
        return tuple(sorted(job.id for job in self._scheduler.get_jobs()))

    async def start(self) -> None:
        if not self.enabled:
            log.info("plugin scheduler disabled")
            return
        if self._scheduler is not None:
            return
        loop = self.loop or asyncio.get_running_loop()
        specs = collect_schedule_specs(self.plugins, self.config)
        scheduler_cfg = self.config.get("scheduler") or {}
        timezone = ZoneInfo(str(scheduler_cfg.get("timezone", _DEFAULT_TIMEZONE)))
        self._scheduler = AsyncIOScheduler(
            event_loop=loop,
            timezone=timezone,
            job_defaults={"coalesce": True, "max_instances": 1},
        )
        for spec in specs:
            self._scheduler.add_job(
                self._run_spec,
                trigger=spec.trigger,
                args=(spec,),
                id=spec.job_id,
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=spec.misfire_grace_time,
            )
        self._scheduler.start()
        log.info("plugin scheduler started jobs=%d", len(specs))

    async def stop(self) -> None:
        self._stopping = True
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
        tasks = tuple(self._running_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._running_tasks.clear()
        log.info("plugin scheduler stopped")

    async def _run_spec(self, spec: PluginScheduleSpec) -> None:
        if self._stopping:
            return
        task = asyncio.current_task()
        if task is not None:
            self._running_tasks.add(task)
        started = asyncio.get_running_loop().time()
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(spec.script_path),
                *spec.args,
                cwd=str(spec.plugin_root),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=os.environ.copy(),
            )
            try:
                returncode = await asyncio.wait_for(
                    process.wait(), timeout=spec.timeout_seconds
                )
            except asyncio.TimeoutError:
                await self._terminate(process)
                log.error(
                    "plugin schedule timeout plugin=%s schedule=%s",
                    spec.plugin_name,
                    spec.schedule_id,
                )
                return
            if returncode == 0:
                log.info(
                    "plugin schedule succeeded plugin=%s schedule=%s duration_ms=%d",
                    spec.plugin_name,
                    spec.schedule_id,
                    int((asyncio.get_running_loop().time() - started) * 1000),
                )
            else:
                log.error(
                    "plugin schedule failed plugin=%s schedule=%s return_code=%d",
                    spec.plugin_name,
                    spec.schedule_id,
                    returncode,
                )
        except asyncio.CancelledError:
            if "process" in locals() and process.returncode is None:
                await self._terminate(process)
            raise
        except OSError as exc:
            log.error(
                "plugin schedule launch failed plugin=%s schedule=%s error=%s",
                spec.plugin_name,
                spec.schedule_id,
                type(exc).__name__,
            )
        finally:
            if task is not None:
                self._running_tasks.discard(task)

    @staticmethod
    async def _terminate(process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            return
        try:
            process.kill()
        except ProcessLookupError:
            return
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except asyncio.TimeoutError:
            log.error("plugin child process did not exit after kill")


__all__ = [
    "PluginScheduleSpec",
    "PluginScheduler",
    "ScheduleConfigError",
    "collect_schedule_specs",
]
