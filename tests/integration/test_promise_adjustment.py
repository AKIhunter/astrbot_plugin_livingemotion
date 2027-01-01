"""主动调整追问：真实 SQLite、虚拟时间，模型和消息发送全部打桩。"""
import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_livingemotion.contracts import Context, SceneKind
from astrbot_plugin_livingemotion.runtime.promise_service import PromiseService
from astrbot_plugin_livingemotion.storage.promise_store import PromiseStore
from test_application import application, Message
from test_promise_actions import scenario, add


def failure(kind="content_rejected", *, request_id="request-one", asked=False, **extra):
    data = dict(kind=kind, prompt="窗边的猫", reason="受控原因", use_reference=False,
                request_id=request_id, adjustment_asked=asked)
    data.update(extra)
    return data


async def handoff(s, **changes):
    data = failure(**changes)
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id=data["request_id"], source_event_id="source", failure=data)
    return result["promise_id"]


def isolate_notice(s, result="sent"):
    s.app.send_promise_notice = AsyncMock(return_value=result)
    s.app.purpose_model = AsyncMock(side_effect=AssertionError("追问不能请求模型"))
    return s.app.send_promise_notice


async def test_reference_fallback_does_not_authorize_provider_error_replay(scenario):
    s = scenario
    data = {**failure(kind="provider_error", request_id="ref-reject-1", use_reference=True,
                      reference_asset="d" * 32, notified=False, handoff_version=2),
            "failure_class": "provider_error", "auto_reference_retry": True,
            "lh_attempts": 3, "reference_fallbacks": 2}
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="ref-reject-1", source_event_id="src-rr", failure=data)
    pid = result["promise_id"]
    assert result["task_status"] == "waiting"
    s.clock[0] += 800
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["retry_count"] == 0
    assert not s.peer.calls


async def test_plain_provider_error_without_reference_retry_stays_held(scenario):
    s = scenario
    data = {**failure(kind="provider_error", request_id="plain-pe", notified=False,
                      handoff_version=2), "failure_class": "provider_error"}
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="plain-pe", source_event_id="src-pe", failure=data)
    assert result["task_status"] == "waiting"


async def test_verbatim_resume_restores_unstarted_failure_only_once(scenario):
    s = scenario
    data = failure(kind="provider_error", request_id="v-provider", notified=False,
                   handoff_version=2, failure_class="provider_error")
    pid = (await s.service.promises.accept_image_handoff(
        s.context, request_id="v-provider", source_event_id="src-v1", failure=data))["promise_id"]
    resumed = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="窗边的猫", source_event_id="src-v2", verbatim=True)
    assert resumed["status"] == "resumed"
    saved = json.loads((await s.service.promises.get(pid))["action_result_json"])
    assert saved["verbatim_restore"] is True and saved["verbatim_restores"] == 1
    assert saved["kind"] == "adjusted_request"
    # 恢复后已是排期状态；未知结果的待办不能原样恢复。
    second = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="窗边的猫", source_event_id="src-v3", verbatim=True)
    assert second["status"] == "conflict"
    unknown = failure(kind="result_unknown", request_id="v-unknown", notified=False,
                      handoff_version=2, failure_class="result_unknown")
    pid2 = (await s.service.promises.accept_image_handoff(
        s.context, request_id="v-unknown", source_event_id="src-u1",
        failure=unknown))["promise_id"]
    rejected = await s.service.promises.resume_image_handoff(
        s.context, pid2, prompt="窗边的猫", source_event_id="src-u2", verbatim=True)
    assert rejected["status"] == "rejected"


async def test_legacy_preflight_requires_explicit_retry_and_preserves_claim(scenario):
    s = scenario
    store = s.service.promises
    rid = "c" * 64
    pid = await handoff(s, kind="provider_error", request_id=rid, use_reference=True,
                        reference_asset=rid, failure_class="provider_error", handoff_version=2)
    async def retry(mid, explicit):
        return await store.resume_image_handoff(s.context, pid, prompt="窗边的猫",
            source_event_id=mid, verbatim=True, explicit_retry=explicit)

    assert (await retry("initial", True))["status"] == "resumed"
    saved = json.loads((await store.get(pid))["action_result_json"])
    saved.update(kind="adjusted_request", prompt_retry_count=0)
    for k in ("reason_code", "attempt_history"):
        saved.pop(k, None)
    assert await store.hold_image_failure(s.context, pid, saved, expect=("scheduled",))
    assert await store.mark_dispatch_exhausted(pid)
    prior = await store.get(pid)
    assert (await retry("status", False))["status"] == "rejected"
    assert (await retry("initial", True))["status"] == "rejected"
    assert (await retry("confirmed", True))["status"] == "resumed"
    assert (await retry("duplicate", True))["status"] == "conflict"
    now = await store.get(pid)
    assert now["retry_count"] == prior["retry_count"] == 1
    assert now["action_result_json"] == prior["action_result_json"]


async def test_unverified_image_context_notifies_once_without_model(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s, kind="provider_error")
    assert await s.service.promises.hold_image_failure(
        s.context, pid, failure("image_unavailable", reason_code="receipt_scope_mismatch"),
        expect=("waiting",))
    await s.service.run_due()
    await s.service.run_due()
    notice.assert_awaited_once()
    assert "没开始拍" in notice.await_args.args[1]
    s.app.purpose_model.assert_not_awaited()


