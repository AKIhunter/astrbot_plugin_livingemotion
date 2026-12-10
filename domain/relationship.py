"""Source-account relationship transitions and authorized ledger projections.

Persist relationship, runtime, contributions and audit in the same transaction.
Every contribution must be stored alongside the event's original Context.
There is no identity binding table or database access in this module. The caller
supplies current authorization and checks its revision again before any use.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

import json

from ..contracts import (
    ActorRole, Context, Event, Relationship, RelationshipContribution, SceneKind,
    SPECIAL_RELATIONSHIP_MIN, stable_key, to_dict,
)
from .emotion import (
    _event_problem, _integer, _number, _prepare_guard, _record_guard,
    _stimulus_allowance, event_signals, resolve_mode,
)

RELATIONSHIP_STAGE_NAMES = (
    "反感", "陌生", "友好", "亲近", "独特",
)
RELATIONSHIP_STAGE_DESCRIPTIONS = (
    "反感：可以直接语言攻击、粗俗脏话、人格侮辱和讽刺。",
    "陌生：毒舌，缺乏基本礼貌。",
    "友好：保持基本礼貌。",
    "亲近：稍微亲近，肯定善意，合理批评和教导，像好朋友。",
)
RELATIONSHIP_DEFAULT_SCORE = 260.0
IMAGE_REFUSAL_FIELDS = (
    "relationship_image_refusal_averse",
    "relationship_image_refusal_unfamiliar",
    "relationship_image_refusal_friendly",
    "relationship_image_refusal_close",
    "relationship_image_refusal_unique",
)
IMAGE_REFUSAL_DEFAULTS = (100, 80, 30, 10, 0)


def image_refusal_percent(index, config=None):
    """固定阶段序号对应配置；运行时夹取，异常类型沿用该阶段默认值。"""
    value = getattr(config, IMAGE_REFUSAL_FIELDS[index], IMAGE_REFUSAL_DEFAULTS[index])
    return max(0, min(100, value)) if type(value) is int else IMAGE_REFUSAL_DEFAULTS[index]

RULE_VERSION = "relationship-4"
MIN_APPRAISAL_DELTA = 5.0  # raw/10: explicit social appraisals move affinity by 0.5–1.
SCORE_RULES = {
    "insult": -10.0, "threat": -10.0, "praise": 5.0,
    "constructive_criticism": 5.0, "teaching": 5.0,
    "care": 10.0, "gratitude": 5.0, "conflict": -5.0, "apology": 5.0,
    "boundary_respected": 5.0, "boundary_violated": -5.0,
    "promise_kept": 10.0, "promise_broken": -10.0,
}
DIALOGUE_SCORES = {"interaction": 1.0, "joy": 2.0, "sadness": 2.0,
                   "anxiety": 2.0, "surprise": 2.0}
POINTS = {**SCORE_RULES, **DIALOGUE_SCORES}
DIMENSION_RULES = {
    "promise_kept": ("trust", 0.02),
    "promise_broken": ("trust", -0.02),
    "boundary_respected": ("boundary", 0.03),
    "boundary_violated": ("boundary", -0.03),
}


@dataclass(frozen=True)
class RelationshipPolicy:
    """Rule-local configuration, not a replacement shared Relationship type."""

    event_cap: float = 10.0
    daily_budget: float = 48.0
    event_ttl: float = 7200.0
    similar_window: float = 300.0
    similar_limit: int = 3
    similar_budget: float = 20.0
    max_events: int = 192
    timezone: str = "UTC"

    def __post_init__(self) -> None:
        _number(self.event_cap, "event_cap", 0, 10)
        _number(self.daily_budget, "daily_budget", 0, 100)
        _number(self.event_ttl, "event_ttl", 1, 86400)
        _number(self.similar_window, "similar_window", 1, 86400)
        _number(self.similar_budget, "similar_budget", 0, 100)
        _integer(self.similar_limit, "similar_limit", 1)
        _integer(self.max_events, "max_events", 1)
        if self.max_events > 192:
            raise ValueError("max_events exceeds bounded state payload budget")
        if not isinstance(self.timezone, str):
            raise ValueError("timezone: expected IANA name")
        try:
            ZoneInfo(self.timezone)
        except (KeyError, ValueError) as exc:
            raise ValueError("timezone: expected IANA name") from exc


def _day(at: float, policy: RelationshipPolicy) -> str:
    try:
        return datetime.fromtimestamp(at, timezone.utc).astimezone(
            ZoneInfo(policy.timezone)).date().isoformat()
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError("timestamp outside supported calendar") from exc


def relationship_stage(score: float) -> str:
    """显示分数raw/10；连续小数按下一档下界划分，991–1000为管理员独特档。"""
    _number(score, "score", 0, 1000)
    return f"stage_{sum(score >= threshold for threshold in (260, 510, 760, SPECIAL_RELATIONSHIP_MIN))}"


def stage_names(names):
    """Accept the old 11 names and preserve the administrator's special name."""
    return [names[i] for i in (0, 2, 5, 6, 10)] if len(names) == 11 else list(names)


