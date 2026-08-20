"""模拟 QQ 机器人收到用户指令后的完整处理流程（离线验证指令层，不连 QQ 服务器）。

链路：用户消息 → commands.route_message → 指令 handler（nwpu-help 走真实代码），
多轮等待（账号/密码/验证码/课程名）由预设消息序列按需投喂。
采集层用 FakeCollector（可编排结果）；--live 走真实浏览器采集（需一次短信验证码）。

用法：
  python -X utf8 test_bot_flow.py            # 离线全量：15 条指令覆盖 + 断言
  python -X utf8 test_bot_flow.py live       # 在线：真实登录+采集（验证码写 sms_code.txt）
"""

import asyncio
import importlib
import logging
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from botpy.message import C2CMessage, GroupMessage
import commands  # 触发指令自动加载（含 commands.nwpu-help 全部指令）

PREFIX = "/"
C2C_USER = "user-test-001"
GROUP_ID = "group-test-001"
GROUP_MEMBER = "member-test-001"

logging.basicConfig(level=logging.WARNING, format="%(message)s")

# ---------------------------------------------------------------------------
# 消息 / 客户端模拟
# ---------------------------------------------------------------------------


class FakeAPI:
    def __init__(self):
        self.replies: list[tuple] = []

    async def post_c2c_message(self, **kwargs):
        self.replies.append(("c2c", kwargs))
        self._show("c2c", kwargs)

    async def post_group_message(self, **kwargs):
        self.replies.append(("group", kwargs))
        self._show("group", kwargs)

    async def post_c2c_file(self, **kwargs):
        self.replies.append(("c2c_file", kwargs))
        print("  [bot↑c2c] 上传图片字节")
        return {"file_info": "fake_file_info"}

    async def post_group_file(self, **kwargs):
        self.replies.append(("group_file", kwargs))
        print("  [bot↑group] 上传图片字节")
        return {"file_info": "fake_file_info"}

    @staticmethod
    def _show(scene, kwargs):
        content = kwargs.get("content") or ""
        tag = "文本" if content else f"媒体(msg_type={kwargs.get('msg_type')})"
        print(f"  [bot→{scene}] {content or tag}")


class FakeClient:
    config = {"behavior": {"command_prefix": PREFIX}}


def make_c2c(api, content, user=C2C_USER):
    return C2CMessage(
        api, "evt-c2c",
        {"id": "msg-c2c-1", "content": content, "author": {"user_openid": user}},
    )


def make_group(api, content, group=GROUP_ID, member=GROUP_MEMBER):
    return GroupMessage(
        api, "evt-group",
        {"id": "msg-group-1", "content": content,
         "group_openid": group, "author": {"member_openid": member}},
    )


# ---------------------------------------------------------------------------
# FakeCollector（离线采集层）
# ---------------------------------------------------------------------------


