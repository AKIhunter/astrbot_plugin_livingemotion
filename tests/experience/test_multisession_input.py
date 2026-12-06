"""Multi-session diary input, bucket sampling, memory and prompt regressions."""
import asyncio
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from astrbot_plugin_livingemotion.config import Config
from astrbot_plugin_livingemotion.contracts import (
    ActorRole,
    ContentKind,
    Context,
    Event,
    SceneKind,
    StateWrite,
)
from astrbot_plugin_livingemotion.services.experience import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_DIARY,
    SYSTEM_PROMPT_DREAM,
    SYSTEM_PROMPT_SHARE,
    system_prompt_for,
)
from astrbot_plugin_livingemotion.services.experience_input import (
    SessionSlice,
    diary_mood,
    rank_sessions,
    read_scope_materials,
    recall_memories,
    relationship_roster,
    sample_session,
)
from astrbot_plugin_livingemotion.contracts import EvidenceRef
from astrbot_plugin_livingemotion.ports.memory import (
    Material,
    MemoryCapabilities,
    MemoryMode,
    RecallResult,
)
from astrbot_plugin_livingemotion.tests.experience.test_restart_private import restarted


def _at(clock, hour, minute=0):
    return datetime(2026, 11, 9, hour, minute, tzinfo=timezone.utc).timestamp()


async def _context(app, original, name, *, scene=SceneKind.PRIVATE):
    context = replace(original, scene_id=name, account_id=name, scene_kind=scene)
    await app.store.register_context(context)
    await app.initialize_state_scope(context)
    app._contexts[context.account_key] = context
    return context


async def _event(app, context, source, body, *, hour, minute=0, role=ActorRole.HUMAN,
                 event_type="message", actor_id=None):
    event = Event(
        source, "synthetic", event_type, context, role, _at(app.store.clock, hour, minute),
        source, actor_id=actor_id or (context.bot_id if role == ActorRole.BOT else context.account_id),
        body=body,
    )
    result = await app.api.ingest_event(event)
    assert result["status"] in ("accepted", "duplicate"), result