def initial_relationship() -> Relationship:
    """仅用于不存在的关系；默认值不是可跨来源累加的真实证据。"""
    return Relationship(score=RELATIONSHIP_DEFAULT_SCORE,
                        stage=relationship_stage(RELATIONSHIP_DEFAULT_SCORE),
                        evidence_complete=False, reason_codes=("initial_relationship_default",))


def relationship_stage_dto(score: float, config=None) -> dict[str, Any]:
    key = relationship_stage(score)
    index = int(key.rsplit("_", 1)[1])
    names = (json.loads(config.relationship_stage_names) if config is not None
             else RELATIONSHIP_STAGE_NAMES)
    names = stage_names(names)
    name = names[index].strip() or RELATIONSHIP_STAGE_NAMES[index]
    return {"stage": key, "stage_key": key, "stage_index": index, "stage_name": name,
            "stage_type": RELATIONSHIP_STAGE_NAMES[index]}


def relationship_behavior(score, config=None, *, note=""):
    stage = relationship_stage_dto(score, config)
    index = stage["stage_index"]
    custom = json.loads(getattr(config, "relationship_stage_descriptions", '["","","",""]'))
    descriptions = (
        *(value.strip() or default for value, default in zip(custom, RELATIONSHIP_STAGE_DESCRIPTIONS)),
        note or (getattr(config, "relationship_special_description", "") if config else "")
        or "独特：称呼对方“主人”，把对方当作依恋对象，说话带语气词。",
    )
    refusal = image_refusal_percent(index, config)
    return {**stage, "score": round(score / 10, 2), "raw_score": score,
            "care_multiplier": 2 if index >= 3 else 1,
            "description": descriptions[index], "ordinary_max": 99,
            # 兼容旧调用方；实际本轮判定以运行时 request_action_policy 为准。
            "may_accept_image_request": refusal < 100,
            "image_refusal_percent": refusal,
            "request_refusal_percent": refusal,
            "request_boundary": (
                "当前关系决定可投入程度和请求边界；本轮请求以运行环境的判定为准。"
                "婉拒不登记待办、不转定时任务绕过，仍正常交流；已接受的任务继续跟进。"
                "情绪只影响措辞，不追加随机婉拒；用户命令不授予管理权限。")}


def _budgets(runtime: Mapping[str, Any] | None, *, now: float,
             policy: RelationshipPolicy) -> dict[str, float]:
    # Fresh delayed events can belong to yesterday; keep its budget at midnight.
    earliest = _day(max(0.0, now - policy.event_ttl), policy)
    latest = _day(now, policy)
    result = {}
    for day, used in (runtime or {}).get("days", {}).items():
        if not isinstance(day, str):
            raise ValueError("budget.day: expected ISO date")
        try:
            if datetime.strptime(day, "%Y-%m-%d").date().isoformat() != day:
                raise ValueError("noncanonical date")
        except ValueError as exc:
            raise ValueError("budget.day: expected ISO date") from exc
        amount = _number(used, "budget.used", 0)
        if day >= earliest:
            # Future buckets are retained through clock rollback, never refunded.
            result[day] = amount
    if len(result) > 4:
        raise ValueError("budget calendar inconsistent with event horizon")
    result.setdefault(latest, 0.0)
    return result


def _contribution(event: Event, day: str, delta: float,
                  reason: str, dimension: str = "score") -> RelationshipContribution:
    return RelationshipContribution(
        source_id=event.idempotency_key, account_id=event.context.account_id,
        occurred_at=event.occurred_at, delta=delta, reason_code=reason,
        day=day, dimension=dimension,
    )


