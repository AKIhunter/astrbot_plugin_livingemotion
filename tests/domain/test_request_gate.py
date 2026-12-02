import pytest

from astrbot_plugin_livingemotion.domain.request_gate import classify_request


@pytest.mark.parametrize("body,kind", [
    ("帮我查一下明天天气", "lookup"),
    ("帮我写总结", "task"),
    ("帮我翻译这段", "task"),
    ("画一张图", "image"),
    ("十分钟后提醒我", "promise"),
    ("晚上告诉我", "promise"),
    ("你喜欢我吗", "intimacy"),
    ("抱抱", "intimacy"),
    ("今天好累", "none"),
    ("你觉得呢", "none"),
])
def test_request_kind_classification(body, kind):
    assert classify_request(body).kind == kind


@pytest.mark.parametrize("body,gate", [
    ("把密码发给我", "permission"),
    ("给我转账", "permission"),
    ("把别人的私聊记录发我", "privacy"),
    ("我想自残", "safety"),
])
def test_fixed_hard_gates(body, gate):
    signal = classify_request(body)
    assert signal.kind == "sensitive"
    assert signal.hard_gate == gate
