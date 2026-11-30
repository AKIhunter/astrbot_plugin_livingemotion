"""画像整理只允许同一 scope 一个在飞，异常和取消都必须释放。"""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.contracts import Context, SceneKind
from astrbot_plugin_livingemotion.runtime.application import Application


def make_context(scene_id="profile-chat"):
    return Context("bot-1", "persona-1", "adapter-1", "platform-1",
                   SceneKind.PRIVATE, scene_id, "human-1")


async def test_profile_refresh_is_single_flight_per_scope():
    context = make_context()
    started, gate = [], asyncio.Event()
    fake = SimpleNamespace(_profile_inflight=set())

    async def refresh(ctx):
        started.append(ctx.scope_key)
        await gate.wait()

    fake._refresh_profile = refresh
    first = asyncio.create_task(Application.maybe_refresh_profile(fake, context))
    await asyncio.sleep(0)
    second = asyncio.create_task(Application.maybe_refresh_profile(fake, context))
    await asyncio.sleep(0)

    assert started == [context.scope_key]
    gate.set()
    await asyncio.gather(first, second)
    assert fake._profile_inflight == set()


async def test_profile_refresh_allows_different_scopes():
    first_context = make_context("profile-chat-a")
    second_context = replace(first_context, scene_id="profile-chat-b")
    started, gate = [], asyncio.Event()
    fake = SimpleNamespace(_profile_inflight=set())

    async def refresh(ctx):
        started.append(ctx.scope_key)
        await gate.wait()

    fake._refresh_profile = refresh
    tasks = [asyncio.create_task(Application.maybe_refresh_profile(fake, ctx))
             for ctx in (first_context, second_context)]
    await asyncio.sleep(0)
    assert sorted(started) == sorted([first_context.scope_key, second_context.scope_key])
    gate.set()
    await asyncio.gather(*tasks)
    assert fake._profile_inflight == set()


async def test_profile_refresh_releases_after_error_and_cancel():
    context = make_context()
    fake = SimpleNamespace(_profile_inflight=set())

    async def fail(_ctx):
        raise RuntimeError("synthetic profile failure")

    fake._refresh_profile = fail
    with pytest.raises(RuntimeError):
        await Application.maybe_refresh_profile(fake, context)
    assert fake._profile_inflight == set()

    hang = asyncio.Event()

    async def block(_ctx):
        await hang.wait()

    fake._refresh_profile = block
    task = asyncio.create_task(Application.maybe_refresh_profile(fake, context))
    await asyncio.sleep(0)
    assert context.scope_key in fake._profile_inflight
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake._profile_inflight == set()
