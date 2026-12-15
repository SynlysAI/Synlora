"""旧 Token 用量快照上下文字段补齐测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yuxi.services.chat_service import _enrich_token_usage_limits


@pytest.fixture(autouse=True)
def isolated_model_cache(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "yuxi.models.providers.cache.model_cache",
        SimpleNamespace(get_model_info=lambda _spec: None),
    )


def _run(*, run_id: str = "run-1", threshold: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        id=run_id,
        manifest={
            "model": {"spec": "u-test:glm-5.4"},
            "limits": {"summary_threshold": threshold},
        },
    )


def _token_usage(*, run_id: str = "run-1") -> dict:
    return {
        "current_run_id": run_id,
        "context_window": None,
        "summary_trigger_tokens": None,
        "latest": {"model": {"configured_model_spec": "u-test:glm-5.4"}},
    }


def test_enriches_missing_context_from_same_run_manifest() -> None:
    result = _enrich_token_usage_limits(_token_usage(), _run())

    assert result["context_window"] == 1_000_000
    assert result["context_window_source"] == "catalog"
    assert result["summary_trigger_tokens"] == 799_744
    assert result["summary_trigger_source"] == "auto"


def test_enriches_explicit_summary_threshold() -> None:
    result = _enrich_token_usage_limits(_token_usage(), _run(threshold=64))

    assert result["context_window"] == 1_000_000
    assert result["summary_trigger_tokens"] == 64 * 1024
    assert result["summary_trigger_source"] == "explicit"


def test_derives_trigger_from_existing_context() -> None:
    token_usage = {
        **_token_usage(),
        "context_window": 2000,
        "context_window_source": "profile",
    }

    result = _enrich_token_usage_limits(token_usage, _run())

    assert result["context_window"] == 2000
    assert result["summary_trigger_tokens"] == 1024
    assert result["summary_trigger_source"] == "auto"


def test_derives_default_trigger_from_existing_default_context() -> None:
    token_usage = {
        **_token_usage(),
        "context_window": 100 * 1024,
    }

    result = _enrich_token_usage_limits(token_usage, _run())

    assert result["context_window"] == 100 * 1024
    assert result["context_window_source"] == "default"
    assert result["summary_trigger_tokens"] == 100 * 1024
    assert result["summary_trigger_source"] == "default"


def test_does_not_guess_across_runs() -> None:
    token_usage = _token_usage()

    result = _enrich_token_usage_limits(token_usage, _run(run_id="run-other"))

    assert result is token_usage


def test_keeps_existing_values() -> None:
    token_usage = {
        **_token_usage(),
        "context_window": 2_000_000,
        "context_window_source": "profile",
        "summary_trigger_tokens": 1_600_000,
        "summary_trigger_source": "auto",
    }

    result = _enrich_token_usage_limits(token_usage, _run())

    assert result is token_usage


def test_does_not_guess_without_manifest() -> None:
    token_usage = _token_usage()

    result = _enrich_token_usage_limits(token_usage, SimpleNamespace(id="run-1", manifest=None))

    assert result is token_usage
