"""生图失败的统一判定：哪些失败可以改写重试、哪些可以进入自动重排。

交接（handoff）、结算（settle）、承诺执行（promise_actions）与调度
（promise_service）都只调用这里，不再各自维护一份失败类型集合——之前同一套
规则散落在五处，新增一种失败类型时极易漏改一处而口径漂移。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

# LH 约定可改写描述后重试的内容类失败（与 LH prompt_retry_kinds 对齐）。
PROMPT_REWRITE_KINDS = frozenset({
    "content_rejected", "prompt_too_long", "prompt_adjustment_required"})

# 上游明确指向「描述/参数无效、请修改后重试」的错误标识；
# 鉴权、权限、模型不存在等不在此列，重试只会重复收费。
PROMPT_REPAIRABLE_IDENTIFIERS = frozenset({
    "invalid_request_error", "invalid_parameter"})

# 结果未定或明确缺素材，绝不能自动重排。
UNSETTLED_KINDS = frozenset({
    "result_unknown", "delivery_unknown", "timeout", "reference_missing"})

# 明确未开始、退避后可自动重排的失败类别。
TRANSIENT_CLASSES = frozenset({"rate_limited", "provider_transient"})

# 未排期时提示用户「等待调整」的失败类型。
ADJUSTMENT_KINDS = PROMPT_REWRITE_KINDS | frozenset({"reference_missing"})

KIND_TO_CLASS = {
    "content_rejected": "content_rejected",
    "rate_limited": "rate_limited",
    "provider_error": "provider_error",
    "result_unknown": "result_unknown",
    "delivery_unknown": "delivery_unknown",
    "quota_exhausted": "quota_exhausted",
    "prompt_too_long": "prompt_too_long",
    "prompt_adjustment_required": "prompt_adjustment_required",
    "reference_missing": "reference_missing",
}


def normalized_failure_class(failure: Mapping[str, Any]) -> str:
    """显式 failure_class 优先；缺省时按 kind 归一化（与 LH 回执一致）。"""
    explicit = str(failure.get("failure_class") or "")
    return explicit or KIND_TO_CLASS.get(str(failure.get("kind") or ""), "")


def prompt_repairable_failure(failure: Any) -> bool:
    """上游明确说描述/参数无效的 provider_error：可换等义写法再试，非鉴权/权限/模型错误。"""
    if not isinstance(failure, Mapping) or failure.get("kind") != "provider_error":
        return False
    if normalized_failure_class(failure) != "provider_error":
        return False
    identifier = (str(failure.get("provider_code") or "")
                  or str(failure.get("error_type") or "")).lower()
    return identifier in PROMPT_REPAIRABLE_IDENTIFIERS


def repairable_failure(failure: Any) -> bool:
    """是否属于换一种等义写法后重试有意义的描述类失败（不含剩余预算判断）。"""
    if not isinstance(failure, Mapping):
        return False
    kind = str(failure.get("kind") or "")
    return kind in PROMPT_REWRITE_KINDS or prompt_repairable_failure(failure)


def auto_prompt_retry(failure: Mapping[str, Any], *, policy_enabled: bool,
                      policy_limit: int, retry_limit: int) -> bool:
    """交接时是否给这条失败打 auto_prompt_retry：明确未开始、且当前确有改词机会。"""
    failure_class = normalized_failure_class(failure)
    if failure_class == "policy_rejected":
        return False
    if str(failure.get("reason_code") or "").startswith("prompt_text_"):
        return False
    if not (policy_enabled and int(policy_limit or 0) > 0 and int(retry_limit or 0) > 0):
        return False
    if not repairable_failure(failure):
        return False
    return not failure.get("use_reference") or bool(failure.get("reference_asset"))


def retryable_failure(failure: Mapping[str, Any]) -> bool:
    """失败本身能否进入自动重排（不含重试名额、参考图资产门槛）。

    只认两类：限流/上游瞬时故障（明确未开始），或已获授权且属描述类可改写的失败。
    """
    if not isinstance(failure, Mapping):
        return False
    kind = str(failure.get("kind") or "")
    failure_class = normalized_failure_class(failure)
    if kind in UNSETTLED_KINDS or failure_class == "policy_rejected":
        return False
    if str(failure.get("reason_code") or "").startswith("prompt_text_"):
        return False
    if failure_class in TRANSIENT_CLASSES:
        return True
    if failure.get("auto_prompt_retry") is not True:
        return False
    if kind in PROMPT_REWRITE_KINDS:
        return failure_class in PROMPT_REWRITE_KINDS
    # provider_error 只认「描述/参数无效」的错误标识，不单凭一个自报开关放行。
    return (failure_class == "provider_error" and prompt_repairable_failure(failure))


def transient_retryable(failure: Mapping[str, Any], reason: str) -> bool:
    """等待态里只因限流/瞬时故障就退避重排（结果未定的不算）。"""
    return (reason in TRANSIENT_CLASSES
            and str(failure.get("kind") or "") not in UNSETTLED_KINDS)


def waiting_bucket(failure_class: str, kind: str, *, ready: bool = False,
                   exhausted: bool = False, ready_label: str = "马上") -> str:
    """未发送/未完成时落哪个桶，避免各条路径各写一份桶名。"""
    if failure_class == "policy_rejected":
        return "内容限制"
    if ready:
        return ready_label
    if exhausted:
        return "额度用尽"
    if kind in ADJUSTMENT_KINDS:
        return "等待调整"
    return "等待核对"
