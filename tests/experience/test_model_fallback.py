"""LE 的模型链：没选具体模型时跟随快速开始的默认，异常降级备用并锁 30 分钟。

全部离线：provider 是本地桩，不触网、不读真实配置。
"""

from types import SimpleNamespace

import pytest

from astrbot_plugin_livingemotion.runtime.models import (
    FallbackBinding, Generation, ModelDegrade, ModelUnavailable,
)

ROUTE = "snowluma_onebot:GroupMessage:10001"


class _DB:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, args=()):
        if "INSERT" in sql:
            self.rows[args[0]] = args[1]
            return SimpleNamespace(fetchone=lambda: None)
        value = self.rows.get(args[0])
        return SimpleNamespace(
            fetchone=lambda: (value,) if value is not None else None)


class FakeStore:
    def __init__(self, now=1000.0):
        self.rows = {}
        self.now = now

    def clock(self):
        return self.now

    async def _run(self, operation):
        return operation(_DB(self.rows))


class Host:
    """只实现 LE 用到的那两个入口。"""

    def __init__(self, providers, conf):
        self.provider_manager = SimpleNamespace(
            get_provider_by_id=self._lookup)
        self._providers = providers
        self._conf = conf

    def _lookup(self, pid):
        if pid not in self._providers:
            raise ValueError("provider_missing")
        return self._providers[pid]

    def get_config(self, umo=None):
        return self._conf


def router(pid, text="ok", fail=False):
    class MultiApiRouterProvider:
        def __init__(self):
            self.calls = 0

        def meta(self):
            return SimpleNamespace(id=pid)

        def get_model(self):
            return "mock-model"

        async def text_chat(self, **kwargs):
            self.calls += 1
            if fail:
                raise ValueError("quota_exhausted")
            return SimpleNamespace(role="assistant", completion_text=text)

    return MultiApiRouterProvider()


def app(providers, conf, store, **overrides):
    config = SimpleNamespace(
        provider_id="", fallback_provider_id="", catchup_provider_id="",
        diary_provider_id="", dream_provider_id="", closing_provider_id="",
        behavior_provider_id="", emotion_provider_id="",
    )
    for key, value in overrides.items():
        setattr(config, key, value)
    instance = Generation()
    instance.config = config
    instance.host = Host(providers, conf)
    instance.store = store
    return instance


def host_conf(primary, fallbacks):
    return {"agent_runner": {"config": {"model": {
        "provider_id": primary, "fallback_provider_ids": list(fallbacks)}}}}


@pytest.mark.asyncio
async def test_unset_model_reads_astrbot_430_agent_key():
    """4.30.2 起宿主把快速开始的模型配置放在 agent 键下。"""
    primary = router("multi_api_router:upstream_1")
    store = FakeStore()
    instance = app({"multi_api_router:upstream_1": primary},
                   {"agent": {"config": {"model": {
                       "provider_id": "multi_api_router:upstream_1",
                       "fallback_provider_ids": []}}}}, store)

    binding = await instance._select_model_binding("catchup", ROUTE)
    assert await binding.generate("sys", "data", 64, 1) == "ok"
    assert primary.calls == 1


@pytest.mark.asyncio
async def test_unset_model_follows_default_then_host_fallback():
    """没选具体模型：先默认生成模型，异常就换宿主备用生成模型。"""
    primary = router("multi_api_router:upstream_1", fail=True)
    backup = router("multi_api_router:upstream_14")
    store = FakeStore()
    instance = app({"multi_api_router:upstream_1": primary,
                    "multi_api_router:upstream_14": backup},
                   host_conf("multi_api_router:upstream_1",
                             ["multi_api_router:upstream_14"]), store)

    binding = await instance._select_model_binding("catchup", ROUTE)
    assert isinstance(binding, FallbackBinding)
    assert await binding.generate("sys", "data", 64, 1) == "ok"
    assert (primary.calls, backup.calls) == (1, 1)
    assert await ModelDegrade(store, store.clock).active() == "multi_api_router:upstream_14"


@pytest.mark.asyncio
async def test_fallback_lock_skips_broken_default_for_thirty_minutes():
    """降级后 30 分钟内直接用备用，不再每次先撞一次坏模型。"""
    primary = router("multi_api_router:upstream_1", fail=True)
    backup = router("multi_api_router:upstream_14")
    store = FakeStore()
    instance = app({"multi_api_router:upstream_1": primary,
                    "multi_api_router:upstream_14": backup},
                   host_conf("multi_api_router:upstream_1",
                             ["multi_api_router:upstream_14"]), store)

    first = await instance._select_model_binding("catchup", ROUTE)
    await first.generate("sys", "data", 64, 1)

    store.now += 60                       # 一分钟后
    second = await instance._select_model_binding("catchup", ROUTE)
    assert await second.generate("sys", "data", 64, 1) == "ok"
    assert (primary.calls, backup.calls) == (1, 2)


@pytest.mark.asyncio
async def test_lock_expires_and_returns_to_default():
    """30 分钟到期后重新试默认模型，仍坏就再锁一次。"""
    primary = router("multi_api_router:upstream_1", fail=True)
    backup = router("multi_api_router:upstream_14")
    store = FakeStore()
    instance = app({"multi_api_router:upstream_1": primary,
                    "multi_api_router:upstream_14": backup},
                   host_conf("multi_api_router:upstream_1",
                             ["multi_api_router:upstream_14"]), store)

    first = await instance._select_model_binding("catchup", ROUTE)
    await first.generate("sys", "data", 64, 1)

    store.now += 1801                     # 刚过 30 分钟
    again = await instance._select_model_binding("catchup", ROUTE)
    assert await again.generate("sys", "data", 64, 1) == "ok"
    assert (primary.calls, backup.calls) == (2, 2)


@pytest.mark.asyncio
async def test_budget_error_does_not_degrade():
    """预算/参数类错误不是模型异常，换备用没有意义。"""
    primary = router("multi_api_router:upstream_1")
    backup = router("multi_api_router:upstream_14")
    store = FakeStore()
    instance = app({"multi_api_router:upstream_1": primary,
                    "multi_api_router:upstream_14": backup},
                   host_conf("multi_api_router:upstream_1",
                             ["multi_api_router:upstream_14"]), store)

    binding = await instance._select_model_binding("catchup", ROUTE)
    with pytest.raises(ModelUnavailable) as raised:
        await binding.generate("sys", "data", 0, 1)
    assert str(raised.value) == "invalid_output_budget"
    assert (primary.calls, backup.calls) == (0, 0)
    assert await ModelDegrade(store, store.clock).active() == ""


@pytest.mark.asyncio
async def test_explicit_choice_wins_and_does_not_read_host_config():
    """页面显式选了模型就用它，不去翻宿主配置。"""
    explicit = router("multi_api_router:upstream_20")

    class NoConfigHost(Host):
        def get_config(self, umo=None):
            raise AssertionError("显式配置时不该读宿主默认模型")

    store = FakeStore()
    instance = app({"multi_api_router:upstream_20": explicit},
                   {}, store, catchup_provider_id="multi_api_router:upstream_20")
    instance.host = NoConfigHost({"multi_api_router:upstream_20": explicit}, {})

    binding = await instance._select_model_binding("catchup", ROUTE)
    assert await binding.generate("sys", "data", 64, 1) == "ok"
