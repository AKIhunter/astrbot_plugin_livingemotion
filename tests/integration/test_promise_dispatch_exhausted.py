"""调度次数耗尽后的 2 小时静默取消与用户改动重置。真实 SQLite、虚拟时间。"""
import json
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_livingemotion.contracts import Context
from astrbot_plugin_livingemotion.runtime.promise_service import (
    DISPATCH_EXHAUSTED_GRACE, PromiseService,
)
from test_application import Message, application
from test_promise_actions import add, scenario
from test_promise_adjustment import failure, handoff


def provider_error(s):
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "failed",
        "failure": dict(failure(kind="provider_error", request_id="provider-fail"),
                        failure_class="provider_error", handoff_version=2)})


async def test_le_dispatched_provider_error_gets_two_hour_silent_cancel(scenario):
    s = scenario
    provider_error(s)
    notice = AsyncMock(return_value="sent")
    s.app.send_promise_notice = notice
    s.app.purpose_model = AsyncMock(return_value="这次没弄成，先停一下。")
    pid = await add(s)
    started = s.clock[0]

    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["last_error"]) == (
        "waiting", "held", "provider_error")
    assert row["retry_count"] == 0 and row["dispatch_exhausted_at"] == started
    assert notice.await_count == 1
    view = await s.service.view(s.context)
    assert view["items"][0]["waiting_deadline"] == started + DISPATCH_EXHAUSTED_GRACE

    s.clock[0] += DISPATCH_EXHAUSTED_GRACE - 1
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "waiting"

    s.clock[0] += 1
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["bucket"], row["last_error"]) == (
        "cancelled", "超时取消", "dispatch_exhausted_timeout")
    assert json.loads(row["action_result_json"])["kind"] == "provider_error"
    assert await s.service.promises.count_active(s.context) == 0
    assert notice.await_count == 1
    assert s.app.purpose_model.await_count == 1
    assert s.peer.calls == 0 and not s.sends


async def test_first_handoff_without_le_dispatch_keeps_24h_wait_timeout(scenario):
    s = scenario
    pid = await handoff(s, kind="provider_error", request_id="first-handoff")
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["dispatch_exhausted_at"] == 0
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="先停一下。")
    assert await s.service.run_due() == 0

    s.clock[0] += DISPATCH_EXHAUSTED_GRACE + 1
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["dispatch_exhausted_at"] == 0

    s.clock[0] += 86400 - DISPATCH_EXHAUSTED_GRACE
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["bucket"], row["last_error"]) == (
        "failed", "等待超时", "waiting_timeout")


async def test_retry_budget_must_be_used_before_two_hour_grace(scenario):
    s = scenario
    s.app.config.promise_retry_limit = 2
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="再调整一下还是算了？")

    async def reject_rate(_event, _prompt):
        return {"status": "failed", "failure": dict(
            failure(kind="rate_limited", request_id="rate-fail"),
            failure_class="rate_limited", handoff_version=2)}

    s.peer.generate_deferred_image = reject_rate
    pid = await add(s)
    first = s.clock[0]
    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["retry_count"], row["dispatch_exhausted_at"]) == (
        "scheduled", 1, 0)
    assert await s.service.promises.cancel_dispatch_exhausted_waiting(
        now=first + 3 * 3600, timeout_seconds=DISPATCH_EXHAUSTED_GRACE) == 0

    s.clock[0] = row["due_at"]
    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["retry_count"], row["dispatch_exhausted_at"]) == (
        "scheduled", 2, 0)

    s.clock[0] = row["due_at"]
    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["last_error"]) == (
        "waiting", "held", "retry_exhausted")
    assert row["retry_count"] == 2 and row["dispatch_exhausted_at"] == s.clock[0]
    notice_count = s.app.send_promise_notice.await_count
    assert notice_count == 1

    s.clock[0] += DISPATCH_EXHAUSTED_GRACE
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["last_error"]) == ("cancelled", "dispatch_exhausted_timeout")
    assert s.app.send_promise_notice.await_count == notice_count


