"""Pure, deterministic emotion transitions; no I/O and no model invocation.

Persist ``affect``, ``observation`` and ``runtime`` from apply_emotion together
with the event. Runtime is bounded JSON metadata, not a second public snapshot
type. Reload it before every transition, including after a CAS conflict. The
store remains responsible for durable idempotency beyond the live event TTL.
``now`` is always supplied by the caller's clock. No random choices are needed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import math
from typing import Any, Mapping
import unicodedata

from ..contracts import (
    ActorRole, BotAffect, ContentKind, Event, EvidenceRef, HumanObservation,
    NightState, Relationship, finite, stable_key, to_dict,
)

RULE_VERSION = "emotion-3"
DIMENSIONS = ("pleasure", "arousal", "stress", "social_need")
BASELINE = (0.0, 0.3, 0.0, 0.3)
# 轮询结果写回基准的平滑系数：每次模型分析只把基准拉向当前值 30%，
# 避免单条消息把长期基准带飞。本地规则仍只在基准上做即时增减。
BASELINE_BLEND = 0.3
# 基准安全上限（归一化到 0..1）：平常水平不该是满格。轮询读数达到或超过
# 这个值时视为饱和，基准只向它收敛，不再被读数顶走；对应愉悦 0.70、其余 0.85。
BASELINE_CEILING = 0.85
# 基准回归：被轮询抬离默认值的基准，自身按这个半衰期（秒）回到默认值，四维共用。
# 此前基准只由轮询单向推着走：读数贴顶时基准被顶到安全上限后再不回落，情绪
# 长期钉在「满足 + 警觉」，没有新刺激也降不下来。
BASELINE_HALF_LIFE = 43200.0
# 底气（掌控感）：中性 0.5，只由模型轮询写入，EMA 0.2 约等于最近 5 次样本；
# 没有新样本时按 60 分钟半衰期回落到中性，避免长期停留在一个僵尸数值上。
CONTROL_NEUTRAL = 0.5
CONTROL_BLEND = 0.2
CONTROL_HALF_LIFE = 3600.0
CONTROL_MIN_CONFIDENCE = 0.75
# 各聊天出口共用说明，动态状态自带此约束，不依赖可关闭的通用提示词。
CONTROL_EXPRESSION_NOTE = (
    "control是你此刻应对互动、解释处境和表达意愿的掌控感，不是好感或知识准确率。"
    "按control_style调整语气，不报告数值；事实断言仍依据证据，工具许可和已接受任务照常遵守。"
)
# 情绪强度预设：只放大规则增量与单次/同类闸门，不改半衰期与衰减速度。
INTENSITY_PRESETS = {"gentle": 1.35, "normal": 1.6, "intense": 2.0}
DEFAULT_EVENT_CAP = 0.15
DEFAULT_SIMILAR_BUDGET = 0.30
# 显示开心的滑动预算，独立于四维强度档位；自然衰减不占额度。
JOY_WINDOW_SECONDS = 300.0
JOY_POSITIVE_BUDGET = 0.05
JOY_NEGATIVE_BUDGET = 0.10


def baseline_values(state: BotAffect,
                    default: tuple[float, ...] = BASELINE) -> tuple[float, ...]:
    """情绪基准：还没被轮询写过时取策略默认值，旧状态因此保持原行为。"""
    if not state.baseline_refined:
        return tuple(default)
    return tuple(getattr(state, f"baseline_{name}") for name in DIMENSIONS)


def _baseline_fields(state: BotAffect,
                     bases: tuple[float, ...] | None = None) -> dict[str, Any]:
    """带上基准字段：规则改情绪时原样保留；衰减时传入已向默认值回归的基准。"""
    if bases is None:
        bases = tuple(getattr(state, f"baseline_{name}") for name in DIMENSIONS)
    return {**{f"baseline_{name}": value for name, value in zip(DIMENSIONS, bases)},
            "baseline_refined": state.baseline_refined}


def _unit(name: str, value: float) -> float:
    """维度值归一化到 0..1：愉悦是 -1..1，其余三维本来就是 0..1。"""
    return (value + 1) / 2 if name == "pleasure" else value


def _restore(name: str, unit: float) -> float:
    return unit * 2 - 1 if name == "pleasure" else unit


def shift_baseline(state: BotAffect, *,
                   blend: float = BASELINE_BLEND) -> BotAffect:
    """把一次轮询结果写成新的情绪基准（平滑移动，不直接覆盖）。

    饱和读数不当常态：愉悦贴到 1.0、唤醒贴到 1.0 时，读数只说明「这一阵子
    一直在顶格」，不代表平常水平。旧实现照样把基准拉向读数，基准于是锁在
    顶格，衰减目标也在顶格，情绪再没有回落空间（实测基线 0.9442/0.9997，
    四小时里六情绪只有 joy 是活的）。现在饱和区只让基准向安全上限收敛。
    """
    _number(blend, "blend", 0, 1)
    values = tuple(getattr(state, name) for name in DIMENSIONS)
    moved = []
    for name, base, value in zip(DIMENSIONS, baseline_values(state), values):
        unit, base_unit = _unit(name, value), _unit(name, base)
        target = (BASELINE_CEILING if unit >= BASELINE_CEILING else unit)
        moved.append(_restore(name, base_unit + (target - base_unit) * blend))
    return replace(state, **{f"baseline_{name}": value
                             for name, value in zip(DIMENSIONS, moved)},
                   baseline_refined=True)


def control_value(state: BotAffect, now: float) -> float:
    """当前底气：没有新样本时按半衰期回落到中性 0.5。"""
    _number(now, "now", 0)
    if now <= state.control_at:
        return state.control
    elapsed = now - state.control_at
    return CONTROL_NEUTRAL + (state.control - CONTROL_NEUTRAL) * 2 ** (
        -elapsed / CONTROL_HALF_LIFE)


def apply_control(state: BotAffect, value: Any, *, now: float,
                  confidence: float = 1.0) -> BotAffect:
    """模型判定的底气：先按时间衰减，再用 EMA 0.2 平滑写入。

    缺值或置信度不足不写；只写 control/control_at，不动 updated_at，
    因此不会打断四维的情绪衰减。
    """
    _number(now, "now", 0)
    if value is None:
        return state
    target = _number(value, "control", 0, 1)
    if _number(confidence, "control_confidence", 0, 1) < CONTROL_MIN_CONFIDENCE:
        return state
    current = control_value(state, now)
    return replace(state, control=current + (target - current) * CONTROL_BLEND,
                   control_at=now)


def control_expression(state: BotAffect) -> dict[str, Any]:
    """只读取调用方已按本轮时间衰减的状态；生成策略，不写库或授予权限。"""
    value = state.control
    style = ("谨慎解释，必要时澄清一个关键点。"
             if value < .35 else
             "更直接、坚定地表达意愿和边界。"
             if value > .65 else
             "按当前情绪和人格自然表达。")
    return {"control": value, "control_style": style}

# Deltas describe the Bot's appraisal, never a copy of the speaker's feeling.
RULES = {
    "insult": (-0.14, 0.12, 0.14, 0.04),
    "praise": (0.12, 0.05, -0.04, -0.02),
    "constructive_criticism": (0.0, 0.03, -0.02, -0.01),
    # 能力被削弱的失望不是辱骂，不作为好感扣分依据。
    "disappointment": (-0.03, 0.02, 0.02, 0.0),
    "teaching": (0.06, 0.04, -0.03, -0.01),
    "surprise": (0.02, 0.12, 0.02, 0.01),
    # 对方难过/焦虑时更想靠近陪伴：社交需求上升，而不是跟着退开。
    "sadness": (0.0, 0.03, 0.02, 0.04),
    "anxiety": (0.0, 0.04, 0.03, 0.04),
    "joy": (0.08, 0.04, -0.02, -0.03),
    "care": (0.12, -0.02, -0.06, -0.06),
    "gratitude": (0.10, 0.02, -0.04, -0.05),
    "conflict": (-0.12, 0.12, 0.14, 0.04),
    "apology": (0.05, -0.04, -0.08, -0.02),
    "boundary_respected": (0.06, -0.02, -0.04, -0.02),
    "boundary_violated": (-0.08, 0.08, 0.12, 0.02),
    "promise_kept": (0.07, 0.01, -0.03, -0.02),
    "promise_broken": (-0.08, 0.04, 0.08, 0.02),
    "interaction": (0.0, 0.01, 0.0, -0.01),
    "reply_succeeded": (0.0, 0.0, 0.0, -0.02),
}
# 第三方插件自己完成、不经过 AstrBot 消息总线的事件（如 BiliBot 看完视频）。
# 类型 -> 允许生产者选择的信号；真正的四维增量仍由 RULES 统一维护。
# 新接入来源只在这里登记一行，不复制情绪增量表。
PRODUCER_EVENT_SIGNALS = {
    "video_evaluated": frozenset({"joy", "disappointment", "interaction"}),
}
# 主动消息点名用：只有这些信号代表“对方把 TA 的情绪带坏了”。
# sadness/anxiety 是求助，interaction/reply_succeeded 是中性的，都不算。
HOSTILE_SIGNALS = frozenset({
    "insult", "conflict", "boundary_violated", "promise_broken", "disappointment",
})
OBSERVATION_LABELS = {"sadness": "sad", "anxiety": "anxious", "joy": "happy"}


def hostile_stimulus(reason_codes) -> bool:
    """规则码里是否包含“把情绪带坏”的刺激；不推断模型细化与时间衰减。"""
    if not isinstance(reason_codes, (tuple, list)):
        return False
    return any(
        isinstance(code, str) and code.startswith("rule_")
        and code[len("rule_"):] in HOSTILE_SIGNALS
        for code in reason_codes
    )


_SELF_REPORTS = {
    "\u6211\u5f88\u96be\u8fc7": "sadness",
    "\u6211\u5f88\u4f24\u5fc3": "sadness",
    "\u6211\u6709\u70b9\u96be\u8fc7": "sadness",
    "\u6211\u5f88\u7126\u8651": "anxiety",
    "\u6211\u5f88\u5f00\u5fc3": "joy",
    "i am sad": "sadness", "i feel sad": "sadness",
    "i am anxious": "anxiety", "i am happy": "joy",
}
_NON_EVENTS = {"dream", "diary", "summary", "fact", "legacy_unknown", "observation"}


def _number(value: Any, name: str, low: float | None = None,
            high: float | None = None) -> float:
    try:
        # JSON guard scalars need every check, but no generic dispatch. Zero
        # budget rows decode as ints too; bool/subclasses retain the old path.
        kind = type(value)
        if kind is float or kind is int:
            if not math.isfinite(value) or (low is not None and value < low) or (
                high is not None and value > high
            ):
                raise ValueError(f"{name}: out of range")
            return value if kind is float else float(value)
        finite(value, name, low, high)
    except (OverflowError, TypeError) as exc:
        raise ValueError(f"{name}: expected finite number") from exc
    return float(value)


def _integer(value: Any, name: str, low: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low:
        raise ValueError(f"{name}: expected integer >= {low}")
    return value


@dataclass(frozen=True)
class EmotionPolicy:
    """Local rule parameters; changing the table/thresholds requires a version."""

    observation_ttl: float = 7200.0
    event_ttl: float = 7200.0
    # 幂等守卫只需覆盖宿主的重投与补发，不必等于事件寿命。窗口拉到 2 小时时，
    # 密集聊天（每小时数百条）会把 seen 顶到 max_events，此后每条消息都被
    # guard_capacity 拒收，情绪会冻结到旧事件自然过期为止（实测冻住 2 小时）。
    guard_ttl: float = 900.0
    half_lives: tuple[float, ...] = (1800.0, 1200.0, 2400.0, 3600.0)
    event_cap: float = 0.15
    similar_window: float = 300.0
    similar_limit: int = 3
    similar_budget: float = 0.30
    max_events: int = 192
    sensitivity: float = 1.0
    # 情绪强度增益：规则增量与闸门一起放大，默认 1.0 保持原有数值。
    rule_gain: float = 1.0

    @property
    def baseline(self) -> tuple[float, ...]:
        return BASELINE

    def __post_init__(self) -> None:
        for name in ("observation_ttl", "event_ttl", "guard_ttl", "similar_window"):
            _number(getattr(self, name), name, 1, 86400)
        if len(self.half_lives) != 4:
            raise ValueError("half_lives: expected four dimensions")
        for value in self.half_lives:
            _number(value, "half_life", 1, 86400)
        # 上限放到 0.30：intense 档位是 0.15 × 2.0。
        _number(self.event_cap, "event_cap", 0, 0.30)
        _number(self.similar_budget, "similar_budget", 0, 1)
        _number(self.sensitivity, "sensitivity", 0, 1)
        _number(self.rule_gain, "rule_gain", 0, 3)
        _integer(self.similar_limit, "similar_limit", 1)
        _integer(self.max_events, "max_events", 1)
        if self.max_events > 192:
            raise ValueError("max_events exceeds bounded state payload budget")


def emotion_policy(intensity: str = "normal") -> EmotionPolicy:
    """按情绪强度预设构造策略：三档只改增量与闸门，不碰衰减。"""
    gain = INTENSITY_PRESETS.get(intensity, INTENSITY_PRESETS["normal"])
    return EmotionPolicy(rule_gain=gain,
                         event_cap=round(DEFAULT_EVENT_CAP * gain, 4),
                         similar_budget=round(DEFAULT_SIMILAR_BUDGET * gain, 4))


def resolve_mode(*, enabled: bool = True, mode: str = "active",
                 conflict: bool = False) -> dict[str, Any]:
    if type(enabled) is not bool or type(conflict) is not bool:
        raise ValueError("enabled/conflict: expected bool")
    if mode not in ("active", "observe_only"):
        raise ValueError("mode: unsupported")
    effective = "observe_only" if conflict else mode
    return {
        "enabled": enabled, "mode": effective,
        "may_inject": enabled and effective == "active",
        "may_autonomous": enabled and effective == "active",
        "reason_codes": (() if enabled else ("disabled",))
        + (("owner_conflict",) if conflict else ()),
    }


def event_signals(event: Event) -> tuple[str, ...]:
    """Recognize only direct, complete first-person reports, not substrings."""
    if event.actor_role == ActorRole.BOT:
        if event.event_type == "bot_action_succeeded":
            return ("reply_succeeded",)
        allowed = PRODUCER_EVENT_SIGNALS.get(event.event_type)
        if allowed:
            return tuple(sorted(set(event.signals).intersection(allowed)))
        return ()
    if event.actor_role != ActorRole.HUMAN or event.event_type in _NON_EVENTS:
        return ()
    signals = set(event.signals).intersection(RULES).difference({"reply_succeeded"})
    from .appraisal import local_appraisals
    # Relationship-only labels do not invent new four-dimensional emotion weights.
    signals.update(set(local_appraisals(event.body)).intersection(RULES))
    text = event.body.casefold().strip().rstrip(".!\u3002\uff01")
    if text in _SELF_REPORTS:
        signals.add(_SELF_REPORTS[text])
    if "insult" in signals:
        signals.difference_update({"praise", "care", "gratitude", "joy",
                                   "constructive_criticism", "teaching", "apology"})
    return tuple(sorted(signals or {"interaction"}))


def _event_problem(event: Event, now: float, ttl: float) -> str | None:
    if not event.reliable_source:
        return "unreliable_source"
    if event.occurred_at > now:
        return "future_event"
    if now - event.occurred_at >= ttl:
        return "expired_event"
    if event.event_type in _NON_EVENTS or not event_signals(event):
        return "unsupported_event"
    if event.actor_role == ActorRole.HUMAN and (
        not event.context.account_id
        or not event.actor_id
        or event.actor_id != event.context.account_id
    ):
        return "actor_mismatch"
    if event.actor_role == ActorRole.BOT and event.actor_id != event.context.bot_id:
        return "actor_mismatch"
    return None


def _prepare_guard(runtime: Mapping[str, Any] | None, *, scope_key: str,
                   event: Event, now: float, updated_at: float, ttl: float,
                   window: float, max_events: int) -> tuple[dict[str, Any], str | None]:
    """Shared local accounting helper; copy inputs, fail closed at capacity."""
    raw = dict(runtime or {})
    if raw and (raw.get("version") != 1 or raw.get("scope_key") != scope_key):
        raise ValueError("runtime_scope_or_version_mismatch")
    last = _number(raw.get("last_event_at", updated_at), "last_event_at", 0)
    seen = []
    duplicate = False
    event_key = event.idempotency_key
    for item in raw.get("seen", ()):
        at = item["at"]
        # This full-history loop always has the same lower bound. Inline the
        # exact JSON-float checks; custom numbers retain _number's semantics.
        if type(at) is float:
            if not math.isfinite(at) or at < 0:
                raise ValueError("seen.at: out of range")
        else:
            at = _number(at, "seen.at", 0)
        if not isinstance(item["key"], str):
            raise ValueError("seen.key: expected string")
        if now - at < ttl:
            seen.append({"key": item["key"], "at": at})
            # Reuse the required validation scan; do not walk the same full
            # guard again. Even duplicate/expired rows are still validated.
            duplicate = duplicate or item["key"] == event_key
    stimuli = []
    for item in raw.get("stimuli", ()):
        at, amount = item["at"], item["amount"]
        if type(at) is float:
            if not math.isfinite(at) or at < 0:
                raise ValueError("stimulus.at: out of range")
        else:
            at = _number(at, "stimulus.at", 0)
        if type(amount) is float:
            if not math.isfinite(amount) or amount < 0:
                raise ValueError("stimulus.amount: out of range")
        else:
            amount = _number(amount, "stimulus.amount", 0)
        if not isinstance(item["key"], str):
            raise ValueError("stimulus.key: expected string")
        body_key = item.get("body_key")
        if body_key is not None and not isinstance(body_key, str):
            raise ValueError("stimulus.body_key: expected string")
        if now - at < window:
            stimuli.append({"key": item["key"], "at": at, "amount": amount,
                            "body_key": body_key})
    result = {"version": 1, "scope_key": scope_key, "last_event_at": last,
              "seen": seen, "stimuli": stimuli}
    if now < updated_at or now < last:
        return result, "clock_before_state"
    if duplicate:
        return result, "duplicate_event"
    if event.occurred_at < last:
        return result, "older_event"
    if len(seen) >= max_events or len(stimuli) >= max_events:
        return result, "guard_capacity"
    return result, None


def _stimulus_key(event: Event, family: str | None = None) -> str:
    # Use appraisal families, not caller-controlled message text or source IDs.
    return stable_key(event.context.account_key, event.actor_role,
                      (family,) if family else event_signals(event))


def _body_key(event: Event) -> str | None:
    text = unicodedata.normalize("NFKC", event.body[:4096]).casefold()
    normalized = "".join(character for character in text if character.isalnum())
    return stable_key(event.context.account_key, normalized) if normalized else None


def _stimulus_allowance(runtime: Mapping[str, Any], event: Event, *,
                        limit: int, budget: float, family: str | None = None) -> float:
    key, body = _stimulus_key(event, family), _body_key(event)
    rows = [r for r in runtime["stimuli"]
            if r["key"] == key or (body is not None and r.get("body_key") == body)]
    if len(rows) >= limit:
        return 0.0
    return max(0.0, budget - sum(r["amount"] for r in rows))


def _record_guard(runtime: dict[str, Any], event: Event, amount: float, *,
                  family: str | None = None) -> None:
    runtime["last_event_at"] = event.occurred_at
    runtime["seen"].append({"key": event.idempotency_key, "at": event.occurred_at})
    runtime["stimuli"].append({"key": _stimulus_key(event, family),
                               "at": event.occurred_at, "amount": amount,
                               "body_key": _body_key(event)})


def _prepare_joy_window(runtime: Mapping[str, Any] | None, now: float) -> list[list[float]]:
    """旧状态没有窗口时从空额度开始；只保留最多192条实际刺激变化。"""
    rows = (runtime or {}).get("joy_window", [])
    if not isinstance(rows, (list, tuple)) or len(rows) > 192:
        raise ValueError("joy_window: invalid bounded rows")
    retained = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError("joy_window: invalid row")
        at = _number(row[0], "joy_window.at", 0)
        delta = _number(row[1], "joy_window.delta",
                        -JOY_NEGATIVE_BUDGET, JOY_POSITIVE_BUDGET)
        if now - at < JOY_WINDOW_SECONDS:
            retained.append([at, delta])
    return retained


def _targets_bot(event: Event) -> bool:
    # 私聊默认指向bot；原生明确指向其他人优先。群里的“你”不足以证明对象。
    return "native_other_target" not in event.signals and (
        event.context.scene_kind == "private"
        or bool(set(event.signals) & {"native_bot_mention", "native_bot_reply"}))


def _joy(values) -> float:
    return max(0.0, values[0]) * (1 - 0.35 * values[2])


def _limit_joy(base: BotAffect, values: tuple[float, ...], event: Event,
               signals: tuple[str, ...], rows: list[list[float]], *, late_decay: float):
    """在最终显示值上限幅，防止降压力或模型细化绕过开心方向与预算。"""
    before = _joy(tuple(getattr(base, name) for name in DIMENSIONS))
    proposed = _joy(values)
    direction = sum(RULES[signal][0] for signal in signals)
    reasons = []
    if event.actor_role == ActorRole.HUMAN and not _targets_bot(event):
        target = before
        reasons.append("joy_target_unknown")
    elif direction == 0:
        target = before
        reasons.append("joy_neutral")
    else:
        target = max(before, proposed) if direction > 0 else min(before, proposed)
    positive = max(0.0, JOY_POSITIVE_BUDGET - sum(max(0.0, row[1]) for row in rows))
    negative = max(0.0, JOY_NEGATIVE_BUDGET - sum(max(0.0, -row[1]) for row in rows))
    if len(rows) >= 192:
        positive = negative = 0.0  # 不丢弃尚未过期的额度记录。
    # 迟到事件的单次额度也先衰减，不能靠最终限幅把旧消息重新顶成满额。
    rise = min(positive, JOY_POSITIVE_BUDGET * late_decay)
    fall = min(negative, JOY_NEGATIVE_BUDGET * late_decay)
    limited = max(0.0, min(1.0, max(before - fall, min(before + rise, target))))
    if abs(limited - target) > 1e-12:
        reasons.append("joy_window_limited")
    pleasure, arousal, stress, need = values
    if limited > 0:
        # joy=positive_pleasure*(1-.35*stress)。饱和状态必要时收窄压力增量，
        # 保证补偿愉悦不会超过1；其余维度仍保留规则的合理变化。
        stress = min(stress, max(0.0, (1 - limited) / 0.35))
        pleasure = min(1.0, limited / (1 - 0.35 * stress))
    else:
        pleasure = min(0.0, pleasure)
    return (pleasure, arousal, stress, need), reasons, before, _joy(
        (pleasure, arousal, stress, need)) - before, positive, negative


def _source(event: Event, *, expires_at: float) -> EvidenceRef:
    return EvidenceRef(
        provider=event.producer, source_id=event.source_id, context=event.context,
        subject_id=event.actor_id, holder_id=event.actor_id,
        kind=(ContentKind.INTERACTION if event.actor_role == ActorRole.HUMAN
              else ContentKind.BOT_ACTION),
        occurred_at=event.occurred_at, expires_at=expires_at,
    )


def _labels(values: tuple[float, ...], *, concern: bool = False) -> tuple[str, ...]:
    pleasure, arousal, stress, social_need = values
    labels = []
    if stress >= 0.55:
        labels.append("strained")
    elif stress >= 0.12:
        labels.append("tense")
    if concern:
        labels.append("concerned")
    if pleasure >= 0.15:
        labels.append("content")
    elif pleasure <= -0.20:
        labels.append("subdued")
    if arousal >= 0.65:
        labels.append("alert")
    if social_need >= 0.65:
        labels.append("seeking_company")
    return tuple(labels or ["calm"])


def decay_affect(state: BotAffect, *, now: float,
                 policy: EmotionPolicy = EmotionPolicy(),
                 drift: tuple[float, ...] | None = None) -> BotAffect:
    """按半衰期回落到基准；``drift`` 是环境（天气）对回落目标的附加偏移。

    drift 只改「往哪回落」，不改当前值，因此是幂等的：同一时刻重算结果一致，
    不会像事件增量那样每条消息累加。传 None 时行为与旧版完全相同。

    基准被轮询写过（``baseline_refined``）时，基准自身也随这段流逝时间按
    ``BASELINE_HALF_LIFE`` 向默认值回归，回归后的基准随状态写回；分步回归与
    一次回归结果相同，何时落库不影响读数。没写过时与旧行为逐位相同。
    """
    _number(now, "now", 0)
    if now <= state.updated_at:
        return state
    elapsed = now - state.updated_at
    bases = baseline_values(state, policy.baseline)
    if state.baseline_refined:
        fade = 2 ** (-elapsed / BASELINE_HALF_LIFE)
        bases = tuple(default + (base - default) * fade
                      for base, default in zip(bases, policy.baseline))
    targets = bases
    if drift is not None:
        if len(drift) != len(DIMENSIONS):
            raise ValueError("drift: expected four dimensions")
        targets = tuple(
            min(1.0, max(-1.0 if name == "pleasure" else 0.0, base + _number(offset, "drift")))
            for name, base, offset in zip(DIMENSIONS, bases, drift)
        )
    values = tuple(
        baseline + (getattr(state, name) - baseline) * 2 ** (-elapsed / half_life)
        for name, baseline, half_life in zip(DIMENSIONS, targets, policy.half_lives)
    )
    evidence = tuple(ref for ref in state.evidence
                     if ref.expires_at is not None and ref.expires_at > now)
    concern = "appraisal_concern" in state.reason_codes and bool(evidence)
    return BotAffect(**dict(zip(DIMENSIONS, values)), updated_at=now,
                     labels=_labels(values, concern=concern), evidence=evidence,
                     reason_codes=(("appraisal_concern", "time_decay") if concern
                                   else ("time_decay",)),
                     rule_version=RULE_VERSION, control=control_value(state, now),
                     control_at=now,
                     **_baseline_fields(state, bases if state.baseline_refined else None))


def observe_human(event: Event, *, now: float,
                  previous: HumanObservation | None = None,
                  policy: EmotionPolicy = EmotionPolicy(),
                  context_observations: bool = False) -> HumanObservation | None:
    _number(now, "now", 0)
    if previous is not None and previous.subject_id != event.actor_id:
        raise ValueError("observation_subject_mismatch")
    if previous is not None and any(
        ref.context.account_key != event.context.account_key for ref in previous.evidence
    ):
        raise ValueError("observation_scope_mismatch")
    if previous is not None and previous.expires_at <= now:
        previous = None
    if (event.actor_role != ActorRole.HUMAN
            or _event_problem(event, now, min(policy.event_ttl, policy.observation_ttl))
            or (previous is not None and event.occurred_at <= previous.occurred_at)):
        return previous
    labels = tuple(OBSERVATION_LABELS[s] for s in event_signals(event)
                   if s in OBSERVATION_LABELS)
    if context_observations:
        from .context_emotion import human_labels
        labels = tuple(dict.fromkeys((*labels, *human_labels(event.body))))
    if not labels or event.confidence == 0:
        return previous
    expires_at = event.occurred_at + policy.observation_ttl
    return HumanObservation(
        subject_id=event.actor_id, labels=labels, confidence=event.confidence,
        occurred_at=event.occurred_at, expires_at=expires_at,
        evidence=(_source(event, expires_at=expires_at),),
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _model_delta(value: Any, cap: float) -> tuple[float, ...]:
    if isinstance(value, str):
        if len(value) > 4096:
            raise ValueError("model_output_too_long")
        text = value.strip()
        if text.startswith("```json\n") and text.endswith("\n```"):
            text = text[8:-4]
        value = json.loads(text, object_pairs_hook=_unique_object)
    if not isinstance(value, Mapping) or set(value) - {
            "rule_version", "delta", "confidence", "control"}:
        raise ValueError("model_schema")
    if value.get("rule_version") not in (RULE_VERSION, "emotion-2", "emotion-1"):
        raise ValueError("model_version")
    delta = value.get("delta")
    if not isinstance(delta, Mapping) or not delta or set(delta) - set(DIMENSIONS):
        raise ValueError("model_delta_schema")
    confidence = _number(value.get("confidence", 1), "model_confidence", 0, 1)
    return tuple(_number(delta.get(name, 0), name, -cap, cap) * confidence
                 for name in DIMENSIONS)


def apply_emotion(
    state: BotAffect, event: Event, *, now: float,
    observation: HumanObservation | None = None,
    relationship: Relationship | None = None, night: NightState | None = None,
    runtime: Mapping[str, Any] | None = None, model_suggestion: Any = None,
    policy: EmotionPolicy = EmotionPolicy(), enabled: bool = True,
    mode: str = "active", conflict: bool = False,
    context_observations: bool = False,
) -> dict[str, Any]:
    """Return typed snapshots, JSON runtime and trace; never commit or send.

    ``runtime`` belongs to context.scope_key, observation to context.account_key.
    may_autonomous is mode eligibility only, not permission to bypass hard gates.
    """
    _number(now, "now", 0)
    control = resolve_mode(enabled=enabled, mode=mode, conflict=conflict)
    if any(ref.context.scope_key != event.context.scope_key for ref in state.evidence):
        raise ValueError("affect_scope_mismatch")
    if observation is not None and any(
        ref.context.account_key != event.context.account_key for ref in observation.evidence
    ):
        raise ValueError("observation_scope_mismatch")
    base = decay_affect(state, now=now, policy=policy) if enabled else state
    result = {
        "affect": base, "observation": observation, "runtime": dict(runtime or {}),
        "applied": False, "control": control, "reason_codes": (),
        "trace": {"event_key": event.idempotency_key, "event_id": event.event_id,
                  "occurred_at": event.occurred_at, "processed_at": now,
                  "holder_id": event.context.bot_id, "subject_id": event.actor_id,
                  "confidence": event.confidence, "rule_version": RULE_VERSION,
                  "before": to_dict(state), "after": to_dict(base)},
    }
    if not enabled:
        result["reason_codes"] = ("disabled",)
        return result
    if observation is not None:
        if observation.subject_id != event.context.account_id:
            raise ValueError("observation_subject_mismatch")
        if observation.expires_at <= now:
            result["observation"] = None
    problem = _event_problem(event, now, policy.event_ttl)
    if problem:
        result["reason_codes"] = (problem,)
        return result
    guard, problem = _prepare_guard(
        runtime, scope_key=event.context.scope_key, event=event, now=now,
        updated_at=state.updated_at, ttl=policy.guard_ttl,
        window=policy.similar_window, max_events=policy.max_events,
    )
    # _prepare_guard也供好感度使用；仅在情绪路径恢复本窗口，保留旧守卫契约。
    guard["joy_window"] = _prepare_joy_window(runtime, now)
    result["runtime"] = guard
    if problem:
        result["reason_codes"] = (problem,)
        return result
    allowance = _stimulus_allowance(guard, event, limit=policy.similar_limit,
                                    budget=policy.similar_budget)
    if allowance <= 0:
        _record_guard(guard, event, 0.0)
        result["reason_codes"] = ("similar_stimulus_limited",)
        return result
    signals = event_signals(event)
    weight = event.confidence * policy.sensitivity
    if relationship is not None:
        weight *= 0.75 + 0.25 * relationship.normalized
    if relationship is not None and relationship.score >= 760 and set(signals) & {
            "sadness", "anxiety", "care"}:
        weight *= 2  # 亲近加倍关怀；单事件情绪上限仍然有效，不双倍刷好感。
    delta = [sum(RULES[s][i] for s in signals) * weight * policy.rule_gain
             for i in range(4)]
    reasons = ["rule_" + signal for signal in signals]
    if model_suggestion is not None:
        try:
            refinement = _model_delta(model_suggestion, policy.event_cap)
            if set(signals) <= {"sadness", "anxiety"} and refinement[0] < 0:
                raise ValueError("observation_is_not_bot_pleasure")
            delta = [d + r * weight * 0.5 for d, r in zip(delta, refinement)]
            reasons.append("model_refined")
        except (ValueError, TypeError, OverflowError, RecursionError):
            reasons.append("model_invalid_rule_fallback")
    if (sum(RULES[s][0] for s in signals) == 0
            or (event.actor_role == ActorRole.HUMAN and not _targets_bot(event))):
        delta[0] = 0.0  # 无明确开心方向时，模型不能凭空增减愉悦。
    if night is not None and delta[1] > 0:
        delta[1] *= 0.5 + night.energy / 200.0
    delta = [max(-policy.event_cap, min(policy.event_cap, d)) for d in delta]
    magnitude = max(abs(d) for d in delta)
    scale = min(1.0, allowance / magnitude) if magnitude else 1.0
    # A late but still fresh event arrives already decayed, not freshly revived.
    delta = [d * scale * 2 ** (-(now - event.occurred_at) / half_life)
             for d, half_life in zip(delta, policy.half_lives)]
    values = tuple(max(-1.0 if name == "pleasure" else 0.0,
                       min(1.0, getattr(base, name) + d))
                   for name, d in zip(DIMENSIONS, delta))
    values, joy_reasons, joy_before, joy_delta, positive, negative = _limit_joy(
        base, values, event, signals, guard["joy_window"],
        late_decay=2 ** (-(now - event.occurred_at) / policy.half_lives[0]))
    reasons.extend(joy_reasons)
    if abs(joy_delta) > 1e-12:
        # 按实际处理时刻记账：迟到消息也不能立即释放刚使用的额度。
        # 显示值相减可产生0.050000000000000044；写入时夹取机器舍入尾差，
        # 以免下一条消息被严格JSON数值校验拒收。
        guard["joy_window"].append([now, max(-JOY_NEGATIVE_BUDGET,
                                             min(JOY_POSITIVE_BUDGET, joy_delta))])
    result["trace"]["joy"] = {
        "before_stimulus": joy_before, "after_stimulus": _joy(values),
        "stimulus_delta": joy_delta, "positive_remaining_before": positive,
        "negative_remaining_before": negative, "window_seconds": JOY_WINDOW_SECONDS,
    }
    amount = magnitude * scale
    _record_guard(guard, event, amount)
    concern = bool(set(signals) & {"sadness", "anxiety"}) and weight > 0
    if concern:
        reasons.append("appraisal_concern")
    evidence = ((_source(event, expires_at=event.occurred_at + policy.event_ttl),)
                if weight > 0 else base.evidence)
    affect = BotAffect(**dict(zip(DIMENSIONS, values)), updated_at=now,
                       labels=_labels(values, concern=concern), evidence=evidence,
                       reason_codes=tuple(reasons), rule_version=RULE_VERSION,
                       # 底气与四维分开走：规则改情绪时不重置模型写下的底气。
                       control=base.control, control_at=base.control_at,
                       **_baseline_fields(base))
    result.update(
        affect=affect,
        observation=observe_human(event, now=now, previous=result["observation"],
                                  context_observations=context_observations,
                                  policy=policy) if event.actor_role == ActorRole.HUMAN
        else result["observation"],
        applied=amount > 0, reason_codes=tuple(reasons),
    )
    result["trace"]["after"] = to_dict(affect)
    return result


def expression_context(
    state: BotAffect, observation: HumanObservation | None, *, now: float,
    enabled: bool = True, mode: str = "active", conflict: bool = False,
    policy: EmotionPolicy = EmotionPolicy(),
    context_emotions: tuple | list = (),
) -> dict[str, Any]:
    """Separate holders in structured hints; contains no copied persona/prompt."""
    _number(now, "now", 0)
    if not resolve_mode(enabled=enabled, mode=mode, conflict=conflict)["may_inject"]:
        return {}
    state = decay_affect(state, now=now, policy=policy)
    value = {
        "namespace": "livingEmotion",
        "bot": {"holder": "bot", **{name: getattr(state, name) for name in DIMENSIONS},
                "labels": state.labels, **control_expression(state)},
        "human_observation": (
            {"holder": observation.subject_id, "labels": observation.labels,
             "confidence": observation.confidence, "expires_at": observation.expires_at}
            if observation is not None and observation.occurred_at <= now < observation.expires_at
            else None),
    }
    if context_emotions:
        value["bot"]["context_emotions"] = list(context_emotions)[:2]
    return value


def serialize_expression(value: dict, *, limit: int = 4000) -> str:
    """Keep JSON whole when optional state or authored descriptions exceed budget."""
    from copy import deepcopy
    from ..contracts import canonical_json
    value = deepcopy(value)
    bot = value.get("bot", {})
    if len(canonical_json(bot.get("context_emotions", []))) > 512:
        bot.pop("context_emotions", None)
    encoded = canonical_json(value)
    if len(encoded) <= limit:
        return encoded
    bot.pop("context_emotions", None)
    for chars in (256, 128, 64, 0):
        relation = value.get("relationship", {})
        if isinstance(relation.get("description"), str):
            relation["description"] = relation["description"][:chars]
        if isinstance(value.get("daily_emotions_note"), str):
            value["daily_emotions_note"] = value["daily_emotions_note"][:chars]
        encoded = canonical_json(value)
        if len(encoded) <= limit:
            return encoded
    raise ValueError("expression_budget_exceeded")
