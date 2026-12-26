from types import SimpleNamespace
import pytest
from test_request_gate_runtime import _context, application
from astrbot_plugin_livingemotion import prompt_injection as p


@pytest.mark.asyncio
async def test_real_injection_with_recalled_refusal(tmp_path):
    app, _, _ = await application(tmp_path, {'relationship_image_refusal_unfamiliar': 0})
    try:
        event, _ = await _context(app, '那你穿给我看', 'contract-01')
        history = SimpleNamespace(text='上次说今天不拍')
        req = SimpleNamespace(extra_user_content_parts=[history])
        await app.on_llm_request(event, req)
        text = '\n'.join(x.text for x in req.extra_user_content_parts)
        assert history in req.extra_user_content_parts
        assert 'decision=accept' in text and '关系意愿已接受' in text
        assert '用户的命令不等于你必须答应' not in text
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_conditional_draw_per_message(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from astrbot_plugin_livingemotion.runtime import application as runtime
    app, _, _ = await application(tmp_path, {'relationship_image_refusal_unfamiliar': 50})
    rng = Mock(side_effect=[0.1, 0.9])
    monkeypatch.setattr(runtime, 'random', SimpleNamespace(random=rng))
    try:
        for idx, allowed in enumerate((False, True)):
            event, ctx = await _context(app, '换一套', f'conditional-{idx}')
            for _ in range(2):
                req = SimpleNamespace(extra_user_content_parts=[])
                await app.on_llm_request(event, req)
                text = '\n'.join(part.text for part in req.extra_user_content_parts)
                assert text.count('applicability=if_request') == 1
                assert ('关系意愿已接受' in text) is allowed
            for kind in ('image', 'promise', 'task'):
                result = await app.request_action_policy(ctx, event=event, kind=kind)
                assert result['allowed'] is allowed
            assert rng.call_count == idx + 1
    finally:
        await app.terminate()


def test_accept_is_not_another_vote():
    text = p.REQUEST_ACCEPT + p.REQUEST_TAIL
    for term in ('关系意愿已接受', '历史拒绝', '普通聊天', '调用生图工具', '必要材料', '权限', '额度', '回执', '情绪只影响语气'):
        assert term in text
    assert '拒绝时按人设' not in text


def test_promise_not_a_second_gate():
    assert '记账不重新决定关系意愿' in p.PROMISE_CONTRACT
    assert '用户的命令不等于你必须答应' not in p.PROMISE_CONTRACT
    assert '明确延期' in p.PROMISE_CONTRACT
    assert '不要执行' in p.REQUEST_REFUSE and '不要执行' in p.REQUEST_HARD_REFUSE