class FakeCollector:
    def __init__(self, need_sms=False, login_script=None):
        self.logged_in = False
        self.need_sms = need_sms
        self.login_script = list(login_script or [])
        self.grades_rows = [
            ["高等数学A(上)", 5.0, 4.0, 96, "2025-2026-1"],
            ["大学英语(二)", 3.0, 3.5, 88, "2025-2026-1"],
        ]
        self.gpa = 3.9
        self.schedule_payload = {
            "semesters": [{"name": "2025-2026-1", "dataSemester": "2025-2026-1"}],
            "courses": [
                {"name": "高等数学A(上)", "scheduleText": "1~16周 星期一 1-2节",
                 "teacher": "张三", "location": "教学西楼A101", "dataSemester": "2025-2026-1"},
                {"name": "大学英语(二)", "scheduleText": "1~16周 星期三 3-4节",
                 "teacher": "李四", "location": "外语楼B203", "dataSemester": "2025-2026-1"},
            ],
            "studentTableVm": {
                "activities": [
                    {"courseName": "高等数学A(上)", "weekday": 1, "startUnit": 1, "endUnit": 2,
                     "weekIndexes": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16],
                     "teachers": [{"nameZh": "张三"}], "campus": "长安校区", "building": "教学西楼", "room": "A101"},
                    {"courseName": "大学英语(二)", "weekday": 3, "startUnit": 3, "endUnit": 4,
                     "weekIndexes": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16],
                     "teachers": [{"nameZh": "李四"}], "campus": "长安校区", "building": "外语楼", "room": "B203"},
                ],
                "arrangedLessonSearchVms": [{"semester": {"id": "2025-2026-1", "nameZh": "2025-2026-1"}}],
            },
        }
        self.balance = 42.5

    async def login(self, uid, account, password, sms_callback=None):
        print(f"  [fake] login uid={uid}")
        if self.need_sms and sms_callback:
            code = await sms_callback()
            if not code:
                return {"ok": False, "error": "sms_cancelled"}
            print(f"  [fake] 收到验证码 {code}")
        if self.login_script:
            result = self.login_script.pop(0)
            if not result.get("ok"):
                print(f"  [fake] 登录失败: {result.get('error')}")
                return result
        self.logged_in = True
        print("  [fake] 登录成功")
        return {"ok": True}

    async def collect(self, uid, mode, credentials=None, sms_callback=None):
        print(f"  [fake] collect mode={mode} logged_in={self.logged_in} creds={'有' if credentials else '无'}"
              f"{' sms=需要' if sms_callback else ''}")
        if credentials is None and not self.logged_in:
            # 模拟登录态失效：无凭据且未登录返回 interactive_login
            return {"ok": False, "error": "interactive_login"}
        if self.need_sms and sms_callback:
            code = await sms_callback()
            if not code:
                return {"ok": False, "error": "sms_cancelled"}
            print(f"  [fake] 收到验证码 {code}")
        self.logged_in = True
        if mode == "grades":
            return {"ok": True, "rows": list(self.grades_rows), "gpa": self.gpa}
        if mode == "schedule":
            return {"ok": True, "payload": self.schedule_payload}
        if mode == "electricity":
            return {"ok": True, "balance": self.balance}
        return {"ok": True}

    def has_session(self, uid: str) -> bool:
        return self.logged_in

    def clear_session(self, uid: str) -> None:
        self.logged_in = False
        print("  [fake] clear_session")


# ---------------------------------------------------------------------------
# 消息泵与断言
# ---------------------------------------------------------------------------


async def feed(client, api, msg_factory, content, timeout: float = 10.0):
    """发送消息并派发；单条指令 10s 超时兜底（防卡死，超时继续下一条）。"""
    print(f"\n[用户] 发送: {content!r}")
    msg = msg_factory(content)
    try:
        await asyncio.wait_for(commands.route_message(client, msg, PREFIX), timeout=timeout)
    except asyncio.TimeoutError:
        print(f"  [超时] 指令 {content!r} 处理超过 {timeout}s，已放弃")


async def user_pump(client, api, msg_factory, inputs, sms_file=None, interval=0.4,
                    timeout: float = 10.0):
    """按预设序列投喂；sms_file 非空时同时轮询验证码文件。

    timeout 为总时限：防止等待者存在但输入耗尽时空转（无限循环兜底）。
    """
    idx = 0
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        if asyncio.get_running_loop().time() > deadline:
            print(f"  [pump] 超时({timeout}s)，停止投喂", flush=True)
            return
        has_waiter = commands.conversations.active_count > 0
        if has_waiter and idx < len(inputs):
            content = inputs[idx]
            idx += 1
            await feed(client, api, msg_factory, content)
            continue
        if sms_file and sms_file.is_file():
            code = sms_file.read_text(encoding="utf-8", errors="ignore").strip()
            if len(code) >= 4:
                sms_file.write_text("", encoding="utf-8")
                await feed(client, api, msg_factory, code)
                continue
        if not has_waiter and (idx >= len(inputs) or not inputs):
            await asyncio.sleep(2.0)
            return
        await asyncio.sleep(interval)


class Assertor:
    """记录断言结果：每条指令 → 是否命中预期关键词。"""

    def __init__(self):
        self.cases: list[dict] = []
        self._current = None

    def start(self, name):
        self._current = {"name": name, "checks": [], "ok": None}
        self.cases.append(self._current)

    def check(self, label, condition):
        self._current["checks"].append((label, bool(condition)))
        print(f"    [断言] {'✓' if condition else '✗'} {label}")

    def finish(self):
        self._current["ok"] = all(ok for _, ok in self._current["checks"])
        return self._current["ok"]

    def summary(self):
        passed = sum(1 for c in self.cases if c["ok"])
        print("\n" + "=" * 60)
        print(f"断言汇总: {passed}/{len(self.cases)} 通过")
        for c in self.cases:
            if not c["ok"]:
                fails = [label for label, ok in c["checks"] if not ok]
                print(f"  ✗ {c['name']}: {fails}")
        print("=" * 60)
        return passed == len(self.cases)


