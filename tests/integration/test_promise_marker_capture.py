"""Promise marker extraction must happen before peer punctuation cleanup.

The marker is removed from the visible chain early, kept on the event, and
only persisted after the host confirms every required part was sent.
"""
from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.contracts import Context
from test_retro_reply import FinalMessage, at_time


async def prepared(tmp_path):
    app, _, _, _ = await at_time(tmp_path, 10)
    message = FinalMessage(identifier="promise-capture")
    await app.on_message(message)
    request = SimpleNamespace(extra_user_content_parts=[])
    await app.on_llm_request(message, request)
    await app.admit_llm_request(message, request)
    return app, message


async def promise_count(app):
    return await app.store._run(
        lambda db: db.execute("SELECT COUNT(*) FROM promises").fetchone()[0])


@pytest.mark.asyncio
async def test_single_marker_is_removed_and_stored(tmp_path):
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [
            SimpleNamespace(text="好 <!--promise:1分钟:拍一张刚睡醒的自拍-->"),
        ]
        await app.capture_promise_marks(message)
        assert "promise" not in "".join(part.text for part in message.result.chain)
        assert message.get_extra("livingemotion:promise_created") == [
            ("1分钟", "拍一张刚睡醒的自拍"),
        ]
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_multiple_markers_across_components_are_removed(tmp_path):
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [
            SimpleNamespace(text="先说一句 <!--promise:1分钟:提醒我喝水"),
            SimpleNamespace(text="--> 再说一句 <!--promise:2分钟:提醒我收衣服-->"),
        ]
        await app.capture_promise_marks(message)
        visible = "".join(part.text for part in message.result.chain)
        assert "promise" not in visible
        assert visible.strip() == "先说一句  再说一句"
        assert message.get_extra("livingemotion:promise_created") == [
            ("1分钟", "提醒我喝水"), ("2分钟", "提醒我收衣服"),
        ]
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_multiple_markers_create_multiple_promises(tmp_path):
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [
            SimpleNamespace(text="甲 <!--promise:1分钟:提醒我喝水-->"),
            SimpleNamespace(text="乙 <!--promise:2分钟:提醒我收衣服-->"),
        ]
        await app.capture_promise_marks(message)
        message.set_extra("livingemotion:promise_send", {
            "success": {id(part) for part in message.result.chain}, "failed": False,
        })
        await app.on_reply_sent(message)
        assert await promise_count(app) == 2
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_no_marker_is_noop(tmp_path):
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [SimpleNamespace(text="普通回复")]
        await app.capture_promise_marks(message)
        assert message.result.chain[0].text == "普通回复"
        assert message.get_extra("livingemotion:promise_created") is None
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_failed_send_does_not_create_promise(tmp_path):
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [
            SimpleNamespace(text="好 <!--promise:1分钟:提醒我喝水-->"),
        ]
        message.send = lambda *_args, **_kwargs: None
        await app.capture_promise_marks(message)
        message.set_extra("livingemotion:promise_send", {"success": set(), "failed": True})
        await app.on_reply_sent(message)
        assert await promise_count(app) == 0
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_success_is_created_once_even_if_hook_repeats(tmp_path):
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [
            SimpleNamespace(text="好 <!--promise:1分钟:提醒我喝水-->"),
        ]

        async def send(_message, *_args, **_kwargs):
            return True

        message.send = send
        await app.capture_promise_marks(message)
        part = message.result.chain[0]
        message.set_extra("livingemotion:promise_send", {
            "success": {id(part)}, "failed": False,
        })
        await app.on_reply_sent(message)
        await app.on_reply_sent(message)
        assert await promise_count(app) == 1
        assert message.get_extra("livingemotion:promise_created") is None
        assert message.get_extra("livingemotion:promise_cancels") is None
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_punctuation_cleanup_would_not_see_marker(tmp_path):
    """Capture must remove the marker before any later visible-text cleanup."""
    app, message = await prepared(tmp_path)
    try:
        message.result.chain = [
            SimpleNamespace(text="好 <!--promise:1分钟:提醒我喝水-->"),
        ]
        await app.capture_promise_marks(message)
        visible = "".join(part.text for part in message.result.chain)
        # Simulate the peer's punctuation cleanup: the marker is already gone.
        assert "<" not in visible and "-->" not in visible and "promise" not in visible
        assert message.get_extra("livingemotion:promise_created")
    finally:
        await app.terminate()
