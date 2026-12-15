"""模型上下文窗口解析。

模型上下文只有一个语义 Owner：显式模型配置优先，其次为模型目录、LangChain
profile 和默认值。摘要阈值、Token 用量快照和模型列表都通过本模块取值，
避免各自实现一套优先级。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from typing import Any

from yuxi.models.providers import cache as model_cache_module
from yuxi.utils.logging_config import logger

DEFAULT_CONTEXT_WINDOW = 100 * 1024
CONTEXT_CATALOG_RESOURCE = "model_context_catalog.json"


@dataclass(frozen=True)
class ModelContext:
    """模型上下文解析结果及其来源。"""

    context_window: int
    source: str
    provider_id: str | None = None
    model_id: str | None = None
    catalog_version: str | None = None
    candidates: dict[str, int | None] = field(default_factory=dict)


@dataclass(frozen=True)
class _ContextCatalog:
    providers: dict[str, dict[str, int]]
    models: dict[str, int]
    version: str | None


_WARNED: set[str] = set()


def _positive_int(value: Any) -> int | None:
    """读取正整数，bool、非整数和非法值返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer():
        return int(value) if value > 0 else None
    return None


def _warn_once(key: str, message: str) -> None:
    """同一进程内只记录一次同类解析告警。"""
    if key in _WARNED:
        return
    _WARNED.add(key)
    logger.warning(message)


@cache
def _load_context_catalog() -> _ContextCatalog:
    """加载随包发布的模型上下文目录，失败时回退空目录。"""
    try:
        raw = files("yuxi.models.providers").joinpath(CONTEXT_CATALOG_RESOURCE).read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("invalid model context catalog")
        providers_data = data.get("providers") or {}
        models_data = data.get("models") or {}
        if not isinstance(providers_data, dict) or not isinstance(models_data, dict):
            raise ValueError("invalid model context catalog")
    except (OSError, ValueError):
        _warn_once("catalog", "模型上下文目录不可用，按默认 100K 解析")
        return _ContextCatalog({}, {}, None)

    providers: dict[str, dict[str, int]] = {}
    for provider_id, models in providers_data.items():
        if not isinstance(models, dict):
            continue
        providers[str(provider_id).lower()] = {
            str(model_id).lower(): context for model_id, context in models.items() if _positive_int(context) is not None
        }
    models = {
        str(model_id).lower(): context
        for model_id, context in models_data.items()
        if _positive_int(context) is not None
    }
    return _ContextCatalog(providers, models, (data.get("_meta") or {}).get("version"))


def _model_info(model_spec: str):
    """读取模型缓存；缓存不可用时返回 None，不阻塞对话。"""
    try:
        return model_cache_module.model_cache.get_model_info(model_spec)
    except Exception:
        _warn_once("cache", "模型缓存不可用，上下文窗口按目录/默认值解析")
        return None


def resolve_model_context(model_spec: str, model_profile: Mapping[str, Any] | None = None) -> ModelContext:
    """解析模型上下文窗口及来源。

    优先级：显式模型配置 > 供应商目录精确匹配 > LangChain profile >
    全局目录最小正上下文 > 默认 100K。目录按 model id 精确匹配，避免把
    别名、量化或带后缀的模型误判成另一个上下文窗口。
    """
    info = _model_info(model_spec)
    provider_id = getattr(info, "provider_id", None) or (
        model_spec.split(":", 1)[0] if model_spec and ":" in model_spec else None
    )
    model_id = getattr(info, "model_id", None) or (model_spec.split(":", 1)[-1] if model_spec else None)

    configured = _positive_int(getattr(info, "context_length", None))
    if getattr(info, "context_length", None) is not None and configured is None:
        _warn_once(f"invalid:{model_spec}", f"模型 {model_spec} 的 context_length 非法，按其他来源解析")

    catalog = _load_context_catalog()
    catalog_provider = (
        catalog.providers.get(str(provider_id).lower(), {}).get(str(model_id).lower())
        if provider_id and model_id
        else None
    )
    catalog_global = catalog.models.get(str(model_id).lower()) if model_id else None
    profile_context = None
    if isinstance(model_profile, Mapping):
        profile_context = _positive_int(model_profile.get("max_input_tokens"))

    candidates: dict[str, int | None] = {
        "configured": configured,
        "catalog_provider": catalog_provider,
        "profile": profile_context,
        "catalog_global": catalog_global,
        "default": DEFAULT_CONTEXT_WINDOW,
    }
    if configured:
        context_window, source = configured, "configured"
    elif catalog_provider:
        context_window, source = catalog_provider, "catalog"
    elif profile_context:
        context_window, source = profile_context, "profile"
    elif catalog_global:
        context_window, source = catalog_global, "catalog"
    else:
        context_window, source = DEFAULT_CONTEXT_WINDOW, "default"

    if source != "default":
        conflicting = [
            value
            for candidate_source, value in candidates.items()
            if candidate_source != "default" and value and value != context_window
        ]
        if any(abs(value - context_window) / context_window > 0.2 for value in conflicting):
            _warn_once(
                f"conflict:{model_spec}",
                f"模型上下文来源不一致: spec={model_spec} chosen={context_window} "
                f"source={source} candidates={candidates}",
            )

    return ModelContext(
        context_window=context_window,
        source=source,
        provider_id=provider_id,
        model_id=model_id,
        catalog_version=catalog.version,
        candidates=candidates,
    )
