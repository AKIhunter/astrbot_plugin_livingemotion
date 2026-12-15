import asyncio
from dataclasses import replace
import json

import pytest

from astrbot_plugin_livingemotion.contracts import NightState
from astrbot_plugin_livingemotion.runtime.models import OpenAIBinding
from budget_support import App, scope


async def test_real_provider_request_local_wire_payload(rig, wire, record_property):
    app = App(rig, wire)
    result = await app.behavior_model(await app.behavior_request(output_tokens=23))
    await rig.runtime.join()
    payload = wire.requests[0]
    record_property("measurements", {
        "calls": len(wire.requests), "max_tokens": payload.get("max_tokens"),
        "n": payload.get("n"), "message_count": len(payload["messages"]),
        "roles": [m["role"] for m in payload["messages"]],
        "tools_present": "tools" in payload, "shared_provider_unchanged": wire.unchanged(),
        "thinking_disabled": payload.get("enable_thinking") is False,
    })
    assert result == "ok" and len(wire.requests) == 1
    assert "max_tokens" not in payload and payload["n"] == 1
    assert payload["model"] == "qwen-offline-fixture" and "max_completion_tokens" not in payload
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]
    assert "tools" not in payload and "tool_choice" not in payload
    assert payload["enable_thinking"] is False
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["temperature"] == .2 and wire.unchanged()
    # 只有主动消息需要接最近对话；普通行为请求不额外带聊天正文。
    assert "recent_dialogue" not in json.loads(payload["messages"][1]["content"])


async def test_real_behavior_composition_exact_input_boundary(rig, wire, record_property):
    app = App(rig, wire)
    await app.behavior_model(await app.behavior_request(0, persona=""))
    messages = wire.requests[0]["messages"]
    binding = OpenAIBinding(wire.provider)
    base = binding.count(messages[0]["content"], messages[1]["content"])
    # 输入上限跟随配置（默认 200000），不再写死 4096。
    limit = rig.config.model_input_tokens
    assert 0 < base < limit
    persona = "a" * (limit - base)
    await app.behavior_model(await app.behavior_request(1, persona=persona))
    second = wire.requests[1]["messages"]
    actual_count = binding.count(second[0]["content"], second[1]["content"])
    with pytest.raises(ValueError, match="token_limit"):
        await app.behavior_model(await app.behavior_request(2, persona=persona + "a"))
    with pytest.raises(ValueError, match="token_limit"):
        await app.behavior_model(await app.behavior_request(3, output_tokens=1025))
    record_property("measurements", {"boundary_input_upper_bound": actual_count,
                                      "wire_calls": len(wire.requests),
                                      "oversized_rejected_before_wire": 2})
    assert actual_count == limit and len(wire.requests) == 2 and wire.unchanged()


@pytest.mark.parametrize("mode", ("error", "timeout", "cancel"))
async def test_provider_error_timeout_cancel_output_no_retry(rig, wire, mode, record_property):
    await rig.reopen(model_daily_limit=1, fallback_provider_id="synthetic-fallback")
    app = App(rig, wire)
    request = await app.behavior_request(output_tokens=4)
    wire.mode = "blocked" if mode == "cancel" else mode
    task = asyncio.create_task(app.behavior_model(request))
    await asyncio.wait_for(wire.entered.wait(), 3)
    if mode == "cancel":
        await rig.runtime.stop()
    with pytest.raises(ValueError):
        await task
    await rig.runtime.join()
    rows = await rig.rows()
    record_property("measurements", {
        "wire_calls": len(wire.requests), "transport_cancellations": wire.cancelled,
        "persisted_outcomes": rows, "shared_provider_unchanged": wire.unchanged(),
    })
    # 失败后不重试：只有首次请求落到 wire，备用上游只做解析、不追加请求。
    assert len(wire.requests) == 1 and wire.unchanged()
    assert rows[0]["status"] == ("cancelled" if mode == "cancel" else "failed")
    await rig.reopen()
    app = App(rig, wire)
    with pytest.raises(ValueError, match="quota_exhausted"):
        await app.behavior_model(await app.behavior_request(2))
    assert len(wire.requests) == 1


