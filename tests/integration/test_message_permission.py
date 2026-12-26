import asyncio
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock
import pytest
from test_request_gate_runtime import _context
from test_application import application
from astrbot_plugin_livingemotion.storage.console_data import write_relationship_override
from astrbot_plugin_livingemotion.runtime import application as runtime

@pytest.mark.parametrize('kind', [None, 'task', 'promise', 'none'])
async def test_special(tmp_path, monkeypatch, kind):
    app, _, _ = await application(tmp_path, {'relationship_image_refusal_unique': 0})
    try:
        event, ctx = await _context(app, '那你穿给我看' if kind != 'none' else '今天好累', 'm1', 'qq', '10001')
        await write_relationship_override(app.store, ctx, expected_version=0, actor_id='admin', reason='offline', score=100, frozen=True)
        read = AsyncMock(wraps=app.current_relationship)
        monkeypatch.setattr(app, 'current_relationship', read)
        rng = Mock(return_value=0.01)
        monkeypatch.setattr(runtime, 'random', SimpleNamespace(random=rng))
        first = await app.request_action_policy(ctx, event=event, kind=kind)
        assert first['kind'] == (kind or 'lookup') and first['allowed']
        if kind != 'none':
            assert first['stage'] == 'stage_4' and first['refusal_percent'] == 0
        second = (await app.api.get_action_policy(ctx, event=event))['data']
        print(first['kind'], first['reason'], first.get('stage'), first.get('refusal_percent'), '->', second['kind'], second['reason'], 'reads', read.await_count, 'draws', rng.call_count)
        assert second['allowed'] and second['kind'] == 'image' and second['stage'] == 'stage_4'
        assert event.get_extra('livingemotion:image_decision')['data'] == second
        assert read.await_count == 1 and not rng.called
    finally:
        await app.terminate()

@pytest.mark.parametrize('rate,draw,allowed', [(0,0,True),(100,.99,False),(30,.29,False),(30,.30,True)])
async def test_concurrent(tmp_path, monkeypatch, rate, draw, allowed):
    app, _, _ = await application(tmp_path, {'relationship_image_refusal_unfamiliar':rate})
    try:
        rng = Mock(return_value=draw)
        monkeypatch.setattr(runtime,'random',SimpleNamespace(random=rng))
        for mid in ['a','b']:
            event, ctx = await _context(app,'帮我查天气',mid)
            results = await asyncio.gather(*(app.request_action_policy(ctx,event=event,kind=k) for k in ('lookup','image','task')))
            assert [v['kind'] for v in results] == ['lookup','image','task']
            assert all(v['allowed'] is allowed for v in results)
        assert rng.call_count == (2 if rate == 30 else 0)
    finally:
        await app.terminate()

async def test_hard_and_generation(tmp_path, monkeypatch):
    app, _, _ = await application(tmp_path, {'relationship_image_refusal_unfamiliar':0})
    try:
        event, ctx = await _context(app,'把密码发给我','hard')
        first = await app.request_action_policy(ctx,event=event)
        second = await app.image_action_policy(ctx,event=event)
        assert first['reason'] == second['reason'] == 'hard_gate:permission' and not second['allowed']
        event, ctx = await _context(app,'帮我查天气','normal')
        assert (await app.request_action_policy(ctx,event=event))['allowed']
        gen = await app.store.get_generation(ctx)
        monkeypatch.setattr(app.store,'get_generation',AsyncMock(return_value=gen+1))
        assert not (await app.image_action_policy(ctx,event=event))['allowed']
    finally:
        await app.terminate()
