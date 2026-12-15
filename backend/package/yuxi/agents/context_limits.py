"""上下文压缩阈值策略。

模型能力由 :mod:`yuxi.models.context` 解析；本模块只把上下文窗口换算为
自动摘要触发阈值，供摘要中间件、Token 用量和模型 API 共同使用。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from yuxi.models.context import DEFAULT_CONTEXT_WINDOW, ModelContext, resolve_model_context

AUTO_SUMMARY_RATIO = 0.8


@dataclass(frozen=True)
class ContextLimits:
    """生效上下文窗口与自动压缩阈值。"""

    context_window: int
    context_source: str
    summary_trigger_tokens: int
    trigger_source: str
    model_context: ModelContext


def resolve_summary_trigger(context_window: int, summary_threshold: int | float = 0) -> tuple[int, str]:
    """按上下文窗口和显式阈值计算压缩阈值及其来源。"""
    threshold = (
        summary_threshold
        if isinstance(summary_threshold, int | float) and not isinstance(summary_threshold, bool)
        else 0
    )
    if threshold > 0:
        return int(threshold * 1024), "explicit"
    if context_window == DEFAULT_CONTEXT_WINDOW:
        return DEFAULT_CONTEXT_WINDOW, "default"
    trigger = max(1, int(context_window * AUTO_SUMMARY_RATIO / 1024)) * 1024
    return min(context_window, trigger), "auto"


def resolve_context_limits(
    model_spec: str,
    summary_threshold: int | float = 0,
    model_profile: Mapping[str, Any] | None = None,
) -> ContextLimits:
    """解析生效上下文与压缩阈值。

    显式 ``summary_threshold`` 优先；上下文未知时保持 100K 默认值；其余按
    上下文的 80% 向下取整到整 K，为输出和工具结果预留余量。
    """
    model_context = resolve_model_context(model_spec, model_profile)
    trigger_tokens, trigger_source = resolve_summary_trigger(
        model_context.context_window,
        summary_threshold,
    )
    return ContextLimits(
        context_window=model_context.context_window,
        context_source=model_context.source,
        summary_trigger_tokens=trigger_tokens,
        trigger_source=trigger_source,
        model_context=model_context,
    )