async def test_lh_prompt_rewrite_exhausted_redrafts_until_le_budget(scenario):
    s = scenario
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="这张没能拍成，先不折腾了。")
    s.app.config.promise_retry_limit = 1
    s.peer.generate_deferred_image = AsyncMock(return_value={
        "status": "exhausted",
        "failure": dict(failure(kind="content_rejected", request_id="prompt-exhausted"),
                        failure_class="content_rejected", handoff_version=2,
                        prompt_retry_count=2, exhausted=True)})
    pid = await add(s)

    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["retry_count"]) == (
        "scheduled", "retry_ready", 1)
    artifact = json.loads(row["action_result_json"])
    assert artifact["kind"] == "content_rejected" and artifact["prompt_retry_count"] == 0
    s.app.send_promise_notice.assert_not_awaited()

    s.clock[0] += 301
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["last_error"] == "retry_exhausted"
    assert s.peer.generate_deferred_image.await_count == 2
    s.app.send_promise_notice.assert_awaited_once()

    s.clock[0] += DISPATCH_EXHAUSTED_GRACE
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "cancelled"



async def test_unknown_result_after_dispatch_gets_two_hour_grace(scenario):
    s = scenario
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="先核对一下。")
    s.peer.result = "unknown"
    pid = await add(s)

    assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["last_error"]) == (
        "unknown", "unknown", "result_unknown")
    assert row["dispatch_exhausted_at"] == s.clock[0]

    s.clock[0] += DISPATCH_EXHAUSTED_GRACE
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["last_error"]) == (
        "cancelled", "unknown", "dispatch_exhausted_timeout")


async def test_user_adjustment_resets_count_timer_and_runs_full_pipeline(scenario):
    s = scenario
    provider_error(s)
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="先停一下。")
    pid = await add(s)
    assert await s.service.run_due() == 0
    old = (await s.service.promises.get(pid))["dispatch_exhausted_at"]
    assert old > 0

    s.clock[0] += 3600
    result = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-user-source")
    assert result == {"status": "resumed", "promise_id": pid}
    row = await s.service.promises.get(pid)
    artifact = json.loads(row["action_result_json"])
    assert (row["status"], row["action_state"]) == ("scheduled", "retry_ready")
    assert row["retry_count"] == 0 and row["dispatch_exhausted_at"] == 0
    assert row["waiting_since"] == 0
    assert artifact["kind"] == "adjusted_request"
    assert artifact["prompt_retry_count"] == 0
    assert artifact["adjustment_round"] == 1
    assert artifact["prompt"] == "花园里的橙色猫"
    assert row["due_at"] == s.clock[0]

    # 超过旧 2h 期限也不会取消；这条用户改动会重新进入完整生图流程。
    s.clock[0] = old + DISPATCH_EXHAUSTED_GRACE + 60
    seen = []

    async def generated(event, prompt):
        seen.append((event.message_obj.message_id, prompt))
        return {"status": "generated", "path": str(s.file),
                "request_id": "image-adjusted", "revised": "花园里的橙色猫"}

    s.peer.generate_deferred_image = generated
    assert await s.service.run_due() == 1
    assert seen and seen[0][1] == "花园里的橙色猫"
    assert seen[0][0].endswith(":0")
    row = await s.service.promises.get(pid)
    assert row["status"] == "sent" and row["dispatch_exhausted_at"] == 0


async def test_new_round_exhaustion_starts_a_new_two_hour_deadline(scenario):
    s = scenario
    s.app.config.promise_retry_limit = 0
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="想改画面还是算了？")
    pid = await handoff(s, kind="provider_error", request_id="renew-round")
    result = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-user")
    assert result["status"] == "resumed"
    provider_error(s)
    s.clock[0] += 300
    await s.service.run_due()
    first = await s.service.promises.get(pid)
    assert first["status"] == "waiting" and first["dispatch_exhausted_at"] == s.clock[0]
    old_exhausted = first["dispatch_exhausted_at"]

    s.clock[0] += 3600
    result = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的黑猫", source_event_id="new-user-2")
    assert result["status"] == "resumed"
    s.clock[0] += 100
    await s.service.run_due()
    second = await s.service.promises.get(pid)
    assert second["status"] == "waiting"
    assert second["dispatch_exhausted_at"] == s.clock[0] > old_exhausted

    s.clock[0] = second["dispatch_exhausted_at"] + DISPATCH_EXHAUSTED_GRACE - 1
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "waiting"
    s.clock[0] += 1
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["last_error"] == "dispatch_exhausted_timeout"


@pytest.mark.parametrize("kind", [
    "result_unknown", "delivery_unknown", "image_action_unknown", "action_interrupted",
])
async def test_unknown_and_interrupted_failures_stay_non_resumable(scenario, kind):
    s = scenario
    pid = await handoff(s, kind=kind, request_id=f"blocked-{kind}")
    result = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-user")
    assert result == {"status": "rejected", "reason": "adjustment_required"}
    assert (await s.service.promises.get(pid))["status"] == "waiting"


