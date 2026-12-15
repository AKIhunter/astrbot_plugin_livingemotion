"""Native protocol contract doubles; never connect to a QQ client."""
import asyncio
import sys
from types import ModuleType, SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.adapters.behavior_sender import AstrBotBehaviorSender
from astrbot_plugin_livingemotion.contracts import Context, stable_key
from astrbot_plugin_livingemotion.services.behavior import SendRequest, mention_target


def modules(monkeypatch):
    class NativeEvent:
        pass
    class Session:
        @staticmethod
        def from_str(route):
            platform, kind, target = route.split(":", 2)
            return SimpleNamespace(platform_name=platform, message_type=SimpleNamespace(value=kind),
                                   session_id=target)
    for name, attr, value in (
        ("astrbot.core.platform.astr_message_event", "MessageSesion", Session),
        ("astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event",
         "AiocqhttpMessageEvent", NativeEvent),
    ):
        module = ModuleType(name)
        setattr(module, attr, value)
        monkeypatch.setitem(sys.modules, name, module)
    return NativeEvent


@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("response,status", [
    ({"message_id": -456}, "confirmed"),
    ({"status": "ok", "retcode": 0, "data": {"message_id": "789"}}, "confirmed"),
    ({"status": "failed", "retcode": 100, "data": {"message_id": 1}}, "rejected"),
    ({"status": "ok", "retcode": 1, "data": {"message_id": 1}}, "unknown"),
    ({"message_id": True}, "unknown"), ({"message_id": ""}, "unknown"),
    ({"message_id": 0}, "unknown"), (True, "unknown"), (None, "unknown"),
    (TimeoutError(), "unknown"),
])
async def test_native_receipt_once(monkeypatch, group, response, status):
    Event = modules(monkeypatch)
    event = Event()
    event.platform_meta = SimpleNamespace(id="adapter", name="aiocqhttp")
    event.get_group_id = lambda: "333" if group else ""
    event.get_sender_id = lambda: "222"
    event.get_self_id = lambda: "111"
    route = "adapter:" + ("GroupMessage:333" if group else "FriendMessage:222")
    event.unified_msg_origin = route
    context = Context(stable_key("local", "adapter", "aiocqhttp", "qq", "111"),
                      "persona", "adapter", "qq", "group" if group else "private",
                      "333" if group else "222", "222", route=route)
    calls = []
    async def transport(**params):
        calls.append(params)
        if isinstance(response, Exception):
            raise response
        return response
    event.bot = SimpleNamespace(send_private_msg=transport, send_group_msg=transport)
    source = SimpleNamespace(context=context, event=lambda: event)
    async def current(_):
        return source
    async def recorded(_):
        return route
    async def host(*_):
        raise AssertionError("native path must never dispatch a second time")
    async def authorize():
        return True
    sender = AstrBotBehaviorSender(host, make_chain=lambda text, at=None: text,
                                  recorded_route=recorded, current_source=current)
    receipt = await sender(SendRequest("intent", context, "合成文本", authorize))
    assert receipt.status == status and len(calls) == 1
    assert calls[0]["self_id"] == 111
    assert calls[0]["group_id" if group else "user_id"] == (333 if group else 222)
    assert receipt.confirmed_parts == (1 if status == "confirmed" else 0)
    assert receipt.intent_id == "intent" and receipt.route == route
    calls.clear()
    async def denied():
        return False
    assert (await sender(SendRequest("denied", context, "test", denied))).status == "rejected"
    assert calls == []
    event.unified_msg_origin = "adapter:FriendMessage:999"
    assert (await sender(SendRequest("wrong-route", context, "test", authorize))).status == "rejected"
    assert calls == []


def test_mention_target_only_for_group():
    """群聊取最后发言者，私聊留空——私聊 @ 没有意义。"""
    group = Context("bot", "persona", "adapter", "qq", "group", "333", "222")
    private = Context("bot", "persona", "adapter", "qq", "private", "222", "222")
    assert mention_target(group) == "222"
    assert mention_target(private) == ""