def install_fake(nwpu_cmds, **kwargs) -> FakeCollector:
    """替换 nwpu_cmds 的单例变量 _collector_inst 为 FakeCollector（_collector() 函数原样）。"""
    fake = FakeCollector(**kwargs)
    nwpu_cmds._collector_inst = fake
    return fake


def all_bot_text(api) -> str:
    return "\n".join(str(r.get("content") or "") for _, r in api.replies)


# ---------------------------------------------------------------------------
# 场景：离线全量 15 条指令
# ---------------------------------------------------------------------------


async def run_offline(nwpu_cmds) -> bool:
    api = FakeAPI()
    client = FakeClient()
    ok = Assertor()

    # 1) help / ping（纯本地）
    ok.start("/help")
    await feed(client, api, lambda c: make_c2c(api, c), "/help")
    ok.check("返回指令列表", "翱翔" in all_bot_text(api))
    ok.finish()

    ok.start("/ping")
    await feed(client, api, lambda c: make_c2c(api, c, user="4E2F71A3CBC1B5D9066ED7C476C4754D"), "/ping")
    ok.check("返回 pong", "pong" in all_bot_text(api).lower())
    ok.finish()

    # 2) 未登录时子指令自动进入登录引导（无输入则超时跳过）
    for name, msg in [("未登录-课表", "/课表"), ("未登录-成绩", "/翱翔成绩")]:
        ok.start(name)
        await feed(client, api, lambda c: make_c2c(api, c), msg)
        ok.check("进入登录引导", "登录信息已失效" in all_bot_text(api))
        ok.finish()

    # 3) 登录流程（含短信验证码多轮）
    ok.start("/翱翔 登录（验证码）")
    install_fake(nwpu_cmds, need_sms=True)
    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_c2c(api, c), ["2026262794", "2DE@jDaww)Tm", "6666"],
        timeout=30.0))
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔", timeout=30.0)
    await pump
    text = all_bot_text(api)
    ok.check("登录成功提示", "登录成功" in text)
    ok.check("自动拉取成绩", "成绩" in text)
    ok.finish()

    # 4) 成绩（带新成绩检测）
    ok.start("/翱翔成绩（新成绩检测）")
    nwpu_cmds._collector_inst.grades_rows.append(["大学物理(上)", 4.0, 4.5, 95, "2025-2026-1"])
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔成绩")
    await asyncio.sleep(2.0)
    text = all_bot_text(api)
    ok.check("返回成绩（文本或图片）", "高等数学A(上)" in text or any(k == "c2c_file" for k, _ in api.replies))
    ok.check("新成绩检测", "有新成绩" in text)
    ok.finish()

    # 5) 全部成绩 / 排名 / 考试
    ok.start("/翱翔全部成绩")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔全部成绩")
    await asyncio.sleep(2.0)
    ok.check("返回全部成绩", any(k == "c2c_file" for k, _ in api.replies) or "高等数学A(上)" in all_bot_text(api))
    ok.finish()

    ok.start("/翱翔排名")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔排名")
    await asyncio.sleep(2.0)
    ok.check("返回 GPA", "绩点" in all_bot_text(api))
    ok.finish()

    ok.start("/翱翔考试")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔考试")
    await asyncio.sleep(2.0)
    ok.check("返回考试提示", "考试" in all_bot_text(api))
    ok.finish()

    # 6) 课表（图片）+ 本周课表
    ok.start("/翱翔课表（图片）")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔课表")
    await asyncio.sleep(2.0)
    text = all_bot_text(api)
    ok.check("生成课表图片", any(k == "c2c_file" for k, _ in api.replies))
    ok.check("wakeup 引导", "wake up" in text)
    ok.finish()

    ok.start("/翱翔本周课表")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔本周课表")
    await asyncio.sleep(2.0)
    ok.check("生成本周课表图片", any(k == "c2c_file" for k, _ in api.replies))
    ok.finish()

    # 7) 电费
    ok.start("/翱翔电费")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费")
    await asyncio.sleep(2.0)
    text = all_bot_text(api)
    ok.check("返回剩余电费或结算提示", "剩余电费" in text or "结算" in text)
    ok.finish()

    # 7b) 电费绑定 / 查询 / 解绑
    ok.start("/翱翔电费绑定（带参）")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费绑定 20260001")
    await asyncio.sleep(0.5)
    ok.check("绑定成功", "已绑定一卡通号" in all_bot_text(api))
    ok.finish()

    ok.start("/翱翔电费绑定（多轮）")
    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_c2c(api, c), ["20260002"], timeout=40.0))
    await asyncio.sleep(0.3)
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费绑定", timeout=35.0)
    await pump
    ok.check("多轮绑定成功", "已绑定一卡通号" in all_bot_text(api))
    ok.finish()

    ok.start("/翱翔电费查询")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费查询")
    await asyncio.sleep(2.0)
    text = all_bot_text(api)
    ok.check("查询返回余额或结算提示", "剩余电费" in text or "结算" in text)
    ok.finish()

    ok.start("/翱翔电费解绑")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费解绑")
    await asyncio.sleep(0.5)
    ok.check("解绑成功", "已解绑一卡通号" in all_bot_text(api))
    ok.finish()

    ok.start("/翱翔电费解绑（重复）")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费解绑")
    await asyncio.sleep(0.5)
    ok.check("提示未绑定", "尚未绑定" in all_bot_text(api))
    ok.finish()

    # 8) 加权百分制成绩
    ok.start("/翱翔加权百分制成绩")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔加权百分制成绩")
    await asyncio.sleep(2.0)
    ok.check("返回加权均分", "加权百分制成绩为" in all_bot_text(api))
    ok.finish()

    # 9) 成绩查询（/翱翔 成绩查询 不带参 → 多轮等待课程名）
    ok.start("/翱翔 成绩查询（多轮）")
    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_c2c(api, c), ["高等数学"], timeout=40.0))
    await asyncio.sleep(0.3)          # 先让路由挂起到 ConversationManager.prompt
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔 成绩查询", timeout=35.0)
    await pump
    ok.check("返回查询结果", "共查询到1门课" in all_bot_text(api))
    ok.finish()

    # 10) 退出登录 → 再触发子指令应提示未登录
    ok.start("/翱翔退出登录")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔退出登录")
    await asyncio.sleep(1.0)
    ok.check("退出成功", "退出成功" in all_bot_text(api))
    ok.finish()

    ok.start("退出后-课表自动登录引导")
    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_c2c(api, c), ["2026262794", "2DE@jDaww)Tm"], timeout=40.0))
    await asyncio.sleep(0.3)
    await feed(client, api, lambda c: make_c2c(api, c), "/课表", timeout=35.0)
    await pump
    text = all_bot_text(api)
    ok.check("登录引导", "登录信息已失效" in text and "请输入账号" in text)
    ok.check("登录后出课表", any(k == "c2c_file" for k, _ in api.replies))
    ok.finish()

    # 11) 未知指令（走完整 handler 链路：dispatch 未命中 → c2c 回未知指令）
    ok.start("/未知指令")
    from handlers import c2c as c2c_handler

    msg = make_c2c(api, "/不存在的指令")
    await asyncio.wait_for(c2c_handler.on_message(client, msg), 10.0)
    ok.check("提示未知", "未知" in all_bot_text(api))
    ok.finish()

    return ok.summary()


