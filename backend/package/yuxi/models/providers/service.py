# ruff: noqa: E501

import asyncio
import hashlib
import json
import os
import re
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.knowledge.utils.url_fetcher import (
    SSRFGuardTransport,
    assert_no_blocked_address,
    resolve_hostname_addresses,
)
from yuxi.models.providers.builtin import BUILTIN_PROVIDERS
from yuxi.models.providers.cache import USER_UID_SIGNATURE_SECRET_ENV
from yuxi.models.providers.repository import (
    ModelProviderActor,
    create_model_provider,
    delete_model_provider,
    get_accessible_model_provider,
    get_model_provider,
    list_model_providers,
    update_model_provider,
)
from yuxi.storage.postgres.models_business import ModelProvider
from yuxi.utils import logger

VALID_MODEL_TYPES = {"chat", "embedding", "rerank"}
VALID_MODEL_SOURCES = {"manual", "remote"}
VALID_PROVIDER_TYPES = {"openai", "anthropic", "gemini", "openrouter"}
OPENAI_COMPATIBLE_REQUEST_BODY_PROVIDER_TYPES = {"openai", "openrouter"}
ALLOWED_EXTRA_BODY_FIELDS = {
    "enable_thinking",
    "reasoning",
    "reasoning_effort",
    "thinking",
    "thinking_budget",
}
_PROVIDER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,99}$")
_PRIVATE_PROVIDER_PREFIX = "u-"
_PRIVATE_NETWORK_ENV = "YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK"


def _normalize_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _normalize_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _validate_provider_id(provider_id: str) -> None:
    if not _PROVIDER_ID_RE.match(provider_id):
        raise ValueError("provider_id 只能包含字母、数字、下划线和中划线，长度 2-100")


def _private_network_allowed() -> bool:
    """内网模型网关需显式放行；默认阻止私有模型指向非公网地址。"""
    return os.getenv(_PRIVATE_NETWORK_ENV, "").strip().lower() in {"1", "true", "yes"}


def _private_provider_slug(display_name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", (display_name or "").strip().lower()).strip("-")[:40]
    return slug or "model"


async def _generate_private_provider_id(db: AsyncSession, owner_uid: str, display_name: str) -> str:
    """为私有供应商生成全局唯一且可读的标识。"""
    digest = hashlib.sha256(owner_uid.encode("utf-8")).hexdigest()[:8]
    base = f"{_PRIVATE_PROVIDER_PREFIX}{digest}-{_private_provider_slug(display_name)}"
    candidate = base
    for _ in range(5):
        if await get_model_provider(db, candidate) is None:
            return candidate
        candidate = f"{base}-{uuid.uuid4().hex[:6]}"
    raise ValueError("无法生成唯一的私有模型标识")


async def _validate_private_endpoint(url: str, *, field: str) -> None:
    """私有模型地址只接受 http/https；默认拒绝非公网解析结果。"""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"{field} 必须是 http/https 地址")
    if _private_network_allowed():
        return
    try:
        addresses = await resolve_hostname_addresses(parsed.hostname)
        assert_no_blocked_address(addresses)
    except ValueError as exc:
        # 不记录解析出的私网地址，避免把用户私有端点写入日志。
        logger.warning(f"私有模型地址校验失败: {field}: {type(exc).__name__}")
        raise ValueError(
            f"{field} 不允许指向内网、回环或云元数据地址；内网部署可设置 {_PRIVATE_NETWORK_ENV}=true 放行"
        ) from exc


