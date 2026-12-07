"""AstrBot 4.30 cron 唤醒不得进入普通采集，但图片与承诺路径仍可用。"""

from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.contracts import Context
from astrbot_plugin_livingemotion.cron_compat import is_cron_wakeup
from test_application import Message, application


class AgentWakeupEvent(Message):
    def __init__(self, identifier="cron-1", body="每日自拍", source="cron",
                 source_id="job-1", **kwargs):
        super().__init__(identifier=identifier, body=body, **kwargs)
        self.source, self.source_id = source, source_id
        self.message_str = body


def test_is_cron_wakeup_recognizes_both_host_versions():
    legacy = Message("legacy", "提醒")
    legacy.set_extra("cron_job", {"id": "job-legacy", "run_once": False})

    assert is_cron_wakeup(legacy)
    assert is_cron_wakeup(AgentWakeupEvent())
    assert not is_cron_wakeup(Message("normal", "普通聊天"))
    assert not is_cron_wakeup(AgentWakeupEvent(source="plugin"))
    # 4.29 的承诺事件同样使用 cron 平台名，但没有 cron_job extra。
    promise = Message("promise", "画一张猫")
    promise.platform_meta = SimpleNamespace(id="adapter", name="cron")
    assert not is_cron_wakeup(promise)


@pytest.mark.asyncio
async def test_430_cron_wakeup_skips_ordinary_collection(tmp_path):
    app, _, _ = await application(tmp_path)
    try:
        event = AgentWakeupEvent()
        await app.on_message(event)
        assert "livingemotion:context" not in event.extra
        assert "livingemotion:ingest" not in event.extra
        assert not app._live_contexts

        normal = Message("normal", "普通聊天")
        await app.on_message(normal)
        assert normal.extra["livingemotion:ingest"] == "accepted"
        assert app._live_contexts
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_429_cron_extra_also_skips_ordinary_collection(tmp_path):
    app, _, _ = await application(tmp_path)
    try:
        event = AgentWakeupEvent()
        event.source = ""
        event.extra["cron_job"] = {"id": "legacy-job", "run_once": False}
        await app.on_message(event)
        assert "livingemotion:context" not in event.extra
        assert "livingemotion:ingest" not in event.extra
        assert not app._live_contexts
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_430_cron_wakeup_keeps_image_and_promise_paths_usable(tmp_path):
    app, _, _ = await application(tmp_path)
    try:
        seed = Message("seed", "你好")
        await app.on_message(seed)
        scope = Context.from_dict(seed.extra["livingemotion:context"])
        app.promise_actions_active = lambda: True

        event = AgentWakeupEvent(identifier="cron-image", body="画一张自拍")
        resolved = await app.api._image_scope(None, event)
        assert resolved.route == event.unified_msg_origin
        assert event.extra["livingemotion:context"]["route"] == event.unified_msg_origin

        receipt = await app.api.resume_image_followup(
            scope, event=event, promise_id="promise-1", prompt="画一只猫")
        assert receipt["reason_code"] == "user_adjustment_required"

        event.set_extra("_livinghello_image_binding", {
            "promise_id": "promise-1", "request_id": "request-1",
            "prompt": "窗边的猫", "use_reference": False,
        })
        bound = await app.api.bind_image_promise(scope, event=event)
        assert bound["reason_code"] == "invalid_image_binding"

        # LE 自己构造的 4.29 承诺事件仍按 promise_id 走 delivery 校验。
        promise = Message("promise", "画一张猫")
        promise.platform_meta = SimpleNamespace(id="adapter", name="cron")
        promise.set_extra("livingemotion:promise_id", "promise-1")
        promise_scope = await app.api._image_scope(None, promise)
        assert promise_scope.route == promise.unified_msg_origin
    finally:
        await app.terminate()