async def test_legacy_waiting_is_asked_once_across_restart(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    assert await s.service.run_due() == 0
    assert await s.service.run_due() == 0
    s.service = PromiseService(s.service.store, s.app)
    assert await s.service.run_due() == 0
    notice.assert_awaited_once()
    text = notice.call_args.args[1]
    assert "暂时还没弄好" in text and "保留" in text
    assert not any(word in text for word in ("任务", "接口", "待办", "服务", pid[:8]))
    assert (await s.service.promises.get(pid))["adjustment_notice_state"] == "sent"
    assert s.peer.calls == 0 and not s.sends


async def test_v2_rate_limit_is_delayed_and_deduped(scenario):
    s = scenario
    base = failure(request_id="v2-one", kind="rate_limited")
    base.update(notified=False, handoff_version=2, image_fingerprint="img-abc")
    first = await s.service.promises.accept_image_handoff(
        s.context, request_id="v2-one", source_event_id="source-v2", failure=base)
    assert first["status"] == "accepted" and first["task_status"] == "scheduled"
    row = await s.service.promises.get(first["promise_id"])
    assert row["due_at"] == s.service.store.clock() + 300
    assert row["retry_count"] == 1
    assert row["fingerprint"] == "img-abc"

    same_request = await s.service.promises.accept_image_handoff(
        s.context, request_id="v2-one", source_event_id="source-v2", failure=base)
    assert same_request["status"] == "duplicate"
    assert same_request["promise_id"] == first["promise_id"]

    other = dict(base, request_id="v2-two")
    same_source = await s.service.promises.accept_image_handoff(
        s.context, request_id="v2-two", source_event_id="source-v2", failure=other)
    assert same_source["status"] == "duplicate"
    assert same_source["promise_id"] == first["promise_id"]


async def test_exhausted_task_waits_for_user_before_silent_cancel(scenario):
    s = scenario
    pid = await handoff(s, kind="rate_limited", notified=False, handoff_version=2)
    assert (await s.service.promises.get(pid))["retry_count"] == 1
    await s.service.promises.defer(
        pid, retry_at=s.service.store.clock(), max_retry=1, keep_waiting=True)
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["last_error"]) == (
        "waiting", "held", "retry_exhausted")
    started = row["dispatch_exhausted_at"]
    assert started == s.service.store.clock()

    s.app.purpose_model = AsyncMock(return_value="你啊，想改改画面，还是这次就算了？")
    notice = AsyncMock(return_value="sent")
    s.app.send_promise_notice = notice
    await s.service.run_due()
    notice.assert_awaited_once()
    text = notice.call_args.args[1]
    assert "改" in text and "算了" in text and "保留" not in text
    s.app.purpose_model.assert_awaited_once()
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["adjustment_notice_state"] == "sent"
    await s.service.run_due()
    notice.assert_awaited_once()

    s.clock[0] = started + 7200
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["last_error"]) == (
        "cancelled", "dispatch_exhausted_timeout")
    notice.assert_awaited_once()


async def test_lh_already_asked_never_gets_second_question(scenario):
    s = scenario
    notice = isolate_notice(s)
    await handoff(s, asked=True)
    await s.service.run_due()
    notice.assert_not_awaited()


async def test_duplicate_receipt_can_confirm_lh_question(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    assert await handoff(s, asked=True) == pid
    await s.service.run_due()
    notice.assert_not_awaited()


@pytest.mark.parametrize("kind", [
    "provider_error", "result_unknown", "delivery_unknown", "quota_exhausted",
])
async def test_non_content_failures_receive_one_followup_without_image_retry(scenario, kind):
    s = scenario
    notice = isolate_notice(s)
    await handoff(s, kind=kind)
    await s.service.run_due()
    notice.assert_awaited_once()
    text = notice.call_args.args[1]
    if "unknown" in kind:
        assert "核对" in text or "收到" in text
        s.app.purpose_model.assert_not_awaited()
    else:
        assert "暂时还没弄好" in text
    await s.service.run_due()
    notice.assert_awaited_once()
    assert s.peer.calls == 0


async def test_rate_limit_remains_scheduled_without_question(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s, kind="rate_limited")
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "scheduled"
    notice.assert_not_awaited()
    assert s.peer.calls == 0


async def test_due_rejection_redrafts_without_asking(scenario):
    s = scenario
    pid = await add(s)
    notice = isolate_notice(s)
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "exhausted", "failure": failure()})
    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    saved = json.loads(row["action_result_json"])
    assert (row["status"], row["action_state"], row["last_error"], row["bucket"]) == (
        "scheduled", "retry_ready", "content_rejected", "自动重试")
    assert saved["kind"] == "content_rejected" and saved["prompt_retry_count"] == 0
    assert saved["prompt"] == "窗边的猫"
    notice.assert_not_awaited()
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "generated", "path": str(s.file), "request_id": "request-two"})
    s.clock[0] += 301
    assert await s.service.run_due() == 1
    assert (await s.service.promises.get(pid))["status"] == "sent"
    assert len(s.sends) == 1 and notice.await_count == 0


async def test_crash_after_failure_checkpoint_cannot_restart_image(scenario):
    s = scenario
    pid = await add(s)
    await s.service.promises.move(pid, status="running", expect=("scheduled",))
    assert await s.service.promises.hold_image_request(s.context, pid, failure())
    notice = isolate_notice(s)
    s.service = PromiseService(s.service.store, s.app)
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "waiting"
    notice.assert_awaited_once()
    assert s.peer.calls == 0


@pytest.mark.parametrize("result", ["unknown", "failed", RuntimeError("uncertain")])
async def test_unknown_notice_never_resends_or_regenerates(scenario, result):
    s = scenario
    notice = isolate_notice(s, result)
    if isinstance(result, Exception):
        notice.side_effect = result
    pid = await handoff(s)
    await s.service.run_due()
    s.clock[0] += 86400
    s.service = PromiseService(s.service.store, s.app)
    await s.service.run_due()
    notice.assert_awaited_once()
    assert (await s.service.promises.get(pid))["adjustment_notice_state"] == "unknown"
    assert s.peer.calls == 0


async def test_rejected_notice_retries_with_new_intent_then_stops(scenario):
    s = scenario
    notice = isolate_notice(s, "rejected")
    pid = await handoff(s)
    await s.service.run_due()
    await s.service.run_due()
    assert notice.await_count == 1
    s.clock[0] += 301
    notice.return_value = "sent"
    await s.service.run_due()
    assert notice.await_count == 2
    assert notice.call_args_list[0].args[2] != notice.call_args_list[1].args[2]
    assert (await s.service.promises.get(pid))["status"] == "waiting"
    assert s.peer.calls == 0


async def test_rejected_notice_is_bounded_but_task_stays_waiting(scenario):
    s = scenario
    notice = isolate_notice(s, "rejected")
    pid = await handoff(s)
    for _ in range(5):
        await s.service.run_due()
        s.clock[0] += 301
    assert notice.await_count == 4
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["adjustment_notice_state"] == "rejected"


