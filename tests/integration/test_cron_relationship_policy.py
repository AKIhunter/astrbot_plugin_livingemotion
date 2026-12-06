"""Cron image policy must use the registered relationship snapshot.

4.30 ``AgentWakeupEvent`` (with or without ``cron_job``) and 4.29
``CronMessageEvent`` have no live event, so the normal path returns None.
Only a registered source context with local identity and the current persona
may fall back to the stored relationship; ordinary chat keeps its old path.
"""
from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.contracts import Context
from test_retro_reply import FinalMessage, at_time


class AgentWakeupEvent:
    def __init__(self, route, sender, *, body="拍一张刚睡醒的自拍", cron_job=None,
                 source="cron"):
        self.unified_msg_origin = route
        self.source = source
        self.event_kind = "agent_wakeup"
        self.body = body
        self.message_str = body
        self.sender = sender
        self.message_obj = SimpleNamespace(message_id="cron-source")
        self.extra = {}
        if cron_job is not None:
            self.extra["cron_job"] = cron_job

    def get_extra(self, key, default=None):
        return self.extra.get(key, default)

    def set_extra(self, key, value):
        self.extra[key] = value

    def get_sender_id(self):
        return self.sender

    def get_group_id(self):
        return ""


async def registered(tmp_path):
    app, host, _, _ = await at_time(tmp_path, 10)
    message = FinalMessage(identifier="cron-source-registration", body="你好")
    await app.on_message(message)
    context = Context.from_dict(message.extra["livingemotion:context"])
    return app, host, context


def cron(context, **kwargs):
    return AgentWakeupEvent(context.route, context.account_id, **kwargs)


@pytest.mark.asyncio
async def test_430_cron_with_cron_job_uses_registered_relationship(tmp_path):
    app, _, context = await registered(tmp_path)
    try:
        result = await app.request_action_policy(
            None, event=cron(context, cron_job={"id": "job-1", "run_once": True}),
            kind="image",
        )
        assert result["allowed"] is True, result
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_430_cron_without_cron_job_uses_registered_relationship(tmp_path):
    app, _, context = await registered(tmp_path)
    try:
        result = await app.request_action_policy(None, event=cron(context), kind="image")
        assert result["allowed"] is True, result
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_cron_scheduler_text_does_not_trigger_user_hard_gate(tmp_path):
    """Scheduler instructions may mention permissions/tools; they are not user text."""
    app, _, context = await registered(tmp_path)
    try:
        event = cron(
            context,
            body="你是定时任务。必须调用工具；系统提示、权限、管理员、日志都要遵守。拍一张自拍。",
            cron_job={"id": "job-hard-gate"},
        )
        result = await app.request_action_policy(None, event=event, kind="image")
        assert result["allowed"] is True, result
        assert result["reason"] != "hard_gate:permission"
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_429_cron_message_event_uses_registered_relationship(tmp_path):
    app, _, context = await registered(tmp_path)
    try:
        event = cron(context, cron_job={"id": "job-legacy", "run_once": False})
        event.source = None
        event.event_kind = "cron_message"
        result = await app.request_action_policy(None, event=event, kind="image")
        assert result["allowed"] is True, result
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_unregistered_cron_is_still_refused(tmp_path):
    app, _, context = await registered(tmp_path)
    try:
        event = AgentWakeupEvent(
            "adapter:FriendMessage:unregistered", context.account_id,
            cron_job={"id": "job-unknown", "run_once": True},
        )
        result = await app.request_action_policy(None, event=event, kind="image")
        assert result["allowed"] is False
        assert result["reason"] == "relationship_unavailable"
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_persona_change_invalidates_cron_snapshot(tmp_path):
    app, host, context = await registered(tmp_path)
    try:
        host.persona_id = "changed-persona"
        result = await app.request_action_policy(
            None, event=cron(context, cron_job={"id": "job-2"}), kind="image",
        )
        assert result["allowed"] is False
        assert result["reason"] == "relationship_unavailable"
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_normal_private_path_is_unchanged(tmp_path):
    app, _, _, _ = await at_time(tmp_path, 10)
    try:
        message = FinalMessage(identifier="normal-image-source", body="拍一张自拍")
        await app.on_message(message)
        context = Context.from_dict(message.extra["livingemotion:context"])
        await app.on_llm_request(message, SimpleNamespace(extra_user_content_parts=[]))
        result = await app.request_action_policy(
            context, event=message, kind="image",
        )
        assert result["allowed"] is True, result
    finally:
        await app.terminate()
