"""Offline checks for multi_api_router bindings; no network or real model."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_livingemotion.runtime.background import ModelResultUnknown
from astrbot_plugin_livingemotion.runtime.models import (
    FallbackBinding, Generation, MODEL_ATTEMPT_CHARGE, ModelUnavailable, RouterBinding,
)


def router(identifier="multi_api_router:upstream_12", model="deepseek-v4-pro-202606",
           text="ok", delay=0.0):
    class MultiApiRouterProvider:
        def __init__(self):
            self.calls = []

        def meta(self):
            return SimpleNamespace(id=identifier)

        def get_model(self):
            return model

        async def text_chat(self, **kwargs):
            self.calls.append(kwargs)
            if delay:
                await asyncio.sleep(delay)
            return SimpleNamespace(role="assistant", completion_text=text)

    return MultiApiRouterProvider()


@pytest.mark.parametrize("identifier", [
    "multi_api_router:upstream_12",
    "multi_api_router:api_upstream_20",
    "multi_api_router:group_1",
])
async def test_router_binding_forwards_budget_without_openai_contract(identifier):
    provider = router(identifier)
    binding = RouterBinding(provider)
    assert binding.count("sys", "data") == len(b"data") + len(b"sys") + 256
    assert await binding.generate("sys", "data", 64, 1) == "ok"
    call = provider.calls[0]
    assert len(provider.calls) == 1
    assert call["prompt"] == "data" and call["system_prompt"] == "sys"
    assert call["contexts"] == [] and call["func_tool"] is None
    assert "max_tokens" not in call and call["request_max_retries"] == 1


async def test_router_binding_does_not_truncate_by_output_budget():
    text = "长" * 2000
    provider = router(text=text)
    assert await RouterBinding(provider).generate("sys", "data", 8, 1) == text
    assert "max_tokens" not in provider.calls[0]


@pytest.mark.parametrize("identifier", [
    "multi_api_router", "multi_api_router:upstream_20:1",
    "multi_api_router:api_", "multi_api_router:group_0", "other_router:group_1",
])
def test_router_binding_rejects_invalid_ids(identifier):
    with pytest.raises(ModelUnavailable) as unpinned:
        RouterBinding(router(identifier=identifier))
    assert str(unpinned.value) == "provider_budget_contract_unsupported"


def test_router_binding_rejects_missing_model():
    with pytest.raises(ModelUnavailable) as empty:
        RouterBinding(router(model=""))
    assert str(empty.value) == "model_unavailable"


async def test_router_binding_timeout_and_output_validation():
    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        await RouterBinding(router(delay=0.05)).generate("sys", "data", 8, 0.001)
    # 输出长度不能拿字节计数替代 Token；仅限制异常大的原始响应。
    assert await RouterBinding(router(text="中文" * 200)).generate("sys", "data", 1024, 1)
    with pytest.raises(ModelResultUnknown, match="model_output_invalid"):
        await RouterBinding(router(text="x" * 32769)).generate("sys", "data", 8, 1)


async def test_fallback_binding_charges_extra_provider_attempts():
    calls = []

    class Binding:
        def __init__(self, name, fail=False):
            self.name, self.fail = name, fail
            self.fingerprint = name
            self.provider = SimpleNamespace(get_model=lambda: name)

        def count(self, system, data):
            return len(system.encode()) + len(data.encode()) + 256

        async def preflight(self):
            return True

        async def generate(self, system, data, output_tokens, timeout):
            calls.append(self.name)
            if self.fail:
                raise ModelUnavailable("provider_down")
            return "ok"

    degrade = SimpleNamespace(
        active=AsyncMock(return_value="primary"), mark=AsyncMock(), SECONDS=1800)
    binding = FallbackBinding([("primary", Binding("primary", fail=True)),
                               ("fallback", Binding("fallback"))], degrade)
    charge = AsyncMock()
    token = MODEL_ATTEMPT_CHARGE.set(charge)
    try:
        assert await binding.generate("sys", "data", 8, 1) == "ok"
    finally:
        MODEL_ATTEMPT_CHARGE.reset(token)
    charge.assert_awaited_once()
    assert calls == ["primary", "fallback"]

    charge = AsyncMock(side_effect=ModelUnavailable("model_quota_exhausted"))
    token = MODEL_ATTEMPT_CHARGE.set(charge)
    calls.clear()
    try:
        with pytest.raises(ModelUnavailable, match="model_quota_exhausted"):
            await binding.generate("sys", "data", 8, 1)
    finally:
        MODEL_ATTEMPT_CHARGE.reset(token)
    assert calls == ["primary"]


@pytest.mark.parametrize("identifier", [
    "multi_api_router:upstream_12",
    "multi_api_router:api_upstream_20",
    "multi_api_router:group_1",
])
async def test_select_model_binding_dispatches_router_provider(identifier):
    provider = router(identifier)
    generation = Generation()
    generation.config = SimpleNamespace(
        provider_id="", fallback_provider_id="",
        diary_provider_id=identifier,
    )
    get_provider_by_id = AsyncMock(side_effect={identifier: provider}.get)
    generation.host = SimpleNamespace(
        provider_manager=SimpleNamespace(get_provider_by_id=get_provider_by_id))
    binding = await generation._select_model_binding("diary")
    assert isinstance(binding, RouterBinding) and binding.provider is provider
    get_provider_by_id.assert_awaited_once_with(identifier)


def test_replaced_router_group_invalidates_in_flight_model_selection():
    a, b = [router("multi_api_router:group_1", "automatic") for _ in range(2)]
    assert RouterBinding(a).fingerprint == RouterBinding(a).fingerprint
    assert RouterBinding(a).fingerprint != RouterBinding(b).fingerprint


async def test_select_model_binding_rejects_unpinned_router():
    provider = router(identifier="multi_api_router", model="automatic")
    generation = Generation()
    generation.config = SimpleNamespace(
        provider_id="", fallback_provider_id="",
        diary_provider_id="multi_api_router",
    )
    generation.host = SimpleNamespace(
        provider_manager=SimpleNamespace(get_provider_by_id=lambda _pid: provider))
    with pytest.raises(ModelUnavailable) as unavailable:
        await generation._select_model_binding("diary")
    assert str(unavailable.value) == "provider_budget_contract_unsupported"