def _validate_private_provider_fields(payload: dict[str, Any], *, partial: bool = False) -> None:
    """私有供应商只支持 chat，并禁止借配置探测服务器环境变量。"""
    if "api_key_env" in payload and payload["api_key_env"]:
        raise ValueError("私有模型不允许配置 api_key_env，请直接填写 API Key")
    if "is_builtin" in payload and payload["is_builtin"]:
        raise ValueError("私有模型不能标记为内置")
    if "capabilities" in payload:
        capabilities = set(payload.get("capabilities") or [])
        if not capabilities:
            payload["capabilities"] = ["chat"]
        elif capabilities != {"chat"}:
            raise ValueError("私有模型仅支持 chat 能力")
    elif not partial:
        payload["capabilities"] = ["chat"]
    for endpoint_field in (
        "embedding_base_url",
        "rerank_base_url",
        "embedding_models_endpoint",
        "rerank_models_endpoint",
    ):
        if payload.get(endpoint_field):
            raise ValueError(f"私有模型仅支持 chat，不能配置 {endpoint_field}")
    models = payload.get("enabled_models")
    if models is not None and not isinstance(models, list):
        raise ValueError("enabled_models 必须是对象列表")
    for model in models or []:
        if not isinstance(model, dict):
            raise ValueError("模型配置必须是对象列表")
        if model.get("type") != "chat":
            raise ValueError(f"私有模型仅支持 chat 模型: {model.get('id')}")


async def _validate_private_model_overrides(payload: dict[str, Any]) -> None:
    """私有模型的 base_url_override 同样必须通过公网地址校验。"""
    for model in payload.get("enabled_models") or []:
        if not isinstance(model, dict):
            continue
        raw_override = model.get("base_url_override")
        if raw_override is not None and not isinstance(raw_override, str):
            raise ValueError(f"模型 {model.get('id')} 的 base_url_override 必须是字符串")
        override = raw_override.strip() if raw_override is not None else ""
        if raw_override is not None and not override:
            # 空白覆盖值不能落成空格串，否则运行时会被当作有效 base_url。
            model["base_url_override"] = None
            continue
        if override:
            await _validate_private_endpoint(override, field=f"模型 {model.get('id')} 的 base_url_override")


def _normalize_include_user_uid(value: Any) -> bool:
    """uid 头开关只接受真实 JSON 布尔值，拒绝字符串等易被 truthiness 误判的输入。"""
    if isinstance(value, bool):
        return value
    raise ValueError("include_user_uid 必须是布尔值")


def _normalize_context_length(value: Any) -> int | None:
    """上下文窗口只接受正整数或空值。"""
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ValueError("context_length 必须是正整数")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or value <= 0:
        raise ValueError("context_length 必须是正整数")
    return value


def _remote_context_length(value: Any) -> int | None:
    """远端目录中的非法上下文值只丢弃，不阻断模型拉取。"""
    try:
        return _normalize_context_length(value)
    except ValueError:
        return None


def _normalize_model_item(model: dict[str, Any]) -> dict[str, Any]:
    """规范化模型配置对象，校验运行所需字段。"""
    model_id = str(model.get("id") or "").strip()
    if not model_id:
        raise ValueError("模型 id 不能为空")

    model_type = str(model.get("type") or "unknown").strip()
    if model_type not in VALID_MODEL_TYPES:
        raise ValueError(f"启用模型 {model_id} 的 type 必须是 chat、embedding 或 rerank")

    # source 区分手动添加 vs 远端拉取，用于跳过远端清单存在性的视觉警告。
    source = str(model.get("source") or "remote").strip()
    if source not in VALID_MODEL_SOURCES:
        raise ValueError(f"模型 {model_id} 的 source 必须是 manual 或 remote")

    normalized = dict(model)
    normalized["id"] = model_id
    normalized["type"] = model_type
    normalized["source"] = source
    normalized["display_name"] = str(model.get("display_name") or model.get("name") or model_id)
    normalized["extra"] = _normalize_dict(model.get("extra"))
    if "context_length" in model:
        normalized["context_length"] = _normalize_context_length(model.get("context_length"))
    if "request_body_overrides" in model:
        overrides = model.get("request_body_overrides")
        if not isinstance(overrides, dict):
            raise ValueError(f"模型 {model_id} 的 request_body_overrides 必须是 JSON 对象")

        invalid_keys = [key for key in overrides if not isinstance(key, str) or not key.strip()]
        if invalid_keys:
            raise ValueError(f"模型 {model_id} 的 request_body_overrides 字段名必须是非空字符串")

        unsupported_fields = sorted(set(overrides) - ALLOWED_EXTRA_BODY_FIELDS)
        if unsupported_fields:
            allowed_fields = ", ".join(sorted(ALLOWED_EXTRA_BODY_FIELDS))
            raise ValueError(
                f"模型 {model_id} 的 request_body_overrides 包含不支持的 extra_body 字段: "
                f"{', '.join(unsupported_fields)}；允许字段: {allowed_fields}"
            )

        try:
            json.dumps(overrides, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"模型 {model_id} 的 request_body_overrides 只能包含合法 JSON 值") from exc

        normalized["request_body_overrides"] = dict(overrides)

    if model_type == "embedding":
        dimension = model.get("dimension")
        if dimension not in (None, ""):
            normalized["dimension"] = int(dimension)
        batch_size = model.get("batch_size")
        if batch_size not in (None, ""):
            normalized["batch_size"] = int(batch_size)

    return normalized