@pytest.mark.asyncio
async def test_group_proactive_puts_at_on_first_bubble_only(monkeypatch):
    """群聊主动消息必须 @ 接收对象，且只 @ 第一条气泡。

    多段话连 @ 同一个人会被当成刷屏；一条都不 @ 则是无指向的话。
    """
    Event = modules(monkeypatch)
    event = Event()
    event.platform_meta = SimpleNamespace(id="adapter", name="aiocqhttp")
    event.get_group_id = lambda: "333"
    event.get_sender_id = lambda: "222"
    event.get_self_id = lambda: "111"
    route = "adapter:GroupMessage:333"
    event.unified_msg_origin = route
    context = Context(stable_key("local", "adapter", "aiocqhttp", "qq", "111"),
                      "persona", "adapter", "qq", "group", "333", "222", route=route)
    calls = []

    async def transport(**params):
        calls.append(params)
        return {"message_id": len(calls)}

    event.bot = SimpleNamespace(send_private_msg=transport, send_group_msg=transport)
    source = SimpleNamespace(context=context, event=lambda: event)

    async def current(_):
        return source

    async def recorded(_):
        return route

    async def host(*_):
        raise AssertionError("native path must never dispatch a second time")

    async def authorize():
        return True

    sender = AstrBotBehaviorSender(host, make_chain=lambda text, at=None: text,
                                  recorded_route=recorded, current_source=current)
    receipt = await sender(SendRequest("intent", context, "第一句\n第二句", authorize, at="222"))
    assert receipt.status == "confirmed" and len(calls) == 2
    first, second = calls[0]["message"], calls[1]["message"]
    assert first[0] == {"type": "at", "data": {"qq": "222"}}
    assert {"type": "text", "data": {"text": "第一句"}} in first
    assert all(item["type"] != "at" for item in second)


def native_private(monkeypatch, response, *, group=False):
    Event = modules(monkeypatch)
    event = Event()
    event.platform_meta = SimpleNamespace(id="adapter", name="aiocqhttp")
    event.get_group_id = lambda: "333" if group else ""
    event.get_sender_id = lambda: "222"
    event.get_self_id = lambda: "111"
    route = "adapter:" + ("GroupMessage:333" if group else "FriendMessage:222")
    event.unified_msg_origin = route
    context = Context(stable_key("local", "adapter", "aiocqhttp", "qq", "111"),
                      "persona", "adapter", "qq", "group" if group else "private",
                      "333" if group else "222", "222", route=route)

    async def transport(**params):
        if isinstance(response, BaseException):
            raise response
        return response

    event.bot = SimpleNamespace(send_private_msg=transport, send_group_msg=transport)
    source = SimpleNamespace(context=context, event=lambda: event)

    async def current(_):
        return source

    async def recorded(_):
        return route

    async def host(*_):
        raise AssertionError("native path must never dispatch a second time")

    async def authorize():
        return True

    return route, context, host, current, recorded, authorize


@pytest.mark.asyncio
async def test_native_private_success_registers_each_confirmed_bubble(monkeypatch):
    route, context, host, current, recorded, authorize = native_private(
        monkeypatch, {"message_id": "789"})
    notes = []
    sender = AstrBotBehaviorSender(
        host, make_chain=lambda text, at=None: text,
        recorded_route=recorded, current_source=current,
        note_outbound=lambda umo, text, message_id="": notes.append((umo, text, message_id)))
    receipt = await sender(SendRequest("intent", context, "第一句\n第二句", authorize))
    assert receipt.status == "confirmed"
    assert notes == [(route, "第一句", "789"), (route, "第二句", "789")]


