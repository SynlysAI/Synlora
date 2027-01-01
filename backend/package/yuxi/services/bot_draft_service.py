"""对话式创建草稿：不落库，只存 Redis，刷新即消失；确认后才创建。"""

from __future__ import annotations

import json
import re
import uuid
from copy import deepcopy
from dataclasses import fields
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import (
    BOT_CATEGORIES,
    BOT_EVENT_KEYS,
    BOT_SCHEMA_ID,
    BOT_TOOL_TIERS,
    BUILTIN_AVATAR_KEYS,
    BUILTIN_ROLE_PREFIXES,
    BotDeclarationError,
    parse_bot_declaration,
)
from yuxi.agents.buildin import get_agent_backend
from yuxi.repositories.agent_repository import (
    AgentRepository,
    published_bot,
    trusted_preset_bot,
    user_can_access_agent,
    user_can_manage_agent,
)
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services.agent_config_service import prepare_agent_config_write
from yuxi.services.bot_errors import BotError
from yuxi.services.run_queue_service import get_redis_client
from yuxi.storage.postgres.models_business import Agent, User
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive

DRAFT_TTL_SECONDS = 30 * 60
CATEGORY_AVATARS = {
    "patrol": "patrol-owl",
    "review": "review-fox",
    "data": "data-octopus",
    "research": "research-rabbit",
    "admin": "admin-penguin",
    "general": "general-bot",
}


