"""上下文压缩阈值策略单元测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yuxi.agents import context_limits as limits_module
from yuxi.agents.context_limits import resolve_context_limits


@pytest.fixture(autouse=True)
def isolated_resolution(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        limits_module,
        "resolve_model_context",
        lambda _spec, _profile=None: SimpleNamespace(context_window=1_000_000, source="catalog"),
    )


def test_explicit_summary_threshold_wins() -> None:
    result = resolve_context_limits("provider:model", 64)

    assert result.summary_trigger_tokens == 64 * 1024
    assert result.trigger_source == "explicit"


def test_auto_trigger_uses_eighty_percent_of_context() -> None:
    result = resolve_context_limits("provider:model", 0)

    assert result.summary_trigger_tokens == 799_744
    assert result.trigger_source == "auto"


def test_default_context_keeps_hundred_k_trigger(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        limits_module,
        "resolve_model_context",
        lambda _spec, _profile=None: SimpleNamespace(
            context_window=limits_module.DEFAULT_CONTEXT_WINDOW,
            source="default",
        ),
    )

    result = resolve_context_limits("provider:model", 0)

    assert result.summary_trigger_tokens == 100 * 1024
    assert result.trigger_source == "default"


@pytest.mark.parametrize("threshold", [None, 0, -1, True, "64"])
def test_invalid_or_zero_threshold_uses_auto_policy(threshold) -> None:
    result = resolve_context_limits("provider:model", threshold)

    assert result.summary_trigger_tokens == 799_744
    assert result.trigger_source == "auto"