# ---------------------------------------------------------------------------
# 场景：群聊
# ---------------------------------------------------------------------------


async def run_group(nwpu_cmds) -> bool:
    api = FakeAPI()
    client = FakeClient()
    ok = Assertor()

    ok.start("群聊-未登录自动登录引导")
    await feed(client, api, lambda c: make_group(api, c), "/课表")
    ok.check("进入登录引导", "登录信息已失效" in all_bot_text(api))
    ok.finish()

    ok.start("群聊-登录+课表")
    install_fake(nwpu_cmds)
    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_group(api, c), ["2026262794", "2DE@jDaww)Tm"]))
    await feed(client, api, lambda c: make_group(api, c), "/翱翔")
    await pump
    await asyncio.sleep(1.0)
    await feed(client, api, lambda c: make_group(api, c), "/翱翔电费")
    await asyncio.sleep(2.0)
    text = all_bot_text(api)
    ok.check("登录成功", "登录成功" in text)
    ok.check("群电费查询", "剩余电费" in text)
    ok.finish()

    return ok.summary()


# ---------------------------------------------------------------------------
# 场景：在线（真实浏览器采集）
# ---------------------------------------------------------------------------


async def run_live(nwpu_cmds) -> bool:
    api = FakeAPI()
    client = FakeClient()
    ok = Assertor()
    print("=" * 60)
    print("在线模式：真实登录（验证码写入 sms_code.txt）+ 全量采集")
    print("=" * 60)
    nwpu_cmds._collector_inst = None  # 恢复真实 Collector
    sms_file = ROOT / "commands" / "nwpu-help" / "sms_code.txt"
    if sms_file.is_file():
        sms_file.write_text("", encoding="utf-8")

    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_c2c(api, c),
        ["2026262794", "2DE@jDaww)Tm"],
        sms_file=sms_file, interval=1.0, timeout=600.0,
    ))

    ok.start("在线-登录")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔", timeout=240.0)
    await asyncio.sleep(5.0)
    text = all_bot_text(api)
    ok.check("真实登录成功", "登录成功" in text)
    ok.finish()

    ok.start("在线-成绩")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔成绩", timeout=240.0)
    await asyncio.sleep(30.0)
    text = all_bot_text(api)
    ok.check("返回真实成绩数据", "成绩：" in text or "GPA" in text)
    ok.check("无交互式验证错误", "额外验证" not in text)
    ok.finish()

    ok.start("在线-课表")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔课表", timeout=240.0)
    await asyncio.sleep(30.0)
    text = all_bot_text(api)
    ok.check("课表数据或图片", "课表" in text or any(k == "c2c_file" for k, _ in api.replies))
    ok.check("无交互式验证错误", "额外验证" not in text)
    ok.finish()

    ok.start("在线-电费")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔电费", timeout=240.0)
    await asyncio.sleep(30.0)
    text = all_bot_text(api)
    ok.check("电费或结算提示", "剩余电费" in text or "结算" in text)
    ok.check("无交互式验证错误", "额外验证" not in text)
    ok.finish()

    await pump
    return ok.summary()