def _slugify(value: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return base[:56] or f"bot-{uuid.uuid4().hex[:12]}"


def build_declaration(
    payload: dict[str, Any], *, base_declaration: dict[str, Any] | None = None
) -> tuple[dict[str, Any], list[str]]:
    """按草稿输入（可带模板基座）组装并校验 Bot 声明。

    Returns:
        ``(声明, 提示)``；未知头像 key 回落到 ``general-bot`` 并给出提示。

    Raises:
        BotError: 声明不合法（``bot_manifest_invalid``）。
    """
    notes: list[str] = []
    category = str(payload.get("category") or (base_declaration or {}).get("category") or "general")
    if category not in BOT_CATEGORIES:
        raise BotError("bot_manifest_invalid", f"未知分类：{category}")

    if isinstance(base_declaration, dict):
        declaration = deepcopy(base_declaration)
        declaration.pop("unattended_approved", None)
        declaration.pop("template", None)
        declaration.setdefault("schema", BOT_SCHEMA_ID)
        inherited_capabilities = declaration.get("capabilities")
        if isinstance(inherited_capabilities, dict) and isinstance(inherited_capabilities.get("roles"), list):
            inherited_capabilities["roles"] = [
                str(role) for role in inherited_capabilities["roles"] if not str(role).startswith(BUILTIN_ROLE_PREFIXES)
            ]
    else:
        declaration = {"schema": BOT_SCHEMA_ID}

    purpose = str(payload.get("purpose") or declaration.get("purpose") or "").strip()
    if not purpose:
        raise BotError("bot_manifest_invalid", "purpose 不能为空")

    avatar = payload.get("avatar")
    if not isinstance(avatar, dict):
        avatar = declaration.get("avatar") if isinstance(declaration.get("avatar"), dict) else {}
    avatar_kind = str((avatar or {}).get("kind") or "builtin")
    if avatar_kind == "builtin":
        key = str((avatar or {}).get("key") or CATEGORY_AVATARS[category])
        if key not in BUILTIN_AVATAR_KEYS:
            notes.append(f"未知头像 key {key}，已回落到 general-bot")
            key = "general-bot"
        avatar = {"kind": "builtin", "key": key}
    else:
        avatar = {"kind": "upload", "url": str((avatar or {}).get("url") or "")}

    surfaces_value = payload.get("surfaces")
    if surfaces_value is None:
        surfaces_value = declaration.get("surfaces") or ["dispatch"]
    surfaces = [str(item) for item in surfaces_value if str(item) in ("dispatch", "automation")]
    if "dispatch" not in surfaces:
        raise BotError("bot_manifest_invalid", "自建 Bot 至少保留 dispatch 入口；automation 需平台管理员批准后生效")

    if "capabilities" in payload and isinstance(payload.get("capabilities"), dict):
        requested = payload["capabilities"]
        raw_tiers = requested.get("requires_tools") if "requires_tools" in requested else ["research.read"]
        tiers = [str(item) for item in (raw_tiers or [])]
        roles = [str(role) for role in (requested.get("roles") or [])]
        reserved_roles = [role for role in roles if role.startswith(BUILTIN_ROLE_PREFIXES)]
        if reserved_roles:
            raise BotError("bot_manifest_invalid", f"自建 Bot 不能占用内置角色：{', '.join(reserved_roles)}")
        result_kind = str(requested.get("result_kind") or "report")
        capabilities: dict[str, Any] = (
            {
                "roles": roles,
                "requires_tools": tiers,
                "result_kind": result_kind,
            }
            if tiers
            else {}
        )
    elif isinstance(declaration.get("capabilities"), dict):
        capabilities = deepcopy(declaration["capabilities"])
        tiers = [str(item) for item in capabilities.get("requires_tools") or []]
    else:
        tiers = []
        capabilities = {}

    if "automation" in surfaces and not capabilities:
        capabilities = {"roles": [], "requires_tools": ["research.read"], "result_kind": "report"}
        tiers = capabilities["requires_tools"]
    unknown_tiers = [tier for tier in tiers if tier not in BOT_TOOL_TIERS]
    if unknown_tiers:
        raise BotError("bot_manifest_invalid", f"未登记的工具档位：{', '.join(unknown_tiers)}")

    declaration.update(
        {
            "schema": declaration.get("schema") or BOT_SCHEMA_ID,
            "purpose": purpose,
            "avatar": avatar,
            "category": category,
            "surfaces": surfaces,
            "approval": str(payload.get("approval") or declaration.get("approval") or "default"),
        }
    )
    if capabilities:
        declaration["capabilities"] = capabilities
    else:
        declaration.pop("capabilities", None)

    defaults = payload.get("automation_defaults")
    if isinstance(defaults, dict):
        events = [str(item) for item in (defaults.get("events") or []) if str(item) in BOT_EVENT_KEYS]
        automation_defaults: dict[str, Any] = {}
        if isinstance(defaults.get("schedule"), dict):
            automation_defaults["schedule"] = defaults["schedule"]
        if events:
            automation_defaults["events"] = events
        if automation_defaults:
            declaration["automation_defaults"] = automation_defaults
        else:
            declaration.pop("automation_defaults", None)
    elif "automation" in surfaces and "automation_defaults" not in declaration:
        declaration["automation_defaults"] = {
            "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}
        }

    memory = payload.get("memory_enabled")
    if memory is not None:
        declaration["memory"] = {"enabled": bool(memory)}
    elif "memory" not in declaration:
        declaration["memory"] = {"enabled": False}
    if isinstance(payload.get("notification_defaults"), dict):
        if "channels" in payload["notification_defaults"]:
            raise BotError(
                "bot_manifest_invalid",
                "notification_defaults.channels 已迁移到 Plane 工作区通知设置",
            )
        declaration["notification_defaults"] = payload["notification_defaults"]

    try:
        parsed = parse_bot_declaration(declaration)
    except BotDeclarationError as exc:
        raise BotError("bot_manifest_invalid", f"声明不合法：{exc}") from exc
    return parsed.persisted(), notes


async def _load_template_declaration(db: AsyncSession, *, user: User, template_slug: str) -> dict[str, Any] | None:
    """读取用户可见模板的已发布声明；模板不存在或不可见时视为没有基座。"""
    slug = str(template_slug or "").strip()
    if not slug:
        return None
    agent = await AgentRepository(db).get_by_slug(slug)
    if agent is None or agent.is_subagent or not user_can_access_agent(user, agent):
        return None
    published, _state = published_bot(agent)
    from yuxi.repositories.agent_repository import is_published_template

    if not is_published_template(agent, published):
        return None
    return published


async def _name_conflict(db: AsyncSession, *, name: str, slug: str) -> bool:
    """检查同名或同 slug 的主智能体，供草稿卡提示。"""
    name_id = await db.scalar(select(Agent.id).where(func.lower(Agent.name) == name.lower()))
    if name_id is not None:
        return True
    slug_id = await db.scalar(select(Agent.id).where(Agent.slug == slug))
    return slug_id is not None


async def _load_source_agent(db: AsyncSession, *, user: User, source_agent_id: str) -> Agent | None:
    """读取可复制为专用 Bot 能力的现有智能体。"""
    try:
        agent_id = int(str(source_agent_id or "").strip())
    except (TypeError, ValueError):
        return None
    agent = await db.get(Agent, agent_id)
    raw_config = agent.config_json if agent is not None and isinstance(agent.config_json, dict) else {}
    if (
        agent is None
        or agent.is_subagent
        or not user_can_access_agent(user, agent)
        or not user_can_manage_agent(user, agent)
        or published_bot(agent)[0] is not None
        or trusted_preset_bot(agent) is not None
        or raw_config.get("bot") is not None
    ):
        return None
    return agent


async def _dry_run(
    db: AsyncSession,
    *,
    name: str,
    declaration: dict[str, Any],
    slug: str,
    visibility: str,
    memory_enabled: bool,
) -> dict[str, Any]:
    """不调用模型的小试跑：核对声明、冲突、档位与自动化批准状态。"""
    conflict = await _name_conflict(db, name=name, slug=slug)
    tiers = list((declaration.get("capabilities") or {}).get("requires_tools") or [])
    automation = "automation" in (declaration.get("surfaces") or [])
    checks = ["Bot 声明校验通过"]
    if tiers:
        checks.append(f"工具档位：{'、'.join(tiers)}")
    checks.append("自动化为自建 Bot，需平台管理员批准后生效" if automation else "仅派发入口，不启用自动化")
    checks.append(
        "未接入 Plane 工作区，只使用 Synlora 内可用能力"
        if visibility != "workspace"
        else "接入 Plane 工作区后按成员范围授权"
    )
    checks.append("实例记忆已开启" if memory_enabled else "实例记忆未开启")
    return {
        "ok": not conflict,
        "summary": (
            f"试跑完成：可创建「{name}」，它会在收到事项时按职责「{declaration['purpose'][:60]}」处理。"
            if not conflict
            else f"试跑完成，但已存在同名或同标识的 Bot：请先改名再创建「{name}」。"
        ),
        "checks": checks,
        "name_conflict": conflict,
        "tool_tiers": tiers,
        "automation_requested": automation,
    }


async def create_draft(*, user: User, payload: dict[str, Any], db: AsyncSession | None = None) -> dict[str, Any]:
    """生成创建草稿（名称、头像、职责、能力、默认自动化、可见性与试跑结果）。"""
    from yuxi.storage.postgres.manager import pg_manager

    if db is None:
        async with pg_manager.get_async_session_context() as session:
            return await create_draft(user=user, payload=payload, db=session)

    name = str(payload.get("name") or "").strip()
    if not name or len(name) > 100:
        raise BotError("bot_invalid_request", "name 不能为空且不超过 100 字")
    if any(key in payload for key in ("plane_workspace", "ask_scope", "ask_user_ids")):
        raise BotError("bot_forbidden", "工作区绑定与谁能问只能由 Plane 工作区设置管理")
    template_slug = str(payload.get("template_slug") or "").strip()
    source_agent_id = str(payload.get("source_agent_id") or "").strip()
    if template_slug and source_agent_id:
        raise BotError("bot_invalid_request", "模板与现有智能体只能选择一种创建来源")
    if source_agent_id:
        source_agent = await _load_source_agent(db, user=user, source_agent_id=source_agent_id)
        if source_agent is None:
            raise BotError("bot_not_found", "所选对话智能体不存在或不可导入")
    base_declaration = await _load_template_declaration(db, user=user, template_slug=template_slug)
    declaration, notes = build_declaration(payload, base_declaration=base_declaration)
    visibility = str(payload.get("visibility") or "personal")
    if visibility == "workspace":
        raise BotError("bot_forbidden", "工作区实例只能在 Plane 工作区设置中上架")
    if visibility not in ("personal", "team"):
        raise BotError("bot_invalid_request", "visibility 只能是 personal 或 team")
    slug_suggestion = _slugify(payload.get("slug") or name)
    memory_enabled = bool((declaration.get("memory") or {}).get("enabled", False))
    trial = await _dry_run(
        db,
        name=name,
        declaration=declaration,
        slug=slug_suggestion,
        visibility=visibility,
        memory_enabled=memory_enabled,
    )
    draft_id = str(uuid.uuid4())
    draft = {
        "draft_id": draft_id,
        "name": name,
        "slug_suggestion": slug_suggestion,
        "template_slug": template_slug or None,
        "source_agent_id": source_agent_id or None,
        "purpose": declaration["purpose"],
        "category": declaration["category"],
        "avatar": declaration["avatar"],
        "surfaces": declaration["surfaces"],
        "capabilities": declaration.get("capabilities") or {},
        "automation_defaults": declaration.get("automation_defaults") or {},
        "notification_defaults": declaration.get("notification_defaults") or {},
        "visibility": visibility,
        "memory_enabled": memory_enabled,
        "declaration": declaration,
        "notes": notes,
        "trial": trial,
        "created_by": str(user.uid),
        "expires_at": format_utc_datetime(utc_now_naive() + timedelta(seconds=DRAFT_TTL_SECONDS)),
    }
    redis = await get_redis_client()
    await redis.set(f"bot:draft:{draft_id}", json.dumps(draft, ensure_ascii=False), ex=DRAFT_TTL_SECONDS)
    return draft


async def get_draft(draft_id: str) -> dict[str, Any]:
    """读取草稿；不存在或已过期时按 ``bot_draft_not_found`` 处理。"""
    redis = await get_redis_client()
    raw = await redis.get(f"bot:draft:{str(draft_id)}")
    if not raw:
        raise BotError("bot_draft_not_found", "草稿不存在或已过期")
    try:
        draft = json.loads(raw)
    except (TypeError, ValueError):
        raise BotError("bot_draft_not_found", "草稿不存在或已过期") from None
    if not isinstance(draft, dict):
        raise BotError("bot_draft_not_found", "草稿不存在或已过期")
    return draft


def _draft_apply_fields(draft: dict[str, Any], payload: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """从草稿与确认载荷构造 Agent 与实例输入，供首次应用和重放共用。"""
    from yuxi.services import bot_service

    bot_service.reject_retired_look_around(payload)
    if any(key in payload for key in ("plane_workspace", "ask_scope", "ask_user_ids")):
        raise BotError("bot_forbidden", "工作区绑定与谁能问只能由 Plane 工作区设置管理")
    name = str(payload.get("name") or draft.get("name") or "").strip()
    if not name or len(name) > 100:
        raise BotError("bot_invalid_request", "name 不能为空且不超过 100 字")
    declaration_payload: dict[str, Any] = {
        "purpose": payload.get("purpose") or draft.get("purpose"),
        "avatar": payload.get("avatar") or draft.get("avatar"),
        "category": payload.get("category") or draft.get("category"),
        "approval": payload.get("approval") or (draft.get("declaration") or {}).get("approval"),
        "memory_enabled": payload.get("memory_enabled", draft.get("memory_enabled")),
    }
    for key in ("surfaces", "capabilities", "automation_defaults", "notification_defaults"):
        if key in payload:
            declaration_payload[key] = payload[key]
    if draft.get("notification_defaults"):
        declaration_payload["notification_defaults"] = draft["notification_defaults"]
    declaration, _notes = build_declaration(declaration_payload, base_declaration=draft.get("declaration"))
    visibility = str(payload.get("visibility") or draft.get("visibility") or "personal")
    if visibility == "workspace":
        raise BotError("bot_forbidden", "工作区实例只能在 Plane 工作区设置中上架")
    if visibility not in ("personal", "team"):
        raise BotError("bot_invalid_request", "visibility 只能是 personal 或 team")
    instance_payload: dict[str, Any] = {
        "bot_slug": "",
        "visibility": visibility,
        "approval_mode": payload.get("approval_mode"),
        "memory_enabled": bool((declaration.get("memory") or {}).get("enabled", False)),
        "memory_upkeep_enabled": bool(payload.get("memory_upkeep_enabled", False)),
        "concurrency_limit": payload.get("concurrency_limit"),
        "daily_unattended_limit": payload.get("daily_unattended_limit"),
    }
    for key in ("team", "scope", "scope_reason", "notification"):
        if key in payload:
            instance_payload[key] = payload[key]
    return name, declaration, instance_payload


async def _draft_source_agent(
    db: AsyncSession,
    *,
    user: User,
    draft: dict[str, Any],
) -> Agent | None:
    """读取草稿绑定的来源智能体，并再次确认它仍可导入。"""
    source_agent_id = str(draft.get("source_agent_id") or "")
    if not source_agent_id:
        return None
    source_agent = await _load_source_agent(db, user=user, source_agent_id=source_agent_id)
    if source_agent is None:
        raise BotError("bot_not_found", "所选对话智能体不存在或不可导入")
    return source_agent


async def _draft_context(
    db: AsyncSession,
    *,
    user: User,
    source_agent: Agent | None,
    payload: dict[str, Any],
) -> tuple[str, dict[str, Any], dict[str, set[str]]]:
    """校验草稿导入与确认载荷中的上下文，并返回可写配置。"""
    backend_id = source_agent.backend_id if source_agent is not None else "ChatbotAgent"
    context_schema = get_agent_backend(backend_id).context_schema
    source_context = deepcopy((source_agent.config_json or {}).get("context") or {}) if source_agent is not None else {}
    submitted_context = payload.get("context")
    if submitted_context is not None and not isinstance(submitted_context, dict):
        raise BotError("bot_invalid_request", "context 必须是对象")
    submitted_context = submitted_context if isinstance(submitted_context, dict) else {}
    declared_fields = {item.name for item in fields(context_schema) if item.metadata.get("configurable", True)}
    unknown_context = sorted(set(submitted_context) - declared_fields)
    if unknown_context:
        raise BotError("bot_invalid_request", f"未知智能体配置：{'、'.join(unknown_context)}")
    try:
        filtered, config_resource_access = await prepare_agent_config_write(
            {"context": {**source_context, **submitted_context}},
            context_schema=context_schema,
            db=db,
            user=user,
        )
    except (ValueError, RuntimeError) as exc:
        raise BotError("bot_invalid_request", f"智能体配置不合法：{exc}") from exc
    filtered_context = filtered.get("context") if isinstance(filtered.get("context"), dict) else {}
    denied_context = sorted(set(submitted_context) - set(filtered_context))
    if denied_context:
        raise BotError("bot_forbidden", f"当前角色不能修改智能体配置：{'、'.join(denied_context)}")
    return backend_id, filtered_context, config_resource_access


def _draft_apply_intent(
    draft_id: str,
    name: str,
    declaration: dict[str, Any],
    source_agent_id: str,
    context: dict[str, Any],
) -> dict[str, Any]:
    """草稿确认的稳定意图；同名请求重放时用于拒绝不同载荷。"""
    return {
        "draft_id": draft_id,
        "name": name,
        "declaration": declaration,
        "source_agent_id": source_agent_id,
        "context": context,
    }


async def _draft_apply_result(db: AsyncSession, *, instance, user: User) -> dict[str, Any]:
    from yuxi.services import bot_service

    agent = await AgentRepository(db).get_by_slug(instance.bot_slug)
    return {
        "agent": {
            "slug": instance.bot_slug,
            "name": agent.name if agent else instance.display_name,
            "description": (agent.description or "") if agent else "",
        },
        "instance": await bot_service.serialize_instance_detail(db, instance, user=user),
    }


async def apply_draft(
    db: AsyncSession,
    *,
    user: User,
    draft_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """确认创建草稿：先建带声明的自建智能体，再启用实例；创建前不落库。"""
    from yuxi.services import bot_service

    request_id = str(payload.get("request_id") or "").strip()
    if not request_id:
        raise BotError("bot_invalid_request", "request_id 不能为空")
    repo = BotRepository(db)
    existing = await repo.get_instance_by_creation_request(request_id)
    try:
        draft = await get_draft(draft_id)
    except BotError:
        if existing is None:
            raise
        draft = None
    if draft is not None and str(draft.get("created_by") or "") != str(user.uid):
        raise BotError("bot_draft_not_found", "草稿不存在或已过期")
    if existing is not None:
        if existing.owner_uid != str(user.uid):
            raise BotError("bot_request_conflict", "request_id 已被不同载荷复用")
        if draft is not None:
            applied_request_id = str(draft.get("applied_request_id") or "")
            if applied_request_id and applied_request_id != request_id:
                raise BotError("bot_request_conflict", "request_id 已被不同载荷复用")
            name, declaration, instance_payload = _draft_apply_fields(draft, payload)
            try:
                source_agent = await _draft_source_agent(db, user=user, draft=draft)
            except BotError as exc:
                if exc.code == "bot_not_found":
                    return await _draft_apply_result(db, instance=existing, user=user)
                raise
            _backend_id, context, _resource_access = await _draft_context(
                db,
                user=user,
                source_agent=source_agent,
                payload=payload,
            )
            replay_payload = {**instance_payload, "request_id": request_id, "bot_slug": existing.bot_slug}
            await bot_service.create_instance(
                db,
                user=user,
                payload=replay_payload,
                extra_intent=_draft_apply_intent(
                    draft_id,
                    name,
                    declaration,
                    str(draft.get("source_agent_id") or ""),
                    context,
                ),
                commit=False,
                inherit_plane_workspace=True,
            )
        return await _draft_apply_result(db, instance=existing, user=user)

    if str(draft.get("applied_request_id") or ""):
        raise BotError("bot_request_conflict", "草稿已经应用，请刷新后查看")
    name, declaration, instance_payload = _draft_apply_fields(draft, payload)
    existing_name = await db.scalar(select(Agent.id).where(func.lower(Agent.name) == name.lower()))
    if existing_name is not None:
        raise BotError("bot_name_conflict", "已有同名 Bot，请改名后再创建")
    slug = _slugify(payload.get("slug") or draft.get("slug_suggestion") or name)
    source_agent_id = str(draft.get("source_agent_id") or "")
    source_agent = await _draft_source_agent(db, user=user, draft=draft)
    backend_id, context, config_resource_access = await _draft_context(
        db,
        user=user,
        source_agent=source_agent,
        payload=payload,
    )
    try:
        agent = await AgentRepository(db).create(
            name=name,
            slug=slug,
            backend_id=backend_id,
            description=declaration["purpose"],
            config_json={"bot": declaration, **({"context": context} if context else {})},
            config_resource_access=config_resource_access,
            created_by=str(user.uid),
            creator=user,
            commit=False,
        )
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={**instance_payload, "request_id": request_id, "bot_slug": agent.slug},
            extra_intent=_draft_apply_intent(
                draft_id,
                name,
                declaration,
                source_agent_id,
                context,
            ),
            commit=False,
            inherit_plane_workspace=True,
        )
        if instance.bot_slug != agent.slug:
            await db.rollback()
            current = await repo.get_instance_by_creation_request(request_id)
            if current is None:
                raise BotError("bot_request_conflict", "request_id 已被不同载荷复用")
            return await _draft_apply_result(db, instance=current, user=user)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise BotError("bot_name_conflict", "Bot 名称、标识或请求冲突，请修改后重试") from exc
    except BotDeclarationError as exc:
        await db.rollback()
        raise BotError("bot_manifest_invalid", f"声明不合法：{exc}") from exc
    except ValueError as exc:
        await db.rollback()
        raise BotError("bot_invalid_request", f"智能体配置不合法：{exc}") from exc
    except BotError:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise
    if instance.plane_workspace_id:
        await bot_service.bind_instance_now(db, instance=instance)
        if instance.status == "ACTIVE":
            await bot_service.sync_instance_subscriptions(db, instance=instance)
    result = await _draft_apply_result(db, instance=instance, user=user)
    try:
        redis = await get_redis_client()
        draft = {
            **draft,
            "applied_request_id": request_id,
            "applied_instance_id": str(instance.id),
        }
        await redis.set(f"bot:draft:{draft_id}", json.dumps(draft, ensure_ascii=False), ex=DRAFT_TTL_SECONDS)
    except Exception:  # noqa: BLE001 - 草稿过期自然清理，不因缓存写入失败回滚已创建结果
        pass
    return result