async def test_crashed_sending_claim_is_not_repeated(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    assert await s.service.promises.claim_adjustment_notice(s.context, pid)
    s.service = PromiseService(s.service.store, s.app)
    await s.service.run_due()
    notice.assert_not_awaited()


async def test_parallel_claims_only_allow_one_sender(scenario):
    s = scenario
    pid = await handoff(s)
    stores = [PromiseStore(s.service.store) for _ in range(8)]
    claims = await asyncio.gather(*(p.claim_adjustment_notice(s.context, pid) for p in stores))
    assert sum(c is not None for c in claims) == 1


async def test_existing_database_migrates_without_changing_waiting_request(scenario):
    s = scenario
    pid = await handoff(s)
    before = await s.service.promises.get(pid)
    for name in ("adjustment_notice_state", "adjustment_notice_attempt", "adjustment_notice_retry_at"):
        await s.service.store._run(lambda db, name=name: db.execute(
            "ALTER TABLE promises DROP COLUMN " + name))
    s.service = PromiseService(s.service.store, s.app)
    notice = isolate_notice(s)
    await s.service.run_due()
    after = await s.service.promises.get(pid)
    assert after["action_result_json"] == before["action_result_json"]
    assert after["status"] == "waiting" and after["adjustment_notice_state"] == "sent"
    notice.assert_awaited_once()


async def test_other_account_and_same_source_cannot_resume(scenario):
    s = scenario
    pid = await handoff(s)
    resume = s.service.promises.resume_image_handoff
    assert (await resume(replace(s.context, account_id="other"), pid,
                         prompt="花园里的猫", source_event_id="new"))["status"] == "missing"
    assert (await resume(s.context, pid, prompt="花园里的猫",
                         source_event_id="source"))["status"] == "rejected"
    assert (await s.service.promises.get(pid))["status"] == "waiting"


async def test_blocked_context_does_not_spend_notification_attempt(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    s.app.allowed = False
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["adjustment_notice_attempt"] == 0
    s.app.allowed = True
    s.clock[0] += 61
    await s.service.run_due()
    notice.assert_awaited_once()


async def test_unavailable_notice_yields_scan_slot_to_next_task(scenario):
    s = scenario
    notice = isolate_notice(s)
    await handoff(s)
    await handoff(s, request_id="request-two")
    original = s.service._live_context
    s.service._live_context = AsyncMock(return_value=None)
    await s.service.run_due(limit=1)
    s.service._live_context = original
    await s.service.run_due(limit=1)
    notice.assert_awaited_once()


async def test_changed_generation_never_sends_old_notice(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    await s.service.store._run(lambda db: db.execute(
        "UPDATE promises SET generation=generation+1 WHERE promise_id=?", (pid,)))
    await s.service.run_due()
    notice.assert_not_awaited()


async def test_group_question_uses_original_account_and_group(scenario):
    s = scenario
    group = replace(s.context, scene_kind=SceneKind.GROUP, scene_id="group-one",
                    route="adapter-1:GroupMessage:group-one")
    s.context = group
    s.app._contexts = {
        "original": group, "other": replace(group, account_id="other"),
    }
    notice = isolate_notice(s)
    await handoff(s)
    await s.service.run_due()
    assert notice.call_args.args[0] == group
    assert notice.call_args.args[1].startswith("@" + group.account_id)


async def test_resume_invalidates_pending_send_authorization(scenario):
    s = scenario
    pid = await handoff(s)
    async def raced_send(*args, **kwargs):
        assert await kwargs["authorize"]()
        await s.service.promises.resume_image_handoff(
            s.context, pid, prompt="花园里的猫", source_event_id="new-source")
        assert not await kwargs["authorize"]()
        return "rejected"
    s.app.send_promise_notice = AsyncMock(side_effect=raced_send)
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert row["status"] == "scheduled" and row["adjustment_notice_state"] == ""


async def test_old_receipt_cannot_confirm_new_blocking_round(scenario):
    s = scenario
    pid = await handoff(s)
    first = await s.service.promises.claim_adjustment_notice(s.context, pid)
    await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的猫", source_event_id="new-source")
    await s.service.promises.move(pid, status="running", expect=("scheduled",))
    await s.service.promises.hold_image_request(
        s.context, pid, {**failure(request_id="request-two"), "prompt": "花园里的猫"})
    assert await s.service.promises.claim_adjustment_notice(s.context, pid)
    assert not await s.service.promises.finish_adjustment_notice(
        pid, 1, payload=first["action_result_json"], state="sent")
    assert (await s.service.promises.get(pid))["adjustment_notice_state"] == "sending"


async def test_repeated_rejection_redrafts_once_then_waits_for_user(scenario):
    s = scenario
    notice = isolate_notice(s)
    s.app.config.promise_retry_limit = 1
    pid = await add(s)
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "exhausted", "failure": failure()})
    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["retry_count"], row["bucket"]) == (
        "scheduled", "retry_ready", 1, "自动重试")
    notice.assert_not_awaited()
    s.clock[0] += 301
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["last_error"], row["bucket"]) == (
        "waiting", "retry_exhausted", "等待调整")
    assert s.peer.generate_deferred_image.await_count == 2
    notice.assert_awaited_once()
    text = notice.call_args.args[1]
    assert "没弄成" in text or "暂时" in text or "保留" in text


async def test_reference_handoff_with_asset_is_scheduled_and_keeps_context(scenario):
    s = scenario
    data = failure(request_id="ref-one", use_reference=True, reference_asset="a" * 32,
                   repair_history=[{"attempt": 1, "outcome": "applied",
                                    "substitutions": [{"from": "x", "to": "y"}]}],
                   rejected_prompts=["fp1"], notified=False, handoff_version=2,
                   auto_prompt_retry=True)
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="ref-one", source_event_id="source-ref", failure=data)
    pid = result["promise_id"]
    row = await s.service.promises.get(pid)
    saved = json.loads(row["action_result_json"])
    assert (row["status"], row["action_state"]) == ("scheduled", "retry_ready")
    assert saved["use_reference"] is True and saved["reference_asset"] == "a" * 32
    assert saved["repair_history"] and saved["rejected_prompts"] == ["fp1"]
    assert saved["adjustment_round"] == 1


async def test_reference_redraft_only_once_then_waits(scenario):
    s = scenario
    notice = isolate_notice(s)
    data = failure(request_id="ref-two", use_reference=True, reference_asset="b" * 32,
                   notified=False, handoff_version=2, auto_prompt_retry=True)
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="ref-two", source_event_id="source-ref2", failure=data)
    pid = result["promise_id"]
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "failed", "failure": failure(request_id="ref-two-2", use_reference=True,
                                               reference_asset="b" * 32)})
    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["bucket"]) == ("waiting", "等待调整")
    assert s.peer.generate_deferred_image.await_count == 1
    notice.assert_awaited_once()


