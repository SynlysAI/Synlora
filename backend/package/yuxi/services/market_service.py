"""工作区市场的发布、发现与使用用例。"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from dataclasses import fields
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import BotDeclarationError
from yuxi.agents.buildin import get_agent_backend
from yuxi.agents.manifest import AgentManifestError
from yuxi.models.providers.cache import model_cache
from yuxi.permissions.resource_permission import normalize_permission_config, scope_matches
from yuxi.repositories.agent_repository import (
    AgentRepository,
    is_published_template,
    published_bot,
    trusted_preset_bot,
    user_can_share_agent,
)
from yuxi.repositories.bot_repository import BotRepository
from yuxi.repositories.department_repository import DepartmentRepository
from yuxi.repositories.market_repository import MarketRepository
from yuxi.repositories.user_repository import UserRepository
from yuxi.services import bot_service
from yuxi.services.agent_config_service import prepare_agent_config_write
from yuxi.services.market_errors import MarketError
from yuxi.storage.postgres.models_business import Agent, MarketListing, MarketRevision, User
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive

MARKET_ASSET_TYPES = {"agent", "bot"}
MARKET_SCOPES = {"user", "department", "global"}
ADMIN_ROLES = {"admin", "superadmin"}


def _canonical_hash(value: Any) -> str:
    """计算稳定 JSON 哈希，用于判断分享定义是否变化。"""
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _text(value: Any, *, field: str, required: bool, max_length: int) -> str:
    """裁剪并校验市场元数据文本。"""
    result = str(value or "").strip()
    if required and not result:
        raise MarketError("market_invalid_request", f"{field}不能为空", status_code=422)
    if len(result) > max_length:
        raise MarketError("market_invalid_request", f"{field}不能超过 {max_length} 个字", status_code=422)
    return result


def _normalize_scope(scope: dict[str, Any] | None, user: User) -> dict[str, Any]:
    """校验发布范围和当前用户的发布权限。"""
    try:
        normalized = normalize_permission_config(
            {"version": 2, "read_scope": scope, "manage_scope": None},
            strict=True,
        )["read_scope"]
    except (TypeError, ValueError) as exc:
        raise MarketError("market_invalid_request", "分享范围不合法", status_code=422) from exc
    if not isinstance(normalized, dict):
        raise MarketError("market_invalid_request", "请选择分享范围", status_code=422)
    level = normalized["access_level"]
    if level not in MARKET_SCOPES:
        raise MarketError("market_invalid_request", "分享范围不合法", status_code=422)
    if user.role in ADMIN_ROLES:
        return normalized
    if level == "global":
        raise MarketError("market_forbidden", "只有管理员可以向整个工作区分享", status_code=403)
    if level == "department":
        department_id = getattr(user, "department_id", None)
        if department_id is None or set(normalized["department_ids"]) != {int(department_id)}:
            raise MarketError("market_forbidden", "只能分享给自己的部门或指定成员", status_code=403)
    return normalized


def _check_private_models(config: dict[str, Any], *, backend_id: str) -> None:
    """拒绝把作者私有模型带进可供他人使用的快照。"""
    schema = get_agent_backend(backend_id).context_schema
    context = config.get("context")
    if not isinstance(context, dict):
        return
    for item in fields(schema):
        if item.metadata.get("kind") != "llm":
            continue
        model_id = context.get(item.name)
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        info = model_cache.get_model_info(model_id.strip())
        if info is not None and info.owner_uid is not None:
            raise MarketError(
                "market_private_model",
                "该作品使用了个人模型。请改用共享模型后再分享",
                status_code=422,
            )
        if info is None and model_id.strip().startswith("u-"):
            raise MarketError(
                "market_private_model",
                "该作品使用了无法共享的个人模型",
                status_code=422,
            )


def _strip_approvals(config: dict[str, Any]) -> None:
    """复制定义时不继承定时任务批准、无人值守批准与通知默认值。"""
    manifest = config.get("manifest")
    if isinstance(manifest, dict):
        surfaces = manifest.get("surfaces")
        if isinstance(surfaces, list) and "schedule" in surfaces:
            manifest["surfaces"] = [surface for surface in surfaces if surface != "schedule"]
            manifest.pop("schedule", None)
            manifest.pop("task", None)
    bot = config.get("bot")
    if isinstance(bot, dict):
        bot.pop("unattended_approved", None)
        bot.pop("notification_defaults", None)


def _capability_summary(
    agent: Agent,
    asset_type: str,
    config: dict[str, Any],
    *,
    automation_approved: bool = False,
) -> dict[str, Any]:
    """生成只描述能力、不暴露配置正文的市场摘要。"""
    backend = get_agent_backend(agent.backend_id)
    context = config.get("context") or {}
    resource_fields = backend.context_schema.get_resource_fields()
    resource_count = sum(1 for name in resource_fields if context.get(name) not in (None, "", []))
    capabilities: list[str] = []
    automation_state = ""
    if asset_type == "agent":
        capabilities.append("即时对话")
    else:
        bot = config.get("bot") or {}
        surfaces = set(bot.get("surfaces") or [])
        capabilities.append("常驻执行")
        if "dispatch" in surfaces:
            capabilities.append("主对话派发")
        if (bot.get("memory") or {}).get("enabled"):
            capabilities.append("保留记忆")
        if "automation" in surfaces:
            if automation_approved:
                capabilities.append("自动化已批准")
                automation_state = "approved"
            else:
                capabilities.append("自动化需批准")
                automation_state = "requires_approval"
    return {
        "capabilities": capabilities,
        "resource_count": resource_count,
        "automation_state": automation_state,
    }


def _build_snapshot(
    agent: Agent,
    *,
    asset_type: str,
    preserve_automation_approval: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """从来源智能体提取可复用定义，剔除运行数据与批准标记。"""
    if asset_type not in MARKET_ASSET_TYPES:
        raise MarketError("market_invalid_request", "作品类型只能是智能体或常驻 Bot", status_code=422)
    if agent.is_subagent:
        raise MarketError("market_invalid_request", "子智能体不能直接分享", status_code=422)
    published = None
    published_state = None
    if asset_type == "bot":
        published, published_state = published_bot(agent)
        if published is None:
            raise MarketError("market_invalid_request", "该智能体尚未发布为常驻 Bot", status_code=422)

    config = copy.deepcopy(agent.config_json or {})
    config.pop("market", None)
    config.pop("installed_from", None)
    if asset_type == "agent":
        config.pop("bot", None)
    elif not isinstance(config.get("bot"), dict):
        config["bot"] = copy.deepcopy(published)
    _strip_approvals(config)
    _check_private_models(config, backend_id=agent.backend_id)
    snapshot = {
        "schema": "synlora-market-snapshot.v1",
        "asset_type": asset_type,
        "backend_id": agent.backend_id,
        "icon": agent.icon,
        "pics": list(agent.pics or []),
        "config": config,
    }
    return snapshot, _capability_summary(
        agent,
        asset_type,
        config,
        automation_approved=preserve_automation_approval and published_state == "approved",
    )


def _present_listing(
    listing: MarketListing,
    revision: MarketRevision,
    *,
    user: User,
) -> dict[str, Any]:
    """序列化用户可见的市场卡片和详情元数据。"""
    scope = listing.read_scope or {}
    level = scope.get("access_level")
    audience_label = {"global": "当前工作区全部用户", "department": "指定部门", "user": "指定成员"}.get(
        level,
        "指定范围",
    )
    is_mine = bool(not listing.official and listing.author_uid and str(listing.author_uid) == str(user.uid))
    payload = {
        "id": listing.id,
        "asset_type": listing.asset_type,
        "title": listing.title,
        "description": listing.description,
        "example_prompt": listing.example_prompt or "",
        "author": {
            "uid": listing.author_uid or "",
            "name": listing.author_name,
        },
        "audience": {"label": audience_label},
        "official": bool(listing.official),
        "status": listing.status,
        "version": int(listing.current_version or 1),
        "published_at": format_utc_datetime(revision.published_at) or "",
        "updated_at": format_utc_datetime(listing.updated_at) or "",
        "is_mine": is_mine,
        "can_manage": is_mine,
        "capabilities": list((revision.summary or {}).get("capabilities") or []),
        "resource_count": int((revision.summary or {}).get("resource_count") or 0),
        "automation_state": str((revision.summary or {}).get("automation_state") or ""),
    }
    if is_mine:
        payload["source_slug"] = listing.source_slug
        payload["read_scope"] = copy.deepcopy(scope)
    return payload


async def _revision_for_listing(db: AsyncSession, listing: MarketListing) -> MarketRevision:
    """读取作品当前修订；不一致时显式失败。"""
    revision = await MarketRepository(db).get_revision(listing.id, int(listing.current_version or 1))
    if revision is None:
        raise MarketError("market_revision_missing", "作品当前版本不存在", status_code=409)
    return revision


async def list_listings(
    db: AsyncSession,
    *,
    user: User,
    asset_type: str = "",
    search: str = "",
    mine: bool = False,
) -> dict[str, Any]:
    """列出当前用户可发现或自己分享过的市场作品。"""
    if asset_type and asset_type not in MARKET_ASSET_TYPES:
        raise MarketError("market_invalid_request", "作品类型不合法", status_code=422)
    repository = MarketRepository(db)
    rows = (
        await repository.list_by_author(str(user.uid), asset_type=asset_type, search=search)
        if mine
        else await repository.list_active(
            user_uid=str(user.uid),
            department_id=getattr(user, "department_id", None),
            asset_type=asset_type,
            search=search,
        )
    )
    items: list[dict[str, Any]] = []
    for listing in rows:
        if not mine and not scope_matches(user, listing.read_scope):
            continue
        revision = await repository.get_revision(listing.id, int(listing.current_version or 1))
        if revision is None:
            continue
        items.append(_present_listing(listing, revision, user=user))
    return {"listings": items, "total": len(items)}


async def get_listing(db: AsyncSession, *, user: User, listing_id: str) -> dict[str, Any]:
    """读取一个有权发现或管理的市场作品。"""
    listing = await MarketRepository(db).get_listing(listing_id)
    if listing is None:
        raise MarketError("market_listing_not_found", "市场作品不存在", status_code=404)
    is_author = bool(listing.author_uid and str(listing.author_uid) == str(user.uid))
    if not is_author and (listing.status != "active" or not scope_matches(user, listing.read_scope)):
        raise MarketError("market_listing_not_found", "市场作品不存在", status_code=404)
    revision = await _revision_for_listing(db, listing)
    return {"listing": _present_listing(listing, revision, user=user)}


async def list_shareable_sources(db: AsyncSession, *, user: User) -> dict[str, Any]:
    """列出当前用户可发布为市场作品的来源。"""
    rows: list[dict[str, Any]] = []
    repository = MarketRepository(db)
    for agent in await AgentRepository(db).list_visible(user=user):
        if not user_can_share_agent(user, agent):
            continue
        published, _state = published_bot(agent)
        asset_types = ["agent", "bot"] if published is not None else ["agent"]
        listings: dict[str, Any] = {}
        for asset_type in asset_types:
            listing = await repository.get_by_source(agent.slug, asset_type)
            if listing is None or not listing.author_uid or str(listing.author_uid) != str(user.uid):
                continue
            listings[asset_type] = {
                "id": listing.id,
                "title": listing.title,
                "description": listing.description,
                "example_prompt": listing.example_prompt or "",
                "read_scope": copy.deepcopy(listing.read_scope or {}),
                "status": listing.status,
                "version": int(listing.current_version or 1),
            }
        rows.append(
            {
                "slug": agent.slug,
                "name": agent.name,
                "description": agent.description or "",
                "asset_types": asset_types,
                "listings": listings,
            }
        )
    return {"sources": rows}


async def list_share_options(db: AsyncSession, *, user: User) -> dict[str, Any]:
    """返回当前用户可选择的成员与部门分享候选项。"""
    departments = await DepartmentRepository(db).list_name_options(limit=200)
    if user.role not in ADMIN_ROLES:
        department_id = getattr(user, "department_id", None)
        departments = [
            (item_id, name)
            for item_id, name in departments
            if department_id is not None and item_id == int(department_id)
        ]
    users = await UserRepository(db).list_member_options(limit=500)
    department_names = {department_id: name for department_id, name in departments}
    return {
        "departments": [{"id": department_id, "name": name} for department_id, name in departments],
        "users": [
            {
                "uid": uid,
                "name": name,
                "department_id": department_id,
                "department_name": department_names.get(department_id, ""),
            }
            for uid, name, department_id in users
        ],
    }


async def publish_listing(db: AsyncSession, *, user: User, payload: dict[str, Any]) -> dict[str, Any]:
    """分享来源作品；定义变化时追加版本，元数据变化保留版本。"""
    source_slug = _text(
        payload.get("source_slug") or payload.get("slug"),
        field="来源作品",
        required=True,
        max_length=80,
    )
    asset_type = _text(payload.get("asset_type"), field="作品类型", required=True, max_length=16)
    source = await AgentRepository(db).get_by_slug(source_slug)
    if source is None or not user_can_share_agent(user, source):
        raise MarketError("market_source_not_found", "可分享的来源作品不存在", status_code=404)
    default_scope = {
        "access_level": "user",
        "department_ids": [],
        "user_uids": [str(user.uid)],
    }
    scope = _normalize_scope(payload.get("read_scope") or default_scope, user)
    try:
        snapshot, summary = _build_snapshot(source, asset_type=asset_type)
    except MarketError:
        raise
    except ValueError as exc:
        raise MarketError(
            "market_requirements_unavailable",
            "该作品依赖的后端当前不可用",
            status_code=409,
        ) from exc
    snapshot_hash = _canonical_hash(snapshot)
    title = _text(payload.get("title") or source.name, field="名称", required=True, max_length=120)
    description = _text(
        payload.get("description") or source.description,
        field="职责",
        required=True,
        max_length=280,
    )
    example_prompt = _text(
        payload.get("example_prompt"),
        field="使用示例",
        required=False,
        max_length=600,
    )

    repository = MarketRepository(db)
    listing = await repository.get_by_source(source.slug, asset_type)
    now = utc_now_naive()
    try:
        if listing is None:
            listing = MarketListing(
                id=str(uuid.uuid4()),
                asset_type=asset_type,
                source_slug=source.slug,
                title=title,
                description=description,
                example_prompt=example_prompt,
                author_uid=str(user.uid),
                author_name=str(getattr(user, "username", "") or user.uid),
                read_scope=scope,
                status="active",
                current_version=1,
                official=False,
                created_at=now,
                updated_at=now,
            )
            await repository.add_listing(listing)
            await repository.add_revision(
                MarketRevision(
                    id=str(uuid.uuid4()),
                    listing_id=listing.id,
                    version=1,
                    snapshot_hash=snapshot_hash,
                    snapshot=snapshot,
                    summary=summary,
                    published_by=str(user.uid),
                    published_at=now,
                )
            )
        else:
            locked_listing = await repository.get_listing(listing.id, for_update=True)
            if locked_listing is None:
                raise MarketError("market_listing_conflict", "作品已发生变化，请刷新后重试")
            listing = locked_listing
            was_official = bool(listing.official)
            if was_official and listing.status == "active":
                raise MarketError("market_forbidden", "官方作品由目录同步维护，不能直接更新", status_code=403)
            if not was_official and (not listing.author_uid or str(listing.author_uid) != str(user.uid)):
                raise MarketError("market_forbidden", "只能更新自己分享的作品", status_code=403)
            if was_official:
                listing.official = False
                listing.author_uid = str(user.uid)
                listing.author_name = str(getattr(user, "username", "") or user.uid)
            listing.title = title
            listing.description = description
            listing.example_prompt = example_prompt
            listing.read_scope = scope
            listing.status = "active"
            listing.updated_at = now
            current = await repository.get_revision(listing.id, int(listing.current_version or 1))
            if was_official or current is None or current.snapshot_hash != snapshot_hash:
                next_version = int(listing.current_version or 1) + 1
                listing.current_version = next_version
                await repository.add_revision(
                    MarketRevision(
                        id=str(uuid.uuid4()),
                        listing_id=listing.id,
                        version=next_version,
                        snapshot_hash=snapshot_hash,
                        snapshot=snapshot,
                        summary=summary,
                        published_by=str(user.uid),
                        published_at=now,
                    )
                )
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise MarketError("market_listing_conflict", "该作品刚刚由另一请求分享，请刷新后重试") from exc
    await db.refresh(listing)
    revision = await _revision_for_listing(db, listing)
    return {"listing": _present_listing(listing, revision, user=user)}


async def unpublish_listing(db: AsyncSession, *, user: User, listing_id: str) -> dict[str, Any]:
    """停止一个作品的新发现与新使用，保留已经独立的副本。"""
    repository = MarketRepository(db)
    listing = await repository.get_listing(listing_id, for_update=True)
    if listing is None:
        raise MarketError("market_listing_not_found", "市场作品不存在", status_code=404)
    if listing.official:
        raise MarketError("market_forbidden", "官方作品由目录同步维护，不能单独取消分享", status_code=403)
    if not listing.author_uid or str(listing.author_uid) != str(user.uid):
        raise MarketError("market_forbidden", "只能取消自己分享的作品", status_code=403)
    listing.status = "unpublished"
    listing.updated_at = utc_now_naive()
    await db.commit()
    revision = await _revision_for_listing(db, listing)
    return {"listing": _present_listing(listing, revision, user=user)}


def _materialized_slug(*, user: User, revision: MarketRevision) -> str:
    """为某个用户与修订生成稳定且不泄露身份的内部 slug。"""
    seed = f"{user.uid}:{revision.id}".encode()
    return f"market-{hashlib.sha256(seed).hexdigest()[:32]}"


async def _prepare_snapshot_agent_config(
    db: AsyncSession,
    *,
    user: User,
    revision: MarketRevision,
) -> tuple[dict[str, Any], str, dict[str, Any], dict[str, set[str]]]:
    """校验快照的后端、模型与资源引用，返回可创建副本的配置。"""
    snapshot = revision.snapshot or {}
    config = copy.deepcopy(snapshot.get("config") or {})
    backend_id = str(snapshot.get("backend_id") or "")
    try:
        backend = get_agent_backend(backend_id)
        prepared, resource_access = await prepare_agent_config_write(
            config,
            context_schema=backend.context_schema,
            db=db,
            user=user,
        )
    except (BotDeclarationError, AgentManifestError, ValueError) as exc:
        raise MarketError(
            "market_requirements_unavailable",
            "该作品依赖的资源当前不可用，或你的账号尚未完成必要接入",
            status_code=409,
        ) from exc
    return snapshot, backend_id, prepared, resource_access


async def _materialize_agent(
    db: AsyncSession,
    *,
    user: User,
    listing: MarketListing,
    revision: MarketRevision,
) -> Agent:
    """从不可变修订创建一个归当前用户所有的独立智能体。"""
    slug = _materialized_slug(user=user, revision=revision)
    repository = AgentRepository(db)
    existing = await repository.get_by_slug(slug)
    if existing is not None:
        expected = f"market:{revision.id}"
        installed_from = (existing.config_json or {}).get("installed_from")
        if str(existing.created_by or "") != str(user.uid) or installed_from != expected:
            raise MarketError("market_listing_conflict", "市场副本标识冲突", status_code=409)
        return existing

    snapshot, backend_id, prepared, resource_access = await _prepare_snapshot_agent_config(
        db,
        user=user,
        revision=revision,
    )
    try:
        async with db.begin_nested():
            return await repository.create(
                name=f"{listing.title}（市场）"[:100],
                slug=slug,
                backend_id=backend_id,
                description=listing.description,
                icon=snapshot.get("icon"),
                pics=list(snapshot.get("pics") or []),
                config_json=prepared,
                config_resource_access=resource_access,
                created_by=str(user.uid),
                creator=user,
                installed_from=f"market:{revision.id}",
                commit=False,
            )
    except (BotDeclarationError, AgentManifestError, ValueError) as exc:
        raise MarketError(
            "market_requirements_unavailable",
            "该作品依赖的资源当前不可用，或你的账号尚未完成必要接入",
            status_code=409,
        ) from exc


async def use_listing(db: AsyncSession, *, user: User, listing_id: str) -> dict[str, Any]:
    """使用当前版本：智能体得到独立副本，常驻 Bot 得到独立实例。"""
    listing = await MarketRepository(db).get_listing(listing_id)
    if listing is None or listing.status != "active" or not scope_matches(user, listing.read_scope):
        raise MarketError("market_listing_not_found", "市场作品不存在", status_code=404)
    revision = await _revision_for_listing(db, listing)
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_scope, 0))"),
        {"lock_scope": f"market-use:{user.uid}:{revision.id}"},
    )
    if listing.asset_type == "agent":
        agent = await _materialize_agent(db, user=user, listing=listing, revision=revision)
        await db.commit()
        return {
            "asset_type": "agent",
            "agent_slug": agent.slug,
            "path": "/agent-manage?tab=agents",
        }

    request_seed = hashlib.sha256(f"market-use:{user.uid}:{revision.id}".encode()).hexdigest()
    request_id = f"market-{request_seed[:40]}"
    existing_instance = await BotRepository(db).get_instance_by_creation_request(request_id)
    if existing_instance is not None:
        if str(existing_instance.owner_uid) != str(user.uid):
            await db.rollback()
            raise MarketError("market_listing_conflict", "市场实例标识冲突", status_code=409)
        await db.commit()
        return {
            "asset_type": "bot",
            "instance_id": str(existing_instance.id),
            "path": f"/bots/{existing_instance.id}",
        }
    bot_slug = str(listing.source_slug or "")
    preset_source = await AgentRepository(db).get_by_slug(bot_slug) if listing.official and bot_slug else None
    if listing.official and preset_source is not None and trusted_preset_bot(preset_source) is not None:
        await _prepare_snapshot_agent_config(db, user=user, revision=revision)
    else:
        agent = await _materialize_agent(db, user=user, listing=listing, revision=revision)
        bot_slug = agent.slug
    if not bot_slug:
        raise MarketError("market_requirements_unavailable", "作品来源已不可用", status_code=409)
    try:
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": request_id,
                "bot_slug": bot_slug,
                "visibility": "personal",
                "display": {"name": (listing.title or bot_slug)[:100]},
            },
            extra_intent={"market_revision": revision.id},
            commit=True,
            inherit_plane_workspace=True,
        )
    except Exception:
        await db.rollback()
        raise
    return {
        "asset_type": "bot",
        "instance_id": str(instance.id),
        "path": f"/bots/{instance.id}",
    }


async def _official_template_payload(agent: Agent) -> dict[str, Any] | None:
    """构造可投影为官方作品的模板快照，不满足目录条件时返回 ``None``。"""
    published, _state = published_bot(agent)
    if published is None or not is_published_template(agent, published):
        return None
    owner_uid = str(agent.created_by or "")
    try:
        snapshot, summary = _build_snapshot(
            agent,
            asset_type="bot",
            preserve_automation_approval=trusted_preset_bot(agent) is not None,
        )
        read_scope = normalize_permission_config(agent.share_config)["read_scope"]
    except (MarketError, ValueError):
        return None
    read_scope = read_scope or {
        "access_level": "user",
        "department_ids": [],
        "user_uids": [owner_uid] if owner_uid else [],
    }
    if read_scope.get("access_level") == "user" and not read_scope.get("user_uids"):
        return None
    return {
        "snapshot": snapshot,
        "summary": summary,
        "read_scope": read_scope,
        "owner_uid": owner_uid,
        "title": str(agent.name or agent.slug)[:120],
        "description": (agent.description or str(published.get("purpose") or agent.name) or agent.slug)[:280],
    }


async def _upsert_official_listing(
    repository: MarketRepository,
    agent: Agent,
    payload: dict[str, Any],
    *,
    now: datetime,
) -> bool:
    """幂等创建或更新官方作品；定义变化才追加不可变修订。"""
    listing = await repository.get_by_source(agent.slug, "bot", for_update=True)
    was_official = bool(listing.official) if listing is not None else False
    snapshot_hash = _canonical_hash(payload["snapshot"])
    title = payload["title"]
    description = payload["description"]
    read_scope = payload["read_scope"]
    if listing is None:
        listing = MarketListing(
            id=str(uuid.uuid4()),
            asset_type="bot",
            source_slug=agent.slug,
            title=title,
            description=description,
            example_prompt="",
            author_uid=payload["owner_uid"] or None,
            author_name="Synlora" if not payload["owner_uid"] else str(agent.updated_by or "Synlora"),
            read_scope=read_scope,
            status="active",
            current_version=1,
            official=True,
            created_at=now,
            updated_at=now,
        )
        await repository.add_listing(listing)
        version = 1
    else:
        current = await repository.get_revision(listing.id, int(listing.current_version or 1))
        metadata_changed = (
            listing.status != "active"
            or listing.title != title
            or listing.description != description
            or listing.read_scope != read_scope
            or not listing.official
        )
        if was_official and current is not None and current.snapshot_hash == snapshot_hash:
            if not metadata_changed:
                return False
            listing.status = "active"
            listing.title = title
            listing.description = description
            listing.read_scope = read_scope
            listing.updated_at = now
            return True
        version = int(listing.current_version or 1) + 1
        listing.official = True
        listing.author_uid = payload["owner_uid"] or None
        listing.author_name = "Synlora" if not payload["owner_uid"] else str(agent.updated_by or "Synlora")
        listing.status = "active"
        listing.title = title
        listing.description = description
        listing.read_scope = read_scope
        listing.current_version = version
        listing.updated_at = now
    await repository.add_revision(
        MarketRevision(
            id=str(uuid.uuid4()),
            listing_id=listing.id,
            version=version,
            snapshot_hash=snapshot_hash,
            snapshot=payload["snapshot"],
            summary=payload["summary"],
            published_by=None,
            published_at=now,
        )
    )
    return True


def _deactivate_official_listing(listing: MarketListing, *, now: datetime) -> bool:
    """失效来源对应的官方作品停止新发现和新使用，保留已有修订。"""
    if not listing.official or listing.status != "active":
        return False
    listing.status = "unpublished"
    listing.updated_at = now
    return True


async def sync_official_template_source(
    db: AsyncSession,
    source_slug: str,
) -> None:
    """同步单个来源的官方投影，供模板创建与修改后立即收敛。"""
    repository = MarketRepository(db)
    agent = await AgentRepository(db).get_by_slug(str(source_slug))
    listing = await repository.get_by_source(str(source_slug), "bot")
    now = utc_now_naive()
    changed = False
    eligible = False
    if agent is not None and not agent.is_subagent:
        payload = await _official_template_payload(agent)
        if payload is not None:
            eligible = True
            changed = await _upsert_official_listing(repository, agent, payload, now=now)
    if not eligible and listing is not None:
        changed = _deactivate_official_listing(listing, now=now) or changed
    if changed:
        await db.commit()


async def sync_official_templates(db: AsyncSession) -> None:
    """把现有显式模板幂等投影成官方市场作品，并收敛失效官方来源。"""
    agents = list((await db.scalars(select(Agent).where(Agent.is_subagent.is_(False)))).all())
    repository = MarketRepository(db)
    now = utc_now_naive()
    changed = False
    eligible_sources: set[str] = set()
    for agent in agents:
        payload = await _official_template_payload(agent)
        if payload is None:
            continue
        eligible_sources.add(str(agent.slug))
        changed = await _upsert_official_listing(repository, agent, payload, now=now) or changed
    for listing in await repository.list_active_official():
        if listing.source_slug not in eligible_sources:
            changed = _deactivate_official_listing(listing, now=now) or changed
    if changed:
        await db.commit()
