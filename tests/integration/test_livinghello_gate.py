"""主动行为发送前查 LivingHello 静态名单：群聊与私聊都生效，拒绝即不发。"""
from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.contracts import Context
from test_application import Message, application

LH_NAMES = ("astrbot_plugin_at_guard", "astrbot_plugin_LivingHello",
            "astrbot_plugin_livinghello", "livinghello")


class FakeLH:
    def __init__(self, allowed=False, reason="blacklist"):
        self.allowed, self.reason, self.calls = allowed, reason, []

    def allow_proactive_reply(self, **kwargs):
        self.calls.append(kwargs)
        return {"read_allowed": self.allowed or self.reason != "blacklist",
                "reply_allowed": self.allowed,
                "reason": "allowed" if self.allowed else self.reason}


async def gate_app(tmp_path, *, group="", allowed=False):
    app, host, native = await application(tmp_path, {
        "timezone": "UTC", "dnd_start": "00:00", "dnd_end": "00:01",
        "allow_sleep": False,
        "autonomy_enabled": True, "group_autonomy_enabled": True,
        "behavior_target_mode": "allowlist",
        "autonomy_qq_ids": "20002", "autonomy_qq_group_ids": "10001",
    })
    fake = FakeLH(allowed=allowed, reason="blacklist" if not allowed else "allowed")
    original = host.get_registered_star

    class Meta:
        activated = True
        star_cls = SimpleNamespace(allow_proactive_reply=fake.allow_proactive_reply)

    host.get_registered_star = lambda name: Meta() if name in LH_NAMES else original(name)
    message = Message("gate-1", "你好", group=group, account="20002")
    await app.on_message(message)
    assert message.extra["livingemotion:ingest"] == "accepted"
    context = Context.from_dict(message.extra["livingemotion:context"])
    return app, host, fake, context


@pytest.mark.asyncio
async def test_group_proactive_and_manual_send_are_denied_by_lh_list(tmp_path):
    app, host, fake, context = await gate_app(tmp_path, group="10001")
    try:
        gate = app.behavior_gate(context)
        assert gate["reply_allowed"] is False
        assert fake.calls[-1]["session_kind"] == "group"
        assert fake.calls[-1]["group_id"] == "10001"
        assert fake.calls[-1]["sender_id"] == "20002"
        result = await app.behavior.execute(context, intent_id="gate-manual", manual=True)
        assert result.status == "rejected"
        assert "livinghello_denied" in result.reason_codes
        assert host.sends == 0
        random_like = await app.behavior.execute(context, intent_id="gate-random")
        assert random_like.status == "rejected"
        assert "livinghello_denied" in random_like.reason_codes
        assert host.sends == 0
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_private_proactive_also_checks_lh_list(tmp_path):
    app, host, fake, context = await gate_app(tmp_path)
    try:
        gate = app.behavior_gate(context)
        assert gate["reply_allowed"] is False
        assert fake.calls[-1]["session_kind"] == "private"
        assert fake.calls[-1]["group_id"] == ""
        result = await app.behavior.execute(context, intent_id="gate-private", manual=True)
        assert result.status == "rejected"
        assert "livinghello_denied" in result.reason_codes
        assert host.sends == 0
    finally:
        await app.terminate()