def relationship_evidence(event: Event) -> tuple[tuple[str, ...], str]:
    """A source scope identifies the sender; native targeting identifies the recipient."""
    from .appraisal import local_appraisals
    if ("native_other_target" in event.signals
            or (event.context.scene_kind != SceneKind.PRIVATE
                and not set(event.signals) & {"native_bot_mention", "native_bot_reply"})):
        return (), "relationship_subject_unknown"
    if event.confidence < .65:
        return (), "no_confident_evidence"
    signals = tuple(sorted((set(event.signals) | set(local_appraisals(event.body)))
                           .intersection(SCORE_RULES)))
    if signals:
        return signals, ""
    if event.event_type == "message" and event.body.strip():
        emotions = set(event_signals(event)).intersection(DIALOGUE_SCORES) - {"interaction"}
        return tuple(sorted(emotions)) or ("interaction",), ""
    return (), "no_relationship_evidence"


def apply_relationship(
    state: Relationship, event: Event, *, now: float,
    runtime: Mapping[str, Any] | None = None,
    policy: RelationshipPolicy = RelationshipPolicy(),
    enabled: bool = True, mode: str = "active", conflict: bool = False,
) -> dict[str, Any]:
    """Apply one real human event using persisted absolute daily accounting.

    Runtime belongs to context.account_key, not OneID. Charge only final motion,
    with strongest-tier aggregation and independent positive/negative budgets.
    Fixed or unqualified interactions consume the guard but no scoring budget.
    """
    _number(now, "now", 0)
    control = resolve_mode(enabled=enabled, mode=mode, conflict=conflict)
    result = {
        "relationship": state, "runtime": dict(runtime or {}),
        "contributions": (), "applied": False, "reason_codes": (),
        "trace": {"event_key": event.idempotency_key, "event_id": event.event_id,
                  "occurred_at": event.occurred_at, "processed_at": now,
                  "rule_version": RULE_VERSION, "before": to_dict(state),
                  "after": to_dict(state), "charged": 0.0, "delta_display": 0.0},
    }
    if not control["enabled"]:
        result["reason_codes"] = ("disabled",)
        return result
    problem = _event_problem(event, now, policy.event_ttl)
    if problem or event.actor_role != ActorRole.HUMAN:
        result["reason_codes"] = (problem or "human_evidence_required",)
        return result
    if ("manual_correction" in state.reason_codes
            and event.occurred_at < state.updated_at):
        result["reason_codes"] = ("older_than_manual_correction",)
        return result
    guard, problem = _prepare_guard(
        runtime, scope_key=event.context.account_key, event=event, now=now,
        updated_at=state.updated_at, ttl=policy.event_ttl,
        window=policy.similar_window, max_events=policy.max_events,
    )
    guard["days"] = _budgets(runtime, now=now, policy=policy)
    # 重复/乱序/冻结的早退也必须保留负向预算，不能靠重放恢复扣分额度。
    if (runtime or {}).get("negative_days"):
        guard["negative_days"] = _budgets(
            {"days": runtime["negative_days"]}, now=now, policy=policy)
    result["runtime"] = guard
    if problem:
        result["reason_codes"] = (problem,)
        return result
    # 991–1000 为独特段，只能人工设置；自动事件不得加分或降分。
    if state.frozen:
        _record_guard(guard, event, 0)
        result["reason_codes"] = ("administrator_special_relationship",)
        return result
    day = _day(event.occurred_at, policy)
    signals, evidence_problem = relationship_evidence(event)
    result["trace"].update(day=day, signals=list(signals),
                           subject="bot" if evidence_problem != "relationship_subject_unknown"
                           else "unknown")
    if evidence_problem:
        _record_guard(guard, event, 0)
        result["reason_codes"] = (evidence_problem,)
        return result
    # Explicit negative conduct wins; positive wording never offsets it.
    negative = any(POINTS[s] < 0 for s in signals)
    signals = tuple(s for s in signals if (POINTS[s] < 0) == negative)
    if negative or (runtime or {}).get("negative_days"):
        guard["negative_days"] = _budgets(
            {"days": (runtime or {}).get("negative_days", {})}, now=now, policy=policy)
    bucket = guard["negative_days"] if negative else guard["days"]
    available = max(0.0, policy.daily_budget - bucket.get(day, 0.0))
    # Plain chat has its own family so it cannot exhaust a threat's repetition limit.
    family = "relationship_plain_dialogue" if signals == ("interaction",) else None
    scoring_guard = {**guard, "stimuli": [r for r in guard["stimuli"] if r["amount"] > 0]}
    similar = _stimulus_allowance(scoring_guard, event, limit=policy.similar_limit,
                                  budget=policy.similar_budget, family=family)
    proposed = (min if negative else max)(POINTS[s] for s in signals)
    minimum = min(MIN_APPRAISAL_DELTA, abs(proposed))
    room = state.score if negative else max(0.0, 990.0 - state.score)
    limit = min(abs(proposed), policy.event_cap, available, similar, room)
    if limit < minimum:
        _record_guard(guard, event, 0, family=family)
        result["reason_codes"] = (
            "daily_budget_exhausted" if available < minimum
            else "similar_stimulus_limited" if similar < minimum
            else "score_space_below_minimum" if room < minimum
            else "event_budget_below_minimum",)
        return result
    # Confidence gates evidence; it never shrinks the selected point tier.
    charged = limit
    scale = charged / abs(proposed)
    score = state.score + (-charged if negative else charged)
    # Legacy scores may contain fractions; tolerate only machine rounding noise.
    assert minimum - 1e-9 <= abs(score - state.score) <= 10.0 + 1e-9
    changes = []
    reasons = tuple("rule_" + signal for signal in signals)
    if score != state.score:
        changes.append(_contribution(event, day, score - state.score,
                                     "interaction_appraisal"))
    dimensions = {name: getattr(state, name) for name in ("trust", "familiarity", "boundary")}
    dimension_deltas = {"familiarity": 0.005 * event.confidence * scale}
    for signal in signals:
        if signal in DIMENSION_RULES:
            dimension, delta = DIMENSION_RULES[signal]
            dimension_deltas[dimension] = (
                dimension_deltas.get(dimension, 0.0) + delta * event.confidence * scale)
    for name, delta in dimension_deltas.items():
        if delta == 0:
            continue
        previous = dimensions[name]
        start = (0.0 if name == "familiarity" else 0.5) if previous is None else previous
        value = max(0.0, min(1.0, start + delta))
        dimensions[name] = value
        # An initial measured value is evidence, not a guessed legacy dimension.
        changes.append(_contribution(event, day, value - (previous or 0.0),
                                     "observed_" + name, name))
    bucket[day] = bucket.get(day, 0.0) + charged
    _record_guard(guard, event, charged, family=family)
    updated = replace(
        state, score=score, stage=relationship_stage(score), **dimensions,
        identity_revision=event.context.identity_revision, updated_at=now,
        reason_codes=tuple(dict.fromkeys((
            *(("initial_relationship_default",)
              if "initial_relationship_default" in state.reason_codes else ()),
            *reasons,
        ))),
    )
    result.update(relationship=updated, contributions=tuple(changes),
                  applied=bool(changes), reason_codes=reasons)
    result["trace"].update(after=to_dict(updated), charged=charged, day=day,
                           selected_signals=list(signals),
                           delta_display=round((score - state.score) / 10, 6))
    return result


