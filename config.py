"""Validated safe defaults, independent of AstrBot's configuration wrapper."""

from dataclasses import dataclass, fields
from datetime import time
from decimal import Decimal
import json
import math
import re
from typing import Any, Mapping
from zoneinfo import ZoneInfo
import unicodedata


from .domain.relationship import (
    IMAGE_REFUSAL_FIELDS, RELATIONSHIP_DEFAULT_SCORE, RELATIONSHIP_STAGE_NAMES,
    stage_names as migrate_stage_names,
)
from .domain.dreaming import DEFAULT_THEMES, theme_pool
from .prompt_injection import DEFAULTS as PROMPT_DEFAULTS, validate as validate_prompts

RELATIONSHIP_STAGE_NAMES_DEFAULT = json.dumps(RELATIONSHIP_STAGE_NAMES, ensure_ascii=False, separators=(",", ":"))
RELATIONSHIP_STAGE_NAMES_FIELD = "relationship_stage_names"


LEGACY_FIELDS = frozenset({
    "memory_mode", "memory_export", "night_enabled", "night_block_chat",
    "sleep_at", "night_policy_version", "autonomy_scopes", "night_schedule_enabled",
})


def qq_numbers(value: str) -> tuple[str, ...]:
    """Accept common separators; reject malformed entries instead of widening scope."""
    if not isinstance(value, str) or len(value) > 2000:
        raise ValueError("QQ/群号名单应为不超过2000字的文本")
    numbers = tuple(dict.fromkeys(re.split(r"[\s,，;；、]+", value.strip())))
    numbers = tuple(number for number in numbers if number)
    if len(numbers) > 100 or any(not re.fullmatch(r"[1-9][0-9]{4,19}", n) for n in numbers):
        raise ValueError("QQ/群号须为5至20位数字，最多100个，多个号码用逗号或空格分隔")
    return numbers