async def test_reference_resume_allowed_only_with_asset(scenario):
    s = scenario
    data = failure(request_id="ref-three", use_reference=True, reference_asset="c" * 32,
                   notified=False, handoff_version=2, auto_prompt_retry=False)
    pid = (await s.service.promises.accept_image_handoff(
        s.context, request_id="ref-three", source_event_id="source-ref3",
        failure=data))["promise_id"]
    assert (await s.service.promises.get(pid))["status"] == "waiting"
    resumed = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="把猫换成红色", source_event_id="new-source")
    assert resumed["status"] == "resumed"
    saved = json.loads((await s.service.promises.get(pid))["action_result_json"])
    assert saved["use_reference"] is True and saved["reference_asset"] == "c" * 32
    assert saved["kind"] == "adjusted_request" and "repair_history" not in saved

    plain = failure(request_id="ref-four", use_reference=True, notified=False,
                    handoff_version=2, auto_prompt_retry=False)
    pid2 = (await s.service.promises.accept_image_handoff(
        s.context, request_id="ref-four", source_event_id="source-ref4",
        failure=plain))["promise_id"]
    rejected = await s.service.promises.resume_image_handoff(
        s.context, pid2, prompt="把猫换成蓝色", source_event_id="new-source-2")
    assert rejected["status"] == "rejected"


@pytest.mark.parametrize("text", [
    "嗯", "好的", "再试一次", "嗯，再试一次", "继续", "", "算了", "这张就不画了", "取消",
])
async def test_store_rejects_acknowledgment_as_new_prompt(scenario, text):
    s = scenario
    pid = await handoff(s)
    result = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt=text, source_event_id="new-source")
    assert result["status"] == "rejected"
    assert (await s.service.promises.get(pid))["status"] == "waiting"


async def test_user_can_cancel_picture_after_auto_redraft(scenario):
    s = scenario
    pid = await add(s)
    notice = isolate_notice(s)
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "exhausted", "failure": failure()})
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "scheduled"
    assert (await s.service.cancel(s.context))["status"] == "cancelled"
    assert (await s.service.promises.get(pid))["status"] == "cancelled"
    assert await s.service.active(s.context) == []
    await s.service.run_due()
    s.peer.generate_deferred_image.assert_awaited_once()
    notice.assert_not_awaited()


@pytest.mark.parametrize("description", [
    "拍一张自拍", "拍一张照片", "画一张图", "晚点拍照给你看", "拍给你看",
])
async def test_photo_selfie_and_drawing_auto_redraft_and_cancel(scenario, description):
    s = scenario
    pid = await add(s, description)
    notice = isolate_notice(s)
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "exhausted", "failure": {**failure(), "prompt": "窗边的自拍"}})
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"]) == ("scheduled", "retry_ready")
    notice.assert_not_awaited()
    assert (await s.service.cancel(s.context))["status"] == "cancelled"
    await s.service.run_due()
    assert s.peer.generate_deferred_image.await_count == 1


async def test_cancel_multiple_waiting_pictures_needs_selection(scenario):
    s = scenario
    ids = [await handoff(s), await handoff(s, request_id="request-two")]
    assert (await s.service.cancel(s.context))["status"] == "ambiguous"
    rows = [await s.service.promises.get(pid) for pid in ids]
    assert all(row["status"] == "waiting" for row in rows)


async def test_cancel_invalidates_pending_notice_authorization(scenario):
    s = scenario
    pid = await handoff(s)
    async def raced_send(*args, **kwargs):
        assert await kwargs["authorize"]()
        assert (await s.service.cancel(s.context))["status"] == "cancelled"
        assert not await kwargs["authorize"]()
        return "rejected"
    s.app.send_promise_notice = AsyncMock(side_effect=raced_send)
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "cancelled"


async def api_app(tmp_path, kind="content_rejected"):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    msg = Message("source", "请画窗边的猫")
    await app.on_message(msg)
    scope = Context.from_dict(msg.get_extra("livingemotion:context"))
    data = {**failure(kind), "notified": True}
    msg.set_extra("_livinghello_image_failure", data)
    receipt = await app.api.handoff_image_failure(scope, event=msg)
    return app, host, scope, receipt["data"]["promise_id"]


async def test_api_v2_handoff_forwards_fields_and_dedupes(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("source-v2", "请画窗边的猫")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        data = {**failure(request_id="api-v2"), "notified": False,
                "handoff_version": 2, "image_fingerprint": "api-fp"}
        msg.set_extra("_livinghello_image_failure", data)
        receipt = await app.api.handoff_image_failure(scope, event=msg)
        pid = receipt["data"]["promise_id"]
        row = await app._promises().promises.get(pid)
        assert abs(row["due_at"] - app._promises().store.clock()) < 1.0
        assert row["fingerprint"] == "api-fp"

        again = {**data, "request_id": "api-v2-other"}
        msg.set_extra("_livinghello_image_failure", again)
        duplicate = await app.api.handoff_image_failure(scope, event=msg)
        assert duplicate["data"]["status"] == "duplicate"
        assert duplicate["data"]["promise_id"] == pid
    finally:
        await app.terminate()


async def test_facade_preserves_lh_question_receipt(tmp_path):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("source", "请画窗边的猫")
        await app.on_message(msg)
        msg.set_extra("_livinghello_image_failure", {**failure(asked=True), "notified": True})
        await app.api.handoff_image_failure(scope, event=msg)
        assert (await app._promises().promises.get(pid))["adjustment_notice_state"] == "sent"
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.parametrize("text", ["嗯", "好的", "再试一次", "继续", "第一张再试一次"])
async def test_facade_cannot_invent_adjustment_from_acknowledgment(tmp_path, text):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("new-source", text)
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="模型擅自改写成花园里的猫")
        assert receipt["reason_code"] == "user_adjustment_required"
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.parametrize("text", [
    "算了", "这张就不画了", "取消", "不用画了", "不拍了", "这张照片不要了", "不用拍了",
])
async def test_facade_never_interprets_cancel_as_adjustment(tmp_path, text):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("cancel-source", text)
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="模型擅自改写的画面")
        assert receipt["reason_code"] == "user_adjustment_required"
        assert host.sends == 0
    finally:
        await app.terminate()


async def test_actual_notice_executor_falls_back_once_when_closing_unavailable(tmp_path):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        app._preparation_guard = AsyncMock(return_value=True)
        app.purpose_model = AsyncMock(side_effect=AssertionError("追问不调用模型"))
        assert await app._promises().run_due() == 0
        assert await app._promises().run_due() == 0
        assert host.sends == 1
        row = await app._promises().promises.get(pid)
        assert row["status"] == "waiting" and row["adjustment_notice_state"] == "sent"
        app.purpose_model.assert_awaited_once()
    finally:
        await app.terminate()