def _normalize_model_list(models: Any) -> list[dict[str, Any]]:
    normalized_models: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in _normalize_list(models):
        if not isinstance(item, dict):
            raise ValueError("模型配置必须是对象列表")
        normalized = _normalize_model_item(item)
        if normalized["id"] in seen_ids:
            raise ValueError(f"模型 id 重复: {normalized['id']}")
        seen_ids.add(normalized["id"])
        normalized_models.append(normalized)
    return normalized_models


def _validate_models_capabilities(enabled_models: list[dict], capabilities: set[str]) -> None:
    """校验 enabled_models 中所有模型的 type 都在 provider capabilities 范围内。"""
    for model in enabled_models or []:
        if model["type"] not in capabilities:
            raise ValueError(f"模型 {model['id']} 的 type={model['type']} 不在 provider 能力 {sorted(capabilities)} 内")


def _validate_request_body_overrides_scope(
    enabled_models: list[dict[str, Any]],
    provider_type: str | None,
) -> None:
    """校验请求体覆盖仅用于 OpenAI 兼容供应商的 chat 模型。"""
    for model in enabled_models or []:
        overrides = model.get("request_body_overrides") or {}
        if not overrides:
            continue
        model_id = model.get("id") or ""
        if provider_type not in OPENAI_COMPATIBLE_REQUEST_BODY_PROVIDER_TYPES:
            raise ValueError(f"模型 {model_id} 的 request_body_overrides 仅支持 OpenAI 兼容供应商")
        if model.get("type") != "chat":
            raise ValueError(f"模型 {model_id} 的 request_body_overrides 仅支持 chat 模型")


_FIELD_DEFAULTS: dict[str, Any] = {
    "capabilities": [],
    "enabled_models": [],
    "headers_json": {},
    "extra_json": {},
    "is_enabled": True,
    "is_builtin": False,
    "include_user_uid": False,
}
_FIELD_NORMALIZERS = {
    "capabilities": _normalize_list,
    "enabled_models": _normalize_model_list,
    "headers_json": _normalize_dict,
    "extra_json": _normalize_dict,
    "is_enabled": bool,
    "is_builtin": bool,
    "include_user_uid": _normalize_include_user_uid,
}


