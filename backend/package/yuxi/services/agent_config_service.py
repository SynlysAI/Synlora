from __future__ import annotations

from dataclasses import fields
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.buildin import get_agent_backend
from yuxi.agents.context import (
    BaseContext,
    filter_config_by_role,
    resolve_agent_resource_options,
)
from yuxi.agents.presets import discover_agent_presets
from yuxi.models.providers.cache import model_cache
from yuxi.repositories.agent_repository import AgentRepository
from yuxi.storage.postgres.models_business import User


def _validate_agent_model_access(
    config_json: dict[str, Any],
    *,
    context_schema: type[BaseContext] | None,
    user: User,
) -> None:
    """拒绝把当前用户无权使用的私有模型写入智能体配置。"""
    context = config_json.get("context")
    if not isinstance(context, dict):
        return
    uid = str(getattr(user, "uid", "") or "")
    for item in fields(context_schema or BaseContext):
        if item.metadata.get("kind") != "llm":
            continue
        value = context.get(item.name)
        if not isinstance(value, str) or not value.strip():
            continue
        if not uid:
            raise ValueError("无法确认用户身份，不能配置智能体模型")
        info = model_cache.get_model_info(value.strip())
        if info is None:
            raise ValueError("智能体模型不存在或不可用")
        if info.model_type != "chat":
            raise ValueError("智能体模型必须是聊天模型")
        if info.owner_uid is not None and info.owner_uid != uid:
            raise ValueError("智能体模型包含无权使用的私有模型")


async def prepare_agent_config_write(
    config_json: dict[str, Any],
    *,
    context_schema: type[BaseContext] | None,
    db: AsyncSession,
    user: User,
) -> tuple[dict[str, Any], dict[str, set[str]]]:
    """过滤可写配置，并解析本次资源补丁对应的可访问键。"""
    filtered = filter_config_by_role(config_json, user.role, context_schema)
    _validate_agent_model_access(filtered, context_schema=context_schema, user=user)
    context = filtered.get("context")
    if not isinstance(context, dict):
        return filtered, {}

    resource_fields = (context_schema or BaseContext).get_resource_fields()
    submitted_fields = {
        field_name
        for field_name in resource_fields.keys() & context.keys()
        if isinstance(context[field_name], list) and context[field_name]
    }
    if not submitted_fields:
        return filtered, {}

    option_fields = {resource_fields[name] for name in submitted_fields}
    options = await resolve_agent_resource_options(option_fields, db=db, user=user)

    resource_access: dict[str, set[str]] = {}
    for field_name in submitted_fields:
        option_field = resource_fields[field_name]
        if option_field not in options:
            raise RuntimeError(f"智能体资源字段 {field_name} 缺少权限解析结果")
        resource_access[field_name] = {option["key"] for option in options[option_field]}
    return filtered, resource_access


async def initialize_agent_presets(db: AsyncSession) -> None:
    """确认所有角色后端存在，再按既有落库规则初始化。"""
    presets = discover_agent_presets()
    for preset in presets:
        get_agent_backend(preset.backend_id)
    repository = AgentRepository(db)
    for preset in presets:
        await repository.ensure_preset(preset)
    from yuxi.services.market_service import sync_official_templates

    await sync_official_templates(db)