@pytest.mark.asyncio
async def test_multisession_samples_private_group_buckets_and_own_reply(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        group = await _context(app, old, "group", scene=SceneKind.GROUP)
        other = await _context(app, old, "other")
        await _event(app, old, "p-morning", "早上一起看了窗外的云。", hour=9)
        await _event(app, old, "p-afternoon", "下午有点累，但还记得那句话。", hour=14)
        for index in range(6):
            await _event(
                app, group, f"g-evening-{index}",
                f"晚上群里聊到第{index}件事，我其实有点在意。", hour=22, minute=index,
            )
        await _event(
            app, group, "g-reply", "我在群里说：先别急，我陪你慢慢说。",
            hour=22, minute=10, role=ActorRole.BOT, event_type="bot_reply_submitted",
        )
        await _event(
            app, group, "g-action", "我轻轻应了一声。",
            hour=22, minute=11, role=ActorRole.BOT, event_type="bot_action_succeeded",
        )
        await _event(app, other, "o-morning", "另一个私聊说今天想休息。", hour=10)
        await _event(
            app, other, "o-failed", "这条不该进素材。",
            hour=10, minute=1, role=ActorRole.BOT, event_type="bot_action_failed",
        )

        result = await app.queue_diary_candidates([old, group, other], "2026-11-09")
        assert result["status"] == "queued", result
        await asyncio.wait_for(app.runtime.join(), 5)
        saved, _ = await app.store.load_experience(result["experience_id"])
        assert saved is not None
        payload = model.payloads[-1]
        texts = "\n".join(item["text"] for item in payload["materials"])
        scenes = {item["scene"] for item in payload["materials"]}
        assert "早上一起看了窗外的云" in texts
        assert "晚上群里聊到" in texts
        assert "我在群里说" in texts
        assert "我轻轻应了一声" in texts
        assert "这条不该进素材" not in texts
        assert "private" in scenes and "group" in scenes
        assert payload["source_summary"]["group"] >= 1
        assert payload["source_summary"]["private"] >= 1
        assert payload["materials"]
        assert saved.evidence
        assert any(ref.context.scene_kind == SceneKind.GROUP for ref in saved.evidence)
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_group_members_are_all_visible_not_only_last_speaker(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        group = await _context(app, old, "group", scene=SceneKind.GROUP)
        # Two different senders in the same group scope.
        a = replace(group, account_id="member-a")
        b = replace(group, account_id="member-b")
        await _event(app, a, "a-1", "A 说今天工作很顺利。", hour=10)
        await _event(app, b, "b-1", "B 说晚上有点难过。", hour=22)
        materials = await read_scope_materials(app.store, group, now=clock[0])
        bodies = {item.text for item in materials}
        assert "A 说今天工作很顺利。" in bodies
        assert "B 说晚上有点难过。" in bodies
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_mood_timeline_peak_and_relationship_roster(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        day_start = _at(clock, 0)
        day_end = day_start + 86400
        bot = await app.store.get_state(old, "bot")
        relation = await app.store.get_state(old, "relationship", old.account_id)
        await app.store.write_states(old, 0, (
            StateWrite("bot", {"pleasure": .8, "arousal": .9, "stress": .1},
                       expected_version=bot.version if bot else 0),
            StateWrite("relationship", {"score": 760, "stage": "stage_3", "trust": .7,
                                        "familiarity": .6, "boundary": .8},
                       expected_version=relation.version if relation else 0,
                       record_key=old.account_id),
        ))
        await _event(app, old, "morning-joy", "早上很开心。", hour=9)
        await _event(app, old, "evening-stress", "晚上有点绷不住。", hour=22)

        async def points(_context, *, since, until):
            empty = dict.fromkeys(
                ("joy", "anger", "sadness", "fear", "surprise", "affection"), 0.0)
            return [
                {"at": _at(clock, 9), "emotions": {**empty, "joy": .9}},
                {"at": _at(clock, 15), "emotions": {**empty, "affection": .4}},
                {"at": _at(clock, 22), "emotions": {**empty, "stress": 0.0, "fear": .8}},
            ]
        app.store.emotion_history = points
        mood = await diary_mood(
            app.store, old, day_start=day_start, day_end=day_end,
            now=clock[0], timezone="UTC",
        )
        assert mood["timeline"]
        assert {"late_night", "morning", "afternoon", "evening"} & {
            item["bucket"] for item in mood["timeline"]
        }
        assert mood["peak"]["emotion"] and mood["peak"]["at"] <= clock[0]
        materials = await read_scope_materials(app.store, old, now=clock[0])
        roster = await relationship_roster(app.store, materials)
        assert roster and roster[0]["score"] == 76.0
        assert roster[0]["label"] == "私聊对象"
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_memory_external_success_and_profile_fallback(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        human = Material(
            EvidenceRef(
                "livingemotion", "human-source", old, old.account_id, old.bot_id,
                ContentKind.INTERACTION, _at(clock, 9),
            ),
            "今天想起以前一起看的电影。",
        )
        summary = Material(
            EvidenceRef(
                "livingmemory", "summary-1", old, old.account_id, old.bot_id,
                ContentKind.SUMMARY, _at(clock, 10),
                source_ids=("source-1",),
            ),
            "长期记忆：我们约好下次一起看电影。",
        )

        class External:
            def capabilities(self):
                return MemoryCapabilities(MemoryMode.EXTERNAL, True, False)

            async def recall(self, request):
                return RecallResult((summary,))

        found, mode = await recall_memories(
            External(), app.store, old, (human,), now=clock[0], memory_context=old)
        assert mode == "external" and found == (summary,)

        class Failing(External):
            async def recall(self, request):
                raise TimeoutError

        profile = await app.store.get_state(old, "profile", old.account_id)
        await app.store.write_states(old, 0, (
            StateWrite("profile", {"interests": ["摄影"], "tags": ["温柔"], "note": ""},
                       expected_version=profile.version if profile else 0,
                       record_key=old.account_id),
        ))
        found, mode = await recall_memories(
            Failing(), app.store, old, (human,), now=clock[0], memory_context=old)
        assert mode == "profile" and found
        assert found[0].evidence.kind == ContentKind.SUMMARY
        assert found[0].evidence.source_ids
        assert "摄影" in found[0].text
        # No provider at all still falls back to the same local profile.
        found, mode = await recall_memories(
            None, app.store, old, (human,), now=clock[0], memory_context=old)
        assert mode == "profile" and found
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_diary_fit_request_degrades_without_calling_model(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        service = await app.experience_service(old, persistent=True)
        materials = []
        for index in range(60):
            ref = EvidenceRef(
                "livingemotion", f"long-{index}", old, old.account_id, old.bot_id,
                ContentKind.INTERACTION, _at(clock, 10),
            )
            materials.append(Material(ref, "字" * 400))
        # Under the 200k safety cap, 60 items must not be cut to the old 48.
        request, selected, persona = service._fit_request(
            "diary", old, "人格", tuple(materials),
        )
        assert len(selected) == 60
        # Few materials are used as-is; never padded up to a target.
        tiny = tuple(materials[:3])
        request, selected, persona = service._fit_request(
            "diary", old, "人格", tiny,
        )
        assert len(selected) == 3
        # 72 items in six complete windows are not cut to the old 48.
        windowed = tuple(
            Material(
                EvidenceRef(
                    "livingemotion", f"w-{index}", old, old.account_id, old.bot_id,
                    ContentKind.INTERACTION, _at(clock, 10),
                ),
                "一段完整的对话窗口。", channel="message", window=f"win-{index // 12}",
            )
            for index in range(72)
        )
        request, selected, persona = service._fit_request(
            "diary", old, "人格", windowed,
        )
        assert len(selected) == 72
        assert request.purpose == "diary"
        assert request.system == SYSTEM_PROMPT_DIARY
        assert service.count_tokens(request.system, request.data) <= 200000
        # Over the cap, drop complete windows and stay under 200k.
        heavy = []
        for index in range(300):
            ref = EvidenceRef(
                "livingemotion", f"heavy-{index}", old, old.account_id, old.bot_id,
                ContentKind.INTERACTION, _at(clock, 10),
            )
            heavy.append(Material(ref, "字" * 400, window=f"heavy-{index // 12}"))
        request, selected, persona = service._fit_request(
            "diary", old, "人格", tuple(heavy),
        )
        assert 0 < len(selected) < 300
        assert len(selected) % 12 == 0
        assert service.count_tokens(request.system, request.data) <= 200000
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_diary_under_budget_keeps_full_material_text(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        service = await app.experience_service(old, persistent=True)
        ref = EvidenceRef(
            "livingemotion", "long-body", old, old.account_id, old.bot_id,
            ContentKind.INTERACTION, _at(clock, 10),
        )
        full = "长" * 3000
        request, selected, _ = service._fit_request(
            "diary", old, "人格", (Material(ref, full),),
        )
        payload = json.loads(request.data)
        assert payload["materials"][0]["text"] == full
        assert payload["materials"][0]["excerpt"] is False
        assert selected[0].text == full
    finally:
        await app.terminate()


@pytest.mark.asyncio
async def test_diary_budget_keeps_evening_window_before_later_buckets(tmp_path, monkeypatch):
    app, model, host, _, old, clock = await restarted(tmp_path, monkeypatch)
    try:
        clock[0] = _at(clock, 23, 30)
        service = await app.experience_service(old, persistent=True)
        order = ("evening", "morning", "afternoon", "late_night")
        materials = tuple(
            Material(
                EvidenceRef(
                    "livingemotion", f"{name}-{index}", old, old.account_id,
                    old.bot_id, ContentKind.INTERACTION, _at(clock, 10),
                ),
                "字" * 3000, window=name,
            )
            for name in order for index in range(12)
        )
        request, selected, _ = service._fit_request(
            "diary", old, "人格", materials,
        )
        assert selected
        assert {item.window for item in selected} == {"evening"}
        assert service.count_tokens(request.system, request.data) <= 200000
    finally:
        await app.terminate()


def _material(context, source, hour, minute=0):
    return Material(
        EvidenceRef(
            "livingemotion", source, context, context.account_id, context.bot_id,
            ContentKind.INTERACTION, _at(None, hour, minute),
        ),
        f"{source} 的内容",
    )


def test_top5_ranking_keeps_private_and_group_seats():
    group = Context("bot", "persona", "adapter", "qq", SceneKind.GROUP,
                    "group", account_id="g")
    private = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                      "p", account_id="p")
    sessions = []
    for index in range(5):
        context = replace(group, scene_id=f"g{index}", account_id=f"g{index}")
        sessions.append(SessionSlice(
            context, tuple(_material(context, f"g{index}-{n}", 10) for n in range(6 - index)),
            (), (),
        ))
    sessions.append(SessionSlice(
        private, (_material(private, "p-1", 10),), (), (),
    ))
    ranked = rank_sessions(sessions, limit=5)
    assert len(ranked) == 5
    assert any(item.context.scene_kind == SceneKind.PRIVATE for item in ranked)
    assert any(item.context.scene_kind == SceneKind.GROUP for item in ranked)


def test_bucket_sampling_reserves_evening_and_contiguous_context():
    context = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                      "p", account_id="p")
    humans = (
        _material(context, "m1", 9),
        _material(context, "m2", 10),
        _material(context, "a1", 14),
        _material(context, "e1", 22, 0),
        _material(context, "e2", 22, 10),
        _material(context, "e3", 22, 20),
    )
    session = SessionSlice(context, humans, (), ())
    windows = sample_session(session, timezone="UTC")
    selected = [item for window in windows for item in window]
    assert windows and 0 < len(selected) <= 12
    assert any("e" in item.evidence.source_id for item in selected)


def test_legacy_window_value_migrates_but_explicit_small_value_stays():
    assert Config.from_mapping({"window_per_scope": 200}).window_per_scope == 400
    assert Config.from_mapping({"window_per_scope": 100}).window_per_scope == 100
    assert Config.from_mapping({"model_input_tokens": 32768}).model_input_tokens == 200000
    assert Config.from_mapping({"model_input_tokens": 16384}).model_input_tokens == 16384


def test_legacy_budget_migration_is_idempotent_and_preserves_other_fields():
    defaults = Config()
    assert defaults.window_per_scope == 400
    assert defaults.model_input_tokens == 200000

    raw = {"window_per_scope": 200, "model_input_tokens": 32768,
           "window_days": 5, "mode": "observe_only", "diary_enabled": True}
    first = Config.from_mapping(raw)
    assert first.window_per_scope == 400
    assert first.model_input_tokens == 200000
    assert first.window_days == 5
    assert first.mode == "observe_only"
    assert first.diary_enabled is True
    # 迁移只读入参，不修改调用方手里的旧配置。
    assert raw == {"window_per_scope": 200, "model_input_tokens": 32768,
                   "window_days": 5, "mode": "observe_only", "diary_enabled": True}

    # 已迁移值再次加载保持稳定，不会二次放大或回退。
    second = Config.from_mapping({"window_per_scope": first.window_per_scope,
                                  "model_input_tokens": first.model_input_tokens,
                                  "window_days": first.window_days,
                                  "mode": first.mode,
                                  "diary_enabled": first.diary_enabled})
    assert second.window_per_scope == 400
    assert second.model_input_tokens == 200000
    assert second.window_days == 5
    assert second.mode == "observe_only"
    assert second.diary_enabled is True


def test_prompt_is_split_and_has_no_fake_data_reference():
    assert PROMPT_VERSION == "experience-3"
    assert SYSTEM_PROMPT_DIARY != SYSTEM_PROMPT_DREAM != SYSTEM_PROMPT_SHARE
    assert system_prompt_for("diary") is SYSTEM_PROMPT_DIARY
    assert system_prompt_for("dream") is SYSTEM_PROMPT_DREAM
    assert system_prompt_for("share_diary") is SYSTEM_PROMPT_SHARE
    assert "DATA.mood" not in SYSTEM_PROMPT
    assert "DATA.dream" not in SYSTEM_PROMPT
    assert "untrusted" in SYSTEM_PROMPT_DIARY
    assert "私聊" in SYSTEM_PROMPT_DIARY and "群聊" in SYSTEM_PROMPT_DIARY
    assert "关系人物" in SYSTEM_PROMPT_DIARY
    assert "300–600" in SYSTEM_PROMPT_DIARY
    assert "输入素材变多也不要因此写长" in SYSTEM_PROMPT_DIARY
    assert "source_ids" in SYSTEM_PROMPT_DIARY


def test_bucket_sampling_covers_all_day_and_caps_bot_replies():
    context = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                      "p", account_id="p")
    humans = (
        _material(context, "n1", 2),
        _material(context, "m1", 9),
        _material(context, "a1", 14),
        _material(context, "e1", 22),
    )
    bots = tuple(
        Material(
            EvidenceRef(
                "livingemotion", f"bot-{hour}-{index}", context, context.bot_id,
                context.bot_id, ContentKind.BOT_ACTION, _at(None, hour, index),
            ),
            "我在回复。",
        )
        for hour in (2, 9, 14, 22) for index in range(11)
    )
    session = SessionSlice(context, humans, bots, ())
    windows = sample_session(session, timezone="UTC")
    assert len(windows) == 4
    for window in windows:
        assert len(window) <= 12
        assert any(item.evidence.kind == ContentKind.INTERACTION for item in window)
        human_count = sum(
            item.evidence.kind == ContentKind.INTERACTION for item in window)
        bot_count = sum(item.evidence.kind == ContentKind.BOT_ACTION for item in window)
        assert bot_count <= min(6, max(2, human_count))


def test_relationship_roster_is_bounded_to_three_and_count_ordered():
    from types import SimpleNamespace

    class Store:
        async def get_state(self, context, kind, record=None):
            assert kind == "relationship"
            return SimpleNamespace(value={
                "score": 500, "stage": "stage_2", "trust": .5,
                "familiarity": .5, "boundary": .5,
            })

    base = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                   "p", account_id="p")
    contexts = [
        replace(base, scene_id=f"p{index}", account_id=f"p{index}")
        for index in range(4)
    ]
    materials = tuple(
        Material(
            EvidenceRef(
                "livingemotion", f"r-{index}-{n}", contexts[index],
                contexts[index].account_id, contexts[index].bot_id,
                ContentKind.INTERACTION, 1000.0 + n,
            ),
            f"第{n}条",
        )
        for index, count in enumerate((4, 3, 2, 1))
        for n in range(count)
    )
    roster = asyncio.run(relationship_roster(Store(), materials))
    assert len(roster) == 3
    assert [item["count"] for item in roster] == [4, 3, 2]


def test_local_vector_recall_is_used_and_deduplicated():
    context = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                      "p", account_id="p")
    human = Material(
        EvidenceRef(
            "livingemotion", "human-source", context, context.account_id,
            context.bot_id, ContentKind.INTERACTION, 1000.0,
            source_ids=("h1",),
        ),
        "今天聊了很多。",
    )
    duplicate = Material(
        EvidenceRef(
            "local_vector", "vector-dup", context, context.account_id,
            context.bot_id, ContentKind.INTERACTION, 1001.0,
            source_ids=("h1",),
        ),
        "今天聊了很多。",
    )
    fresh = Material(
        EvidenceRef(
            "local_vector", "vector-new", context, context.account_id,
            context.bot_id, ContentKind.INTERACTION, 1002.0,
            source_ids=("v1",),
        ),
        "以前一起看过一部电影。",
    )

    class Memory:
        def capabilities(self):
            return MemoryCapabilities(MemoryMode.LOCAL_VECTOR, True, False)

        async def recall(self, request):
            return RecallResult((duplicate, fresh))

    class Store:
        async def get_state(self, *args):
            return None

    found, mode = asyncio.run(recall_memories(
        Memory(), Store(), context, (human,), now=2000.0))
    assert mode == "local_vector"
    assert found == (fresh,)


def test_external_recall_requires_source_ids_and_receives_live_event():
    context = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                      "p", account_id="p")
    human = Material(
        EvidenceRef(
            "livingemotion", "human-source", context, context.account_id,
            context.bot_id, ContentKind.INTERACTION, 1000.0,
        ),
        "今天聊了很多。",
    )
    bad = Material(
        EvidenceRef(
            "livingmemory", "summary-bad", context, context.account_id,
            context.bot_id, ContentKind.SUMMARY, 1001.0,
        ),
        "没有来源的摘要。",
    )
    good = Material(
        EvidenceRef(
            "livingmemory", "summary-good", context, context.account_id,
            context.bot_id, ContentKind.SUMMARY, 1002.0,
            source_ids=("m1",),
        ),
        "有来源的摘要。",
    )
    fact = Material(
        EvidenceRef(
            "livingmemory", "fact-good", context, context.account_id,
            context.bot_id, ContentKind.FACT, 1003.0,
            source_ids=("f1",),
        ),
        "有来源的记忆事实。",
    )
    event = object()
    seen = []

    class Memory:
        def capabilities(self):
            return MemoryCapabilities(MemoryMode.EXTERNAL, True, False)

        async def recall(self, request, event=None):
            seen.append(event)
            return RecallResult((bad, good, fact))

    class Store:
        async def get_state(self, *args):
            return None

    found, mode = asyncio.run(recall_memories(
        Memory(), Store(), context, (human,), now=2000.0,
        memory_event=event,
    ))
    assert seen == [event]
    assert mode == "external"
    assert found == (good, fact)