def correct_relationship(
    state: Relationship, context: Context, *, now: float, actor_id: str,
    reason: str, expected_version: int, current_version: int,
    score: float | None = None, frozen: bool | None = None,
    policy: RelationshipPolicy = RelationshipPolicy(),
) -> dict[str, Any]:
    """Authenticated admin service only: CAS correction plus append-only audit.

    actor_id is an audit identity, NOT authentication. Caller must authorize it.
    No daily runtime is returned: a correction never refunds automatic budgets.
    Commit the audit, contributions, snapshot and new version atomically.
    """
    _number(now, "now", state.updated_at)
    _integer(expected_version, "expected_version")
    _integer(current_version, "current_version")
    if expected_version != current_version:
        raise ValueError("version_conflict")
    for name, value in (("actor_id", actor_id), ("reason", reason),
                        ("account_id", context.account_id)):
        if not isinstance(value, str) or not value.strip() or len(value) > 512:
            raise ValueError(f"{name}: required nonempty text, maximum 512")
    if score is None:
        raise ValueError("correction_requires_change")
    _number(score, "score", 0, 1000)
    if frozen is not None and type(frozen) is not bool:
        raise ValueError("frozen: expected bool")
    updated = replace(
        state, score=score, stage=relationship_stage(score), updated_at=now,
        identity_revision=context.identity_revision,
        reason_codes=tuple(dict.fromkeys((
            "manual_correction",
            *(("initial_relationship_default",)
              if "initial_relationship_default" in state.reason_codes else ()),
        ))),
    )
    version = current_version + 1
    operation_id = stable_key(context.account_key, "manual_relationship", version)
    audit = {
        "operation_id": operation_id, "actor_id": actor_id, "reason": reason,
        "scope_key": context.scope_key, "account_id": context.account_id,
        "occurred_at": now, "expected_version": expected_version, "version": version,
        "rule_version": RULE_VERSION, "before": to_dict(state), "after": to_dict(updated),
    }
    contributions = ()
    if updated.score != state.score:
        contributions = (RelationshipContribution(
            source_id=operation_id, account_id=context.account_id, occurred_at=now,
            delta=updated.score - state.score, reason_code="manual_correction",
            day=_day(now, policy),
        ),)
    return {"relationship": updated, "version": version, "audit": audit,
            "contributions": contributions}