async def test_multiple_pictures_can_be_selected_without_technical_prefix(tmp_path):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("other-source", "请画一只小狗")
        await app.on_message(msg)
        msg.set_extra("_livinghello_image_failure", {
            **failure(request_id="request-two"), "prompt": "公园里的小狗", "notified": True})
        await app.api.handoff_image_failure(scope, event=msg)
        msg = Message("adjust-source", "窗边的猫换成黑猫")
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="窗边的黑猫")
        assert receipt["data"]["status"] == "resumed"
        assert host.sends == 0
    finally:
        await app.terminate()
@pytest.mark.parametrize("text,allowed", [
    ("改成花园里的猫", False), ("第一张改成花园里的猫", True),
])
async def test_multiple_tasks_need_explicit_user_selection(tmp_path, text, allowed):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("other-source", "另一张猫")
        await app.on_message(msg)
        msg.set_extra("_livinghello_image_failure", {
            **failure(request_id="request-two"), "notified": True})
        await app.api.handoff_image_failure(scope, event=msg)
        msg = Message("adjust-source", text)
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="花园里的猫")
        if allowed:
            assert receipt["data"]["status"] == "resumed"
        else:
            assert receipt["reason_code"] == "ambiguous_image_adjustment"
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.parametrize("text", [
    "你自己换一个摆法吧", "你自己试，把你的骚样拍给我看就行", "你来挑一张",
])
async def test_multiple_tasks_user_delegates_choice_to_assistant(tmp_path, text):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("other-source", "另一张猫")
        await app.on_message(msg)
        msg.set_extra("_livinghello_image_failure", {
            **failure(request_id="request-two"), "notified": True})
        await app.api.handoff_image_failure(scope, event=msg)
        msg = Message("adjust-source", text)
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="侧躺在床上，单手撑着头")
        assert receipt["data"]["status"] == "resumed"
        assert host.sends == 0
    finally:
        await app.terminate()


async def test_v2_handoff_ignores_legacy_notified_true(scenario):
    s = scenario
    base = failure(kind="rate_limited", request_id="v2-notified-true")
    base.update(notified=True, handoff_version=2)
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="v2-notified-true", source_event_id="v2-source", failure=base)
    assert result["status"] == "accepted" and result["task_status"] == "scheduled"


async def test_policy_rejected_is_terminal_and_asks_adjust_or_cancel(scenario):
    s = scenario
    data = {**failure(kind="content_rejected", request_id="policy-rejected"),
            "notified": True, "handoff_version": 2,
            "failure_class": "policy_rejected", "provider_status": 451,
            "provider_code": "content_safety", "error_type": "invalid_request_error"}
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="policy-rejected", source_event_id="policy-source",
        failure=data)
    assert result["status"] == "accepted" and result["task_status"] == "failed"
    row = await s.service.promises.get(result["promise_id"])
    assert (row["status"], row["last_error"]) == ("failed", "policy_rejected")
    s.app.purpose_model = AsyncMock(return_value="后台重试全挂了")
    notice = AsyncMock(return_value="sent")
    s.app.send_promise_notice = notice
    await s.service.run_due()
    notice.assert_awaited_once()
    assert "改" in notice.call_args.args[1] and "算了" in notice.call_args.args[1]
    assert "安全" in notice.call_args.args[1] and "重试" not in notice.call_args.args[1]
    s.app.purpose_model.assert_not_awaited()
    await s.service.run_due()
    notice.assert_awaited_once()
    assert s.peer.calls == 0


