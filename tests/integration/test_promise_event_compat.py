"""承诺生图事件在 AstrBot 4.29 与 4.30 的兼容回归。"""

import sys
from types import ModuleType, SimpleNamespace

from astrbot_plugin_livingemotion.runtime.promise_actions import ImagePromiseAction


def module(name, **attrs):
    value = ModuleType(name)
    for key, item in attrs.items():
        setattr(value, key, item)
    return value


class Session:
    platform_id = "platform-1"

    @classmethod
    def from_str(cls, route):
        assert route
        return cls()


class LegacyEvent:
    def __init__(self, *, context, session, message, extras):
        self.context, self.session, self.message = context, session, message
        self.extras = dict(extras)
        self.message_obj = SimpleNamespace(
            message_id="", sender=SimpleNamespace(user_id=""))
        self.role = "member"


class WakeupEvent:
    def __init__(self, *, context, session, platform_meta, prompt, source, source_id, role):
        self.context, self.session = context, session
        self.platform_meta, self.prompt = platform_meta, prompt
        self.source, self.source_id, self.role = source, source_id, role
        self.extras = {}
        self.message_obj = SimpleNamespace(
            message_id="", sender=SimpleNamespace(user_id=""))

    def set_extra(self, key, value):
        self.extras[key] = value

    def get_extra(self, key, default=None):
        return self.extras.get(key, default)


def action(app=None):
    platform = SimpleNamespace(meta=lambda: "resolved-meta")
    app = app or SimpleNamespace(
        host=SimpleNamespace(get_platform_inst=lambda _: platform))
    return ImagePromiseAction(SimpleNamespace(app=app))


def install_session(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "astrbot.core.platform.message_session",
        module("astrbot.core.platform.message_session", MessageSession=Session))


async def test_429_keeps_cron_message_event(le_context, monkeypatch):
    install_session(monkeypatch)
    monkeypatch.setitem(
        sys.modules, "astrbot.core.cron.events",
        module("astrbot.core.cron.events", CronMessageEvent=LegacyEvent))
    row = {"promise_id": "p1", "description": "画一张猫", "retry_count": 2}

    event = action().make_event(le_context, row)

    assert event.message == "画一张猫"
    assert event.extras["livingemotion:promise_id"] == "p1"
    assert event.message_obj.message_id == "promise:p1:2"
    assert event.message_obj.sender.user_id == le_context.account_id
    assert event.role == "member"


async def test_430_uses_agent_wakeup_event(le_context, monkeypatch):
    install_session(monkeypatch)
    monkeypatch.delitem(sys.modules, "astrbot.core.cron.events", raising=False)
    monkeypatch.setitem(
        sys.modules, "astrbot.core.platform.agent_wakeup_event",
        module("astrbot.core.platform.agent_wakeup_event",
               AgentWakeupEvent=WakeupEvent))
    monkeypatch.setitem(
        sys.modules, "astrbot.core.platform.platform_metadata",
        module("astrbot.core.platform.platform_metadata",
               PlatformMetadata=SimpleNamespace))
    row = {"promise_id": "p2", "description": "提醒画猫", "note": "画一张橘猫",
           "retry_count": 1}

    event = action().make_event(le_context, row)

    assert event.platform_meta == "resolved-meta"
    assert event.prompt == "画一张橘猫"
    assert event.source == "plugin"
    assert event.role == "member"
    assert event.extras["livingemotion:promise_id"] == "p2"
    assert event.extras["livingemotion:context"]["route"] == le_context.route
    assert event.message_obj.message_id == "promise:p2:1"
    assert event.message_obj.sender.user_id == le_context.account_id
