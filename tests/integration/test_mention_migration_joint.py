"""联合验证：对象情绪维度迁移 × 群主动消息点名。

迁移负责「人在哪个维度里存」，点名负责「这条群消息 @ 谁」；两者共用
同一份事件/情绪轨迹，但写入路径不同。这里用真实 Application + SQLite、
合成模型与发送捕获，验证迁移后点名仍然命中、门禁与回执不变。
"""
from datetime import datetime, timezone

import pytest

from astrbot_plugin_livingemotion.config import Config
from astrbot_plugin_livingemotion.services.behavior import SendReceipt
from test_application import Binding, Message, application
from test_context_emotions import group_ingest, ingest

GROUP, OTHER_GROUP = "10001", "10002"
TRIGGER, LAST = "20001", "20002"
INSULT = "你就是个废物"
NOW = 1793919600.0


async def scene_state(app, context):
    record = await app.store.get_state(context, "relationship", context.account_id)
    affect = record.value.get("_account_affect") if record else None
    return affect.get("context_emotions") if isinstance(affect, dict) else None


async def joint_app(path, **options):
    app, host, native = await application(path, {
        "context_emotions_enabled": True, "promise_enabled": False,
        "weather_factor_enabled": False, "timezone": "UTC",
        "autonomy_enabled": True, "group_autonomy_enabled": True,
        "behavior_target_mode": "allowlist",
        "autonomy_qq_ids": f"{TRIGGER} {LAST}",
        "autonomy_qq_group_ids": f"{GROUP} {OTHER_GROUP}",
        **options,
    })
    clock = [NOW]
    app.store.clock = app.memory.clock = lambda: clock[0]
    binding = Binding()

    async def model_binding(context, *, delivery=False):
        if not await app.validate_context(context):
            raise ValueError("context_changed")
        return binding

    app.model_binding = model_binding
    return app, host, native, binding, clock


def capture_sender(app, sent=None):
    """保留行为服务的授权/记账，只把真实发送换成可检查的请求捕获。

    配置保存会重建行为服务，迁移后需要重新注入同一个捕获列表。
    """
    sent = [] if sent is None else sent

    async def sender(request):
        if not await request.authorize():
            return SendReceipt(request.intent_id, request.context.route, "rejected")
        sent.append(request)
        return SendReceipt(request.intent_id, request.context.route, "confirmed",
                           f"ack-{len(sent)}", 1, 1)

    app.behavior.sender = sender
    return sent


def test_default_dimension_is_conversation():
    assert Config().context_emotions_dimension == "conversation"


@pytest.mark.asyncio
@pytest.mark.parametrize("dimension", ["conversation", "user"])
async def test_group_mention_hits_trigger_in_both_dimensions(tmp_path, dimension):
    app, host, _, _, clock = await joint_app(
        tmp_path, context_emotions_dimension=dimension)
    sent = capture_sender(app)
    try:
        _, trigger = await group_ingest(app, "hostile", INSULT, GROUP, TRIGGER)
        clock[0] += 1
        _, last = await group_ingest(app, "later-chat", "今天天气不错", GROUP, LAST)
        result = await app.behavior.execute(last, intent_id="joint-trigger", manual=True)
        assert result.status == "succeeded", result
        assert [request.at for request in sent] == [TRIGGER]
        assert sent[0].context == last
        assert host.sends == 0
        period = datetime.fromtimestamp(clock[0], timezone.utc).date().isoformat()
        counts = await app.store.send_statistics(last, period)
        assert counts["global"]["confirmed"] == 1
        assert counts["global"]["consumed"] == 1
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_switch_to_user_shares_one_row_and_mention_still_works(tmp_path):
    app, host, _, _, clock = await joint_app(tmp_path)
    sent = capture_sender(app)
    try:
        _, group = await group_ingest(app, "group-hostile", INSULT, GROUP, TRIGGER)
        clock[0] += 1
        _, private, _ = await ingest(app, "private-hostile", INSULT, account=TRIGGER)
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "user"},
                                expected_revision=app.revision, actor_id="test",
                                reason="联合测试：切到用户维度", context_id=group.account_key)
        capture_sender(app, sent)
        assert app.config.context_emotions_dimension == "user"
        # 跨群与私聊读同一条人级记录。
        group_person = await app.store.context_emotion_record(group)
        private_person = await app.store.context_emotion_record(private)
        assert group_person is not None and private_person is not None
        assert group_person.value == private_person.value
        assert group_person.value["target"] == TRIGGER
        # 迁移后新的群聊发言仍能把 @ 指向最初带坏情绪的人。
        clock[0] += 1
        _, last = await group_ingest(app, "after-migration", "说点别的", GROUP, LAST)
        result = await app.behavior.execute(last, intent_id="joint-after-merge", manual=True)
        assert result.status == "succeeded", result
        assert [request.at for request in sent] == [TRIGGER]
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_switch_back_initializes_only_current_conversation_and_mention_survives(tmp_path):
    app, host, _, _, clock = await joint_app(tmp_path)
    sent = capture_sender(app)
    try:
        _, group = await group_ingest(app, "group-hostile", INSULT, GROUP, TRIGGER)
        clock[0] += 1
        _, private, _ = await ingest(app, "private-hostile", INSULT, account=TRIGGER)
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "user"},
                                expected_revision=app.revision, actor_id="test",
                                reason="联合测试：切到用户维度", context_id=group.account_key)
        merged = (await app.store.context_emotion_record(group)).value["context_emotions"]
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "conversation"},
                                expected_revision=app.revision, actor_id="test",
                                reason="联合测试：切回会话维度", context_id=group.account_key)
        capture_sender(app, sent)
        assert app.config.context_emotions_dimension == "conversation"
        # 只初始化当前会话；其他会话（私聊）清零。
        assert await scene_state(app, group) == merged
        assert await scene_state(app, private) is None
        # 切回会话维度后点名仍按同一群的触发者命中。
        clock[0] += 1
        _, last = await group_ingest(app, "after-fork", "聊点别的", GROUP, LAST)
        result = await app.behavior.execute(last, intent_id="joint-after-fork", manual=True)
        assert result.status == "succeeded", result
        assert [request.at for request in sent] == [TRIGGER]
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_private_and_stranger_never_mentioned_with_gates_intact(tmp_path):
    app, host, _, _, clock = await joint_app(tmp_path)
    sent = capture_sender(app)
    try:
        _, group = await group_ingest(app, "group-hostile", INSULT, GROUP, TRIGGER)
        clock[0] += 1
        _, private, _ = await ingest(app, "private", "你好", account=LAST)
        result = await app.behavior.execute(private, intent_id="joint-private", manual=True)
        assert result.status == "succeeded", result
        assert sent[-1].at == ""
        # 另一个没有情绪触发者的群：显式指定一个没在本群出现过的号码，不 @、正文照发。
        clock[0] += 1
        _, quiet = await group_ingest(app, "quiet-group", "大家好", OTHER_GROUP, LAST)
        result = await app.behavior.execute(quiet, intent_id="joint-stranger",
                                            manual=True, mention="999999")
        assert result.status == "succeeded", result
        assert sent[-1].at == ""
        # 硬门禁仍然生效：静音后直接拒绝，不产生新的发送。
        native = app.native_config
        native["muted_scopes"] = group.scope_key
        await app.refresh_config()
        before = len(sent)
        blocked = await app.behavior.execute(group, intent_id="joint-muted", manual=True)
        assert blocked.status == "rejected" and "muted" in blocked.reason_codes
        assert len(sent) == before
        assert host.sends == 0
    finally:
        await app.terminate()