@pytest.mark.parametrize("response", [
    {"status": "failed", "retcode": 100}, {"message_id": ""}, TimeoutError(), None,
])
@pytest.mark.asyncio
async def test_native_failure_does_not_register(monkeypatch, response):
    _, context, host, current, recorded, authorize = native_private(monkeypatch, response)
    notes = []
    sender = AstrBotBehaviorSender(
        host, make_chain=lambda text, at=None: text,
        recorded_route=recorded, current_source=current,
        note_outbound=lambda umo, text, message_id="": notes.append((umo, text, message_id)))
    await sender(SendRequest("intent", context, "合成文本", authorize))
    assert notes == []


@pytest.mark.asyncio
async def test_native_group_success_does_not_register(monkeypatch):
    _, context, host, current, recorded, authorize = native_private(
        monkeypatch, {"message_id": "789"}, group=True)
    notes = []
    sender = AstrBotBehaviorSender(
        host, make_chain=lambda text, at=None: text,
        recorded_route=recorded, current_source=current,
        note_outbound=lambda umo, text, message_id="": notes.append((umo, text, message_id)))
    receipt = await sender(SendRequest("intent", context, "群消息", authorize))
    assert receipt.status == "confirmed" and notes == []


@pytest.mark.asyncio
async def test_note_callback_failure_does_not_block_send(monkeypatch):
    _, context, host, current, recorded, authorize = native_private(
        monkeypatch, {"message_id": "789"})

    def broken(*args, **kwargs):
        raise RuntimeError("lh reloaded")

    sender = AstrBotBehaviorSender(
        host, make_chain=lambda text, at=None: text,
        recorded_route=recorded, current_source=current, note_outbound=broken)
    receipt = await sender(SendRequest("intent", context, "合成文本", authorize))
    assert receipt.status == "confirmed"


def host_private(group=False):
    route = "adapter:" + ("GroupMessage:333" if group else "FriendMessage:222")
    context = Context(stable_key("local", "adapter", "aiocqhttp", "qq", "111"),
                      "persona", "adapter", "qq", "group" if group else "private",
                      "333" if group else "222", "222", route=route)

    async def recorded(_):
        return route

    async def authorize():
        return True

    return route, context, recorded, authorize


@pytest.mark.asyncio
async def test_host_private_success_registers_each_accepted_bubble():
    route, context, recorded, authorize = host_private()
    notes = []

    async def send(route, chain):
        return True

    sender = AstrBotBehaviorSender(
        send, make_chain=lambda text: SimpleNamespace(chain=[]),
        recorded_route=recorded, current_source=None,
        note_outbound=lambda umo, text, message_id="": notes.append((umo, text, message_id)))
    receipt = await sender(SendRequest("intent", context, "第一句\n第二句", authorize))
    assert receipt.status == "unknown" and receipt.channel == "host"
    assert notes == [(route, "第一句", ""), (route, "第二句", "")]


@pytest.mark.asyncio
async def test_host_failure_does_not_register():
    _, context, recorded, authorize = host_private()
    notes = []

    async def send(route, chain):
        return False

    sender = AstrBotBehaviorSender(
        send, make_chain=lambda text: SimpleNamespace(chain=[]),
        recorded_route=recorded, current_source=None,
        note_outbound=lambda umo, text, message_id="": notes.append((umo, text, message_id)))
    receipt = await sender(SendRequest("intent", context, "合成文本", authorize))
    assert receipt.status == "rejected" and notes == []


@pytest.mark.asyncio
async def test_host_group_success_does_not_register():
    _, context, recorded, authorize = host_private(group=True)
    notes = []

    async def send(route, chain):
        return True

    sender = AstrBotBehaviorSender(
        send, make_chain=lambda text: SimpleNamespace(chain=[]),
        recorded_route=recorded, current_source=None,
        note_outbound=lambda umo, text, message_id="": notes.append((umo, text, message_id)))
    receipt = await sender(SendRequest("intent", context, "群消息", authorize))
    assert receipt.status == "unknown" and notes == []
