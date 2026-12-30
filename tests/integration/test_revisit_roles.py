import pytest

from astrbot_plugin_livingemotion.runtime.revisit_roles import (
    direct_delivery, finish_question, revisited, role_labels,
)


@pytest.mark.parametrize("source,actor,to,clause", [
    ("想看你穿那件外套给我看", "助手", "用户", "我穿那件外套给你看"),
    ("我穿那件外套给你看", "用户", "助手", "你穿那件外套给我看"),
    ("你把周末要带的东西整理成清单发给我吧。", "助手", "用户", "我把周末要带的东西整理成清单发给你"),
    ("我把周末要带的东西整理成清单发给你吧。", "用户", "助手", "你把周末要带的东西整理成清单发给我"),
    ("请你录一段给我听", "助手", "用户", "我录一段给你听"),
    ("我寄明信片给你", "用户", "助手", "你寄明信片给我"),
])
def test_explicit_direct_turn(source, actor, to, clause):
    item = direct_delivery(source)
    assert (item["动作发起者"], item["结果给谁"], item["助手视角"]) == (actor, to, clause)
    assert finish_question(item, "你喜欢什么风格？") == clause + "的话，你喜欢什么风格？"


@pytest.mark.parametrize("text", [
    "朋友说我穿那件外套给你看", "我爸寄明信片给你", "你们穿这个给我看", "我不穿给你看",
    "你穿了给我看", "我说：“你寄给我”", "你让别人寄给我", "你穿给我看吗？",
    "你想让我穿给你看", "中午去吃拉面", "我问他能不能拍给你",
])
def test_no_role_guess(text):
    assert direct_delivery(text) is None


def test_scope_and_topic():
    m = {"text":"想看你穿那件外套给我看"}
    assert not role_labels([m])
    roles, = role_labels([{**m, "说话方向":"用户对助手说"}])
    assert revisited(roles,[{"role":"human","text":"衣服还是按之前说的来吧。"}])
    for text in ("清单还是按之前说的来吧。","还是按之前说的来吧。","衣服按之前说的来？算了"):
        assert not revisited(roles,[{"role":"human","text":text}])
    assert not revisited(roles,[{"role":"human","text":"中午去吃拉面"}])


@pytest.mark.parametrize("draft", [
    "WAIT", "", "你穿这件给我看看。", "拍好了没有？", "已经发给你了！",
    "我弄好了，你喜欢吗？", "你弄好了吗？", "我来穿吗？", "你喜欢什么？你穿给我看。",
])
def test_unsafe_extension_not_sent(draft):
    assert finish_question(direct_delivery("想看你穿那件外套给我看"),draft) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("same_topic,draft,expected", [
    (True,"你穿给我看看？",None),
    (True,"你喜欢什么风格？","我穿那件外套给你看的话，你喜欢什么风格？"),
    (False,"我刚去食堂，吃什么呢？",None),
    (False,"哪个档口好吃呀？","哪个档口好吃呀？"),
])
async def test_sender_only_receives_grounded_message(tmp_path, same_topic, draft, expected):
    import json
    from test_application import Message
    from test_proactive_runtime import proactive_app
    from astrbot_plugin_livingemotion.ports.memory import RecallResult

    app, host, settings, context, binding, clock = await proactive_app(tmp_path)
    try:
        settings.update(allow_sleep=False)
        await app.refresh_config()
        await app.on_message(Message("source", "想看你穿那件外套给我看"))
        clock[0] += 3600
        await app.on_message(Message("current", "衣服还是按之前说的来吧。" if same_topic else "中午去吃拉面"))
        async def materials(req):
            local = await app.local_behavior_materials(req)
            return RecallResult(tuple(m for m in local if m.text == "想看你穿那件外套给我看"))
        app.behavior.materials = materials
        async def gen(system, body, *_):
            p = json.loads(body)
            if same_topic:
                assert p["原话与方向"]["动作发起者"] == "助手"
            else:
                assert "想看你穿" not in body and "拉面" in body
            return draft
        binding.generate = gen
        await app.behavior.execute(context,intent_id="revision",purpose="proactive:memory_followup",manual=True)
        record = await app.store.get_intent(context,"revision")
        assert host.sends == int(expected is not None)
        if expected:
            assert record["value"]["content"] == expected
        else:
            assert record["status"] == "cancelled"
    finally:
        await app.terminate()
