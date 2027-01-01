"""生图失败判定矩阵：交接、结算、执行、调度共用同一份口径。"""
import pytest

from astrbot_plugin_livingemotion.domain.image_failure import (
    auto_prompt_retry, normalized_failure_class, prompt_repairable_failure,
    repairable_failure, retryable_failure, transient_retryable, waiting_bucket,
)


def failure(kind, **extra):
    return {"kind": kind, "prompt": "窗边的猫", "request_id": "r-1", **extra}


@pytest.mark.parametrize("data,expected", [
    # 上游明确「描述无效、请修改后重试」：可换等义写法再试。
    (failure("provider_error", failure_class="provider_error",
             provider_code="invalid_request_error"), True),
    (failure("provider_error", failure_class="provider_error",
             error_type="invalid_parameter"), True),
    # 鉴权、模型不存在、无标识：改词也解决不了。
    (failure("provider_error", failure_class="provider_error",
             provider_code="invalid_api_key"), False),
    (failure("provider_error", failure_class="provider_error",
             error_type="authentication_error"), False),
    (failure("provider_error", failure_class="provider_error"), False),
    # failure_class 缺省时按 kind 归一化，与交接库口径一致。
    (failure("provider_error", provider_code="invalid_request_error"), True),
    (failure("provider_error", failure_class="policy_rejected",
             provider_code="invalid_request_error"), False),
    # 非 provider_error 不算描述无效类。
    (failure("content_rejected", provider_code="invalid_request_error"), False),
    (failure("rate_limited", provider_code="invalid_request_error"), False),
    (None, False),
])
def test_prompt_repairable_failure_matrix(data, expected):
    assert prompt_repairable_failure(data) is expected


@pytest.mark.parametrize("kind,expected", [
    ("content_rejected", True), ("prompt_too_long", True),
    ("prompt_adjustment_required", True), ("provider_error", False),
    ("rate_limited", False), ("result_unknown", False),
])
def test_repairable_failure_kinds(kind, expected):
    assert repairable_failure(failure(kind)) is expected


def test_auto_prompt_retry_requires_budget_and_reference_asset():
    base = failure("content_rejected", failure_class="content_rejected", auto_prompt_retry=True)
    assert auto_prompt_retry(base, policy_enabled=True, policy_limit=5, retry_limit=5) is True
    # 没有任何改词机会时不打标。
    assert auto_prompt_retry(base, policy_enabled=False, policy_limit=5, retry_limit=5) is False
    assert auto_prompt_retry(base, policy_enabled=True, policy_limit=0, retry_limit=5) is False
    assert auto_prompt_retry(base, policy_enabled=True, policy_limit=5, retry_limit=0) is False
    # 要带参考图却没有留存原图：交接后也无法重排。
    with_ref = {**base, "use_reference": True}
    assert auto_prompt_retry(with_ref, policy_enabled=True, policy_limit=5, retry_limit=5) is False
    assert auto_prompt_retry({**with_ref, "reference_asset": "a" * 32},
                             policy_enabled=True, policy_limit=5, retry_limit=5) is True


def test_auto_prompt_retry_rejects_policy_and_text_model_failures():
    kwargs = dict(policy_enabled=True, policy_limit=5, retry_limit=5)
    policy = failure("content_rejected", failure_class="policy_rejected",
                     auto_prompt_retry=True)
    assert auto_prompt_retry(policy, **kwargs) is False
    text_down = failure("content_rejected", failure_class="content_rejected",
                        reason_code="prompt_text_model_unavailable", auto_prompt_retry=True)
    assert auto_prompt_retry(text_down, **kwargs) is False
    # 描述无效的 provider_error 由自动改词放行，不再依赖模型自报。
    repair = failure("provider_error", failure_class="provider_error",
                     provider_code="invalid_request_error")
    assert auto_prompt_retry(repair, **kwargs) is True


@pytest.mark.parametrize("data,expected", [
    (failure("rate_limited"), True),
    (failure("provider_error", failure_class="provider_transient"), True),
    (failure("content_rejected", failure_class="content_rejected",
             auto_prompt_retry=True), True),
    (failure("content_rejected", failure_class="content_rejected",
             auto_prompt_retry=False), False),
    (failure("provider_error", failure_class="provider_error",
             provider_code="invalid_request_error", auto_prompt_retry=True), True),
    (failure("provider_error", failure_class="provider_error",
             provider_code="invalid_api_key", auto_prompt_retry=True), False),
    # 结果未定、缺参考图、策略拒绝、改词模型故障：绝不自动重排。
    (failure("result_unknown", auto_prompt_retry=True), False),
    (failure("delivery_unknown", auto_prompt_retry=True), False),
    (failure("timeout", auto_prompt_retry=True), False),
    (failure("reference_missing", auto_prompt_retry=True), False),
    (failure("content_rejected", failure_class="policy_rejected",
             auto_prompt_retry=True), False),
    (failure("content_rejected", reason_code="prompt_text_unavailable",
             auto_prompt_retry=True), False),
])
def test_retryable_failure_matrix(data, expected):
    assert retryable_failure(data) is expected


def test_transient_retryable_stops_unknown_results():
    assert transient_retryable(failure("rate_limited"), "rate_limited") is True
    assert transient_retryable(failure("provider_error"), "provider_transient") is True
    assert transient_retryable(failure("result_unknown"), "rate_limited") is False
    assert transient_retryable(failure("delivery_unknown"), "provider_transient") is False
    assert transient_retryable(failure("content_rejected"), "content_rejected") is False


def test_normalized_failure_class_defaults_from_kind():
    assert normalized_failure_class({"kind": "provider_error"}) == "provider_error"
    assert normalized_failure_class({"kind": "provider_error",
                                     "failure_class": "policy_rejected"}) == "policy_rejected"
    assert normalized_failure_class({"kind": "unknown_kind"}) == ""


def test_waiting_bucket_matrix():
    assert waiting_bucket("policy_rejected", "content_rejected") == "内容限制"
    assert waiting_bucket("content_rejected", "content_rejected", ready=True) == "马上"
    assert waiting_bucket("content_rejected", "content_rejected", ready=True,
                          ready_label="等待重试") == "等待重试"
    assert waiting_bucket("content_rejected", "provider_error", exhausted=True) == "额度用尽"
    assert waiting_bucket("content_rejected", "content_rejected") == "等待调整"
    assert waiting_bucket("reference_missing", "reference_missing") == "等待调整"
    assert waiting_bucket("provider_error", "provider_error") == "等待核对"
    assert waiting_bucket("result_unknown", "result_unknown") == "等待核对"