async def test_expired_notification_lease_is_recovered_once(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    claimed = await s.service.promises.claim_adjustment_notice(s.context, pid)
    assert claimed
    now = s.service.store.clock()
    await s.service.store._run(lambda db: db.execute(
        "UPDATE promises SET notification_lease_until=?,adjustment_notice_retry_at=? "
        "WHERE promise_id=?", (now - 1, now - 1, pid)))
    await s.service.run_due()
    notice.assert_awaited_once()
    row = await s.service.promises.get(pid)
    assert row["adjustment_notice_state"] == "sent"


async def test_waiting_timeout_is_not_silent(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s)
    await s.service.store._run(lambda db: db.execute(
        "UPDATE promises SET status='failed',last_error='waiting_timeout',"
        "adjustment_notice_state='',adjustment_notice_retry_at=0 WHERE promise_id=?",
        (pid,)))
    await s.service.run_due()
    notice.assert_awaited_once()


async def test_reference_bind_requires_valid_asset(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("bind-source", "按这张图拍")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        pid = (await app._promises().promises.create(
            scope, description="拍一张参考图", note="参考图", bucket="马上",
            due_at=app.store.clock() + 100))["promise_id"]
        base = dict(promise_id=pid, request_id="req-ref", prompt="按这张拍", use_reference=True)
        msg.set_extra("_livinghello_image_binding", dict(base, reference_asset="a" * 32))
        assert (await app.api.bind_image_promise(scope, event=msg))["data"]["status"] == "bound"
        msg.set_extra("_livinghello_image_binding", dict(base))
        assert (await app.api.bind_image_promise(scope, event=msg))["reason_code"] == "invalid_image_binding"
        msg.set_extra("_livinghello_image_binding", dict(base, reference_asset="../bad"))
        assert (await app.api.bind_image_promise(scope, event=msg))["reason_code"] == "invalid_image_binding"
    finally:
        await app.terminate()


async def test_resume_reference_task_accepts_new_reference_asset(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("source-ref", "按这张图拍")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        data = failure(request_id="ref-api", use_reference=True, reference_asset="a" * 32,
                       notified=False, handoff_version=2, auto_prompt_retry=False)
        msg.set_extra("_livinghello_image_failure", data)
        receipt = await app.api.handoff_image_failure(scope, event=msg)
        pid = receipt["data"]["promise_id"]
        assert (await app._promises().promises.get(pid))["status"] == "waiting"

        new_msg = Message("adjust-ref", "把背景换成卧室，按这张图改")
        await app.on_message(new_msg)
        resumed = await app.api.resume_image_followup(
            scope, event=new_msg, promise_id=pid, prompt="卧室里的参考图", reference_asset="b" * 32)
        assert resumed["data"]["status"] == "resumed"
        saved = json.loads((await app._promises().promises.get(pid))["action_result_json"])
        assert (saved["use_reference"], saved["reference_asset"]) == (True, "b" * 32)
        assert saved["kind"] == "adjusted_request" and "repair_history" not in saved

        bad = await app.api.resume_image_followup(
            scope, event=new_msg, promise_id=pid, prompt="卧室里的参考图", reference_asset="../x")
        assert bad["reason_code"] == "invalid_image_adjustment"
    finally:
        await app.terminate()


async def test_reference_bind_requires_valid_asset(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("bind-source", "按这张图拍")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        pid = (await app._promises().promises.create(
            scope, description="拍一张参考图", note="参考图", bucket="马上",
            due_at=app.store.clock() + 100))["promise_id"]
        base = dict(promise_id=pid, request_id="req-ref", prompt="按这张拍", use_reference=True)
        msg.set_extra("_livinghello_image_binding", dict(base, reference_asset="a" * 32))
        assert (await app.api.bind_image_promise(scope, event=msg))["data"]["status"] == "bound"
        msg.set_extra("_livinghello_image_binding", dict(base))
        assert (await app.api.bind_image_promise(scope, event=msg))["reason_code"] == "invalid_image_binding"
        msg.set_extra("_livinghello_image_binding", dict(base, reference_asset="../bad"))
        assert (await app.api.bind_image_promise(scope, event=msg))["reason_code"] == "invalid_image_binding"
    finally:
        await app.terminate()


async def test_resume_reference_task_accepts_new_reference_asset(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("source-ref", "按这张图拍")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        data = failure(request_id="ref-api", use_reference=True, reference_asset="a" * 32,
                       notified=False, handoff_version=2, auto_prompt_retry=False)
        msg.set_extra("_livinghello_image_failure", data)
        receipt = await app.api.handoff_image_failure(scope, event=msg)
        pid = receipt["data"]["promise_id"]
        assert (await app._promises().promises.get(pid))["status"] == "waiting"

        new_msg = Message("adjust-ref", "把背景换成卧室，按这张图改")
        await app.on_message(new_msg)
        resumed = await app.api.resume_image_followup(
            scope, event=new_msg, promise_id=pid, prompt="卧室里的参考图", reference_asset="b" * 32)
        assert resumed["data"]["status"] == "resumed"
        saved = json.loads((await app._promises().promises.get(pid))["action_result_json"])
        assert (saved["use_reference"], saved["reference_asset"]) == (True, "b" * 32)
        assert saved["kind"] == "adjusted_request" and "repair_history" not in saved

        bad = await app.api.resume_image_followup(
            scope, event=new_msg, promise_id=pid, prompt="卧室里的参考图", reference_asset="../x")
        assert bad["reason_code"] == "invalid_image_adjustment"
    finally:
        await app.terminate()


async def test_reference_missing_waits_for_new_reference_and_asks_to_resend(scenario):
    s = scenario
    notice = isolate_notice(s)
    pid = await handoff(s, kind="reference_missing", request_id="ref-miss",
                        notified=False, handoff_version=2, use_reference=True,
                        failure_class="reference_missing")
    row = await s.service.promises.get(pid)
    assert (row["status"], row["bucket"], row["last_error"]) == (
        "waiting", "等待调整", "reference_missing")
    await s.service.run_due()
    notice.assert_awaited_once()
    text = notice.call_args.args[1]
    assert "重新发" in text and "拍" in text and "生成" not in text
    assert (await s.service.promises.get(pid))["adjustment_notice_state"] == "sent"
    assert s.peer.calls == 0


async def test_reference_missing_notice_uses_persona_and_resume_accepts_new_asset(scenario):
    s = scenario
    s.app.purpose_model = AsyncMock(return_value="这张图我这边没打开，你重新发一下那张原图。")
    notice = AsyncMock(return_value="sent")
    s.app.send_promise_notice = notice
    pid = await handoff(s, kind="reference_missing", request_id="ref-miss-2",
                        notified=False, handoff_version=2, use_reference=True,
                        failure_class="reference_missing")
    await s.service.run_due()
    notice.assert_awaited_once()
    system = s.app.purpose_model.await_args.args[2]
    assert "重新发" in system and "生成" in system
    assert notice.call_args.args[1] == "这张图我这边没打开，你重新发一下那张原图。"

    resumed = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="卧室里的参考图", source_event_id="new-source",
        reference_asset="c" * 32)
    assert resumed["status"] == "resumed"
    row = await s.service.promises.get(pid)
    saved = json.loads(row["action_result_json"])
    assert (row["status"], saved["use_reference"], saved["reference_asset"]) == (
        "scheduled", True, "c" * 32)


async def test_result_unknown_fallback_avoids_generation_word(scenario):
    s = scenario
    notice = isolate_notice(s)
    await handoff(s, kind="result_unknown", request_id="unknown-fallback",
                  notified=False, handoff_version=2)
    await s.service.run_due()
    notice.assert_awaited_once()
    text = notice.call_args.args[1]
    assert "核对" in text and "照片" in text and "生成" not in text


async def waiting_provider_error_app(tmp_path):
    """线上 2027-01-01 14:06 同类场景：接口失败、尚未开始，等待用户。"""
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    msg = Message("source", "请画窗边的猫")
    await app.on_message(msg)
    scope = Context.from_dict(msg.get_extra("livingemotion:context"))
    data = {**failure(kind="provider_error", request_id="req-provider"), "notified": False,
            "handoff_version": 2, "failure_class": "provider_error"}
    msg.set_extra("_livinghello_image_failure", data)
    receipt = await app.api.handoff_image_failure(scope, event=msg)
    return app, host, scope, receipt["data"]["promise_id"]


async def test_waiting_contract_tells_model_to_call_tool_with_empty_prompt(tmp_path):
    """注入给主模型的等待说明必须让它知道：追问进度也要调工具、prompt 留空。"""
    app, host, scope, pid = await waiting_provider_error_app(tmp_path)
    try:
        from types import SimpleNamespace
        request = SimpleNamespace(extra_user_content_parts=[])
        await app._inject_promise_contract(request, scope)
        text = request.extra_user_content_parts[0].text
        assert "同样调用生图工具 followup_id" in text
        assert "prompt 留空" in text
        assert "不要让对方重新描述或改画面" in text
        assert "追问由执行器处理" not in text
    finally:
        await app.terminate()


async def test_followup_without_prompt_restores_original_picture_once(tmp_path):
    """主模型追问进度时没填 prompt，也要按原画面原样恢复一次（2027-01-01 线上事故）。"""
    app, host, scope, pid = await waiting_provider_error_app(tmp_path)
    try:
        assert (await app._promises().promises.get(pid))["status"] == "waiting"
        msg = Message("ask-photo", "宝  拍给我的照片呢")
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt=None)
        assert receipt["data"]["status"] == "resumed"
        row = await app._promises().promises.get(pid)
        assert row["status"] == "scheduled" and row["retry_count"] == 1
        saved = json.loads(row["action_result_json"])
        assert saved["verbatim_restore"] is True and saved["verbatim_restores"] == 1
        # 恢复的是原画面，不是用户那句追问。
        assert saved["prompt"] == "窗边的猫"
        assert saved["reason"] == "用户追问进度，按原画面重拍"

        # 恢复后再次追问不会再次重拍：接口直接拒绝，待办仍只有这一次排期。
        again = Message("ask-photo-2", "拍的照片呢宝宝")
        await app.on_message(again)
        second = await app.api.resume_image_followup(
            scope, event=again, promise_id=pid, prompt=None)
        assert second["status"] == "rejected"
        assert second["reason_code"] == "adjustment_required"
        row = await app._promises().promises.get(pid)
        assert row["status"] == "scheduled" and row["retry_count"] == 1
        assert host.sends == 0
        saved = json.loads((await app._promises().promises.get(pid))["action_result_json"])
        assert saved["verbatim_restores"] == 1
    finally:
        await app.terminate()


async def test_followup_model_copied_progress_question_restores_original(tmp_path):
    """模型照抄了用户那句追问当 prompt，也应按原画面恢复，不能拿去当新画面。"""
    app, host, scope, pid = await waiting_provider_error_app(tmp_path)
    try:
        msg = Message("ask-copied", "拍的照片呢宝宝")
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="拍的照片呢宝宝")
        assert receipt["data"]["status"] == "resumed"
        saved = json.loads((await app._promises().promises.get(pid))["action_result_json"])
        assert saved["verbatim_restore"] is True
        assert saved["prompt"] == "窗边的猫"
    finally:
        await app.terminate()


async def test_followup_question_with_new_requirement_is_not_verbatim(tmp_path):
    """追问里带了新要求（加个帽子）就不是纯追问，按新画面普通调整。"""
    app, host, scope, pid = await waiting_provider_error_app(tmp_path)
    try:
        msg = Message("ask-extra", "拍的照片呢，顺便加个帽子")
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="拍的照片呢，顺便加个帽子")
        assert receipt["data"]["status"] == "resumed"
        saved = json.loads((await app._promises().promises.get(pid))["action_result_json"])
        assert "verbatim_restore" not in saved
        assert saved["prompt"] == "拍的照片呢，顺便加个帽子"
    finally:
        await app.terminate()


@pytest.mark.parametrize("prompt", ["", "   ", None])
async def test_followup_blank_prompt_uses_stored_picture(tmp_path, prompt):
    app, host, scope, pid = await waiting_provider_error_app(tmp_path)
    try:
        msg = Message("ask-blank", "照片呢")
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt=prompt)
        assert receipt["data"]["status"] == "resumed"
        saved = json.loads((await app._promises().promises.get(pid))["action_result_json"])
        assert saved["verbatim_restore"] is True and saved["prompt"] == "窗边的猫"
    finally:
        await app.terminate()


