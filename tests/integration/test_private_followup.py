"""Replays of the two unanswered private threads; neither QQ nor a paid model is used."""
import json
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from astrbot_plugin_livingemotion.adapters.private_dialogue import HistoryNotCurrent, has_extra_sends, private_sends
from astrbot_plugin_livingemotion.contracts import SceneKind, stable_key
from astrbot_plugin_livingemotion.services.behavior import PROACTIVE_WAIT
from test_proactive_runtime import proactive_app, drain

PEER, BOT = "10001", "10002"


def test_split_ordinary_reply_is_not_an_unanswered_followup():
    submitted = [{"text":"路上小心  到了告诉我"}]
    wire = [{"text":"路上小心"}, {"text":"到了告诉我"}]
    assert not has_extra_sends(submitted, wire)
    assert has_extra_sends(submitted, [*wire, {"text":"到公司了没？"}])
    assert has_extra_sends(submitted, [*wire, {"text":"路上小心"}])


def qq_context(ctx):
    return replace(ctx, account_id=PEER, scene_id=PEER, platform="qq",
                   route=f"{ctx.adapter_id}:FriendMessage:{PEER}",
                   audience=(f"qq:{BOT}", f"qq:{PEER}"),
                   bot_id=stable_key(ctx.instance_id, ctx.adapter_id, "aiocqhttp", "qq", BOT))


def line(who, at, text, mid, target=None):
    row = {"message_type": "private", "user_id": int(who), "sender": {"user_id": int(who)},
           "time": at, "message_id": mid, "message": [{"type": "text", "data": {"text": text}}]}
    if target:
        row["target_id"] = int(target)
    return row


def wiring(host, ctx, rows):
    call = AsyncMock(return_value={"messages": rows})
    host.get_platform_inst = Mock(return_value=NS(
        meta=lambda: NS(id=ctx.adapter_id, name="aiocqhttp"),
        get_client=lambda: NS(call_action=call)))
    return call


@pytest.mark.parametrize("should_send", [False, True])
@pytest.mark.parametrize("anchor,first,share", [
    ("去图书馆了", "到阅览室了吗？", "分享一个木工视频"),
    ("先休息，晚点聊", "休息得怎么样？", "这里有一条展览介绍"),
])
async def test_replay_model_payload_and_silence(tmp_path, monkeypatch, anchor, first, share, should_send):
    import astrbot_plugin_livingemotion.runtime.models as models
    app, host, _, ctx, binding, clock = await proactive_app(tmp_path)
    try:
        now = int(clock[0])
        local = [{"role": "human", "at": now, "text": anchor, "event_id": "-42"},
                 {"role": "bot", "at": now + 2, "text": "先前普通回复", "event_id": "local"}]
        app.store.recent_scope_dialogue = AsyncMock(return_value=local)
        rows = [line(PEER, now, anchor, -42), line(BOT, now+4, "先前普通回复", 8, PEER),
                line(BOT, now+300, first, 9, PEER), line(BOT, now+800, share, 10, PEER),
                line(BOT, now+801, "其他人的消息", 11, "10003")]
        call = wiring(host, ctx, rows)
        read = models.private_sends
        async def real_reader(host, context, recent):
            return await read(host, qq_context(context), recent)
        monkeypatch.setattr(models, "private_sends", real_reader)
        async def wait(system, data, *args):
            request = json.loads(data)
            assert [r["text"] for r in request["recent_dialogue"]] == [
                anchor, "先前普通回复", first, share]
            assert [r["role"] for r in request["recent_dialogue"]] == ["human", "bot", "bot", "bot"]
            assert '{"action":"wait"}' in system
            assert "event_id" not in data
            assert not any(m["text"] == "hello" for m in request["materials"])
            return json.dumps({"action":"send", "text":"记得歇会儿。"} if should_send else {"action":"wait"})
        local[0]["at"] += 1  # historical material in the fixture precedes latest turn
        rows[0]["time"] += 1
        binding.generate = AsyncMock(side_effect=wait)
        await app.maybe_proact(ctx)
        clock[0] += 1800
        await app.maybe_proact(ctx)
        await drain(app)
        call.assert_awaited_once_with("get_friend_msg_history", self_id=int(BOT), user_id=int(PEER), count=64)
        binding.generate.assert_awaited_once()
        assert host.sends == int(should_send)
        from astrbot_plugin_livingemotion.storage.proactivity import read_schedule
        state = await read_schedule(app.store, ctx)
        if not should_send:
            assert (state["last_outcome"], state["last_reason"]) == ("cancelled", "wait_for_user")
    finally:
        await app.terminate()


async def test_anchor_boundaries_and_new_reply(le_context):
    ctx, host = qq_context(le_context), NS()
    recent = [{"role":"human", "event_id":"-42", "at":10, "text":"去图书馆了"}]
    rows = [line(PEER, 10, "去图书馆了", -42), line(BOT, 11, "到公司了没", 8, PEER),
            line(PEER, 12, "到了", 12)]
    call = wiring(host, ctx, rows)
    with pytest.raises(HistoryNotCurrent):
        await private_sends(host, ctx, recent)
    assert await private_sends(host, ctx, [dict(recent[0], at=12, event_id="12")]) == []
    with pytest.raises(HistoryNotCurrent):
        await private_sends(host, ctx, [dict(recent[0], at=12, event_id="other")])
    call.reset_mock()
    for other in (replace(ctx, scene_kind=SceneKind.GROUP), replace(ctx, bot_id="other"),
                  replace(ctx, scene_id="10003"), replace(ctx, adapter_id="other")):
        assert await private_sends(host, other, recent) is None
    call.assert_not_awaited()
    call.side_effect = TimeoutError
    with pytest.raises(HistoryNotCurrent):
        await private_sends(host, ctx, recent)