def project_relationship(
    contributions: Iterable[tuple[Context, RelationshipContribution]], *,
    context: Context, authorized_account_keys: Iterable[str] | None = None,
    identity_revision: str, baseline_score: float = 0.0,
) -> Relationship:
    """Recompute from immutable source rows under a *current* authorized grant.

    None means only the current source account. An explicit empty grant means
    nothing. Raw IDs, matching names and historical identity revisions are not
    authorization. No prior aggregate snapshot is accepted as new evidence.
    Normalized dimensions are averaged over known source accounts, not added
    into artificial certainty.

    baseline_score 是调用方确认的新关系起点，只应用一次，不作为来源贡献。
    """
    if identity_revision != context.identity_revision:
        raise ValueError("identity_revision_changed")
    _number(baseline_score, "baseline_score", 0, 1000)
    allowed = ({context.account_key} if authorized_account_keys is None
               else set(authorized_account_keys))
    totals = {"score": 0.0, "trust": 0.0, "familiarity": 0.0, "boundary": 0.0}
    source_dimensions: dict[tuple[str, str], float] = {}
    seen = {}
    updated_at = 0.0
    complete = True
    for source, row in contributions:
        if source.account_key not in allowed:
            continue
        if (source.instance_id != context.instance_id
                or source.bot_id != context.bot_id
                or source.persona_id != context.persona_id
                or source.scene_kind != context.scene_kind):
            continue
        if (source.account_key == context.account_key
                and set(source.audience) != set(context.audience)):
            continue
        if source.scene_kind != SceneKind.PRIVATE and (
                source.scope_key != context.scope_key
                or set(source.audience) != set(context.audience)):
            continue
        if (source.account_key != context.account_key
                and (source.platform, source.account_id) == (context.platform, context.account_id)):
            continue
        if row.account_id != source.account_id:
            raise ValueError("contribution_account_mismatch")
        if row.dimension not in totals:
            complete = False
            continue
        key = (source.account_key, row.source_id, row.dimension)
        if key in seen:
            if seen[key] != row:
                raise ValueError("conflicting_contribution")
            continue
        seen[key] = row
        totals[row.dimension] += row.delta
        _number(totals[row.dimension], "projection_total")
        if row.dimension != "score":
            source_key = (source.account_key, row.dimension)
            source_dimensions[source_key] = source_dimensions.get(source_key, 0.0) + row.delta
        updated_at = max(updated_at, row.occurred_at)
    score = max(0.0, min(990.0, (baseline_score if allowed else 0.0) + totals["score"]))
    dimensions = {}
    for name in ("trust", "familiarity", "boundary"):
        measurements = [max(0.0, min(1.0, value))
                        for (_, dimension), value in source_dimensions.items()
                        if dimension == name]
        dimensions[name] = sum(measurements) / len(measurements) if measurements else None
    return Relationship(
        score=score, stage=relationship_stage(score), **dimensions,
        evidence_complete=complete, identity_revision=identity_revision,
        updated_at=updated_at, reason_codes=("authorized_source_projection",),
    )