async def test_followup_with_new_picture_is_normal_adjustment_not_verbatim(tmp_path):
    app, host, scope, pid = await api_app(tmp_path)
    try:
        msg = Message("adjust-new", "改成花园里的猫")
        await app.on_message(msg)
        receipt = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="花园里的猫")
        assert receipt["data"]["status"] == "resumed"
        row = await app._promises().promises.get(pid)
        saved = json.loads(row["action_result_json"])
        assert "verbatim_restore" not in saved and saved["prompt"] == "花园里的猫"
        assert row["retry_count"] == 0
    finally:
        await app.terminate()


async def test_followup_without_prompt_cannot_restore_content_rejected(tmp_path):
    """内容拒绝不属于明确未开始：LH 已改词用尽，追问不能原样重拍。"""
    app, host, scope, pid = await api_app(tmp_path)
    try:
        ask = Message("content-ask", "拍的照片呢")
        await app.on_message(ask)
        result = await app.api.resume_image_followup(
            scope, event=ask, promise_id=pid, prompt=None)
        assert result["data"]["status"] == "rejected"
        assert result["data"]["reason"] == "adjustment_required"
        row = await app._promises().promises.get(pid)
        assert row["status"] == "waiting" and row["retry_count"] == 0
    finally:
        await app.terminate()