def _normalize_payload(data: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    payload = dict(data)
    if not partial or "provider_id" in payload:
        provider_id = str(payload.get("provider_id") or "").strip()
        _validate_provider_id(provider_id)
        payload["provider_id"] = provider_id

    if not partial or "display_name" in payload:
        display_name = str(payload.get("display_name") or "").strip()
        if not display_name:
            raise ValueError("display_name 不能为空")
        payload["display_name"] = display_name

    if not partial or "base_url" in payload:
        base_url = str(payload.get("base_url") or "").strip()
        if not base_url:
            raise ValueError("base_url 不能为空")
        payload["base_url"] = base_url

    for endpoint_field in (
        "models_endpoint",
        "embedding_models_endpoint",
        "rerank_models_endpoint",
    ):
        if endpoint_field in payload:
            endpoint = str(payload.get(endpoint_field) or "").strip()
            payload[endpoint_field] = endpoint

    provider_type = payload.get("provider_type")
    if provider_type is None and not partial:
        payload["provider_type"] = "openai"
    elif provider_type is not None:
        if provider_type not in VALID_PROVIDER_TYPES:
            raise ValueError(f"provider_type 必须是 {', '.join(sorted(VALID_PROVIDER_TYPES))} 之一")

    # partial 模式下仅规范化传入值，非 partial 补全默认值
    for field, default in _FIELD_DEFAULTS.items():
        if field in payload:
            normalizer = _FIELD_NORMALIZERS.get(field)
            payload[field] = normalizer(payload[field]) if normalizer else payload[field]
        elif not partial:
            payload[field] = default

    # 仅当本次 payload 同时携带 capabilities 与 enabled_models 时做一致性校验，
    # 防止前端把超出 provider.capabilities 的模型 type 写入。
    # partial 模式下若只更新其中一项，跳过校验避免误判（DB 已有值不可见）。
    if "capabilities" in payload and "enabled_models" in payload:
        capabilities_set = set(payload.get("capabilities") or [])
        if capabilities_set:
            _validate_models_capabilities(payload.get("enabled_models"), capabilities_set)

    if not partial:
        _validate_request_body_overrides_scope(payload.get("enabled_models"), payload.get("provider_type"))

    return payload


def resolve_api_key(provider: ModelProvider) -> str | None:
    """解析 provider 的 API Key，优先直接配置，其次从环境变量读取。"""
    if provider.api_key:
        return provider.api_key
    if provider.api_key_env:
        return os.getenv(provider.api_key_env)
    return None


def check_credential_status(provider: ModelProvider) -> str:
    """检查 provider 的凭证配置状态。仅对启用的 provider 做校验。"""
    if not provider.is_enabled:
        return "ok"
    if provider.api_key:
        return "ok"
    if provider.api_key_env:
        return "ok" if os.getenv(provider.api_key_env) else "warning"
    return "warning"


def _models_url(base_url: str, endpoint: str | None = None) -> str:
    base = base_url.rstrip("/")
    if not endpoint:
        return base
    endpoint = endpoint.strip()
    if endpoint.startswith(("http://", "https://")):
        return endpoint
    return f"{base}/{endpoint.lstrip('/')}"


def _normalize_remote_model(raw_model: dict[str, Any], model_type: str = "chat") -> dict[str, Any]:
    model_id = str(raw_model.get("id") or "").strip()
    if not model_id:
        return {}

    architecture = _normalize_dict(raw_model.get("architecture"))
    top_provider = _normalize_dict(raw_model.get("top_provider"))
    raw_type = raw_model.get("type")
    normalized_type = raw_type if raw_type in VALID_MODEL_TYPES else model_type
    context_length = _remote_context_length(raw_model.get("context_length"))
    if context_length is None:
        context_length = _remote_context_length(top_provider.get("context_length"))
    normalized = {
        "id": model_id,
        "object": raw_model.get("object"),
        "created": raw_model.get("created"),
        "owned_by": raw_model.get("owned_by"),
        "type": normalized_type,
        "display_name": raw_model.get("name") or model_id,
        "description": raw_model.get("description"),
        "context_length": context_length,
        "max_completion_tokens": top_provider.get("max_completion_tokens"),
        "input_modalities": architecture.get("input_modalities") or [],
        "output_modalities": architecture.get("output_modalities") or [],
        "supported_parameters": raw_model.get("supported_parameters") or [],
        "pricing": raw_model.get("pricing") or {},
        "default_parameters": raw_model.get("default_parameters") or {},
        "raw_metadata": raw_model,
        "extra": {},
    }
    return {key: value for key, value in normalized.items() if value is not None}


async def get_all_model_providers(db: AsyncSession) -> list[ModelProvider]:
    """获取全部独立模型供应商配置。"""
    return await list_model_providers(db)


async def get_model_provider_by_id(db: AsyncSession, provider_id: str) -> ModelProvider | None:
    """按 provider_id 获取独立模型供应商配置。"""
    return await get_model_provider(db, provider_id)


async def ensure_builtin_model_providers_in_db(db: AsyncSession) -> None:
    """确保独立模型配置模块的内置 provider 模板存在。

    这里只补不存在的内置 provider，不覆盖管理员已编辑的配置。
    """
    existing = await list_model_providers(db)
    existing_ids = {p.provider_id: p for p in existing}

    for provider_def in BUILTIN_PROVIDERS:
        provider_id = provider_def["provider_id"]
        existing_provider = existing_ids.get(provider_id)
        if existing_provider:
            if not existing_provider.enabled_models and provider_def.get("enabled_models"):
                existing_provider.enabled_models = _normalize_model_list(provider_def["enabled_models"])
                existing_provider.capabilities = provider_def.get("capabilities") or existing_provider.capabilities
                existing_provider.updated_by = "system"
                await db.flush()
            continue

        payload = {key: value for key, value in provider_def.items() if value is not None}
        payload["enabled_models"] = provider_def.get("enabled_models", [])
        payload["headers_json"] = payload.get("headers_json") or {}
        payload["extra_json"] = payload.get("extra_json") or {}
        payload["is_enabled"] = False
        payload["is_builtin"] = True
        payload["created_by"] = "system"
        payload["updated_by"] = "system"
        await create_model_provider(db, _normalize_payload(payload))


def _validate_user_uid_header(provider_type: str, include_user_uid: bool) -> None:
    """校验 UID 头适配能力与签名密钥，避免保存不生效的 Gemini 设置。"""
    if not include_user_uid:
        return
    if provider_type == "gemini":
        raise ValueError("Gemini 供应商暂不支持请求携带用户 ID")
    if not (os.getenv(USER_UID_SIGNATURE_SECRET_ENV) or "").strip():
        raise ValueError(
            f"开启“请求携带用户 ID”前，需要先在 API/worker 环境变量配置 {USER_UID_SIGNATURE_SECRET_ENV}"
            "（专用随机密钥，勿复用 JWT_SECRET_KEY）；配置方法详见"
            "https://xerrors.github.io/Yuxi/intro/model-config"
        )


async def create_provider_config(
    db: AsyncSession,
    data: dict[str, Any],
    username: str,
    *,
    owner_uid: str | None = None,
) -> ModelProvider:
    """创建独立模型供应商配置；owner_uid 非空表示仅该用户可见的私有模型。"""
    if owner_uid is not None:
        data = dict(data)
        data.pop("provider_id", None)
        data.pop("visibility", None)
        _validate_private_provider_fields(data)
        await _validate_private_model_overrides(data)
        if data.get("base_url"):
            await _validate_private_endpoint(str(data["base_url"]), field="base_url")
        models_endpoint = str(data.get("models_endpoint") or "").strip()
        if models_endpoint.startswith(("http://", "https://")):
            await _validate_private_endpoint(models_endpoint, field="models_endpoint")
        data["provider_id"] = await _generate_private_provider_id(db, owner_uid, str(data.get("display_name") or ""))
    payload = _normalize_payload(data)
    if owner_uid is not None:
        payload["owner_uid"] = owner_uid
        payload["is_builtin"] = False
        payload["api_key_env"] = None
        payload["capabilities"] = ["chat"]
        for endpoint_field in (
            "embedding_base_url",
            "rerank_base_url",
            "embedding_models_endpoint",
            "rerank_models_endpoint",
        ):
            payload[endpoint_field] = None
    else:
        if payload["provider_id"].startswith(_PRIVATE_PROVIDER_PREFIX):
            raise ValueError("全局模型标识不能使用 u- 前缀")
    if await get_model_provider(db, payload["provider_id"]):
        raise ValueError(f"供应商 {payload['provider_id']} 已存在")
    _validate_user_uid_header(payload["provider_type"], payload["include_user_uid"])
    payload["created_by"] = username
    payload["updated_by"] = username
    return await create_model_provider(db, payload)


async def update_provider_config(
    db: AsyncSession,
    provider_id: str,
    data: dict[str, Any],
    username: str,
    *,
    actor: ModelProviderActor,
) -> ModelProvider | None:
    """更新当前访问者可见的独立模型供应商配置。"""
    provider = await get_accessible_model_provider(db, provider_id, actor=actor)
    if provider is None:
        return None
    data = dict(data)
    if "visibility" in data:
        expected = "private" if provider.owner_uid else "global"
        if data["visibility"] != expected:
            raise ValueError("模型可见范围创建后不可修改")
        data.pop("visibility", None)
    if provider.owner_uid is not None:
        _validate_private_provider_fields(data, partial=True)
        await _validate_private_model_overrides(data)
        if data.get("base_url"):
            await _validate_private_endpoint(str(data["base_url"]), field="base_url")
        models_endpoint = str(data.get("models_endpoint") or "").strip()
        if models_endpoint.startswith(("http://", "https://")):
            await _validate_private_endpoint(models_endpoint, field="models_endpoint")
    payload = _normalize_payload(data, partial=True)
    # partial 更新时仅传 enabled_models，结合 DB 中现有 capabilities 校验
    if "enabled_models" in payload and "capabilities" not in payload:
        existing_caps = set(provider.capabilities or [])
        if existing_caps:
            _validate_models_capabilities(payload.get("enabled_models"), existing_caps)
    if "enabled_models" in payload or "provider_type" in payload:
        _validate_request_body_overrides_scope(
            payload.get("enabled_models", provider.enabled_models or []),
            payload.get("provider_type", provider.provider_type),
        )
    _validate_user_uid_header(
        payload.get("provider_type", provider.provider_type),
        payload.get("include_user_uid", provider.include_user_uid),
    )
    payload["updated_by"] = username
    if provider.owner_uid is not None:
        payload["api_key_env"] = None
    return await update_model_provider(db, provider, payload)


async def delete_provider_config(db: AsyncSession, provider_id: str, *, actor: ModelProviderActor) -> bool:
    """删除当前访问者可见的独立模型供应商配置。"""
    provider = await get_accessible_model_provider(db, provider_id, actor=actor)
    if provider is None:
        return False
    await delete_model_provider(db, provider)
    return True


async def _fetch_models_from_endpoint(
    client: httpx.AsyncClient,
    provider: ModelProvider,
    headers: dict[str, str],
    endpoint: str | None,
    model_type: str,
) -> list[dict[str, Any]]:
    """按单个模型类型端点拉取并规范化远端模型列表。"""
    if not endpoint:
        return []

    response = await client.get(_models_url(provider.base_url, endpoint), headers=headers)
    response.raise_for_status()
    payload = response.json()

    raw_models = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(raw_models, list):
        raise ValueError(f"{endpoint} 响应必须是列表或包含 data 列表")

    models = []
    for raw_model in raw_models:
        if isinstance(raw_model, dict):
            normalized = _normalize_remote_model(raw_model, model_type)
            if normalized:
                models.append(normalized)
    return models


async def fetch_remote_models(provider: ModelProvider) -> list[dict[str, Any]]:
    """按 provider 配置实时拉取远端模型列表，不落库。

    Chat 模型默认走 /models；embedding 只有 provider 声明能力时才走
    /embeddings/models；rerank 供应商没有稳定通用端点，配置了 endpoint 才拉取。
    """
    headers = dict(provider.headers_json or {})
    api_key = resolve_api_key(provider)
    if api_key:
        headers.setdefault("Authorization", f"Bearer {api_key}")

    capabilities = set(provider.capabilities or [])
    chat_endpoint = (provider.models_endpoint or "").strip()
    # 仅 chat 能力（含未声明能力的旧数据）默认走 /models；embedding/rerank-only
    # 供应商不该因为 chat 端点不存在而整体拉取失败。
    if not chat_endpoint and (not capabilities or "chat" in capabilities):
        chat_endpoint = "/models"
    endpoint_specs = [(chat_endpoint, "chat")] if chat_endpoint else []
    if "embedding" in capabilities:
        endpoint_specs.append((provider.embedding_models_endpoint, "embedding"))
    if "rerank" in capabilities and provider.rerank_models_endpoint:
        endpoint_specs.append((provider.rerank_models_endpoint, "rerank"))

    seen_ids: set[tuple[str, str]] = set()
    models: list[dict[str, Any]] = []
    client_kwargs: dict[str, Any] = {"timeout": 40.0}
    if getattr(provider, "owner_uid", None) is not None and not _private_network_allowed():
        client_kwargs["transport"] = SSRFGuardTransport()
    async with httpx.AsyncClient(**client_kwargs) as client:
        results = await asyncio.gather(
            *[
                _fetch_models_from_endpoint(client, provider, headers, endpoint, model_type)
                for endpoint, model_type in endpoint_specs
            ]
        )
        for fetched_models in results:
            for model in fetched_models:
                model_key = (model["id"], model["type"])
                if model_key in seen_ids:
                    continue
                seen_ids.add(model_key)
                models.append(model)
    return models


async def test_model_status_by_spec(
    spec: str,
    *,
    uid: str | None = None,
    include_diagnostics: bool = True,
) -> dict:
    """根据 spec 测试模型连接状态；私有模型仅所有者可测试。"""
    from yuxi.models.providers.cache import model_cache

    info = model_cache.get_model_info(spec)
    if not info:
        return {"spec": spec, "status": "error", "message": f"未找到模型: {spec}"}
    if info.owner_uid is not None and info.owner_uid != uid:
        return {"spec": spec, "status": "error", "message": "无权测试该模型"}

    diagnostics = include_diagnostics or info.owner_uid is not None
    try:
        if info.model_type == "embedding":
            from yuxi.models.embed import select_embedding_model

            model = select_embedding_model(spec)
            success, message = await model.test_connection()
            return {
                "spec": spec,
                "status": "available" if success else "unavailable",
                "message": "连接正常" if success else (message if diagnostics else "模型连接失败"),
                "model_type": "embedding",
            }
        if info.model_type == "rerank":
            from yuxi.models.rerank import get_reranker

            model = get_reranker(spec)
            success, message = await model.test_connection()
            return {
                "spec": spec,
                "status": "available" if success else "unavailable",
                "message": "连接正常" if success else (message if diagnostics else "模型连接失败"),
                "model_type": "rerank",
            }

        from yuxi.models.chat import select_model

        model = select_model(model_spec=spec)
        test_messages = [{"role": "user", "content": "Say 1"}]
        response = await model.call(test_messages, stream=False)
        if response and response.content:
            return {"spec": spec, "status": "available", "message": "连接正常", "model_type": "chat"}
        return {"spec": spec, "status": "unavailable", "message": "响应无效", "model_type": "chat"}
    except Exception as e:
        # 全局模型可能包含内部 Base URL，只向管理员回显；私有模型错误已由适配器脱敏，
        # 所有者仍需要状态码与错误码判断额度、鉴权等可操作原因。
        return {
            "spec": spec,
            "status": "error",
            "message": str(e) if diagnostics else "模型连接失败",
            "model_type": info.model_type,
        }