async def test_output_over_budget_is_not_rejected_by_length(rig, wire, record_property):
    """输出预算只用于额度记账，不再按正文长度拒绝。"""
    await rig.reopen(model_daily_limit=1)
    app = App(rig, wire)
    wire.text = "a" * 5
    result = await app.behavior_model(await app.behavior_request(output_tokens=4))
    await rig.runtime.join()
    record_property("measurements", {"wire_calls": len(wire.requests),
                                      "persisted_outcomes": await rig.rows()})
    assert result == "aaaaa"
    assert len(wire.requests) == 1 and wire.unchanged()
    assert [row["status"] for row in await rig.rows()] == ["succeeded"]


async def test_active_generation_caller_cancel_reaches_transport(rig, wire, record_property):
    app = App(rig, wire)
    wire.mode = "blocked"
    task = asyncio.create_task(app.behavior_model(await app.behavior_request()))
    await asyncio.wait_for(wire.entered.wait(), 3)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(.05)
    wire.release.set()
    await rig.runtime.join()
    rows = await rig.rows()
    record_property("measurements", {
        "wire_calls": len(wire.requests), "transport_cancellations": wire.cancelled,
        "persisted_outcomes": rows, "shared_provider_unchanged": wire.unchanged(),
    })
    assert len(wire.requests) == wire.cancelled == 1, "caller cancellation did not reach transport"
    assert rows[0]["status"] == "cancelled"


def night(rig):
    return NightState(phase="asleep", updated_at=rig.now, sleep_started_at=rig.now - 3700,
                      wake_at=rig.now + 3600, sleep_stage="N3")


async def queue_entry(app, rig, purpose):
    service = await app.experience_service(scope())
    if purpose == "diary":
        result = await service.queue_diary(scope(), persona_text="Synthetic persona.")
    else:
        result = await service.queue_dream(
            scope(), night(rig), persona_text="Synthetic persona.")
    await rig.runtime.join()
    return service, result


@pytest.mark.parametrize("purpose", ("diary", "dream"))
async def test_live_experience_wire_budget_and_persisted_purpose_limit(
        rig, wire, purpose, record_property):
    await rig.ingest(0)
    wire.mode = "entry"
    app = App(rig, wire)
    service, first = await queue_entry(app, rig, purpose)
    assert first["status"] == "queued", first
    assert service.outcome(first["job_id"])["status"] == "created", service.outcome(first["job_id"])
    saved = await rig.store.load_experience(first["experience_id"])
    assert saved is not None
    await rig.reopen()
    app = App(rig, wire)
    _, denied = await queue_entry(app, rig, purpose)
    record_property("measurements", {
        "wire_calls": len(wire.requests), "after_restart_reason": denied["reason_code"],
        "payload_max_tokens": [p.get("max_tokens") for p in wire.requests],
        "payload_n": [p.get("n") for p in wire.requests],
        "input_byte_upper_bounds": [
            OpenAIBinding(wire.provider).count(p["messages"][0]["content"],
                                               p["messages"][1]["content"])
            for p in wire.requests],
        "persisted_outcomes": await rig.rows(),
    })
    assert denied["reason_code"] == "daily_content_preserved"
    assert len(wire.requests) == 1
    assert all("max_tokens" not in p and p["n"] == 1 for p in wire.requests)
    assert wire.unchanged()


@pytest.mark.parametrize("purpose", ("diary", "dream"))
async def test_live_experience_unknown_attempts_blocked_after_restart(
        rig, wire, purpose, record_property):
    await rig.ingest(0)
    wire.mode = "error"
    app = App(rig, wire)
    service, result = await queue_entry(app, rig, purpose)
    assert result["status"] == "queued", result
    assert service.outcome(result["job_id"])["status"] == "unknown"
    assert len(wire.requests) == 1
    await rig.reopen()
    app = App(rig, wire)
    _, denied = await queue_entry(app, rig, purpose)
    record_property("measurements", {
        "explicit_attempts": 1, "wire_calls": len(wire.requests),
        "implicit_retries": len(wire.requests) - 1,
        "blocked_reason": denied["reason_code"], "persisted_outcomes": await rig.rows(),
    })
    # 结果未知不自动重试，重启后同样挡住，避免重复计费。
    assert denied["reason_code"] == "model_result_unknown"
    assert len(wire.requests) == 1


