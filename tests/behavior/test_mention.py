"""群主动消息点名：情绪触发者优先、显式号码兜底、私聊与陌生目标不乱 @。"""
import json
from dataclasses import replace

import pytest

from astrbot_plugin_livingemotion.contracts import ActorRole, Context, Event
from astrbot_plugin_livingemotion.page_api.errors import ConsoleError
from astrbot_plugin_livingemotion.page_api.validation import body_parameters
from astrbot_plugin_livingemotion.services.behavior import mention_target
from astrbot_plugin_livingemotion.storage import SQLiteStore


def group(scene="room", account="human"):
    return Context("bot", "persona", "adapter", "qq", "group", scene, account)


class Headers:
    def getlist(self, key):
        return []


class Request:
    query = {}
    content_type = "application/json"
    headers = Headers()

    def __init__(self, value):
        self.raw = json.dumps(value).encode()

    async def body(self):
        return self.raw


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


@pytest.fixture
async def store(tmp_path):
    clock = Clock(1_800_000_000.0)
    value = SQLiteStore(tmp_path / "mention.sqlite3", clock=clock)
    await value.open()
    yield value, clock
    await value.close()


async def seed(store, context, actor, *, reason_codes, at):
    trigger = replace(context, account_id=actor)
    generation = await store.get_generation(context)
    event = Event(f"event-{actor}-{at}", "test", "message", trigger, ActorRole.HUMAN,
                  at, f"source-{actor}-{at}", actor_id=actor, body=f"{actor} 说了一句")
    result = await store.commit_event(event, generation, traces=(
        {"kind": "emotion", "event_key": event.idempotency_key,
         "subject_id": actor, "reason_codes": list(reason_codes)},))
    assert result.accepted
    await store.register_context(trigger)
    return trigger


def test_mention_priority_and_private():
    room = group()
    private = Context("bot", "persona", "adapter", "qq", "private", "human", "human")
    assert mention_target(room, trigger="333", explicit="444") == "333"
    assert mention_target(room, explicit="444") == "444"
    # 触发者格式不合法时继续看显式号码，最后才回落到最后发言者。
    assert mention_target(room, trigger="not-a-qq", explicit="444") == "444"
    assert mention_target(room, trigger="0") == "human"
    assert mention_target(room) == "human"
    assert mention_target(private, trigger="333", explicit="444") == ""


@pytest.mark.asyncio
async def test_trigger_requires_recent_hostile_signal(store):
    db, clock = store
    room = group()
    await seed(db, room, "old", reason_codes=("rule_insult",), at=clock())
    clock.value += 7201  # 超出两小时窗口，旧火气不再算数
    await seed(db, room, "nice", reason_codes=("rule_praise",), at=clock())
    assert await db.emotion_trigger_account(room, since=clock() - 7200) == ""
    await seed(db, room, "troll", reason_codes=("rule_conflict",), at=clock())
    assert await db.emotion_trigger_account(room, since=clock() - 7200) == "troll"


@pytest.mark.asyncio
async def test_trigger_is_scope_scoped(store):
    db, clock = store
    room, other = group("room-a"), group("room-b")
    await seed(db, other, "troll", reason_codes=("rule_insult",), at=clock())
    assert await db.emotion_trigger_account(room, since=clock() - 7200) == ""


@pytest.mark.asyncio
async def test_membership_uses_registered_source_context(store):
    db, clock = store
    room, other = group("room-a"), group("room-b")
    await seed(db, room, "known", reason_codes=("rule_insult",), at=clock())
    assert await db.scope_has_account(room, "known") is True
    assert await db.scope_has_account(room, "stranger") is False
    # 同一个 QQ 在别的群里出现过，不能当作本群成员。
    await seed(db, other, "elsewhere", reason_codes=("rule_insult",), at=clock())
    assert await db.scope_has_account(room, "elsewhere") is False


@pytest.mark.asyncio
async def test_action_transport_accepts_mention_only_for_behavior_send():
    base = {"context_id": "scope", "expected_revision": 1, "reason": "点名",
            "confirmed": True}
    value = await body_parameters("action", Request(
        {**base, "action": "behavior.send", "mention_qq": "123456"}))
    assert value["mention_qq"] == "123456"
    assert "mention_qq" not in await body_parameters(
        "action", Request({**base, "action": "behavior.send"}))
    for payload in (
        {**base, "action": "behavior.send", "mention_qq": "abc"},
        {**base, "action": "behavior.send", "mention_qq": "0"},
        {**base, "action": "night.sleep", "mention_qq": "123456"},
    ):
        with pytest.raises(ConsoleError):
            await body_parameters("action", Request(payload))
