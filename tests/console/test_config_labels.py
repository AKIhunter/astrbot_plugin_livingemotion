"""配置面板完整性：任何可编辑字段都必须有中文标签和帮助文案。

这类缺失会让整个设置页直接 KeyError 崩溃（新增字段忘记同步 CONFIG_HELP），
所以必须用测试锁住，而不是靠人记得。
"""

from dataclasses import fields
import json
from pathlib import Path

from astrbot_plugin_livingemotion.config import LEGACY_FIELDS, Config
from astrbot_plugin_livingemotion.runtime.config_help import CONFIG_HELP
from astrbot_plugin_livingemotion.runtime.console import FIELD_LABELS

ROOT = Path(__file__).resolve().parents[2]

EDITABLE = [f.name for f in fields(Config) if f.name not in LEGACY_FIELDS]


def test_every_field_has_help_text():
    missing = [name for name in EDITABLE if name not in CONFIG_HELP]
    assert missing == [], "缺 CONFIG_HELP 会让 config_dto 抛 KeyError：%s" % missing


def test_every_field_has_chinese_label():
    missing = [name for name in EDITABLE if name not in FIELD_LABELS]
    assert missing == [], "缺 FIELD_LABELS 会显示成「高级设置：xxx」：%s" % missing


def test_help_text_is_a_triple():
    bad = [name for name in EDITABLE
           if not isinstance(CONFIG_HELP.get(name), tuple) or len(CONFIG_HELP[name]) != 3
           or not all(isinstance(part, str) and part.strip() for part in CONFIG_HELP[name])]
    assert bad == []


def test_promise_retry_help_matches_default():
    assert Config().promise_retry_limit == 5
    assert "默认5" in CONFIG_HELP["promise_retry_limit"][1]


def test_schema_text_and_bounds_match_runtime_defaults():
    schema = json.loads((ROOT / "_conf_schema.json").read_text())
    assert schema["promise_tick_seconds"]["default"] == 15
    assert "默认 15" in schema["promise_tick_seconds"]["description"]
    assert schema["weather_poll_seconds"]["slider"]["max"] == 21600
    assert schema["experience_body_chars"]["slider"] == {"min": 1, "max": 2000, "step": 1}
    output_description = schema["model_output_tokens"]["description"]
    assert "不再作为模型请求的 max_tokens" in output_description
    assert "内部额度估算" in output_description