# ---------------------------------------------------------------------------
# 场景：debug（先登录再验证 /翱翔成绩，30s 交互超时）
# ---------------------------------------------------------------------------


async def run_debug(nwpu_cmds) -> bool:
    api = FakeAPI()
    client = FakeClient()
    ok = Assertor()
    print("=" * 60)
    print("debug 模式：未登录拦截 → 真实登录（验证码写 sms_code.txt）→ /翱翔成绩")
    print("=" * 60)
    nwpu_cmds._collector_inst = None  # 恢复真实 Collector
    logging.getLogger().setLevel(logging.DEBUG)
    sms_file = ROOT / "commands" / "nwpu-help" / "sms_code.txt"
    if sms_file.is_file():
        sms_file.write_text("", encoding="utf-8")

    ok.start("未登录自动登录引导")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔成绩")
    ok.check("进入登录引导", "登录信息已失效" in all_bot_text(api))
    ok.finish()

    ok.start("真实登录（30s 交互超时）")
    pump = asyncio.create_task(user_pump(
        client, api, lambda c: make_c2c(api, c),
        ["2026262794", "2DE@jDaww)Tm"],
        sms_file=sms_file, interval=1.0, timeout=30.0,
    ))
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔", timeout=30.0)
    await pump
    text = all_bot_text(api)
    ok.check("登录成功", "登录成功" in text)
    ok.finish()

    ok.start("登录后 /翱翔成绩（会话内复用）")
    await feed(client, api, lambda c: make_c2c(api, c), "/翱翔成绩", timeout=30.0)
    await asyncio.sleep(10.0)
    text = all_bot_text(api)
    ok.check("返回真实成绩", "成绩：" in text or "GPA" in text)
    ok.check("无额外验证错误", "额外验证" not in text)
    ok.finish()

    logging.getLogger().setLevel(logging.WARNING)
    return ok.summary()


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


async def main() -> None:
    scenes = sys.argv[1:] or ["offline"]
    nwpu_cmds = importlib.import_module("commands.nwpu-help.nwpu_cmds")
    all_pass = True
    for scene in scenes:
        try:
            if scene == "offline":
                all_pass &= await asyncio.wait_for(run_offline(nwpu_cmds), timeout=300)
            elif scene == "group":
                all_pass &= await asyncio.wait_for(run_group(nwpu_cmds), timeout=180)
            elif scene == "live":
                all_pass &= await asyncio.wait_for(run_live(nwpu_cmds), timeout=900)
            elif scene == "debug":
                all_pass &= await asyncio.wait_for(run_debug(nwpu_cmds), timeout=240)
            else:
                raise SystemExit(f"未知场景: {scene}")
        except asyncio.TimeoutError:
            print(f"!! 场景 {scene} 超时")
            all_pass = False
        except Exception:
            traceback.print_exc()
            all_pass = False
    sys.exit(0 if all_pass else 1)


if __name__ == "__main__":
    asyncio.run(main())