@dataclass(frozen=True)
class Config:
    enabled: bool = True
    mode: str = "active"
    memory_mode: str = "none"
    memory_read: bool = False
    memory_export: bool = False
    autonomy_enabled: bool = False
    # owner_only：只主动找管理员；allowlist：沿用 autonomy_qq_ids/群名单。
    behavior_target_mode: str = "owner_only"
    behavior_owner_qq: str = ""
    group_autonomy_enabled: bool = False
    # 宿主自己也有一条「主动找主人聊话题」的 cron。两套同时跑，
    # 同一时段就会各说一次。默认让行：检测到宿主任务在跑时不发自己的
    # 随机主动行为；关掉宿主那条之后，这边自动接管，不需要再改配置。
    proactive_native_yield: bool = True
    emotion_model_enabled: bool = False
    # Optional account-scoped feelings; existing installations retain their behavior.
    context_emotions_enabled: bool = False
    # Opt-in diagnostics. Never a source for emotion or prompt state.
    context_emotion_shadow_enabled: bool = False
    # 对象情绪按会话还是按 QQ 号记录：conversation 各群与私聊独立（存量行为），user 同一 QQ 互通。
    context_emotions_dimension: str = "conversation"
    dream_enabled: bool = False
    dream_theme_pool: str = json.dumps(DEFAULT_THEMES, ensure_ascii=False)
    dream_owner_notify: bool = False
    dream_owner_qq: str = ""
    diary_enabled: bool = False
    night_enabled: bool = True
    night_block_chat: bool = False
    persona_mode: str = "follow"
    persona_id: str = ""
    timezone: str = ""
    provider_id: str = ""
    fallback_provider_id: str = ""
    autonomy_scopes: str = ""
    autonomy_qq_ids: str = ""
    autonomy_qq_group_ids: str = ""
    muted_scopes: str = ""
    # Saved legacy field only; allow_sleep is the sole runtime permission.
    night_schedule_enabled: bool = False
    sleep_at: str = "01:00"
    wake_at: str = "08:00"
    diary_at: str = "23:00"
    diary_backfill_yesterday: bool = False
    scheduler_seconds: int = 60
    dnd_start: str = "01:00"
    dnd_end: str = "08:00"
    active_start: str = "00:00"
    active_end: str = "23:59"
    behavior_daily_limit: int = 6
    behavior_scope_daily_limit: int = 2
    behavior_cooldown_seconds: int = 7200
    behavior_unanswered_limit: int = 2
    behavior_random_min_minutes: int = 90
    behavior_random_max_minutes: int = 240
    behavior_idle_minutes: int = 20
    behavior_style: str = "balanced"
    behavior_emotional_share: bool = True
    behavior_provider_id: str = ""
    diary_retries: int = 2
    dream_per_night: int = 2
    diary_retention_days: int = 30
    dream_retention_days: int = 7
    dream_half_life_seconds: int = 86400
    experience_body_chars: int = 2000
    model_concurrency: int = 1
    queue_size: int = 100
    model_daily_limit: int = 48
    # 10 分钟一次模型情绪细化；深夜静默时段直接跳过（见 refinement.in_quiet_hours）。
    emotion_interval_seconds: int = 600
    # 静默时段按 UTC+8（或配置的时区）的本地小时计算；start == end 视为关闭。
    emotion_quiet_start_hour: int = 3
    emotion_quiet_end_hour: int = 8
    # 情绪强度三档：gentle 保守 / normal 平常（推荐）/ intense 激进。
    # 只放大单次增量与同类累计闸门，不改半衰期与衰减速度。
    emotion_intensity: str = "normal"
    # Provider token 预算。20 万是日记/梦境输入的硬安全上限，不是目标值；
    # 素材少时按实际使用，不为了凑预算而补内容。
    model_input_tokens: int = 200000
    # 兼容保留：仅用于 LE 内部额度估算，不再作为请求的 max_tokens。
    model_output_tokens: int = 1024
    model_timeout_seconds: int = 30
    window_days: int = 7
    window_per_scope: int = 400
    window_global: int = 10000
    body_max_chars: int = 8000
    event_days: int = 30
    persona_shared_state: bool = True
    night_policy_version: int = 2
    allow_sleep: bool = True
    nap_enabled: bool = True
    nap_start: str = "13:00"
    nap_end: str = "14:30"
    fatigue_start: str = "23:30"
    fatigue_end: str = "07:00"
    deep_sleep_at: str = "02:30"
    lie_in_min_minutes: int = 0
    lie_in_max_minutes: int = 90
    wake_mode: str = "chat"
    wake_reply_limit: int = 10
    wake_window_minutes: int = 10
    energy_reply_cost: float = 2.0
    energy_fatigue_per_minute: float = 0.5
    energy_recovery_per_minute: float = 1.0
    # 缺省保持已发布的白天不回血、补觉跟随下一次起床规则。
    energy_daytime_recovery_enabled: bool = False
    recovery_follow_wake_at: bool = True
    recovery_max_minutes: int = 120
    # Legacy energy_comfort_percent remains in saved config but is ignored;
    # version-two sleep rules use the fixed strict >20% awake threshold.
    catchup_enabled: bool = True
    catchup_reply_enabled: bool = True
    profile_autofill_enabled: bool = True
    profile_autofill_interval_hours: int = 6
    promise_enabled: bool = True
    promise_max_active: int = 3
    promise_max_depth: int = 3
    promise_advance_limit: int = 3
    promise_tick_seconds: int = 15
    promise_retry_limit: int = 5
    promise_wait_timeout_hours: int = 24
    # 承诺兑现的片段缓存：兑现后一段时间内，用户追问直接读这份快照，
    # 不再走向量检索。默认一天；到期即释放，回到正常检索。
    promise_trace_ttl_hours: float = 24.0
    # 承诺落库时预取几条记忆材料。外部后端只认真实事件，必须在这时取。
    promise_recall_limit: int = 4
    # 承诺代办与可耦合插件的协作方式：auto 跟随检测，on 强制动作，off 强制纯文本。
    # 动作模式只执行具体事件（发图等）并附一句承接语，不生成“被动回复式”正文。
    coupling_promise_actions: str = "auto"
    closing_enabled: bool = False
    closing_random: bool = False
    closing_lead_minutes: int = 5
    diary_provider_id: str = ""
    dream_provider_id: str = ""
    catchup_provider_id: str = ""
    closing_provider_id: str = ""
    emotion_provider_id: str = ""
    home_city: str = ""
    # 天气权重因子：本地按时轮询实况，只改四维回落目标，不经过大模型。
    weather_factor_enabled: bool = True
    weather_poll_seconds: int = 14400
    weather_transition_seconds: int = 900
    weather_weight_scale: float = 1.0
    weather_stale_seconds: int = 7200
    weather_forecast_days: int = 7
    weather_forecast_refresh_seconds: int = 21600
    weather_window_start_hour: int = 6
    weather_window_end_hour: int = 1
    weather_degrade_after_failures: int = 3
    weather_recover_after_successes: int = 2
    embedding_provider_id: str = ""
    livingmemory_enabled: bool = False
    memory_write: bool = False
    relationship_stage_names: str = RELATIONSHIP_STAGE_NAMES_DEFAULT
    relationship_stage_descriptions: str = '["","","",""]'
    relationship_special_description: str = ""
    relationship_image_refusal_averse: int = 100
    relationship_image_refusal_unfamiliar: int = 80
    relationship_image_refusal_friendly: int = 30
    relationship_image_refusal_close: int = 10
    relationship_image_refusal_unique: int = 0
    wake_autocatchup_enabled: bool = True
    wake_greeting_enabled: bool = True
    wake_greeting_texts: str = (
        "刚醒，我看看之前你们说了什么。|我醒了，先把这几小时翻一翻。|醒了…看看都说了什么。")
    # 好感是可改写的敏感数据：默认只读，只有管理员在设置里显式打开才出现编辑入口。
    relationship_edit_enabled: bool = False
    tone_prompt_enabled: bool = False
    tone_prompt_text: str = PROMPT_DEFAULTS["tone_prompt"]
    relationship_prompt_enabled: bool = False
    relationship_prompt_text: str = PROMPT_DEFAULTS["relationship_prompt"]
    night_prompt_enabled: bool = False
    night_prompt_text: str = PROMPT_DEFAULTS["night_prompt"]
    prompt_core_enabled: bool = True
    character_prompt_enabled: bool = False
    character_preset: str = "sarcastic"
    character_custom_text: str = ""
    # Flat native field; the console renders separate drafts, never a nested config group.
    character_preset_texts: str = "{}"

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "Config":
        known = {item.name for item in fields(cls)}
        data = {key: val for key, val in value.items() if key in known}
        # Only explicitly named legacy character text belongs to the custom draft.
        # tone_prompt_text also contains action/sleep rules and must not be migrated as personality.
        if "character_preset" not in value and isinstance(value.get("character_prompt_text"), str):
            data["character_preset"] = "custom"
            data.setdefault("character_custom_text", value["character_prompt_text"])
            data.setdefault("character_prompt_enabled", value.get("character_prompt_enabled", False))
        # 旧版允许 8000；升级只收窄正文长度，保留其余原配置。
        if type(data.get("experience_body_chars")) is int:
            data["experience_body_chars"] = min(2000, data["experience_body_chars"])
        # Older saved configs carried the old 200-per-scope default.  Diary now
        # needs a full day of context; migrate only that legacy value, not
        # deliberate smaller limits.
        if data.get("window_per_scope") == 200:
            data["window_per_scope"] = 400
        # The old 32768 was a byte-proxy default.  The field now means provider
        # tokens and 200k is the diary safety ceiling; migrate the legacy value.
        if data.get("model_input_tokens") == 32768:
            data["model_input_tokens"] = 200000
        # Missing new fields identify an old native configuration, not consent
        # to merge its scenes or enable new sleep blocking.
        data.setdefault("persona_shared_state", False)
        # The current native schema no longer exposes the old rule-version knob.
        # New number-list fields identify it; raw older mappings retain policy 1.
        data.setdefault("night_policy_version", 2 if (
            "autonomy_qq_ids" in value or "autonomy_qq_group_ids" in value
        ) else 1)
        data.setdefault("livingmemory_enabled", value.get("memory_mode") == "external")
        # Explicit permission wins; old-only configs inherit their saved permission.
        if "allow_sleep" not in value and "night_schedule_enabled" in value:
            data["allow_sleep"] = bool(value["night_schedule_enabled"] and
                                      value.get("night_enabled", True))
        elif "allow_sleep" not in value and "night_enabled" in value:
            data["allow_sleep"] = value["night_enabled"]
        return cls(**data)

    def __post_init__(self) -> None:
        from .prompt_injection import validate_character
        validate_character(self)
        validate_prompts(self)
        for name in IMAGE_REFUSAL_FIELDS:
            if type(getattr(self, name)) is not int or not 0 <= getattr(self, name) <= 100:
                raise ValueError(f"{name}: expected integer percentage 0..100")
        if not isinstance(self.relationship_stage_descriptions, str) or len(self.relationship_stage_descriptions) > 8192:
            raise ValueError("relationship_stage_descriptions: expected a bounded JSON array")
        try:
            descriptions = json.loads(self.relationship_stage_descriptions)
        except (TypeError, ValueError):
            raise ValueError("relationship_stage_descriptions: expected 4 descriptions") from None
        if (not isinstance(descriptions, list) or len(descriptions) != 4
                or any(not isinstance(value, str) or len(value) > 1000
                       or any(unicodedata.category(c) in ("Cs", "Cf")
                              or (unicodedata.category(c) == "Cc" and c not in "\n\r\t")
                              for c in value) for value in descriptions)):
            raise ValueError("relationship_stage_descriptions: maximum 1000 characters per description")
        object.__setattr__(self, "relationship_stage_descriptions",
                           json.dumps([value.strip() for value in descriptions],
                                      ensure_ascii=False, separators=(",", ":")))
        raw_stage_names = self.relationship_stage_names
        if not isinstance(raw_stage_names, str) or len(raw_stage_names) > 4096:
            raise ValueError("relationship_stage_names: expected a bounded JSON array")
        try:
            stage_names = json.loads(raw_stage_names)
        except json.JSONDecodeError as exc:
            raise ValueError("relationship_stage_names: expected a JSON array") from exc
        if not isinstance(stage_names, list) or len(stage_names) not in (5, 11):
            raise ValueError("relationship_stage_names: expected 5 names (legacy 11 accepted)")
        normalized_names = []
        unique_names = []
        for value in stage_names:
            if (not isinstance(value, str) or len(value) > 100
                    or any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp")
                           for char in value)):
                raise ValueError("relationship_stage_names: each name must be at most 100 single-line characters")
            value = value.strip()
            normalized_names.append(value)
            if value:
                unique_names.append(value.casefold())
        if len(set(unique_names)) != len(unique_names):
            raise ValueError("relationship stage names must be unique")
        object.__setattr__(self, "relationship_stage_names",
                           json.dumps(migrate_stage_names(normalized_names), ensure_ascii=False, separators=(",", ":")))
        if (not isinstance(self.relationship_special_description, str)
                or len(self.relationship_special_description) > 1000):
            raise ValueError("relationship_special_description: maximum 1000 characters")
        if self.mode not in ("active", "observe_only"):
            raise ValueError("invalid mode")
        if self.memory_mode not in ("none", "local_lite", "external"):
            raise ValueError("invalid memory mode")
        if self.coupling_promise_actions not in ("auto", "on", "off"):
            raise ValueError("invalid coupling promise actions mode")
        if type(self.promise_max_active) is not int or not 1 <= self.promise_max_active <= 10:
            raise ValueError("promise_max_active: expected 1-10")
        if type(self.promise_retry_limit) is not int or not 0 <= self.promise_retry_limit <= 10:
            raise ValueError("promise_retry_limit: expected 0-10")
        if type(self.promise_wait_timeout_hours) is not int or not 1 <= self.promise_wait_timeout_hours <= 168:
            raise ValueError("promise_wait_timeout_hours: expected 1-168")
        if (not isinstance(self.promise_trace_ttl_hours, (int, float))
                or isinstance(self.promise_trace_ttl_hours, bool)
                or not 1 <= float(self.promise_trace_ttl_hours) <= 168):
            raise ValueError("promise_trace_ttl_hours: expected 1-168 hours")
        if (type(self.promise_recall_limit) is not int
                or not 1 <= self.promise_recall_limit <= 8):
            raise ValueError("promise_recall_limit: expected 1-8")
        if self.context_emotions_dimension not in ("conversation", "user"):
            raise ValueError("invalid context emotions dimension")
        if self.persona_mode not in ("follow", "explicit", "none"):
            raise ValueError("invalid persona mode")
        if self.persona_mode == "explicit" and not self.persona_id:
            raise ValueError("explicit persona required")
        if self.night_policy_version not in (1, 2):
            raise ValueError("invalid night policy version")
        if self.wake_mode not in ("chat", "never", "both"):
            raise ValueError("invalid wake mode")
        if self.behavior_style not in ("gentle", "balanced", "lively"):
            raise ValueError("invalid behavior style")
        if self.emotion_intensity not in ("gentle", "normal", "intense"):
            raise ValueError("invalid emotion intensity")
        if type(self.weather_factor_enabled) is not bool:
            raise ValueError("weather_factor_enabled: expected bool")
        for name, low, high in (("weather_poll_seconds", 300, 21600),
                                ("weather_transition_seconds", 0, 7200),
                                ("weather_stale_seconds", 300, 86400),
                                ("weather_forecast_days", 1, 16),
                                ("weather_forecast_refresh_seconds", 600, 86400),
                                ("weather_window_start_hour", 0, 23),
                                ("weather_window_end_hour", 0, 23),
                                ("weather_degrade_after_failures", 1, 10),
                                ("weather_recover_after_successes", 1, 7)):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not low <= value <= high):
                raise ValueError(f"{name}: expected {low}..{high} seconds")
            object.__setattr__(self, name, int(value))
        scale = self.weather_weight_scale
        if (isinstance(scale, bool) or not isinstance(scale, (int, float))
                or not math.isfinite(scale) or not 0 <= scale <= 3):
            raise ValueError("weather_weight_scale: expected 0..3")
        object.__setattr__(self, "weather_weight_scale", float(scale))
        qq_numbers(self.autonomy_qq_ids)
        qq_numbers(self.autonomy_qq_group_ids)
        if self.behavior_target_mode not in ("owner_only", "allowlist"):
            raise ValueError("behavior_target_mode: expected owner_only or allowlist")
        if self.behavior_owner_qq and len(qq_numbers(self.behavior_owner_qq)) != 1:
            raise ValueError("behavior_owner_qq: expected one valid QQ number")
        object.__setattr__(self, "dream_theme_pool", json.dumps(
            theme_pool(self.dream_theme_pool), ensure_ascii=False))
        if self.dream_owner_qq and len(qq_numbers(self.dream_owner_qq)) != 1:
            raise ValueError("梦境主人QQ须为一个合法号码")
        if self.behavior_random_min_minutes > self.behavior_random_max_minutes:
            raise ValueError("invalid behavior random interval")
        # Without timezone automatic v2 scheduling remains pending.
        if self.timezone:
            ZoneInfo(self.timezone)
        for name in ("sleep_at", "wake_at", "diary_at", "dnd_start", "dnd_end",
                     "active_start", "active_end", "nap_start", "nap_end",
                     "fatigue_start", "fatigue_end", "deep_sleep_at"):
            value = getattr(self, name)
            if len(value) != 5 or time.fromisoformat(value).second:
                raise ValueError("invalid schedule time")
        if self.sleep_at == self.wake_at:
            raise ValueError("empty sleep window")
        if self.dnd_start == self.dnd_end or self.active_start == self.active_end:
            raise ValueError("empty behavior window")
        defaults = {item.name: item.default for item in fields(self)}
        for name, default in defaults.items():
            value = getattr(self, name)
            if isinstance(default, bool) and type(value) is not bool:
                raise ValueError(f"{name}: expected boolean")
            minimum = 0 if name in (
                "diary_retries", "lie_in_min_minutes", "lie_in_max_minutes",
                "closing_lead_minutes", "emotion_quiet_start_hour", "emotion_quiet_end_hour",
                # 天气0秒表示立即采用目标权重。
                "weather_transition_seconds",
                "promise_retry_limit",
            ) or name in IMAGE_REFUSAL_FIELDS else 1
            if type(default) is int and (type(value) is not int or value < minimum):
                raise ValueError(f"{name}: expected positive integer")
            string_max = (10000 if name == "character_custom_text" else
                          180100 if name == "character_preset_texts" else 8192)
            if isinstance(default, str) and (not isinstance(value, str) or len(value) > string_max):
                raise ValueError(f"{name}: expected bounded string")
            if type(default) is float:
                # 缓存允许一周；其余浮点参数保持原范围。
                low, high = (1, 168) if name == "promise_trace_ttl_hours" else (0, 100)
                if (type(value) not in (int, float) or not math.isfinite(value)
                        or not low <= value <= high
                        or Decimal(str(value)) * 10 != (Decimal(str(value)) * 10).to_integral()):
                    raise ValueError(f"{name}: expected {low}..{high} in steps of 0.1")
        if self.lie_in_min_minutes > self.lie_in_max_minutes:
            raise ValueError("invalid lie-in interval")
        if self.nap_start == self.nap_end or self.fatigue_start == self.fatigue_end:
            raise ValueError("empty night policy window")
        if self.night_policy_version == 2:
            def minute(value):
                hours, minutes = value.split(":")
                return int(hours) * 60 + int(minutes)
            start = minute(self.fatigue_start)
            deep = (minute(self.deep_sleep_at) - start) % 1440
            wake = (minute(self.wake_at) - start) % 1440
            if not 0 < deep < wake:
                raise ValueError("deep sleep must be between fatigue start and base wake")
        for name, maximum in (
            ("model_concurrency", 8), ("queue_size", 1000),
            ("window_days", 7), ("window_per_scope", 600),
            ("window_global", 10000), ("body_max_chars", 8000),
            ("model_input_tokens", 200000), ("model_output_tokens", 8192),
            ("model_timeout_seconds", 120), ("scheduler_seconds", 3600),
            ("diary_retries", 2), ("dream_per_night", 2),
            ("diary_retention_days", 365), ("dream_retention_days", 30),
            ("experience_body_chars", 2000),
            ("lie_in_max_minutes", 1440), ("wake_reply_limit", 100),
            ("wake_window_minutes", 1440), ("closing_lead_minutes", 60),
            ("recovery_max_minutes", 1440),
            ("behavior_random_max_minutes", 10080), ("behavior_idle_minutes", 1440),
            ("emotion_quiet_start_hour", 23), ("emotion_quiet_end_hour", 23),
        ):
            if getattr(self, name) > maximum:
                raise ValueError(f"{name}: exceeds safety maximum {maximum}")
