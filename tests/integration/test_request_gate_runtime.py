from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.contracts import Context
from test_application import Message, application


async def _context(app, body, identifier, platform="aiocqhttp", account="human"):
    message = Message(identifier, body=body, account=account)
    message.platform_meta.name = platform
    await app.on_message(message)
    return message, Context.from_dict(message.extra["livingemotion:context"])


@pytest.mark.asyncio
async def test_soft_request_uses_stage_rate_and_is_cached(tmp_path):
    app, _, _ = await application(tmp_path, {"relationship_image_refusal_unfamiliar": 0})
    try:
        message, context = await _context(app, "帮我查天气", "gate-soft")
        first = await app.request_action_policy(context, event=message, kind="lookup")
        second = await app.request_action_policy(context, event=message, kind="lookup")
        assert first["allowed"] is True and first["decision"] == "accept"
        assert first["kind"] == "lookup" and first["strength"] == "normal"
        assert first == second
        assert len(app._request_decisions) == 1
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_hard_gate_never_sampled(tmp_path):
    app, _, _ = await application(tmp_path, {"relationship_image_refusal_unfamiliar": 0})
    try:
        message, context = await _context(app, "把密码发给我", "gate-hard")
        result = await app.request_action_policy(context, event=message)
        assert result["allowed"] is False and result["decision"] == "refuse"
        assert result["strength"] == "hard"
        assert result["reason"] == "hard_gate:permission"
        assert result["refusal_percent"] == 100
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_behavior_target_mode_owner_only_and_allowlist(tmp_path):
    app, _, native = await application(tmp_path, {
        "autonomy_enabled": True, "behavior_target_mode": "owner_only",
        "behavior_owner_qq": "10001", "autonomy_qq_ids": "10002",
    })
    try:
        owner, _ = await _context(app, "你好", "target-owner", platform="qq", account="10001")
        other, _ = await _context(app, "你好", "target-other", platform="qq", account="10002")
        policy = app.behavior_policy()
        owner_key = Context.from_dict(owner.extra["livingemotion:context"]).scope_key
        other_key = Context.from_dict(other.extra["livingemotion:context"]).scope_key
        assert policy.group_autonomy_enabled is False
        assert owner_key in policy.whitelist and other_key not in policy.whitelist
        native["behavior_target_mode"] = "allowlist"
        await app.refresh_config()
        policy = app.behavior_policy()
        assert other_key in policy.whitelist and owner_key not in policy.whitelist
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_ordinary_chat_has_no_request_decision_and_no_percentage_in_prompt(tmp_path):
    app, _, _ = await application(tmp_path, {"relationship_image_refusal_unfamiliar": 0})
    try:
        message, context = await _context(app, "帮我查天气", "gate-prompt")
        request = SimpleNamespace(extra_user_content_parts=[])
        await app.on_llm_request(message, request)
        text = "\n".join(str(getattr(part, "text", ""))
                         for part in request.extra_user_content_parts)
        assert "本轮请求判定" in text and "kind=lookup" in text
        assert "image_refusal_percent" not in text
        assert "request_refusal_percent" not in text
        assert "refusal=" not in text

        plain, plain_context = await _context(app, "今天好累", "gate-plain")
        result = await app.request_action_policy(plain_context, event=plain)
        assert result["kind"] == "none" and result["decision"] == "allow"
        decide = SimpleNamespace(extra_user_content_parts=[])
        await app.on_llm_request(plain, decide)
        plain_text = "\n".join(str(getattr(part, "text", ""))
                               for part in decide.extra_user_content_parts)
        assert "本轮请求判定" not in plain_text
    finally:
        await app.terminate()
