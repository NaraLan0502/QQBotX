"""统一文本路由与多轮会话的关键主流程冒烟测试。"""

import asyncio
import unittest
from types import SimpleNamespace

import commands
from botpy.message import C2CMessage, GroupMessage
from handlers import c2c as c2c_handler
from handlers import group as group_handler


class FakeAPI:
    def __init__(self):
        self.replies = []

    async def post_c2c_message(self, **kwargs):
        self.replies.append(kwargs)
        return {"id": "reply-c2c"}

    async def post_group_message(self, **kwargs):
        self.replies.append(kwargs)
        return {"id": "reply-group"}


def c2c(api, content="", user="user-1", message_id="c2c-1"):
    return C2CMessage(api, "event-c2c", {
        "id": message_id, "content": content, "author": {"user_openid": user},
    })


def group(api, content="", group_id="group-1", member="member-1", message_id="group-msg-1"):
    return GroupMessage(api, "event-group", {
        "id": message_id,
        "content": content,
        "group_openid": group_id,
        "author": {"member_openid": member},
    })


class RoutingSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await commands.conversations.close()
        self.client = SimpleNamespace(config={"behavior": {"command_prefix": "/"}})

    async def asyncTearDown(self):
        await commands.conversations.close()

    async def test_c2c_and_group_plain_text_advance_sessions(self):
        api = FakeAPI()
        for origin, answer, handler in (
            (c2c(api), c2c(api, "回答", message_id="c2c-2"), c2c_handler),
            (group(api), group(api, "回答", message_id="group-msg-2"), group_handler),
        ):
            waiting = asyncio.create_task(commands.conversations.wait(origin, timeout=1))
            await asyncio.sleep(0)
            await handler.on_message(self.client, answer)
            result = await waiting
            self.assertIs(commands.ConversationStatus.REPLIED, result.status)
            self.assertIs(answer, result.message)

    async def test_group_key_isolated_by_group_and_member(self):
        api = FakeAPI()
        origin = group(api, group_id="group-a", member="member-a")
        waiting = asyncio.create_task(commands.conversations.wait(origin, timeout=1))
        await asyncio.sleep(0)

        self.assertFalse(commands.conversations.consume(group(api, "错群", "group-b", "member-a")))
        self.assertFalse(commands.conversations.consume(group(api, "错成员", "group-a", "member-b")))
        answer = group(api, "正确", "group-a", "member-a", "answer")
        self.assertTrue(commands.conversations.consume(answer))
        self.assertIs(answer, (await waiting).message)

    async def test_exact_cancel_bypasses_waiter_but_similar_text_does_not(self):
        api = FakeAPI()
        origin = c2c(api)
        waiting = asyncio.create_task(commands.conversations.wait(origin, timeout=1))
        await asyncio.sleep(0)
        similar = c2c(api, "/取消一下", message_id="similar")
        result = await commands.route_message(self.client, similar, "/")
        self.assertIs(commands.RouteStatus.CONVERSATION, result.status)
        self.assertIs(commands.ConversationStatus.REPLIED, (await waiting).status)

        waiting = asyncio.create_task(commands.conversations.wait(origin, timeout=1))
        await asyncio.sleep(0)
        exact = c2c(api, "/取消", message_id="exact")
        result = await commands.route_message(self.client, exact, "/")
        self.assertIs(commands.RouteStatus.CANCELLED, result.status)
        self.assertIs(commands.ConversationStatus.CANCELLED, (await waiting).status)

    async def test_unknown_and_plain_text_keep_existing_behavior(self):
        api = FakeAPI()
        plain = await commands.route_message(self.client, c2c(api, "你好"), "/")
        self.assertIs(commands.RouteStatus.UNHANDLED, plain.status)
        unknown = await commands.route_message(self.client, c2c(api, "/不存在"), "/")
        self.assertIs(commands.RouteStatus.UNKNOWN_COMMAND, unknown.status)
        self.assertIn("未知指令", api.replies[-1]["content"])

        legacy = await commands.route_message(self.client, c2c(api, "/help"), "/")
        self.assertIs(commands.RouteStatus.COMMAND, legacy.status)
        self.assertIn("/help", api.replies[-1]["content"])

    async def test_plugin_handler_uses_three_argument_contract(self):
        api = FakeAPI()
        received = {}

        @commands.command("__prefix_probe__", allow=["global"])
        async def prefix_probe(client, message, args):
            received.update(args=args)

        result = await commands.route_message(self.client, c2c(api, "!__prefix_probe__ hello"), "!")

        self.assertIs(commands.RouteStatus.COMMAND, result.status)
        self.assertEqual({"args": "hello"}, received)

    async def test_close_cancels_and_cleans_active_session(self):
        api = FakeAPI()
        waiting = asyncio.create_task(commands.conversations.wait(c2c(api), timeout=1))
        await asyncio.sleep(0)
        await commands.conversations.close()
        self.assertEqual(0, commands.conversations.active_count)
        self.assertIs(commands.ConversationStatus.CANCELLED, (await waiting).status)

    def test_unsupported_message_type_fails_explicitly(self):
        with self.assertRaisesRegex(TypeError, "不支持"):
            commands.ConversationKey.from_message(SimpleNamespace())


if __name__ == "__main__":
    unittest.main(verbosity=2)
