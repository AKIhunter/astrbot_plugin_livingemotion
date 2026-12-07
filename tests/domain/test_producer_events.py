"""第三方插件自产事件：事件类型 → 允许信号 → 四维情绪，不碰关系或作息。"""

from dataclasses import replace

import pytest

from astrbot_plugin_livingemotion.api import LivingEmotionAPI
from astrbot_plugin_livingemotion.config import Config
from astrbot_plugin_livingemotion.contracts import ActorRole, BotAffect, Context, Event
from astrbot_plugin_livingemotion.domain.emotion import (
    PRODUCER_EVENT_SIGNALS, apply_emotion, event_signals,
)
from astrbot_plugin_livingemotion.runtime.background import BackgroundRuntime
from astrbot_plugin_livingemotion.runtime.projector import Projector


def context():
    return Context("bot", "persona", "adapter", "bili", "private", "self", "self")


def video_event(**changes):
    base = Event(
        "event-1", "bilibot", "video_evaluated", context(), ActorRole.BOT,
        1_800_000_000.0, "video:BV1xx:1800000000", actor_id="bot",
        signals=("joy",), confidence=0.8, body="看完B站视频，评分 8.6/10",
    )
    return replace(base, **changes)


def test_video_evaluated_is_registered_with_limited_signals():
    assert PRODUCER_EVENT_SIGNALS["video_evaluated"] == {
        "joy", "disappointment", "interaction",
    }


def test_only_registered_signals_survive_for_bot_events():
    assert event_signals(video_event()) == ("joy",)
    assert event_signals(video_event(signals=("insult", "reply_succeeded"))) == ()
    assert event_signals(video_event(event_type="video_unknown")) == ()


def test_positive_and_negative_video_evaluations_move_pleasure():
    positive = apply_emotion(BotAffect(), video_event(), now=1_800_000_001.0)
    assert positive["applied"]
    assert positive["affect"].pleasure > 0
    assert "rule_joy" in positive["reason_codes"]

    negative = apply_emotion(
        BotAffect(), video_event(signals=("disappointment",), confidence=0.7),
        now=1_800_000_001.0,
    )
    assert negative["applied"]
    assert negative["affect"].pleasure < 0
    assert "rule_disappointment" in negative["reason_codes"]


def test_unknown_type_or_wrong_actor_does_not_change_emotion():
    unknown = apply_emotion(
        BotAffect(), video_event(event_type="video_unknown"), now=1_800_000_001.0,
    )
    assert not unknown["applied"]
    assert unknown["reason_codes"] == ("unsupported_event",)

    mismatch = apply_emotion(
        BotAffect(), video_event(actor_id="other"), now=1_800_000_001.0,
    )
    assert not mismatch["applied"]
    assert mismatch["reason_codes"] == ("actor_mismatch",)


@pytest.mark.asyncio
async def test_public_ingest_accepts_and_dedupes_video_event(le_store):
    config = Config()
    api = LivingEmotionAPI(
        le_store, config, BackgroundRuntime(le_store, config),
        project_event=Projector(le_store, lambda: config),
        instance_id=await le_store.get_instance_id(),
    )
    resolved = await api.resolve_producer_context({
        "producer": "bilibot", "bot_account": "900", "adapter_id": "bilibot:900",
        "platform": "bili", "scene_kind": "private", "scene_id": "900",
        "account_id": "900", "persona_id": "persona", "persona_revision": "revision",
    })
    assert resolved["status"] == "ok"
    scope = Context.from_dict(resolved["data"])
    event = video_event(context=scope, actor_id=scope.bot_id)

    result = await api.ingest_event(event)
    assert result["status"] == "accepted" and result["domain_applied"]
    affect = await api.get_bot_state(scope)
    assert affect["data"]["pleasure"] > 0
    assert (await api.ingest_event(event))["status"] == "duplicate"


@pytest.mark.asyncio
async def test_video_event_accumulates_with_message_on_shared_state(le_store):
    config = Config()
    instance = await le_store.get_instance_id()
    human = Context(
        "qq-bot", "persona", "adapter", "qq", "private", "1001", "1001",
        identity_revision="human-source", instance_id=instance,
    )
    await le_store.register_context(human)
    await le_store.initialize_state_mode(human, shared=True)
    api = LivingEmotionAPI(
        le_store, config, BackgroundRuntime(le_store, config),
        project_event=Projector(le_store, lambda: config), instance_id=instance,
    )
    human_result = await api.ingest_event(Event(
        "human-1", "synthetic-host", "message", human, ActorRole.HUMAN,
        1_800_000_000.0, "human-message-1", actor_id="1001",
        signals=("praise",), body="你做得很好",
    ))
    assert human_result["status"] == "accepted"
    before_video = await le_store.get_state(human, "bot")

    resolved = await api.resolve_producer_context({
        "producer": "bilibot", "bot_account": "900", "adapter_id": "bilibot:900",
        "platform": "bili", "scene_kind": "private", "scene_id": "900",
        "account_id": "900", "persona_id": "persona", "persona_revision": "revision",
    })
    scope = Context.from_dict(resolved["data"])
    video_result = await api.ingest_event(video_event(
        context=scope, actor_id=scope.bot_id, occurred_at=1_800_000_000.5,
    ))
    assert video_result["status"] == "accepted" and video_result["domain_applied"]

    after_video = await le_store.get_state(scope, "bot")
    assert after_video.version == before_video.version + 1
    assert "rule_joy" in after_video.value["reason_codes"]
    assert after_video.value["arousal"] > before_video.value["arousal"]
    assert (await le_store.query_records(scope, "emotion"))["total"] == 1