@pytest.mark.parametrize("kind", ["provider_error", "rate_limited", "quota_exhausted"])
async def test_confirmed_not_started_failures_are_resumable(scenario, kind):
    s = scenario
    pid = await handoff(s, kind=kind, request_id=f"resume-{kind}")
    if kind == "rate_limited":
        await s.service.promises.defer(
            pid, retry_at=s.service.store.clock(), max_retry=1)
        await s.service.promises.defer(
            pid, retry_at=s.service.store.clock(), max_retry=1, keep_waiting=True)
        assert (await s.service.promises.get(pid))["status"] == "waiting"
    result = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-user")
    assert result == {"status": "resumed", "promise_id": pid}
    row = await s.service.promises.get(pid)
    assert (row["status"], row["action_state"], row["retry_count"]) == (
        "scheduled", "retry_ready", 0)
    assert row["dispatch_exhausted_at"] == 0


async def test_duplicate_receipt_does_not_extend_exhausted_deadline(scenario):
    s = scenario
    provider_error(s)
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="先停一下。")
    pid = await add(s)
    assert await s.service.run_due() == 0
    first = (await s.service.promises.get(pid))["dispatch_exhausted_at"]
    s.clock[0] += 3600
    assert await s.service.promises.mark_dispatch_exhausted(pid, last_error="provider_error")
    assert (await s.service.promises.get(pid))["dispatch_exhausted_at"] == first

    s.clock[0] += DISPATCH_EXHAUSTED_GRACE - 3600
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "cancelled"
    assert (await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="late"))["status"] == "conflict"


async def test_exhausted_grace_survives_restart_and_clears_on_resume(scenario):
    s = scenario
    provider_error(s)
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="先停一下。")
    pid = await add(s)
    assert await s.service.run_due() == 0
    started = (await s.service.promises.get(pid))["dispatch_exhausted_at"]
    s.clock[0] += DISPATCH_EXHAUSTED_GRACE - 10
    s.service = PromiseService(s.service.store, s.app)
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "waiting"
    s.clock[0] += 10
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "cancelled"
    assert started + DISPATCH_EXHAUSTED_GRACE == s.clock[0]


async def test_api_resume_allows_provider_error_after_exhaustion(tmp_path):
    app, host, _ = await application(tmp_path, {"timezone": "UTC"})
    app.promise_actions_active = lambda: True
    try:
        message = Message("source-pe", "请画窗边的猫")
        await app.on_message(message)
        scope = Context.from_dict(message.get_extra("livingemotion:context"))
        message.set_extra("_livinghello_image_failure", dict(
            failure(kind="provider_error", request_id="api-provider"),
            notified=True, handoff_version=2, failure_class="provider_error"))
        receipt = await app.api.handoff_image_failure(scope, event=message)
        pid = receipt["data"]["promise_id"]
        assert await app._promises().promises.mark_dispatch_exhausted(pid)

        adjustment = Message("adjust-source", "改成花园里的黑猫")
        await app.on_message(adjustment)
        resumed = await app.api.resume_image_followup(
            scope, event=adjustment, promise_id=pid, prompt="花园里的黑猫")
        assert resumed["data"]["status"] == "resumed"
        row = await app._promises().promises.get(pid)
        artifact = json.loads(row["action_result_json"])
        assert (row["status"], row["action_state"]) == ("scheduled", "retry_ready")
        assert row["retry_count"] == 0 and row["dispatch_exhausted_at"] == 0
        assert row["waiting_since"] == 0 and artifact["adjustment_round"] == 1
        assert artifact["kind"] == "adjusted_request"
        assert host.sends == 0
    finally:
        await app.terminate()


async def test_old_database_migrates_dispatch_exhausted_at_without_cancelling_waiting(scenario):
    s = scenario
    pid = await handoff(s, kind="provider_error", request_id="legacy-waiting")
    await s.service.store._run(lambda db: db.execute(
        "ALTER TABLE promises DROP COLUMN dispatch_exhausted_at"))
    s.service = PromiseService(s.service.store, s.app)
    row = await s.service.promises.get(pid)
    assert row["dispatch_exhausted_at"] == 0
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="先停一下。")
    s.clock[0] += DISPATCH_EXHAUSTED_GRACE + 1
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "waiting"
