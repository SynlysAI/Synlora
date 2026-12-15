"""模型上下文窗口解析单元测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yuxi.models import context as context_module
from yuxi.models.context import DEFAULT_CONTEXT_WINDOW, resolve_model_context


@pytest.fixture(autouse=True)
def isolated_catalog(monkeypatch: pytest.MonkeyPatch):
    """每个用例使用独立缓存和目录，避免 Redis 与进程级缓存干扰。"""
    context_module._WARNED.clear()
    monkeypatch.setattr(
        context_module,
        "_original_load_context_catalog",
        context_module._load_context_catalog,
        raising=False,
    )
    monkeypatch.setattr(
        context_module,
        "_load_context_catalog",
        lambda: context_module._ContextCatalog({}, {}, "test-version"),
    )
    monkeypatch.setattr(
        context_module.model_cache_module,
        "model_cache",
        SimpleNamespace(get_model_info=lambda _spec: None),
    )


def _set_model_cache(monkeypatch: pytest.MonkeyPatch, info) -> None:
    monkeypatch.setattr(
        context_module.model_cache_module,
        "model_cache",
        SimpleNamespace(get_model_info=lambda _spec: info),
    )


def _set_catalog(monkeypatch: pytest.MonkeyPatch, providers=None, models=None) -> None:
    monkeypatch.setattr(
        context_module,
        "_load_context_catalog",
        lambda: context_module._ContextCatalog(providers or {}, models or {}, "test-version"),
    )


def test_explicit_model_context_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_model_cache(
        monkeypatch,
        SimpleNamespace(
            provider_id="provider-a",
            model_id="model-a",
            context_length=1_048_576,
        ),
    )
    _set_catalog(monkeypatch, models={"model-a": 200_000})

    result = resolve_model_context("provider-a:model-a")

    assert result.context_window == 1_048_576
    assert result.source == "configured"
    assert result.candidates["catalog_global"] == 200_000


def test_provider_catalog_match_precedes_profile_and_global(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_model_cache(monkeypatch, None)
    _set_catalog(
        monkeypatch,
        providers={"provider-a": {"model-a": 200_000}},
        models={"model-a": 1_000_000},
    )

    result = resolve_model_context(
        "provider-a:model-a",
        model_profile={"max_input_tokens": 128_000},
    )

    assert result.context_window == 200_000
    assert result.source == "catalog"


def test_profile_context_precedes_global_catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_model_cache(monkeypatch, None)
    _set_catalog(monkeypatch, models={"model-a": 1_000_000})

    result = resolve_model_context(
        "custom:model-a",
        model_profile={"max_input_tokens": 128_000},
    )

    assert result.context_window == 128_000
    assert result.source == "profile"


def test_global_catalog_matches_custom_provider_case_insensitively(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_model_cache(monkeypatch, None)
    _set_catalog(monkeypatch, models={"glm-5.4": 1_000_000})

    result = resolve_model_context("custom-provider:GLM-5.4")

    assert result.context_window == 1_000_000
    assert result.source == "catalog"
    assert result.model_id == "GLM-5.4"


def test_unknown_model_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_model_cache(monkeypatch, None)

    result = resolve_model_context("custom-provider:unknown-model")

    assert result.context_window == DEFAULT_CONTEXT_WINDOW
    assert result.source == "default"


@pytest.mark.parametrize("value", ["1048576", True, 0, -1, 1.5])
def test_invalid_model_config_is_ignored(monkeypatch: pytest.MonkeyPatch, value) -> None:
    _set_model_cache(
        monkeypatch,
        SimpleNamespace(provider_id="provider-a", model_id="model-a", context_length=value),
    )

    result = resolve_model_context("provider-a:model-a")

    assert result.context_window == DEFAULT_CONTEXT_WINDOW
    assert result.source == "default"


def test_shipped_catalog_resolves_glm_5_4(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_model_cache(monkeypatch, None)
    monkeypatch.setattr(
        context_module,
        "_load_context_catalog",
        context_module._original_load_context_catalog,
    )

    result = resolve_model_context("u-f681d03c-glm-5-3:glm-5.4")

    assert result.context_window == 1_000_000
    assert result.source == "catalog"
    assert result.catalog_version == "0.0.165"