async def test_diary_owner_quota_shared_across_scenes_and_clear(rig, wire, record_property):
    await rig.ingest(0)
    wire.mode = "entry"
    app = App(rig, wire)
    _, first = await queue_entry(app, rig, "diary")
    assert first["status"] == "queued"
    await rig.store.clear_scope(scope(), 0)
    await rig.reopen()
    await rig.ingest(1, scope(1))
    app = App(rig, wire)
    service = await app.experience_service(scope(1))
    denied = await service.queue_diary(scope(1), persona_text="Synthetic persona.")
    record_property("measurements", {"wire_calls": len(wire.requests),
                                      "after_clear_other_scene": denied["reason_code"]})
    assert denied["reason_code"] == "daily_content_preserved"
    assert len(wire.requests) == 1


async def test_same_night_dream_unknown_blocks_retry_after_midnight_restart(
        rig, wire, record_property):
    await rig.ingest(0)
    wire.mode = "error"
    original_night = night(rig)
    app = App(rig, wire)
    service = await app.experience_service(scope())
    result = await service.queue_dream(scope(), replace(original_night, updated_at=rig.now))
    assert result["status"] == "queued", result
    await rig.runtime.join()
    assert service.outcome(result["job_id"])["status"] == "unknown"
    await rig.reopen()
    rig.now += 1801
    app = App(rig, wire)
    service = await app.experience_service(scope())
    denied = await service.queue_dream(scope(), replace(original_night, updated_at=rig.now))
    record_property("measurements", {"wire_calls": len(wire.requests),
                                      "after_midnight_restart": denied["reason_code"],
                                      "persisted_outcomes": await rig.rows()})
    # 跨过午夜也要先挡住上一次未定的结果，不能把它当成新的梦境重试。
    assert denied["reason_code"] == "model_result_unknown" and len(wire.requests) == 1


@pytest.mark.parametrize("purpose", ("diary", "dream"))
async def test_live_experience_oversized_persona_fits_before_queue(
        rig, wire, purpose, record_property):
    await rig.ingest(0)
    app = App(rig, wire)
    service = await app.experience_service(scope())
    args = {"persona_text": "a" * 4096}
    result = (await service.queue_diary(scope(), **args) if purpose == "diary"
              else await service.queue_dream(scope(), night(rig), **args))
    await rig.runtime.join()
    record_property("measurements", {"wire_calls": len(wire.requests),
                                      "status": result["status"]})
    # 输入预算内不再直接拒绝：装配阶段按真实 token 预算裁剪后照常排队。
    assert result["status"] == "queued", result
    assert len(wire.requests) == 1 and wire.unchanged()
    assert "max_tokens" not in wire.requests[0] and wire.requests[0]["n"] == 1


async def test_real_emotion_refinement_payload_budget(rig, wire, record_property):
    app = App(rig, wire)
    event = await rig.ingest(0)
    # Obtain the original pre-event seed through the real projector on a second scope.
    from astrbot_plugin_livingemotion.runtime.projector import Projector
    event = replace(event, event_id="refinement-event", source_id="refinement-source",
                    context=scope(2), actor_id=scope(2).account_id)
    projection = await Projector(rig.store, lambda: rig.config)(event)
    committed = await rig.api.ingest_event(event)
    wire.text = json.dumps({"rule_version": "emotion-1", "delta": {
        "pleasure": 0, "arousal": 0, "stress": 0, "social_need": 0}, "confidence": .5})
    await app.refine_emotion(event, 0, committed["versions"]["bot:"], projection.refinement)
    await rig.runtime.join()
    record_property("measurements", {
        "wire_calls": len(wire.requests),
        "max_tokens": wire.requests[0].get("max_tokens") if wire.requests else None,
        "persisted_outcomes": await rig.rows(),
    })
    assert len(wire.requests) == 1 and "max_tokens" not in wire.requests[0]
    assert (await rig.rows())[0]["purpose"] == "emotion" and wire.unchanged()
