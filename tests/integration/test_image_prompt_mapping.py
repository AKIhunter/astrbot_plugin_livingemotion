"""真实承诺SQLite + LH真实映射器 + 全打桩模型/生图/投递，零付费请求。"""
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_livingemotion.runtime.promise_service import PromiseService
from astrbot_plugin_livingemotion.runtime.promise_actions import DELIVERY_CONTRACT
from test_promise_actions import scenario, add
from test_application import application, Message
from astrbot_plugin_livingemotion.contracts import Context


@pytest.fixture
def mapping(scenario, monkeypatch, tmp_path):
    s = scenario
    configured = os.environ.get("LIVINGHELLO_SOURCE")
    lh = Path(configured) if configured else Path(__file__).resolve().parents[3] / "LivingHello"
    if not configured and not lh.exists():
        # 部署后的相邻插件使用宿主标准包名。
        lh = Path(__file__).resolve().parents[3] / "astrbot_plugin_LivingHello"
    assert (lh / "images/guard_image_prompt.py").is_file(), (
        "此显式矩阵需要配套 LH 源码，请设置 LIVINGHELLO_SOURCE")
    monkeypatch.syspath_prepend(str(lh))
    spec = importlib.util.spec_from_file_location("_lh_prompt_mapping_fixture", lh / "images/guard_image_prompt.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    guard = module.ImagePromptMapping(tmp_path)
    values = {"provider_id": "images", "protocol": "images", "prompt_guard_enabled": True,
              "prompt_guard_retry_limit": 2, "prompt_guard_learn_enabled": True}
    connection = ("https://example.invalid/v1", "fixture-only", "image-one")
    s.guard, s.image_values, s.connection = guard, values, connection
    s.peer.get_image_prompt_mapping_contract = lambda: guard.policy(values, connection)
    s.peer.prepare_image_prompt_repair = lambda prompt, proposal, **_: guard.prepare_repair(values, connection, prompt, proposal)
    s.generated = []

    async def generate(event, prompt):
        s.peer.calls += 1
        prepared = guard.apply(values, connection, prompt, event.get_extra("_livinghello_image_prompt_repair"))
        s.generated.append((event.message_obj.message_id, prompt, prepared))
        request_id = f"image-{s.peer.calls}"
        if s.reject:
            return {"status": "failed", "failure": {
                "kind": s.reject, "reason": "受控失败", "prompt": prompt,
                "attempted_prompt": prepared["prompt"], "request_id": request_id}}
        guard.observe(request_id, prepared, "success")
        return {"status": "generated", "path": str(s.file), "request_id": request_id,
                "effective_prompt": prepared["prompt"], "prompt": prompt,
                "original_prompt": event.get_extra("_livinghello_image_original_prompt"),
                "deferred_promise_id": event.get_extra("livingemotion:promise_id"),
                "session": s.context.route, "delivery_contract": DELIVERY_CONTRACT}

    s.peer.generate_deferred_image = AsyncMock(side_effect=generate)
    s.reject = "content_rejected"
    s.app.send_promise_notice = AsyncMock(return_value="sent")
    s.app.purpose_model = AsyncMock(return_value="这张暂时还没弄好。")
    s.prompt_text = AsyncMock(return_value="blue blouse")
    if (lh / "images/guard_promise_image.py").is_file():
        from images.guard_promise_image import generate_promise_image

        claims = set()

        def claim(key):
            if key in claims:
                return False
            claims.add(key)
            return True

        async def execute(event, prompt, *, authorize):
            assert await authorize()
            return await s.peer.generate_deferred_image(event, prompt)

        settings = SimpleNamespace(
            refresh=lambda: None, blocked=lambda _: False, values={**values, "enabled": True},
            receipt_scope=lambda event: "test", ledger=None,
            direction=SimpleNamespace(select=lambda *args: ("test", [], [])),
            prompt_policy=s.peer.get_image_prompt_mapping_contract,
            learned_pairs=lambda: guard.learned(guard.scope(values, connection)),
            prompt_text=SimpleNamespace(complete=s.prompt_text),
            prepare_prompt_repair=lambda prompt, proposal, scope: guard.prepare_repair(
                values, connection, prompt, proposal),
            claim_deferred_run=claim, deferred_run_claimed=lambda key: key in claims)
        plugin = SimpleNamespace(
            _image_generation=lambda: settings,
            get_deferred_image_contract=s.peer.get_deferred_image_contract,
            generate_deferred_image=execute)
        s.peer.generate_promise_image = lambda *a, **kw: generate_promise_image(plugin, *a, **kw)
        s.real_executor = True
    else:
        s.real_executor = False
    return s


@pytest.fixture(autouse=True)
def require_current_executor(request, mapping):
    # CI still pins a released, older LH to exercise the existing facade; the
    # real executor matrix requires a checkout containing this paired change.
    if request.node.name != "test_facade_readiness_and_authorized_handoff_preserve_original":
        assert mapping.real_executor, "需要包含 guard_promise_image.py 的 LH 配套源码"


def proposal(source="blouse", target="shirt", **changes):
    return json.dumps({"changes_scene": False, "substitutions": [{"from": source, "to": target}], **changes})


def next_proposal(_event, _key, _instruction, data, **_):
    if "prompt" not in data:
        return "blue fabaa"
    word = data["prompt"].split()[-1]
    index = 26 * (ord(word[-2]) - 97) + ord(word[-1]) - 96
    return proposal(word, "fab" + chr(97 + index // 26) + chr(97 + index % 26))


@pytest.mark.parametrize("le_limit,lh_limit,expected_calls", [
    (0, 10, 11), (10, 0, 1), (3, 10, 41), (2, 2, 7), (10, 2, 23), (5, 5, 31)])
async def test_prompt_retry_budget_per_le_round(mapping, le_limit, lh_limit, expected_calls):
    """首轮 1+LH，每次自动调度最多 LH 次。"""
    s = mapping
    s.app.config.promise_retry_limit = le_limit
    s.image_values["prompt_guard_retry_limit"] = lh_limit
    s.prompt_text.side_effect = next_proposal
    pid = await add(s)
    assert await s.service.run_due() == 0
    for _ in range(le_limit):
        # 单调时钟不前进，下一次轮询即可执行。
        assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["last_error"] == "retry_exhausted"
    assert s.peer.calls == expected_calls
    s.app.send_promise_notice.assert_awaited_once()


async def test_remaining_le_budget_does_not_cap_prompt_retry_round(mapping):
    s = mapping
    s.app.config.promise_retry_limit = 3
    s.image_values["prompt_guard_retry_limit"] = 10
    pid = await add(s)
    await s.service.store._run(lambda db: db.execute(
        "UPDATE promises SET retry_count=2 WHERE promise_id=?", (pid,)))
    s.prompt_text.side_effect = next_proposal
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert s.peer.calls == 10
    assert row["status"] == "scheduled" and row["retry_count"] == 3
    s.clock[0] += 301
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["last_error"] == "retry_exhausted"
    assert s.peer.calls == 20
    s.app.send_promise_notice.assert_awaited_once()


async def test_explicit_rejection_retries_same_scene_then_learns(mapping):
    s = mapping
    initial = s.peer.generate_deferred_image.side_effect

    async def accept_repair(event, prompt):
        s.reject = "content_rejected" if s.peer.calls == 0 else ""
        return await initial(event, prompt)

    s.peer.generate_deferred_image.side_effect = accept_repair
    s.prompt_text.side_effect = ["blue blouse", proposal()]
    pid = await add(s)
    assert await s.service.run_due() == 1
    row = await s.service.promises.get(pid)
    artifact = json.loads(row["action_result_json"])
    assert artifact["original_prompt"] == "blue blouse"
    assert artifact["prompt_retry_count"] == 1
    assert s.generated[1][2]["prompt"] == "blue shirt"
    assert s.generated[0][0] != s.generated[1][0]
    assert s.peer.calls == 2 and len(s.sends) == 1
    assert s.guard.apply(s.image_values, s.connection, "red blouse")["prompt"] == "red shirt"
    s.app.purpose_model.assert_not_awaited()
    assert s.prompt_text.await_count == 2
    assert s.prompt_text.await_args.kwargs["read_legacy"]() == {
        "closing": "", "general": "", "fallback": "", "daily_limit": 48}


async def test_rounds_are_bounded_and_exhaustion_waits_for_user(mapping):
    s = mapping
    s.app.config.promise_retry_limit = 2
    s.image_values["prompt_guard_retry_limit"] = 2
    s.prompt_text.side_effect = lambda *args, **kw: (
        "blue blouse" if "把已约定的图片需求" in str(args[2] if len(args) > 2 else "") else proposal())
    pid = await add(s)
    assert await s.service.run_due() == 0
    for _ in range(2):
        s.clock[0] += 301
        assert await s.service.run_due() == 0
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["last_error"] == "retry_exhausted"
    assert s.peer.calls == 2  # 重复的替换不可重复请求。
    assert s.prompt_text.await_count == 7
    s.app.send_promise_notice.assert_awaited_once()
    assert s.guard.learned(s.guard.scope(s.image_values, s.connection)) == []
    s.clock[0] += 3600
    s.service = PromiseService(s.service.store, s.app)
    assert await s.service.run_due() == 0 and s.peer.calls == 2
    assert (await s.service.promises.get(pid))["status"] == "waiting"
    s.clock[0] += 3601
    assert await s.service.run_due() == 0 and s.peer.calls == 2
    row = await s.service.promises.get(pid)
    assert (row["status"], row["last_error"]) == ("cancelled", "dispatch_exhausted_timeout")
    s.app.send_promise_notice.assert_awaited_once()


@pytest.mark.parametrize("kind", ["result_unknown", "delivery_unknown", "provider_error", "quota_exhausted"])
async def test_non_repairable_failures_do_not_request_rewrite(mapping, kind):
    s = mapping
    s.reject = kind
    pid = await add(s)
    await s.service.run_due()
    assert s.peer.calls == 1
    assert s.prompt_text.await_count == 1
    assert s.app.purpose_model.await_count == (0 if "unknown" in kind else 1)
    row = await s.service.promises.get(pid)
    assert row["status"] == ("unknown" if "unknown" in kind else "waiting")
    assert row["dispatch_exhausted_at"] == s.clock[0]
    s.clock[0] += 3600
    await s.service.run_due()
    assert s.peer.calls == 1
    s.clock[0] += 3601
    await s.service.run_due()
    assert (await s.service.promises.get(pid))["status"] == "cancelled"
    assert s.peer.calls == 1


@pytest.mark.parametrize("cause", ["disabled", "zero", "noop", "invalid", "pose"])
async def test_invalid_proposals_never_resend_rejected_image(mapping, cause):
    s = mapping
    s.app.config.promise_retry_limit = 1
    s.image_values["prompt_guard_retry_limit"] = 1
    if cause == "disabled":
        s.image_values["prompt_guard_enabled"] = False
    elif cause == "zero":
        s.image_values["prompt_guard_retry_limit"] = 0
    answer = {"noop": json.dumps({"changes_scene": False, "substitutions": []}),
              "invalid": "invalid",
              "pose": proposal(changes_scene=True, notice="建议改站姿，需要你确认。")}.get(cause, proposal())
    def text(*args, **kw):
        ins = str(args[2]) if len(args) > 2 else ""
        return "blue blouse" if "把已约定的图片需求" in ins else answer
    s.prompt_text.side_effect = text
    pid = await add(s)
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    if cause in {"disabled", "zero"}:
        assert row["status"] == "waiting" and s.peer.calls == 1
        s.app.send_promise_notice.assert_awaited_once()
        return
    assert row["status"] == "scheduled"
    if cause == "pose":
        assert "站姿" in json.dumps(json.loads(row["action_result_json"]), ensure_ascii=False)
    s.clock[0] += 301
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["last_error"] == "retry_exhausted"
    assert s.peer.calls == 1
    s.app.send_promise_notice.assert_awaited_once()


async def test_cancel_during_rewrite_prevents_paid_retry(mapping):
    s = mapping
    pid = await add(s)

    # running准备阶段通过事务直接模拟“整会话取消”，取消代次也会被实时检查。
    async def cancel_midway(*args, **kwargs):
        if "整理同一张图的提示词" in args[2]:
            await s.service.store._run(lambda db: db.execute(
                "UPDATE promises SET status='cancelled' WHERE promise_id=?", (pid,)))
            return proposal()
        return "blue blouse"
    s.prompt_text.side_effect = cancel_midway
    await s.service.run_due()
    assert s.peer.calls == 1 and (await s.service.promises.get(pid))["status"] == "cancelled"


async def test_handoff_schedules_only_authorized_content_retry(mapping):
    s = mapping
    failure = {"kind": "content_rejected", "prompt": "blue blouse", "reason": "受控失败",
               "request_id": "handoff-image", "use_reference": False, "auto_prompt_retry": True}
    result = await s.service.promises.accept_image_handoff(
        s.context, request_id="handoff-image", source_event_id="source", failure=failure)
    assert result["task_status"] == "scheduled"
    s.prompt_text.side_effect = lambda *args, **kw: (
        "blue blouse" if "把已约定的图片需求" in str(args[2] if len(args) > 2 else "") else proposal())
    s.reject = ""
    s.clock[0] += 301
    assert await s.service.run_due() == 1 and s.peer.calls == 1
    assert s.generated[0][2]["prompt"] == "blue shirt"


async def test_restart_with_prepared_repair_reuses_it_without_model_call(mapping):
    s = mapping
    pid = await add(s)
    recipe = s.guard.prepare_repair(s.image_values, s.connection, "blue blouse", json.loads(proposal()))
    await s.service.promises.move(pid, status="running", expect=("scheduled",))
    await s.service.promises.checkpoint_action(pid, "retry_ready", {
        "kind": "adjusted_prompt", "prompt": "blue blouse", "original_prompt": "blue blouse",
        "prompt_retry_count": 1, "prompt_repair": recipe})
    s.service = PromiseService(s.service.store, s.app)
    s.reject = ""
    s.prompt_text.side_effect = AssertionError("恢复准备结果不能重新调用模型")
    assert await s.service.run_due() == 1
    assert s.peer.calls == 1 and s.generated[0][2]["prompt"] == "blue shirt"


async def test_user_adjustment_resets_budget_and_clears_old_candidate(mapping):
    s = mapping
    pid = await add(s)
    await s.service.promises.move(pid, status="running", expect=("scheduled",))
    await s.service.promises.hold_image_request(s.context, pid, {
        "kind": "prompt_adjustment_required", "prompt": "blue blouse", "request_id": "failed",
        "prompt_retry_count": 2, "prompt_repair": {}, "notice": "确认站姿"})
    resumed = await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-user")
    assert resumed["status"] == "resumed"
    artifact = json.loads((await s.service.promises.get(pid))["action_result_json"])
    assert artifact["prompt_retry_count"] == 0 and artifact["original_prompt"] == "花园里的橙色猫"
    assert "prompt_repair" not in artifact and "notice" not in artifact


async def test_user_adjustment_after_exhaustion_starts_fresh_round(mapping):
    s = mapping
    s.app.config.promise_retry_limit = 0
    s.image_values["prompt_guard_retry_limit"] = 0
    keys = []

    async def budgeted(_event, key, system, data, **_):
        keys.append(key)
        return "blue blouse"

    s.prompt_text.side_effect = budgeted
    pid = await add(s)
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    assert row["status"] == "waiting" and row["last_error"] == "retry_exhausted"
    assert s.peer.calls == 1 and len(keys) == 1
    assert (await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-source"))["status"] == "resumed"
    row = await s.service.promises.get(pid)
    assert row["action_state"] == "retry_ready"
    s.reject = ""
    s.clock[0] += 301
    assert await s.service.run_due() == 1
    assert s.generated[-1][1] == "花园里的橙色猫"
    assert len(keys) == 1


async def test_rate_limit_after_repair_preserves_recipe_and_does_not_rewrite_again(mapping):
    s = mapping
    generate = s.peer.generate_deferred_image.side_effect
    kinds = iter(["content_rejected", "rate_limited", ""])

    async def successive(event, prompt):
        s.reject = next(kinds)
        return await generate(event, prompt)
    s.peer.generate_deferred_image.side_effect = successive
    s.prompt_text.side_effect = ["blue blouse", proposal()]
    pid = await add(s)
    assert await s.service.run_due() == 0
    assert (await s.service.promises.get(pid))["status"] == "scheduled"
    s.clock[0] += 301
    assert await s.service.run_due() == 1
    assert s.prompt_text.await_count == 2 and s.peer.calls == 3
    assert s.generated[-1][2]["prompt"] == "blue shirt"


@pytest.mark.parametrize("phase,reason", [("draft", "prompt_text_quota_exhausted"),
                                          ("repair", "prompt_text_result_unknown")])
async def test_prompt_text_stop_keeps_promise_and_sends_notice_without_le_model(mapping, phase, reason):
    from images.guard_image_text import PromptTextUnavailable

    s = mapping
    s.image_values["prompt_guard_retry_limit"] = 1
    s.app.config.promise_retry_limit = 1
    s.prompt_text.side_effect = ((["blue blouse"] if phase == "repair" else [])
                                 + [PromptTextUnavailable(reason)])
    pid = await add(s)
    await s.service.run_due()
    row = await s.service.promises.get(pid)
    saved = json.loads(row["action_result_json"])
    assert (row["status"], row["action_state"]) == ("waiting", "held")
    assert saved["reason_code"] == reason
    assert s.peer.calls == (1 if phase == "repair" else 0)
    s.app.purpose_model.assert_not_awaited()
    notice = s.app.send_promise_notice.await_args.args[1]
    assert "不需要你补画面描述" in notice and "补一句" not in notice
    assert (await s.service.promises.resume_image_handoff(
        s.context, pid, prompt="花园里的橙色猫", source_event_id="new-user"))["status"] == "resumed"


async def test_facade_readiness_and_authorized_handoff_preserve_original(mapping, tmp_path):
    s = mapping
    app, _, _ = await application(tmp_path, {"timezone": "UTC"})
    try:
        app.promise_actions_active = lambda: True
        msg = Message("source", "请画窗边的猫")
        await app.on_message(msg)
        scope = Context.from_dict(msg.get_extra("livingemotion:context"))
        ready = await app.api.get_image_prompt_retry_policy(scope, event=msg)
        assert ready["data"]["allowed"] is True
        app.bridge.discover = lambda _: s.peer
        msg.set_extra("_livinghello_image_failure", {
            "kind": "content_rejected", "reason": "受控失败", "prompt": "blue blouse",
            "original_prompt": "blue blouse", "attempted_prompt": "blue blouse",
            "request_id": "facade-image", "notified": True, "use_reference": False})
        receipt = await app.api.handoff_image_failure(scope, event=msg)
        assert receipt["data"]["task_status"] == "scheduled"
        row = await app._promises().promises.get(receipt["data"]["promise_id"])
        assert json.loads(row["action_result_json"])["original_prompt"] == "blue blouse"
        app.promise_actions_active = lambda: False
        assert (await app.api.get_image_prompt_retry_policy(scope, event=msg))["data"]["allowed"] is False
    finally:
        await app.terminate()