async def test_followup_without_prompt_cannot_restore_result_unknown(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("unknown-src", "请画窗边的猫")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        data = failure(kind="result_unknown", request_id="unknown-api",
                       notified=False, handoff_version=2,
                       failure_class="result_unknown")
        msg.set_extra("_livinghello_image_failure", data)
        receipt = await app.api.handoff_image_failure(scope, event=msg)
        pid = receipt["data"]["promise_id"]
        ask = Message("unknown-ask", "拍的照片呢")
        await app.on_message(ask)
        result = await app.api.resume_image_followup(
            scope, event=ask, promise_id=pid, prompt=None)
        assert result["data"]["status"] == "rejected"
        assert result["data"]["reason"] == "adjustment_required"
        row = await app._promises().promises.get(pid)
        assert row["status"] == "waiting" and row["retry_count"] == 0
        assert host.sends == 0
    finally:
        await app.terminate()


async def test_followup_with_reference_cannot_use_verbatim(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        msg = Message("ref-src", "按这张图拍")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        data = failure(request_id="ref-follow", use_reference=True,
                       reference_asset="a" * 32, notified=False,
                       handoff_version=2, auto_prompt_retry=False)
        msg.set_extra("_livinghello_image_failure", data)
        receipt = await app.api.handoff_image_failure(scope, event=msg)
        pid = receipt["data"]["promise_id"]
        assert (await app._promises().promises.get(pid))["status"] == "waiting"
        ask = Message("ref-ask", "拍的照片呢")
        await app.on_message(ask)
        result = await app.api.resume_image_followup(
            scope, event=ask, promise_id=pid, prompt=None)
        assert result["data"]["status"] == "rejected"
        assert result["data"]["reason"] == "adjustment_required"
    finally:
        await app.terminate()


async def test_followup_without_prompt_with_missing_stored_prompt_is_rejected(tmp_path):
    """待办没有留存原画面时不能瞎恢复，按需要明确调整拒掉。"""
    app, host, scope, pid = await waiting_provider_error_app(tmp_path)
    try:
        def strip_prompt(db):
            row = db.execute("SELECT action_result_json FROM promises WHERE promise_id=?",
                             (pid,)).fetchone()
            saved = json.loads(row["action_result_json"])
            saved.pop("prompt", None)
            db.execute("UPDATE promises SET action_result_json=? WHERE promise_id=?",
                       (json.dumps(saved, ensure_ascii=False), pid))
        await app._promises().store._run(strip_prompt)
        msg = Message("ask-empty", "拍的照片呢")
        await app.on_message(msg)
        result = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt=None)
        assert result["status"] == "rejected"
        assert result["reason_code"] == "adjustment_required"
        assert (await app._promises().promises.get(pid))["status"] == "waiting"
    finally:
        await app.terminate()


@pytest.mark.parametrize("text,other_kind,choose_other,expected", [
    ("你再试试看", "result_unknown", False, "resumed"),
    ("你再试试看 小伙伴", "result_unknown", False, "resumed"),
    ("再试试，取消", "result_unknown", False, "user_adjustment_required"),
    ("再试试，换衣服", "result_unknown", False, "adjustment_required"),
    ("再试一次", "delivery_unknown", False, "resumed"),
    ("拍的照片呢", "result_unknown", False, "resumed"),
    ("你再试试看", "provider_error", False, "ambiguous_image_adjustment"),
    ("第一张再试一次", "result_unknown", False, "ambiguous_image_adjustment"),
    ("第一张再试一次", "result_unknown", True, "result_unknown"),
    ("第二张再试一次", "result_unknown", False, "resumed"),
    ("第三张再试一次", "result_unknown", False, "ambiguous_image_adjustment"),
    ("你再试试看", "result_unknown", True, "result_unknown"),
    ("取消", "result_unknown", False, "user_adjustment_required"),
    ("嗯", "result_unknown", False, "user_adjustment_required"),
    ("今天天气不错", "result_unknown", False, "adjustment_required"),
])
async def test_only_eligible_original_can_resume(tmp_path, text, other_kind, choose_other, expected):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        service = app._promises()
        msg = Message("original", "请画窗边的猫")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        async def put(key, kind, prompt, **extra):
            data = failure(kind, request_id=key, prompt=prompt, notified=True,
                           handoff_version=2, failure_class=kind, **extra)
            result = await service.promises.accept_image_handoff(
                scope, request_id=key, source_event_id=key, failure=data)
            return result["promise_id"]

        now = app.store.clock()
        app.store.clock = lambda: now
        other = await put("older", other_kind, "草地上的狗")
        now += 1
        state = dict(use_reference=True, reference_asset="a" * 32, original_prompt="小猫",
                     attempted_prompt="窗边的猫", repair_history=[{"prompt": "小猫"}],
                     user_request="请画一只小猫")
        pid = await put("current", "provider_error", "窗边的猫", **state)
        assert [r["promise_id"] for r in await service.active(scope)] == [other, pid]
        msg = Message("new", text)
        await app.on_message(msg)
        result = await app.api.resume_image_followup(
            scope, event=msg, promise_id=other if choose_other else pid, prompt=None)
        data = result.get("data", {})
        assert (data.get("detail") or data.get("status") or result["reason_code"]) == expected
        assert (await service.promises.get(other))["status"] == "waiting"
        row = await service.promises.get(pid)
        if expected == "resumed":
            assert (row["status"], row["retry_count"]) == ("scheduled", 1)
            saved = json.loads(row["action_result_json"])
            assert all(saved[k] == value for k, value in state.items())
            assert saved["verbatim_restores"] == 1
        else:
            assert (row["status"], row["retry_count"]) == ("waiting", 0)
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.parametrize("text,action,expected", [
    ("请按刚刚的要求重新拍一次", "retry_original", "resumed"),
    ("我已经换了图片模型", "retry_original", "user_adjustment_required"),
    ("今天风很大", "retry_original", "user_adjustment_required"),
    ("先别重拍了", "retry_original", "user_adjustment_required"),
    ("重新拍，换成日落", "retry_original", "user_adjustment_required"),
    ("明天再拍", "retry_original", "user_adjustment_required"),
    ("取消，明天再试", "retry_original", "user_adjustment_required"),
    ("照片呢", "status", "status_only"),
    ("再试一次", "adjust", "user_adjustment_required"),
    ("再试一次", "unsupported", "invalid_image_adjustment"),
])
async def test_structured_followup_requires_user_intent(tmp_path, text, action, expected):
    app, host, scope, pid = await api_app(tmp_path, "provider_error")
    try:
        msg = Message("new", text)
        await app.on_message(msg)
        result = await app.api.resume_image_followup(
            scope, event=msg, promise_id=pid, prompt="", followup_action=action)
        data = result.get("data", {})
        assert (data.get("detail") or data.get("status") or result["reason_code"]) == expected
        assert host.sends == 0
    finally:
        await app.terminate()


async def repair_handoff(tmp_path, identifier):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    peer = SimpleNamespace(get_image_prompt_mapping_contract=lambda: {
        "contract": "livinghello.image-prompt-mapping.v1",
        "enabled": True, "retry_limit": 2})
    app.bridge.discover = lambda _: peer
    msg = Message("source-repair", "请画窗边的猫")
    await app.on_message(msg)
    scope = Context.from_dict(msg.get_extra("livingemotion:context"))
    data = {**failure(kind="provider_error", request_id="repair-" + identifier),
            "notified": False, "handoff_version": 2, "failure_class": "provider_error",
            "provider_status": 200, "provider_code": identifier, "error_type": identifier,
            "prompt_retry_count": 1}
    msg.set_extra("_livinghello_image_failure", data)
    receipt = await app.api.handoff_image_failure(scope, event=msg)
    return app, receipt


async def test_provider_error_prompt_repair_handoff_is_scheduled(tmp_path):
    """上游明确说描述无效（invalid_request_error）的 provider_error 属明确未开始，可重排。"""
    app, receipt = await repair_handoff(tmp_path, "invalid_request_error")
    try:
        assert receipt["status"] == "ok"
        assert receipt["data"]["task_status"] == "scheduled"
        row = await app._promises().promises.get(receipt["data"]["promise_id"])
        assert row["bucket"] == "马上"
        assert json.loads(row["action_result_json"])["auto_prompt_retry"] is True
    finally:
        await app.terminate()


async def test_provider_error_auth_failure_handoff_stays_held(tmp_path):
    """鉴权类 provider_error 改词也解决不了，仍按等待核对保留，不自动重排。"""
    app, receipt = await repair_handoff(tmp_path, "invalid_api_key")
    try:
        assert receipt["status"] == "ok"
        assert receipt["data"]["task_status"] == "waiting"
        row = await app._promises().promises.get(receipt["data"]["promise_id"])
        assert row["bucket"] == "等待核对"
        assert json.loads(row["action_result_json"]).get("auto_prompt_retry") is False
    finally:
        await app.terminate()
