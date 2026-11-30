"""对象情绪维度切换的历史迁移：会话→人级合并、人级→会话拆分、补合并与幂等。"""
import json

import pytest

from astrbot_plugin_livingemotion import emotion_dimension_migration as migration
from astrbot_plugin_livingemotion.contracts import (
    Context, SceneKind, StateWrite, account_person_key,
)
from astrbot_plugin_livingemotion.domain.context_emotion import empty_state
from astrbot_plugin_livingemotion.runtime.application import ApplicationError
from astrbot_plugin_livingemotion.storage.context_emotions import PERSON_KIND
from test_context_emotions import group_ingest, ingest, local_app, shared

UNFAIR = "虽然你没做错，但我就是要怪你"
INSULT = "你就是个废物"


def person_value(record):
    return record.value if record is not None else None


async def scene_state(app, context):
    record = await app.store.get_state(context, "relationship", context.account_id)
    affect = record.value.get("_account_affect") if record else None
    return affect.get("context_emotions") if isinstance(affect, dict) else None


@pytest.mark.asyncio
async def test_switch_to_user_merges_latest_scene_record_and_keeps_audit(tmp_path):
    app, _, native, clock = await local_app(tmp_path)
    try:
        _, group = await group_ingest(app, "warm", UNFAIR, "g1", "a")
        group_state = await scene_state(app, group)
        clock[0] += 1
        _, private, _ = await ingest(app, "insult", INSULT, account="a")
        private_state = await scene_state(app, private)
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "user"},
                                expected_revision=app.revision, actor_id="test",
                                reason="switch to user", context_id=private.account_key)
        assert app.config.context_emotions_dimension == "user"
        person = await app.store.context_emotion_record(private)
        assert person is not None and person.kind == PERSON_KIND
        assert person.value["target"] == "a"
        # 最近更新的私聊受伤记录胜出。
        assert person.value["context_emotions"] == private_state
        assert person.value["context_emotions"] != group_state
        # 会话记录原样保留，作为审计；用户维度读取统一走人级记录。
        assert await scene_state(app, group) == group_state
        assert await scene_state(app, private) == private_state
        hurt = next(item for item in private_state["items"] if item["kind"] == "hurt")
        assert await shared(app, group) == {"hurt": pytest.approx(hurt["intensity"], abs=.01)}
        assert await shared(app, private) == {"hurt": pytest.approx(hurt["intensity"], abs=.01)}
        audit = await app.store.audit_records(limit=5)
        row = next(item for item in audit if item["action"] == "context_emotions.migrate")
        assert row["value"]["direction"] == "merge"
        assert row["value"]["created"] == 1 and row["value"]["records"] == 2
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_switch_back_copies_only_current_conversation_and_clears_rest(tmp_path):
    app, _, _, clock = await local_app(tmp_path)
    try:
        # 会话维度先留下私聊记录，切到用户维度后它成为合并来源。
        _, private, _ = await ingest(app, "private", UNFAIR, account="a")
        assert await scene_state(app, private) is not None
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "user"},
                                expected_revision=app.revision, actor_id="test",
                                reason="switch to user", context_id=private.account_key)
        # 用户维度下群聊产生新的受伤，写入同一人级记录。
        clock[0] += 1
        _, group = await group_ingest(app, "group-insult", INSULT, "g1", "a")
        merged = await app.store.context_emotion_record(group)
        assert merged is not None and merged.value["target"] == "a"
        copy = merged.value["context_emotions"]
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "conversation"},
                                expected_revision=app.revision, actor_id="test",
                                reason="switch back", context_id=group.account_key)
        assert app.config.context_emotions_dimension == "conversation"
        # 当前群聊拿到合并值；私聊旧记录被清空，从零开始。
        assert await scene_state(app, group) == copy
        assert await scene_state(app, private) is None
        expected = {item["kind"]: pytest.approx(item["intensity"], abs=.01)
                    for item in copy["items"]}
        assert await shared(app, group) == expected
        assert await shared(app, private) == {}
        # 人级记录保留（不可拆回），但会话维度不再读取。
        assert await app.store.context_emotion_record(private) is not None
        audit = next(item for item in await app.store.audit_records(limit=10)
                     if item["action"] == "context_emotions.migrate")
        assert audit["value"]["direction"] == "fork" and audit["value"]["copied"] is True
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_retroactive_merge_when_config_is_already_user(tmp_path):
    app, _, native, clock = await local_app(tmp_path)
    try:
        _, group = await group_ingest(app, "group", UNFAIR, "g1", "a")
        clock[0] += 1
        _, private, _ = await ingest(app, "private", INSULT, account="a")
        # 模拟线上现状：配置已经是 user，但历史会话记录尚未合并。
        native["context_emotions_dimension"] = "user"
        await app.refresh_config()
        assert await app.store.context_emotion_record(group) is None
        preview = await app.console_emotion_dimension_preview("user")
        assert preview["direction"] == "merge" and preview["records"] == 2
        assert preview["accounts"] == 1
        revision = app.revision
        result = await app.console_emotion_dimension_migrate(
            revision, "补合并历史记录", "test", True)
        assert result["created"] == 1 and result["accounts"] == 1
        person = await app.store.context_emotion_record(private)
        assert person is not None and person.value["context_emotions"] == await scene_state(app, private)
        # 再跑一次：幂等，不新增、不回退版本。
        version = person.version
        again = await app.console_emotion_dimension_migrate(
            app.revision, "重复合并", "test", True)
        assert again["created"] == 0 and again["updated"] == 0 and again["kept"] == 1
        assert (await app.store.context_emotion_record(private)).version == version
        assert (await app.console_emotion_dimension_preview("user"))["records"] == 0
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_merge_keeps_newer_person_record_written_in_user_mode(tmp_path):
    app, _, _, clock = await local_app(tmp_path)
    try:
        _, private, _ = await ingest(app, "private", UNFAIR, account="a")
        clock[0] += 1
        await app.update_config({"context_emotions_dimension": "user"},
                                expected_revision=app.revision, actor_id="test",
                                reason="switch to user", context_id=private.account_key)
        clock[0] += 1
        _, group = await group_ingest(app, "group", INSULT, "g1", "a")
        before = await app.store.context_emotion_record(group)
        assert before is not None
        # 人级记录比任何会话记录都新：补合并不能把它覆盖成旧的会话分布。
        preview = await app.console_emotion_dimension_preview("user")
        assert preview["records"] == 0 and preview["kept_accounts"] == 1
        result = await app.store.merge_context_emotions_to_person(
            actor_id="test", reason="retro merge")
        assert result["created"] == 0 and result["updated"] == 0 and result["kept"] == 1
        after = await app.store.context_emotion_record(group)
        assert after.version == before.version
        assert after.value["context_emotions"] == before.value["context_emotions"]
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_preview_counts_two_accounts_three_scenes(tmp_path):
    app, _, _, clock = await local_app(tmp_path)
    try:
        await group_ingest(app, "a-g1", UNFAIR, "g1", "a")
        clock[0] += 1
        await group_ingest(app, "a-g2", UNFAIR, "g2", "a")
        clock[0] += 1
        await group_ingest(app, "b-g1", INSULT, "g1", "b")
        preview = await app.console_emotion_dimension_preview("user")
        assert preview["records"] == 3 and preview["accounts"] == 2
        fork_preview = await app.console_emotion_dimension_preview(
            "conversation", context_id="")
        assert fork_preview["direction"] == "split" and fork_preview["records"] == 3
        assert fork_preview["current_context"] is False
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_retroactive_merge_rejects_conversation_dimension(tmp_path):
    app, _, _, _ = await local_app(tmp_path)
    try:
        with pytest.raises(ApplicationError):
            await app.console_emotion_dimension_migrate(
                app.revision, "wrong dimension", "test", True)
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_update_config_rolls_back_when_migration_fails(tmp_path, monkeypatch):
    app, _, native, clock = await local_app(tmp_path)
    try:
        _, private, _ = await ingest(app, "private", UNFAIR, account="a")
        clock[0] += 1

        async def fail(*, actor_id, reason):
            raise RuntimeError("synthetic migration failure")

        monkeypatch.setattr(app.store, "merge_context_emotions_to_person", fail)
        with pytest.raises(ApplicationError):
            await app.update_config({"context_emotions_dimension": "user"},
                                    expected_revision=app.revision, actor_id="test",
                                    reason="must roll back", context_id=private.account_key)
        assert app.config.context_emotions_dimension == "conversation"
        assert native.get("context_emotions_dimension") is None
        assert not getattr(native, "saved", {}).get("context_emotions_dimension")
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_non_chat_scene_records_stay_audit_only(tmp_path):
    app, _, _, _ = await local_app(tmp_path)
    try:
        context = Context("bot", "persona", "adapter", "qq", SceneKind.PUBLIC_COMMENT,
                          "post-1", "a")
        await app.store.write_states(context, 0, (StateWrite(
            "relationship",
            {"score": 10, "updated_at": clock_now(app), "reason_codes": [],
             "_account_affect": {"context": {}, "context_emotions": empty_state()}},
            0, "a"),))
        preview = await app.console_emotion_dimension_preview("user")
        assert preview["records"] == 0 and preview["audit_only"] == 1
        result = await app.store.merge_context_emotions_to_person(
            actor_id="test", reason="audit only")
        assert result["records"] == 0 and result["audit_only"] == 1
        people = await app.store._run(lambda db: db.execute(
            "SELECT COUNT(*) FROM owner_states WHERE kind=?", (PERSON_KIND,)).fetchone()[0])
        assert people == 0
    finally:
        await app.terminate()


def clock_now(app):
    return app.store.clock()


def test_person_key_matches_contracts():
    context = Context("实例", "大小姐", "adapter", "qq", SceneKind.GROUP, "g1", "851911696")
    assert migration.account_person_key(
        context.instance_id, context.persona_id, context.platform, context.account_id
    ) == account_person_key(context)