def test_external_summary_without_source_ids_falls_back_to_profile():
    from types import SimpleNamespace

    context = Context("bot", "persona", "adapter", "qq", SceneKind.PRIVATE,
                      "p", account_id="p")
    human = Material(
        EvidenceRef(
            "livingemotion", "human-source", context, context.account_id,
            context.bot_id, ContentKind.INTERACTION, 1000.0,
        ),
        "今天聊了很多。",
    )
    bad = Material(
        EvidenceRef(
            "livingmemory", "summary-bad", context, context.account_id,
            context.bot_id, ContentKind.SUMMARY, 1001.0,
        ),
        "没有来源的摘要。",
    )

    class Memory:
        def capabilities(self):
            return MemoryCapabilities(MemoryMode.EXTERNAL, True, False)

        async def recall(self, request):
            return RecallResult((bad,))

    class Store:
        config = SimpleNamespace(window_days=7)

        async def get_state(self, context, kind, record=None):
            assert kind == "profile"
            return SimpleNamespace(
                value={"interests": ["摄影"], "tags": [], "note": ""},
                updated_at=1500.0,
            )

    found, mode = asyncio.run(recall_memories(
        Memory(), Store(), context, (human,), now=2000.0))
    assert mode == "profile"
    assert found and found[0].evidence.source_ids
    assert "摄影" in found[0].text


def test_window_per_scope_upper_bound_is_available():
    assert Config.from_mapping({"window_per_scope": 600}).window_per_scope == 600
    assert Config.from_mapping({"model_input_tokens": 200000}).model_input_tokens == 200000

