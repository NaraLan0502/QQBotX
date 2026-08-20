"""插件定时任务调度器的离线冒烟测试。"""

from __future__ import annotations

import asyncio
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import ModuleType

from utils.plugin_scheduler import PluginScheduler, collect_schedule_specs


def make_plugin(root: Path, script_body: str, schedules):
    (root / "jobs").mkdir(parents=True)
    (root / "__init__.py").write_text("", encoding="utf-8")
    script = root / "jobs" / "job.py"
    script.write_text(textwrap.dedent(script_body), encoding="utf-8")
    module = ModuleType(f"{root.name}.plugin")
    module.__file__ = str(root / "__init__.py")
    module.PLUGIN_NAME = root.name
    module.SCHEDULES = schedules
    return module, script


class PluginSchedulerSmokeTests(unittest.IsolatedAsyncioTestCase):
    def base_config(self, **overrides):
        scheduler = {
            "enabled": True,
            "timezone": "Asia/Shanghai",
            "max_runtime_seconds": 2,
            "misfire_grace_time_seconds": 1,
        }
        scheduler.update(overrides)
        return {"scheduler": scheduler}

    def test_collects_directory_plugin_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "demo"
            plugin, _ = make_plugin(
                root,
                "print('ok')",
                [{"id": "daily", "trigger": "cron", "expression": "0 8 * * *", "script": "jobs/job.py"}],
            )
            specs = collect_schedule_specs([plugin], self.base_config())
            self.assertEqual(("demo:daily",), tuple(spec.job_id for spec in specs))

            plugin.SCHEDULES = [{
                "id": "escape",
                "trigger": "cron",
                "expression": "0 8 * * *",
                "script": "../outside.py",
            }]
            self.assertEqual((), collect_schedule_specs([plugin], self.base_config()))

            plugin.SCHEDULES = [
                {"id": "same", "trigger": "cron", "expression": "0 8 * * *", "script": "jobs/job.py"},
                {"id": "same", "trigger": "cron", "expression": "0 9 * * *", "script": "jobs/job.py"},
            ]
            self.assertEqual((), collect_schedule_specs([plugin], self.base_config()))

    async def test_scheduler_runs_script_and_prevents_duplicate_registration(self):
        with tempfile.TemporaryDirectory() as temp:
            plugin, _ = make_plugin(
                Path(temp) / "demo",
                "print('ok')",
                [{"id": "daily", "trigger": "cron", "expression": "0 8 * * *", "script": "jobs/job.py"}],
            )
            scheduler = PluginScheduler(self.base_config(), [plugin])
            await scheduler.start()
            await scheduler.start()
            self.assertEqual(("demo:daily",), scheduler.registered_job_ids)
            spec = collect_schedule_specs([plugin], self.base_config())[0]
            await scheduler._run_spec(spec)
            await scheduler.stop()

    async def test_timeout_terminates_child_process(self):
        with tempfile.TemporaryDirectory() as temp:
            plugin, _ = make_plugin(
                Path(temp) / "demo",
                "import time\ntime.sleep(30)",
                [{"id": "slow", "trigger": "cron", "expression": "0 8 * * *", "script": "jobs/job.py", "timeout_seconds": 0.1}],
            )
            spec = collect_schedule_specs([plugin], self.base_config())[0]
            scheduler = PluginScheduler(self.base_config(), [plugin])
            started = time.monotonic()
            await scheduler._run_spec(spec)
            self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
