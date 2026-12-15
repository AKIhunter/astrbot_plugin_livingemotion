"""Shared, bounded experience input builder.

Diary and manual generation must not drift: both use this module for
multi-session material sampling, emotion arcs, relationship rosters and
optional memory recall.  Everything here is read-only with respect to chat
sources; the caller still owns authorization and commit guards.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from ..contracts import (
    ActorRole,
    BotAffect,
    ContentKind,
    Context,
    Event,
    EvidenceRef,
    SPECIAL_RELATIONSHIP_MIN,
    SceneKind,
    account_person_key,
    prompt_json,
    stable_key,
)
from ..domain.dreaming import six_emotions
from ..domain.emotion import decay_affect
from ..domain.relationship import RELATIONSHIP_STAGE_NAMES, relationship_stage_dto
from ..ports.memory import Material, MemoryRequest
from ..storage.console_data import read_qq_nicknames, read_relationship_overrides

# Four local-day buckets.  Evening owns 18:00-24:00 so the usual 22:00 peak
# is never split with the late-night bucket.
BUCKETS: tuple[tuple[str, int, int], ...] = (
    ("late_night", 0, 6),
    ("morning", 6, 12),
    ("afternoon", 12, 18),
    ("evening", 18, 24),
)
BUCKET_LABELS = {
    "late_night": "深夜",
    "morning": "上午",
    "afternoon": "下午",
    "evening": "傍晚",
}

SESSION_LIMIT = 5
# Per bucket we keep a contiguous context window, not isolated one-liners.
# The hard token budget decides how many of these windows actually fit.
WINDOW_MESSAGES = 12
# Ingested bodies never exceed body_max_chars (8000).  Keep the full body for
# diary by default; the provider token ceiling is the only degradation trigger.
DIARY_MATERIAL_CHARS = 8000
DIARY_INPUT_HARD_TOKENS = 200000
MEMORY_LIMIT = 3
STATE_LIMIT = 2
MEMORY_TIMEOUT_SECONDS = 2.0
CLUSTER_SECONDS = 600.0
# A hard per-scope cap so a chatty bot cannot turn the body window into its own
# transcript.  Per bucket windows apply a tighter cap below.
BOT_MATERIAL_LIMIT = 40

_PLAIN_BAD = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]"
    r"|https?://|www\.|<[^>]+>|!\[",
    re.IGNORECASE,
)
_LABEL_ZH = {
    "calm": "平静",
    "content": "满足",
    "subdued": "低落",
    "tense": "紧张",
    "strained": "紧绷",
    "concerned": "在意",
    "alert": "警觉",
    "seeking_company": "想有人陪",
}


def _plain(text: str) -> bool:
    return not _PLAIN_BAD.search(text)


@dataclass(frozen=True)
class SessionSlice:
    context: Context
    human: tuple[Material, ...]
    bot: tuple[Material, ...]
    state: tuple[Material, ...]
    other: tuple[Material, ...] = ()

    @property
    def latest(self) -> float:
        items = self.human or self.bot or self.state
        return max((item.evidence.occurred_at for item in items), default=0.0)


@dataclass(frozen=True)
class ExperienceInput:
    materials: tuple[Material, ...]
    source_contexts: tuple[Context, ...]
    mood: Mapping[str, Any]
    relationships: tuple[Mapping[str, Any], ...]
    memory_mode: str
    stats: Mapping[str, Any]


def bucket_name(at: float, timezone: str) -> str:
    hour = datetime.fromtimestamp(at, ZoneInfo(timezone)).hour
    for name, start, end in BUCKETS:
        if start <= hour < end:
            return name
    return "late_night"


async def read_scope_materials(store, context: Context, *, now: float) -> tuple[Material, ...]:
    """Read bounded local events and state for one real chat scope.

    Unlike the old per-account filter this keeps every member of a group:
    ``scope_key`` is the isolation boundary.  Each evidence ref still carries
    the actual sender context, so provenance remains exact.
    """
    materials: list[Material] = []
    window = max(1, int(getattr(store.config, "window_per_scope", 400)))
    for row in await store.read_window(context, limit=window):
        try:
            event = Event.from_dict({**row["metadata_json"], "body": row["body"]})
        except (ValueError, TypeError, KeyError):
            continue
        if event.context.scope_key != context.scope_key or not event.reliable_source:
            continue
        if any(
            ref.kind in (ContentKind.DIARY, ContentKind.DREAM)
            or any(item.startswith("le-export:") for item in (ref.source_id, *ref.source_ids))
            for ref in event.evidence
        ):
            continue
        if event.source_id.startswith("le-export:") or event.event_type not in (
            "message",
            "interaction",
            "bot_action_succeeded",
            "bot_reply_submitted",
        ):
            continue
        if event.actor_role == ActorRole.BOT:
            if (
                event.event_type not in ("bot_action_succeeded", "bot_reply_submitted")
                or event.actor_id != context.bot_id
            ):
                continue
            kind, subject = ContentKind.BOT_ACTION, context.bot_id
        elif event.actor_role == ActorRole.HUMAN:
            if (
                event.actor_id != event.context.account_id
                or event.event_type == "bot_action_succeeded"
            ):
                continue
            kind, subject = ContentKind.INTERACTION, event.actor_id
        else:
            kind, subject = ContentKind.LEGACY_UNKNOWN, "unknown"
        source = replace(
            event.context,
            persona_revision=context.persona_revision,
            identity_revision=context.identity_revision,
        )
        ref = EvidenceRef(
            "livingemotion",
            event.idempotency_key,
            source,
            subject,
            context.bot_id,
            kind,
            event.occurred_at,
            expires_at=event.occurred_at + store.config.window_days * 86400,
            source_ids=(event.source_id,),
        )
        if event.body.strip() and ref.occurred_at <= now and _plain(event.body):
            materials.append(Material(ref, event.body, channel=event.event_type))

    for kind in ("bot", "night"):
        record = await store.get_state(context, kind)
        if record is None:
            continue
        try:
            value = record.value
            if kind == "bot":
                state = BotAffect(**{
                    key: value[key] for key in (
                        "pleasure", "arousal", "stress", "social_need", "updated_at",
                    ) if key in value
                })
                data = {
                    key: getattr(state, key)
                    for key in ("pleasure", "arousal", "stress", "social_need")
                }
            else:
                state = NightStateProxy(
                    **{
                        key: value[key] for key in (
                            "phase", "energy", "updated_at", "sleep_stage",
                        ) if key in value
                    }
                )
                data = {
                    "phase": state.phase,
                    "energy": state.energy,
                    "sleep_stage": state.sleep_stage,
                }
            occurred = value.get("updated_at", record.updated_at)
            ref = EvidenceRef(
                "livingemotion",
                f"state:{kind}:{context.scope_key}:{record.version}",
                context,
                context.bot_id,
                context.bot_id,
                ContentKind.OBSERVATION,
                occurred,
                expires_at=occurred + store.config.window_days * 86400,
            )
            if occurred <= now and _plain(prompt_json(data)):
                materials.append(Material(ref, prompt_json(data), channel="state"))
        except (ValueError, TypeError):
            continue
    # Bot replies are real material, but they are bounded separately from human
    # messages: keep the newest allowed replies and never let them grow without
    # limit.  Per-window sampling applies a second, tighter cap.
    bots = [item for item in materials if item.evidence.kind == ContentKind.BOT_ACTION]
    if len(bots) > BOT_MATERIAL_LIMIT:
        keep = {id(item) for item in bots[-BOT_MATERIAL_LIMIT:]}
        materials = [
            item for item in materials
            if item.evidence.kind != ContentKind.BOT_ACTION or id(item) in keep
        ]
    return tuple(materials)


class NightStateProxy:
    """Minimal night snapshot without importing the full contract here."""

    def __init__(self, phase="awake", energy=100.0, updated_at=0.0, sleep_stage=None):
        self.phase = getattr(phase, "value", phase)
        self.energy = energy
        self.updated_at = updated_at
        self.sleep_stage = sleep_stage


async def persona_contexts(store, target: Context) -> tuple[Context, ...]:
    """All registered private/group scopes of the same instance and persona."""
    result: list[Context] = []
    seen: set[str] = set()
    for context in await store.list_contexts(limit=512):
        if (
            context.instance_id != target.instance_id
            or context.persona_id != target.persona_id
            or context.scene_kind == SceneKind.PUBLIC_COMMENT
            or context.scope_key in seen
        ):
            continue
        seen.add(context.scope_key)
        result.append(context)
    if (
        target.scene_kind != SceneKind.PUBLIC_COMMENT
        and target.scope_key not in seen
    ):
        result.append(target)
    return tuple(result)


async def collect_day_sessions(
    store, target: Context, *, day_start: float, day_end: float, now: float,
    contexts: Sequence[Context] | None = None,
) -> tuple[SessionSlice, ...]:
    candidates = tuple(contexts) if contexts is not None else await persona_contexts(store, target)
    sessions: list[SessionSlice] = []
    for context in candidates:
        if context.scene_kind == SceneKind.PUBLIC_COMMENT:
            continue
        try:
            items = await read_scope_materials(store, context, now=now)
        except Exception:
            continue
        in_day = tuple(
            item for item in items if day_start <= item.evidence.occurred_at < day_end
        )
        human = tuple(item for item in in_day if item.evidence.kind == ContentKind.INTERACTION)
        bot = tuple(item for item in in_day if item.evidence.kind == ContentKind.BOT_ACTION)
        state = tuple(item for item in in_day if item.evidence.kind == ContentKind.OBSERVATION)
        other = tuple(item for item in in_day if item.evidence.kind == ContentKind.LEGACY_UNKNOWN)
        if human or bot or state or other:
            sessions.append(SessionSlice(context, human, bot, state, other))
    return tuple(sessions)


def rank_sessions(
    sessions: Iterable[SessionSlice], *, limit: int = SESSION_LIMIT,
) -> tuple[SessionSlice, ...]:
    """Top sessions by human volume, with one private and one group seat."""
    ranked = sorted(
        (item for item in sessions if item.human),
        key=lambda item: (
            -len(item.human),
            -max(m.evidence.occurred_at for m in item.human),
            item.context.scope_key,
        ),
    )
    if not ranked:
        # A quiet day may still have recorded state; keep the target only.
        return tuple(item for item in sessions if item.state)[:1]
    selected = list(ranked[:limit])
    for kind in (SceneKind.PRIVATE, SceneKind.GROUP):
        best = next((item for item in ranked if item.context.scene_kind == kind), None)
        if best is None or any(item.context.scene_kind == kind for item in selected):
            continue
        if len(selected) < limit:
            selected.append(best)
        elif selected:
            selected[-1] = best
    # Stable order: rank again after the seat replacement.
    selected.sort(key=lambda item: (
        -len(item.human),
        -max(m.evidence.occurred_at for m in item.human),
        item.context.scope_key,
    ))
    return tuple(selected[:limit])


def _cluster_indices(items: Sequence[Material], size: int) -> list[int]:
    """Indices of a contiguous densest cluster, favouring the newest edge."""
    if not items or size <= 0:
        return []
    best_start = best_end = 0
    best_count = -1
    for start in range(len(items)):
        end = start
        while (
            end + 1 < len(items)
            and items[end + 1].evidence.occurred_at - items[start].evidence.occurred_at
            <= CLUSTER_SECONDS
        ):
            end += 1
        count = end - start + 1
        if count >= best_count:
            best_start, best_end, best_count = start, end, count
    take = min(size, best_end - best_start + 1)
    return list(range(best_end - take + 1, best_end + 1))


def sample_session(
    session: SessionSlice, *, timezone: str,
) -> tuple[tuple[Material, ...], ...]:
    """One contiguous window per bucket, around the densest human moment.

    Windows include adjacent bot/unknown messages so the model sees a real
    exchange instead of isolated one-liners.  The hard token budget decides
    how many complete windows survive.
    """
    humans = sorted(session.human, key=lambda item: item.evidence.occurred_at)
    combined = sorted(
        (*session.human, *session.bot, *session.other),
        key=lambda item: (item.evidence.occurred_at, item.evidence.source_id),
    )
    by_bucket_humans = {
        name: [item for item in humans if bucket_name(item.evidence.occurred_at, timezone) == name]
        for name, _start, _end in BUCKETS
    }
    by_bucket_combined = {
        name: [item for item in combined if bucket_name(item.evidence.occurred_at, timezone) == name]
        for name, _start, _end in BUCKETS
    }
    windows: list[tuple[Material, ...]] = []
    for name in ("evening", "morning", "afternoon", "late_night"):
        bucket_humans = by_bucket_humans[name]
        if not bucket_humans:
            continue
        anchor_index = _cluster_indices(bucket_humans, 1)
        if not anchor_index:
            continue
        anchor = bucket_humans[anchor_index[-1]]
        bucket = by_bucket_combined[name]
        position = next(
            (index for index, item in enumerate(bucket)
             if item.evidence.source_id == anchor.evidence.source_id),
            0,
        )
        start = max(0, position - WINDOW_MESSAGES // 2)
        end = min(len(bucket), start + WINDOW_MESSAGES)
        start = max(0, end - WINDOW_MESSAGES)
        window = list(bucket[start:end])
        # Keep the exchange readable without letting bot replies outnumber the
        # people in this window.  The anchor is always human, so at least one
        # human remains; two bot replies are allowed for a one-line exchange.
        human_count = sum(
            item.evidence.kind == ContentKind.INTERACTION for item in window)
        bot_limit = min(WINDOW_MESSAGES // 2, max(2, human_count))
        bot_positions = [
            index for index, item in enumerate(window)
            if item.evidence.kind == ContentKind.BOT_ACTION
        ]
        if len(bot_positions) > bot_limit:
            anchor_position = max(0, min(position - start, len(window) - 1))
            kept = set(sorted(
                bot_positions,
                key=lambda index: (abs(index - anchor_position), index),
            )[:bot_limit])
            window = [
                item for index, item in enumerate(window)
                if index not in bot_positions or index in kept
            ]
        if window:
            windows.append(tuple(window))
    return tuple(windows)


async def diary_mood(
    store, context: Context, *, day_start: float, day_end: float, now: float,
    timezone: str,
) -> dict[str, Any]:
    """Current snapshot plus a compact four-bucket mean/peak timeline."""
    record = await store.get_state(context, "bot")
    raw = dict(record.value) if record is not None else {}
    dims = {
        name: round(float(raw[name]), 3)
        for name in ("pleasure", "arousal", "stress", "social_need")
        if type(raw.get(name)) in (int, float) and math.isfinite(raw[name])
    }
    labels = raw.get("labels") if isinstance(raw.get("labels"), (list, tuple)) else ()
    label = "、".join(str(item) for item in labels if isinstance(item, str)) or "未标注"
    current = BotAffect(
        **dims,
        **{
            key: raw[key] for key in (
                "baseline_pleasure", "baseline_arousal", "baseline_stress",
                "baseline_social_need", "baseline_refined",
            ) if key in raw
        },
        updated_at=record.updated_at if record else now,
    )
    current_emotions = dict(six_emotions(decay_affect(current, now=now)))
    points = await store.emotion_history(context, since=day_start, until=now)
    points = [
        point for point in points
        if point.get("emotions") is not None and point["at"] < day_end
    ]
    timeline = []
    for name, start, end in BUCKETS:
        bucket_points = [
            point for point in points
            if start <= datetime.fromtimestamp(point["at"], ZoneInfo(timezone)).hour < end
        ]
        if not bucket_points:
            continue
        mean = {
            key: round(sum(point["emotions"][key] for point in bucket_points)
                       / len(bucket_points), 3)
            for key in current_emotions
        }
        peaks: dict[str, float] = {}
        peak_at: dict[str, float] = {}
        for point in bucket_points:
            for key, value in point["emotions"].items():
                if value > peaks.get(key, -1.0):
                    peaks[key] = round(value, 3)
                    peak_at[key] = point["at"]
        timeline.append({
            "bucket": name,
            "label": BUCKET_LABELS[name],
            "from": f"{start:02d}:00",
            "to": f"{end:02d}:00",
            "emotions": mean,
            "peaks": peaks,
            "peak_at": peak_at,
        })
    if points:
        daily = {
            key: round(sum(point["emotions"][key] for point in points) / len(points), 3)
            for key in current_emotions
        }
        basis = "daily_recorded_mean"
        peak_key, peak_value, peak_at = max(
            (
                (key, point["emotions"][key], point["at"])
                for point in points for key in point["emotions"]
            ),
            key=lambda row: row[1],
            default=("calm", 0.0, 0.0),
        )
    else:
        daily = dict(current_emotions)
        basis = "current_state"
        peak_key, peak_value, peak_at = max(
            ((key, value, now) for key, value in current_emotions.items()),
            key=lambda row: row[1],
            default=("calm", 0.0, 0.0),
        )
    return {
        "label": label,
        "label_zh": "、".join(_LABEL_ZH.get(item, item) for item in labels) or "未标注",
        "dimensions": dims,
        "current_emotions": current_emotions,
        "emotions": daily,
        "timeline": timeline,
        "peak": {"emotion": peak_key, "value": round(peak_value, 3), "at": peak_at},
        "basis": basis,
    }


def profile_text(value: Mapping[str, Any]) -> str:
    interests = [str(item).strip() for item in (value.get("interests") or ())
                 if str(item).strip()]
    tags = [str(item).strip() for item in (value.get("tags") or ()) if str(item).strip()]
    note = str(value.get("note") or "").strip()
    parts = []
    if interests:
        parts.append("兴趣：" + "、".join(interests[:6]))
    if tags:
        parts.append("标签：" + "、".join(tags[:6]))
    if note:
        parts.append("备注：" + note[:200])
    return "；".join(parts)


async def _profile_memories(
    store, humans: Sequence[Material], *, now: float,
) -> tuple[Material, ...]:
    seen: set[str] = set()
    result: list[Material] = []
    for item in humans:
        ref = item.evidence
        account = ref.context.account_id
        if not account or account in seen:
            continue
        seen.add(account)
        record = await store.get_state(ref.context, "profile", account)
        if record is None:
            continue
        text = profile_text(record.value)
        if not text:
            continue
        source_id = "profile:" + stable_key(
            "profile", ref.context.account_key, record.updated_at, text,
        )
        occurred = min(float(record.updated_at or now), now)
        summary = EvidenceRef(
            "livingemotion", source_id, ref.context, account, ref.context.bot_id,
            ContentKind.SUMMARY, occurred,
            expires_at=occurred + store.config.window_days * 86400,
            source_ids=(source_id,),
        )
        result.append(Material(summary, text[:DIARY_MATERIAL_CHARS], channel="profile"))
        if len(result) >= MEMORY_LIMIT:
            break
    return tuple(result)


async def recall_memories(
    memory, store, target: Context, humans: Sequence[Material], *, now: float,
    memory_context: Context | None = None, memory_event: object | None = None,
) -> tuple[tuple[Material, ...], str]:
    """External/local recall first, then local profile; never blocks the diary.

    External LivingMemory keeps its own strict provenance contract: only
    summaries carrying ``source_ids`` are usable.  Without an external
    connection the local vector backend returns ordinary materials; those are
    accepted (they always carry source_ids) and de-duplicated against the
    dialogue already sampled for this diary.  The profile store remains the
    final fallback.
    """
    context = memory_context or target
    mode = "none"
    try:
        capabilities = memory.capabilities() if memory is not None else None
        mode = getattr(getattr(capabilities, "mode", None), "value", "none")
        if capabilities is not None and capabilities.recall:
            query = " ".join(item.text[:120] for item in humans[:3])
            request = MemoryRequest(
                stable_key("diary-memory", target.scope_key, context.scope_key,
                           int(now // 86400)),
                "experience_diary",
                context,
                query=query,
                limit=MEMORY_LIMIT,
            )
            if memory_event is None:
                result = await asyncio.wait_for(
                    memory.recall(request), timeout=MEMORY_TIMEOUT_SECONDS,
                )
            else:
                # Live host event lets LivingMemory apply its native scope check.
                result = await asyncio.wait_for(
                    memory.recall(request, event=memory_event),
                    timeout=MEMORY_TIMEOUT_SECONDS,
                )
            seen_sources = {
                source_id
                for item in humans
                for source_id in (item.evidence.source_id, *item.evidence.source_ids)
            }
            if mode == "external":
                # External memory is citable only when it keeps original sources.
                picked = tuple(
                    item for item in result.materials
                    if item.evidence.source_ids
                    and not seen_sources.intersection(
                        (item.evidence.source_id, *item.evidence.source_ids))
                )[:MEMORY_LIMIT]
            elif mode in ("local_vector", "local_lite"):
                picked = tuple(
                    item for item in result.materials
                    if item.evidence.source_ids
                    and not seen_sources.intersection(
                        (item.evidence.source_id, *item.evidence.source_ids))
                )[:MEMORY_LIMIT]
            else:
                picked = ()
            if picked:
                return picked, mode
    except Exception:
        pass
    local = await _profile_memories(store, humans, now=now)
    return local, ("profile" if local else mode)


_ADDRESS_BREAK = re.compile(r"[，,。．.；;、\n\r]")
_ADDRESS_QUOTES = " \t「」『』“”\"'‘’《》【】"


def unique_relation_address(text) -> str:
    """管理员独特关系备注里的第一个短句当称呼；不像称呼时返回空串。"""
    head = _ADDRESS_BREAK.split(str(text or "").strip(), 1)[0].strip(_ADDRESS_QUOTES)
    return head if 0 < len(head) <= 12 else ""


async def relationship_roster(
    store, humans: Sequence[Material], *, limit: int = 3,
    nicknames: Mapping[tuple[str, str], str] | None = None,
    overrides: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[Mapping[str, Any], ...]:
    """At most three people: special relationships first, then frequency."""
    counts: Counter[tuple[str, str]] = Counter()
    contexts: dict[tuple[str, str], Context] = {}
    for item in humans:
        ref = item.evidence
        key = (ref.context.scope_key, ref.context.account_id)
        if not ref.context.account_id:
            continue
        counts[key] += 1
        contexts[key] = ref.context
    nicknames = nicknames or {}
    overrides = overrides or {}
    ranked = []
    for key, count in counts.most_common():
        context = contexts[key]
        record = await store.get_state(context, "relationship", context.account_id)
        if record is None:
            continue
        value = dict(record.value)
        override = overrides.get(account_person_key(context)) or {}
        score = float(value.get("score", 0.0))
        if (override and value.get("_relationship_override_version", 0)
                != override.get("version", 0)):
            # 管理员改分是新起点；状态还没投影过来时先按 override 读。
            score = float(override.get("score", score))
        stage = relationship_stage_dto(score, getattr(store, "config", None))
        stage_index = int(stage["stage"].rsplit("_", 1)[1])
        note = str(override.get("note") or "") if stage_index >= 4 else ""
        name = ""
        if stage_index >= 4:
            configured = str(stage["stage_name"] or "").strip()
            # 第 5 档自定义名称就是管理员设置的独特称呼，生产为「主人」。
            if (configured and configured != RELATIONSHIP_STAGE_NAMES[4]
                    and len(configured) <= 12):
                name = configured
            else:
                name = unique_relation_address(note)
        name = name or nicknames.get((context.platform, context.account_id), "")
        # 独特关系即使当天说话不多，也是日记最该写到的对象；其余仍按互动次数排。
        ranked.append((
            0 if stage_index >= 4 else 1, -count,
            {
                "name": name,
                "label": "私聊对象" if context.scene_kind == SceneKind.PRIVATE else "群友",
                "account_id": context.account_id,
                "scene": context.scene_kind.value,
                "score": round(score / 10.0, 1),
                "stage": stage["stage"],
                "stage_name": stage["stage_name"],
                "note": note[:200],
                "trust": value.get("trust"),
                "familiarity": value.get("familiarity"),
                "boundary": value.get("boundary"),
                "frozen": (bool(value.get("frozen", False))
                           or score >= SPECIAL_RELATIONSHIP_MIN),
                "count": count,
            },
        ))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return tuple(item[2] for item in ranked[:limit])


def _material_payload(item: Material, limit: int, timezone: str) -> dict[str, Any]:
    """Only speaker, time and body reach the model; identifiers stay minimal."""
    ref = item.evidence
    scene = (
        "dream" if ref.kind == ContentKind.DREAM else
        "memory" if ref.kind == ContentKind.SUMMARY else
        "state" if ref.kind == ContentKind.OBSERVATION else
        ref.context.scene_kind.value
    )
    if ref.kind == ContentKind.BOT_ACTION:
        speaker_name = "我"
    elif ref.kind == ContentKind.INTERACTION:
        speaker_name = item.speaker_name
    else:
        speaker_name = ""
    payload = {
        "source_id": ref.source_id,
        "scene": scene,
        "speaker_name": speaker_name,
        "time": datetime.fromtimestamp(
            ref.occurred_at, ZoneInfo(timezone)).strftime("%m-%d %H:%M"),
        "text": item.text[:limit],
    }
    # Only when no name exists: let the prompt use the documented account tail.
    if ref.kind == ContentKind.INTERACTION and not speaker_name and ref.context.account_id:
        payload["account_id"] = ref.context.account_id
    return payload


def source_summary(materials: Sequence[Material]) -> dict[str, int]:
    counts = Counter()
    for item in materials:
        ref = item.evidence
        if ref.kind == ContentKind.SUMMARY:
            counts["memory"] += 1
        elif ref.kind == ContentKind.OBSERVATION:
            counts["state"] += 1
        elif ref.kind == ContentKind.BOT_ACTION:
            counts["bot"] += 1
        else:
            counts[ref.context.scene_kind.value] += 1
    return dict(counts)


def payload_for_experience(
    purpose: str,
    *,
    context: Context,
    persona_text: str,
    mood: Mapping[str, Any] | None,
    dream: Mapping[str, Any] | None,
    materials: Sequence[Material],
    relationships: Sequence[Mapping[str, Any]] = (),
    diary_day: str | None = None,
    home_city: str = "",
    timezone: str = "UTC",
    body_chars: int = 2000,
    material_chars: int = DIARY_MATERIAL_CHARS,
) -> dict[str, Any]:
    ordered = sorted(materials, key=lambda item: item.evidence.occurred_at)
    return {
        "purpose": purpose,
        "body_character_limit": min(2000, body_chars),
        "bot": context.bot_id,
        "narrator": "bot_first_person",
        "program_header": ({
            "date": diary_day,
            "city": home_city or "未配置",
            "timezone": timezone,
            "weather": "program_supplied_only",
        } if diary_day else None),
        "persona": persona_text,
        "grounding": (
            "素材由程序校验；只使用这些素材，不补写素材外的事件或引语。"
            if materials else
            "无已验证当日经历；只写感受，不编造聊天、行程或真实事件。"
        ),
        "mood": dict(mood) if mood else None,
        "dream": dict(dream) if dream else None,
        "relationships": [dict(item) for item in relationships],
        "source_summary": source_summary(materials),
        "materials": [
            _material_payload(item, material_chars, timezone) for item in ordered
        ],
    }


def payload_json(payload: Mapping[str, Any]) -> str:
    return prompt_json(payload)


async def build_diary_input(
    store,
    target: Context,
    *,
    day_start: float,
    day_end: float,
    now: float,
    timezone: str,
    persona_text: str = "",
    memory=None,
    memory_context: Context | None = None,
    memory_event: object | None = None,
    mood_context: Context | None = None,
    contexts: Sequence[Context] | None = None,
) -> ExperienceInput:
    sessions = await collect_day_sessions(
        store, target, day_start=day_start, day_end=day_end, now=now, contexts=contexts,
    )
    ranked = rank_sessions(sessions)
    selected_contexts: list[Context] = []
    windows: list[tuple[Material, ...]] = []
    for session in ranked:
        selected_contexts.append(session.context)
        for window in sample_session(session, timezone=timezone):
            anchor = next(
                (item for item in window if item.evidence.kind == ContentKind.INTERACTION),
                window[0],
            )
            window_id = stable_key(
                "diary-window", session.context.scope_key,
                bucket_name(anchor.evidence.occurred_at, timezone),
                anchor.evidence.source_id,
            )
            windows.append(tuple(
                replace(item, window=window_id) for item in window
            ))
    window_materials = [item for window in windows for item in window]
    nicknames = await read_qq_nicknames(
        store,
        (item.evidence.context for item in window_materials
         if item.evidence.kind in (ContentKind.INTERACTION, ContentKind.BOT_ACTION)),
    )
    if nicknames:
        window_materials = [
            replace(item, speaker_name=nicknames.get(
                (item.evidence.context.platform, item.evidence.context.account_id), ""))
            for item in window_materials
        ]
    human = [
        item for item in window_materials
        if item.evidence.kind == ContentKind.INTERACTION
    ]
    overrides = await read_relationship_overrides(
        store, (item.evidence.context for item in window_materials))
    roster = await relationship_roster(
        store, human, limit=max(0, len(human)), nicknames=nicknames, overrides=overrides,
    )
    # 独特称呼优先于昵称，素材才不会退回「私聊对象（尾号…）」。
    addresses = {
        item["account_id"]: item["name"] for item in roster if item["name"]}
    if addresses:
        window_materials = [
            replace(item, speaker_name=addresses[item.evidence.context.account_id])
            if (item.evidence.kind == ContentKind.INTERACTION
                and item.evidence.context.account_id in addresses)
            else item
            for item in window_materials
        ]
    relationships = roster[:3]

    states: list[Material] = []
    for session in ranked:
        if session.context.scope_key == target.scope_key or not states:
            states.extend(session.state)
    states = states[:STATE_LIMIT]

    memories, memory_mode = await recall_memories(
        memory, store, target, human, now=now, memory_context=memory_context,
        memory_event=memory_event,
    )
    memories = tuple(memories)[:MEMORY_LIMIT]

    # Priority order for token-budget truncation: complete dialogue windows
    # first, then memory, then state.  No fixed material count or character
    # cap is applied here; _fit_request drops whole windows only if the actual
    # provider token count exceeds the hard budget.
    materials = tuple(window_materials) + tuple(memories) + tuple(states)
    source_contexts = []
    seen = set()
    for context in [*selected_contexts, *(
        item.evidence.context for item in materials
    ), target]:
        key = context.scope_key
        if key not in seen:
            seen.add(key)
            source_contexts.append(context)

    mood_context = mood_context or target
    mood = await diary_mood(
        store, mood_context, day_start=day_start, day_end=day_end, now=now,
        timezone=timezone,
    )
    stats = {
        "sessions": len(ranked),
        "session_keys": [item.context.scope_key for item in ranked],
        "windows": len(windows),
        "human": len(human),
        "bot": sum(
            item.evidence.kind == ContentKind.BOT_ACTION for item in window_materials),
        "memory": len(memories),
        "state": len(states),
        "total": len(materials),
    }
    return ExperienceInput(
        materials=materials,
        source_contexts=tuple(source_contexts),
        mood=mood,
        relationships=relationships,
        memory_mode=memory_mode,
        stats=stats,
    )
