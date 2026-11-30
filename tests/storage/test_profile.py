"""画像存储边界：空值、截断、部分更新与版本冲突。

画像由 LivingEmotion 自己维护（监听消息沉淀 + 面板补编），这里只覆盖
存储层的行为边界：不该因为脏输入写坏关系页，也不该把旧版本覆盖新版本。
"""

import pytest

from astrbot_plugin_livingemotion.contracts import CommitResult, StateWrite
from astrbot_plugin_livingemotion.storage.console_data import (
    ProfileWriteRejected, read_self_profile, write_profile, write_self_profile,
)


@pytest.mark.asyncio
async def test_self_profile_roundtrip_by_persona(le_store):
    value = await write_self_profile(le_store, "persona-1", interests=["AI"],
                                     tags=["bot"], note="自画像备注")
    read = await le_store._run(lambda db: read_self_profile(db, "persona-1"))
    assert read == value
    assert await le_store._run(lambda db: read_self_profile(db, "persona-2")) == {}


@pytest.mark.asyncio
async def test_profile_roundtrip_and_partial_update(le_store, le_event):
    context = le_event.context
    value = await write_profile(le_store, context, interests=["摄影", "猫"],
                                tags=["老友"], note="常聊相机")
    assert value["interests"] == ["摄影", "猫"]
    record = await le_store.get_state(context, "profile", context.account_id)
    assert record.value["tags"] == ["老友"]
    # 只改备注时，已有爱好与标签必须保留。
    value = await write_profile(le_store, context, note="改过备注")
    assert value["interests"] == ["摄影", "猫"] and value["tags"] == ["老友"]
    assert value["note"] == "改过备注"


@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.asyncio
async def test_profile_persists_with_state_mode(le_store, le_event, shared):
    """shared / scene 两种 owner 模式下都要真正落库，并能按同一个 QQ 号读回。"""
    context = le_event.context
    await le_store.initialize_state_mode(context, shared=shared)
    await write_profile(le_store, context, interests=["摄影"], tags=["老友"])
    record = await le_store.get_state(context, "profile", context.account_id)
    assert record is not None and record.value["interests"] == ["摄影"]
    # 第二次写必须读得到旧版本并递增，不能退回版本 0 再冲突。
    value = await write_profile(le_store, context, interests=["摄影", "爬山"], merge=True)
    record = await le_store.get_state(context, "profile", context.account_id)
    assert record is not None and record.value == value
    assert record.value["interests"] == ["摄影", "爬山"]
    assert record.version == 2


@pytest.mark.parametrize("reason,code", [
    ("version_conflict", "version_conflict"),
    ("state_owner_required", "write_rejected"),
])
@pytest.mark.asyncio
async def test_profile_write_rejection_is_visible(le_store, le_event, monkeypatch,
                                                  reason, code):
    """存储层拒绝时必须抛错，不能把没落库的值当成已写入返回。"""
    async def reject(*args, **kwargs):
        return CommitResult("rejected", reason)

    monkeypatch.setattr(le_store, "write_states", reject)
    with pytest.raises(ProfileWriteRejected) as exc:
        await write_profile(le_store, le_event.context, interests=["摄影"])
    assert exc.value.reason_code == reason
    assert exc.value.code == code


@pytest.mark.asyncio
async def test_profile_requires_account_record_key(le_store, le_event):
    """画像必须用 QQ 号当 record_key，空键会写出读不回来的行。"""
    context = le_event.context
    with pytest.raises(ValueError, match="account-scoped"):
        await le_store.write_states(
            context, await le_store.get_generation(context),
            (StateWrite("profile", {"interests": ["摄影"]}),))


@pytest.mark.asyncio
async def test_profile_drops_blank_items_and_truncates(le_store, le_event):
    context = le_event.context
    value = await write_profile(
        le_store, context, interests=["  ", "x" * 40, "正常"], tags=[], note="n" * 800)
    # 空项丢弃、单项截到 24 字、备注截到 500 字。
    assert value["interests"] == ["x" * 24, "正常"]
    assert value["tags"] == []
    assert len(value["note"]) == 500


@pytest.mark.asyncio
async def test_profile_empty_list_clears_only_that_field(le_store, le_event):
    context = le_event.context
    await write_profile(le_store, context, interests=["a"], tags=["b"])
    value = await write_profile(le_store, context, interests=[])
    assert value["interests"] == [] and value["tags"] == ["b"]


@pytest.mark.asyncio
async def test_profile_stale_version_is_rejected(le_store, le_event):
    context = le_event.context
    await write_profile(le_store, context, interests=["a"])
    record = await le_store.get_state(context, "profile", context.account_id)
    generation = await le_store.get_generation(context)
    stale = await le_store.write_states(
        context, generation,
        (StateWrite("profile", {"interests": ["旧"]},
                    expected_version=max(0, record.version - 1),
                    record_key=context.account_id),))
    assert not stale.accepted
    fresh = await le_store.get_state(context, "profile", context.account_id)
    assert fresh.value["interests"] == ["a"]


@pytest.mark.asyncio
async def test_profile_merge_only_appends(le_store, le_event):
    """自动沉淀只能追加：手动写过的条目不能被模型提炼冲掉。"""
    context = le_event.context
    await write_profile(le_store, context, interests=["摄影"], tags=["老友"])
    value = await write_profile(le_store, context, interests=["摄影", "爬山"],
                                tags=["夜猫"], merge=True)
    assert value["interests"] == ["摄影", "爬山"]
    assert value["tags"] == ["老友", "夜猫"]
