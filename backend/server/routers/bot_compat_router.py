"""Plane 使用的常驻 Bot v1 兼容端点（``/api/v1/bots*``、``/api/v1/bot-items*``、``/api/v1/bot-runs*``）。

用户态端点用 Plane 委托令牌；服务态端点用服务令牌，事件推送另带 HMAC 签名。
路由保持薄：用例流程在 ``yuxi.services.bot_service`` 与 ``yuxi.services.bot_scheduler``。
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import BOT_EVENT_KEYS
from yuxi.repositories.agent_repository import AgentRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import (
    bot_memory_service,
    bot_observability_service,
    bot_scheduler,
    bot_service,
    bot_workspace_service,
)
from yuxi.services.bot_config import TRIGGER_PAYLOAD_LIMIT, bot_trigger_secret
from yuxi.services.bot_errors import BotError
from yuxi.services.plane_auth_service import plane_config
from yuxi.storage.postgres.models_business import User
from yuxi.utils.auth_utils import AuthUtils

from server.utils.auth_middleware import get_current_user as _base_get_current_user, get_db

bot_compat = APIRouter(prefix="/v1", tags=["bot-compat"])


def _apply_plane_admin_claim(user: User, authorization: str | None) -> None:
    """把同工作区的 Plane 管理员声明挂到本次请求用户对象，供实例管理鉴权。"""
    if not authorization or not authorization.startswith("Bearer "):
        return
    token = authorization[7:].strip()
    if not token or token.startswith("yxkey_"):
        return
    claims = AuthUtils.decode_token(token) or {}
    if claims.get("plane_delegated") is not True or claims.get("plane_workspace_admin") is not True:
        return
    if str(claims.get("sub") or "") != str(user.id):
        return
    workspace_id = str(claims.get("plane_workspace_id") or "")
    if workspace_id:
        user.plane_admin_workspace_id = workspace_id


async def get_current_user(
    authorization: str | None = Header(None),
    user: User | None = Depends(_base_get_current_user),
) -> User | None:
    """兼容端点身份：保留基础鉴权，并附加 Plane 工作区管理员声明。"""
    if user is not None:
        _apply_plane_admin_claim(user, authorization)
    return user


def _require_user(user: User | None) -> User:
    if user is None:
        raise HTTPException(401, "请登录后再访问")
    return user


def _require_service_token(request: Request) -> None:
    """拒绝未配置或错误的服务凭证（与既有兼容面一致返回 403）。"""
    expected = plane_config.plane_service_token
    header = request.headers.get("Authorization", "")
    if not expected or not header.startswith("Bearer "):
        raise HTTPException(403, "Plane service credential is not configured or invalid")
    supplied = header[7:].encode("utf-8")
    if not hmac.compare_digest(supplied, expected.encode("utf-8")):
        raise HTTPException(403, "Plane service credential is not configured or invalid")


def _require_delegated_workspace(authorization: str | None, workspace_id: str | None) -> None:
    """委托令牌自带工作区声明时，请求的工作区必须与之一致。"""
    if not workspace_id or not authorization:
        return
    token = authorization.removeprefix("Bearer ").strip()
    if not token or token.startswith("yxkey_"):
        return
    claims = AuthUtils.decode_token(token) or {}
    claimed = claims.get("plane_workspace_id")
    if claimed and str(claimed) != str(workspace_id):
        raise HTTPException(403, "委托令牌与请求的工作区不一致")


def _reject_workspace_creation(payload: dict[str, Any]) -> None:
    """工作区实例只能通过两阶段上架命令创建。"""
    if payload.get("visibility") == "workspace":
        raise BotError("bot_binding_command_required", "工作区上架必须使用专用绑定命令")


def _reject_workspace_binding_mutation(payload: dict[str, Any], *, instance) -> None:
    """兼容更新接口不能直接修改工作区绑定、提问范围或工作区实例状态。"""
    if payload.get("visibility") == "workspace":
        raise BotError("bot_binding_command_required", "工作区上架必须使用专用绑定命令")
    if any(key in payload for key in ("plane_workspace", "ask_scope", "ask_user_ids")):
        raise BotError("bot_binding_command_required", "工作区绑定与提问范围必须使用专用绑定命令")
    if instance.visibility == "workspace":
        if any(key in payload for key in ("visibility", "status")):
            raise BotError("bot_binding_command_required", "工作区实例的状态与可见性必须使用专用绑定命令")


def _reject_legacy_team_roster(payload: dict[str, Any]) -> None:
    """兼容面不再接受部门与成员名单范围，空名单仍按「不改范围」放行。

    服务层只在团队可见性下拒绝旧名单，非团队可见性会静默丢弃，调用方会误以为范围已经生效。
    """
    legacy = payload.get("team")
    if isinstance(legacy, dict) and (legacy.get("department_ids") or legacy.get("user_uids")):
        raise BotError("bot_scope_invalid", "部门与成员名单范围已停用，请改用科研小组范围")


def _verify_trigger_signature(raw_body: bytes, header: str) -> bool:
    """校验 ``X-Plane-Signature: sha256=<HMAC>``。"""
    secret = bot_trigger_secret()
    if not secret or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256=") :].strip())


def _validate_trigger(body: dict[str, Any]) -> dict[str, Any]:
    """校验触发体：事件键、目标、负载大小与去重键。"""
    from yuxi.services.bot_config import TRIGGER_TARGET_TYPES

    for field in ("trigger_id", "plane_workspace_id", "event_key", "occurred_at"):
        if not str(body.get(field) or "").strip():
            raise BotError("bot_invalid_request", f"{field} 不能为空")
    trigger_id = str(body.get("trigger_id") or "")
    dedup_key = str(body.get("dedup_key") or trigger_id)
    if len(trigger_id) > 128:
        raise BotError("bot_invalid_request", "trigger_id 不得超过 128 个字符")
    if not 1 <= len(dedup_key) <= 190:
        raise BotError("bot_invalid_request", "dedup_key 必须为 1 到 190 个字符")
    if str(body.get("event_key")) not in BOT_EVENT_KEYS:
        raise BotError("bot_invalid_request", f"未知事件键：{body.get('event_key')}")
    target = body.get("target")
    if not isinstance(target, dict) or not str(target.get("type") or "") or not str(target.get("id") or ""):
        raise BotError("bot_invalid_request", "target 必须包含 type 与 id")
    if str(target.get("type")) not in TRIGGER_TARGET_TYPES:
        raise BotError("bot_invalid_request", f"未知目标类型：{target.get('type')}")
    if len(str(target.get("id") or "")) > 64:
        raise BotError("bot_invalid_request", "target.id 不得超过 64 个字符")
    try:
        from uuid import UUID as _UUID

        _UUID(str(body.get("plane_workspace_id")))
    except (TypeError, ValueError):
        raise BotError("bot_invalid_request", "plane_workspace_id 必须是 UUID") from None
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > TRIGGER_PAYLOAD_LIMIT:
        raise BotError("bot_invalid_request", "payload 不得超过 16 KiB")
    return {
        "trigger_id": str(body.get("trigger_id")),
        "plane_workspace_id": str(body.get("plane_workspace_id")),
        "event_key": str(body.get("event_key")),
        "target": {"type": str(target.get("type")), "id": str(target.get("id"))},
        "actor_user_id": str(body.get("actor_user_id") or ""),
        "occurred_at": str(body.get("occurred_at")),
        "payload": payload,
        "dedup_key": dedup_key,
    }


# ---------------------------------------------------------------------------
# 实例
# ---------------------------------------------------------------------------


async def _serialize_instance(db: AsyncSession, instance, *, user: User) -> dict[str, Any]:
    """补齐计数、目录声明与自动化状态后序列化实例。"""
    counts = await BotRepository(db).counts_for_instances([str(instance.id)], requester_uid=str(user.uid))
    return await bot_service.serialize_instance_detail(db, instance, user=user, counts=counts.get(str(instance.id)))


@bot_compat.get("/bots")
async def list_bots(
    plane_workspace_id: str | None = None,
    archived: str = "exclude",
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    authorization: str | None = Header(None),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前成员可见的实例与计数。"""
    bot_service.require_enabled()
    _require_user(user)
    _require_delegated_workspace(authorization, plane_workspace_id)
    instances, next_cursor = await bot_service.list_visible_instances(
        db,
        user=user,
        plane_workspace_id=plane_workspace_id,
        archived=archived,
        limit=limit,
        cursor=cursor,
    )
    return {"instances": instances, "next_cursor": next_cursor}


@bot_compat.post("/bots", status_code=201)
async def create_bot(
    payload: dict = Body(...),
    authorization: str | None = Header(None),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """启用实例（个人或工作区）。"""
    _require_user(user)
    _reject_workspace_creation(payload)
    _reject_legacy_team_roster(payload)
    plane_workspace = payload.get("plane_workspace") if isinstance(payload.get("plane_workspace"), dict) else {}
    _require_delegated_workspace(authorization, plane_workspace.get("workspace_id"))
    instance = await bot_service.create_instance(db, user=user, payload=payload)
    return await _serialize_instance(db, instance, user=user)


@bot_compat.get("/bots/templates")
async def list_templates(
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """模板库：目录里发布 Bot 声明的主智能体。"""
    bot_service.require_enabled()
    _require_user(user)
    from yuxi.repositories.agent_repository import is_published_template, published_bot
    from yuxi.services.agent_capability_service import build_capability_summary

    rows: list[dict[str, Any]] = []
    for agent in await AgentRepository(db).list_visible(user=user):
        published, state = published_bot(agent)
        if published is None or not is_published_template(agent, published):
            continue
        rows.append(
            {
                "slug": agent.slug,
                "name": agent.name,
                "description": agent.description or "",
                "origin": "preset" if agent.created_by is None else "custom",
                "bot": published,
                "automation_state": state,
                "capability_summary": await build_capability_summary(db, agent, user=user),
            }
        )
    return {"templates": rows}


@bot_compat.get("/bots/subscriptions")
async def list_subscriptions(
    request: Request,
    plane_workspace_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """订阅对账（服务令牌）。"""
    bot_service.require_enabled()
    _require_service_token(request)
    return {"subscriptions": await bot_service.workspace_subscriptions(db, workspace_id=plane_workspace_id)}


@bot_compat.post("/bots/import-plans")
async def import_plans(
    request: Request,
    payload: dict = Body(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """迁移旧定时计划（服务令牌）。"""
    _require_service_token(request)
    plans = payload.get("plans") if isinstance(payload.get("plans"), list) else []
    return await bot_service.import_plans(
        db,
        request_id=str(payload.get("request_id") or ""),
        plans=plans,
    )


@bot_compat.post("/bots/import-plans/rollback")
async def rollback_imported_plans(
    request: Request,
    payload: dict = Body(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """回滚旧计划导入（服务令牌），只暂停与停用，不删除历史。"""
    _require_service_token(request)
    plans = payload.get("plans") if isinstance(payload.get("plans"), list) else []
    return await bot_service.rollback_plans(
        db,
        request_id=str(payload.get("request_id") or ""),
        plans=plans,
    )


@bot_compat.get("/bots/observability")
async def get_service_observability(
    request: Request,
    window_hours: int = Query(24, ge=1, le=720),
    pending_threshold_seconds: int | None = Query(None, ge=60, le=2592000),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """供 Plane 和运维脚本读取同一份聚合指标（服务令牌）。"""
    bot_service.require_enabled()
    _require_service_token(request)
    return await bot_observability_service.collect_metrics(
        db,
        window_hours=window_hours,
        pending_threshold_seconds=pending_threshold_seconds,
    )


@bot_compat.get("/bots/overview/items")
async def list_overview_items(
    plane_workspace_id: str | None = None,
    status: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    authorization: str | None = Header(None),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Plane 用户态聚合事项：沿用委托身份、工作区绑定与可问范围。"""
    bot_service.require_enabled()
    user = _require_user(user)
    _require_delegated_workspace(authorization, plane_workspace_id)
    items, next_cursor = await bot_service.list_overview_items(
        db,
        user=user,
        status=status or "",
        limit=limit,
        cursor=cursor,
        plane_workspace_id=plane_workspace_id,
    )
    return {"items": items, "next_cursor": next_cursor}


@bot_compat.get("/bots/workspace-management/workspaces")
async def list_manageable_workspaces(
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：当前账号可管理的 Plane 工作区。"""
    _require_user(user)
    return await bot_workspace_service.list_manageable_workspaces(db, user=user)


@bot_compat.get("/bots/workspace-management/workspaces/{workspace_id}")
async def get_workspace_management(
    workspace_id: str,
    instance_id: str | None = Query(None),
    authorization: str | None = Header(None),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：一个 Plane 工作区的 Bot 管理视图。"""
    _require_user(user)
    _require_delegated_workspace(authorization, workspace_id)
    return await bot_workspace_service.get_workspace_management(
        db,
        user=user,
        workspace_id=workspace_id,
        instance_id=instance_id,
    )


@bot_compat.post("/bots/workspace-management/workspaces/{workspace_id}/publish")
async def publish_workspace_bot(
    workspace_id: str,
    payload: dict = Body(...),
    authorization: str | None = Header(None),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：经两阶段绑定上架工作区 Bot。"""
    _require_user(user)
    _require_delegated_workspace(authorization, workspace_id)
    return await bot_workspace_service.publish_workspace_bot(
        db,
        user=user,
        workspace_id=workspace_id,
        payload=payload,
    )


@bot_compat.post("/bots/workspace-management/bindings/{instance_id}/scope")
async def update_workspace_scope(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：修改工作区 Bot 提问范围。"""
    _require_user(user)
    return await bot_workspace_service.set_workspace_scope(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_compat.post("/bots/workspace-management/bindings/{instance_id}/pause")
async def pause_workspace_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：暂停工作区 Bot。"""
    _require_user(user)
    return await bot_workspace_service.pause_workspace_bot(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_compat.post("/bots/workspace-management/bindings/{instance_id}/resume")
async def resume_workspace_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：恢复工作区 Bot。"""
    _require_user(user)
    return await bot_workspace_service.resume_workspace_bot(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_compat.post("/bots/workspace-management/bindings/{instance_id}/unpublish")
async def unpublish_workspace_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容面：三阶段下架工作区 Bot。"""
    _require_user(user)
    return await bot_workspace_service.unpublish_workspace_bot(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_compat.get("/bots/{instance_id}")
async def get_bot(
    instance_id: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """实例详情。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    return await _serialize_instance(db, instance, user=user)


@bot_compat.get("/bots/definitions/{bot_slug}/revisions")
async def list_bot_definition_revisions(
    bot_slug: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Bot 定义已发布修订列表。"""
    bot_service.require_enabled()
    _require_user(user)
    return await bot_service.list_definition_revisions(db, user=user, bot_slug=bot_slug)


@bot_compat.get("/bots/definitions/{bot_slug}/revisions/{revision}")
async def get_bot_definition_revision(
    bot_slug: str,
    revision: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取一份 Bot 定义修订的完整声明。"""
    bot_service.require_enabled()
    _require_user(user)
    return await bot_service.get_definition_revision(db, user=user, bot_slug=bot_slug, revision=revision)


@bot_compat.patch("/bots/{instance_id}")
async def patch_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """设置、暂停、恢复与关闭。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    _reject_workspace_binding_mutation(payload, instance=instance)
    _reject_legacy_team_roster(payload)
    instance = await bot_service.update_instance(db, user=user, instance=instance, payload=payload)
    return await _serialize_instance(db, instance, user=user)


@bot_compat.post("/bots/{instance_id}/definition/upgrade")
async def upgrade_bot_definition(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """把实例钉住到 Bot 定义的一个已发布修订（升级或回滚）。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    instance = await bot_service.upgrade_instance_definition(db, user=user, instance=instance, payload=payload)
    return await _serialize_instance(db, instance, user=user)


@bot_compat.post("/bots/{instance_id}/archive")
async def archive_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """移除个人或团队实例；历史与记忆保留。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    instance = await bot_service.archive_instance(db, user=user, instance=instance, payload=payload)
    return await _serialize_instance(db, instance, user=user)


@bot_compat.post("/bots/{instance_id}/reactivate")
async def reactivate_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """重新启用已移除或旧接入失败的实例，保留原历史。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    instance = await bot_service.reactivate_instance(db, user=user, instance=instance, payload=payload)
    return await _serialize_instance(db, instance, user=user)


@bot_compat.get("/bots/{instance_id}/items")
async def list_items(
    instance_id: str,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项列表。"""
    bot_service.require_enabled()
    _require_user(user)
    items, next_cursor = await bot_service.list_items(
        db,
        user=user,
        instance_id=instance_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return {"items": items, "next_cursor": next_cursor}


@bot_compat.get("/bots/{instance_id}/chat")
async def list_chat(
    instance_id: str,
    limit: int = Query(50, ge=1, le=100),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前用户与实例的私密主对话。"""
    bot_service.require_enabled()
    _require_user(user)
    return {
        "items": await bot_service.list_chat(
            db,
            user=user,
            instance_id=instance_id,
            limit=limit,
        )
    }


@bot_compat.post("/bots/{instance_id}/dispatch", status_code=201)
async def dispatch(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """直接派发一件事。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    item = await bot_service.dispatch(
        db,
        user=user,
        instance=instance,
        intent=str(payload.get("intent") or ""),
        request_id=str(payload.get("request_id") or ""),
        params=payload.get("params"),
        done_means=payload.get("done_means"),
        collaboration=payload.get("collaboration"),
        thread_id=str(payload.get("thread_id") or "") or None,
    )
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_compat.get("/bots/{instance_id}/automations")
async def list_automations(
    instance_id: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """自动化列表。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    return {"automations": await bot_service.list_automations(db, instance=instance)}


@bot_compat.post("/bots/{instance_id}/automations", status_code=201)
async def create_automation(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """新建自动化。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await bot_service.create_automation(db, user=user, instance=instance, payload=payload)
    return bot_service.serialize_automation(automation)


@bot_compat.patch("/bots/{instance_id}/automations/{automation_id}")
async def patch_automation(
    instance_id: str,
    automation_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """修改、暂停与恢复自动化。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await BotRepository(db).get_automation(automation_id)
    if automation is None or str(automation.instance_id) != str(instance.id):
        raise BotError("bot_automation_invalid", "自动化不存在")
    automation = await bot_service.update_automation(
        db, user=user, instance=instance, automation=automation, payload=payload
    )
    return bot_service.serialize_automation(automation)


@bot_compat.delete("/bots/{instance_id}/automations/{automation_id}")
async def delete_automation(
    instance_id: str,
    automation_id: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """删除自动化。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await BotRepository(db).get_automation(automation_id)
    if automation is None or str(automation.instance_id) != str(instance.id):
        raise BotError("bot_automation_invalid", "自动化不存在")
    await bot_service.delete_automation(db, user=user, instance=instance, automation=automation)
    return {"deleted": True}


@bot_compat.post("/bots/{instance_id}/automations/{automation_id}/run-now")
async def run_automation_now(
    instance_id: str,
    automation_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """立即运行。"""
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await BotRepository(db).get_automation(automation_id)
    if automation is None or str(automation.instance_id) != str(instance.id):
        raise BotError("bot_automation_invalid", "自动化不存在")
    item = await bot_service.run_automation_now(
        db,
        user=user,
        instance=instance,
        automation=automation,
        request_id=str(payload.get("request_id") or ""),
    )
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_compat.get("/bots/{instance_id}/memory")
async def get_memory(
    instance_id: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """记忆正文与修订列表。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.read_memory(db, instance=instance, user=user)


@bot_compat.get("/bots/{instance_id}/memory/revisions/{revision}")
async def get_memory_revision(
    instance_id: str,
    revision: int,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取指定版本的记忆正文。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.read_memory_revision(db, instance=instance, user=user, revision=revision)


@bot_compat.put("/bots/{instance_id}/memory")
async def put_memory(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """写入记忆新修订（owner 与管理员）。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.write_memory(
        db,
        instance=instance,
        user=user,
        content=str(payload.get("content") or ""),
        request_id=str(payload.get("request_id") or ""),
    )


@bot_compat.post("/bots/{instance_id}/memory/restore")
async def restore_memory(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """撤销到指定修订。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.restore_memory(
        db,
        instance=instance,
        user=user,
        revision=int(payload.get("revision") or 0),
        request_id=str(payload.get("request_id") or ""),
    )


@bot_compat.post("/bots/{instance_id}/memory/review")
async def review_memory(
    instance_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """应用或退回一次夜间整理修订。"""
    bot_service.require_enabled()
    _require_user(user)
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.acknowledge_memory_review(
        db,
        instance=instance,
        user=user,
        revision=int(payload.get("revision") or 0),
        request_id=str(payload.get("request_id") or ""),
        accepted=payload.get("accepted", True),
    )


# ---------------------------------------------------------------------------
# 事项
# ---------------------------------------------------------------------------


@bot_compat.get("/bot-items")
async def list_item_events(
    request: Request,
    plane_workspace_id: str,
    after_seq: int = 0,
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项事件流（服务令牌）：收件箱、审计与落地按 seq 消费。"""
    bot_service.require_enabled()
    _require_service_token(request)
    repo = BotRepository(db)
    instances = await repo.list_instances_for_workspace(plane_workspace_id)
    events = await repo.list_events_after(
        instance_ids=[str(item.id) for item in instances],
        after_seq=after_seq,
        limit=limit,
    )
    return {
        "events": [bot_service.serialize_event(event, can_view_decision=True) for event in events],
        "next_after_seq": int(events[-1].seq) if events else int(after_seq),
    }


@bot_compat.get("/bot-items/{item_id}")
async def get_item(
    item_id: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项详情。"""
    bot_service.require_enabled()
    _require_user(user)
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    await bot_service.project_item(db, item=item)
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_compat.get("/bot-items/{item_id}/events")
async def get_item_events(
    item_id: str,
    after_seq: int = 0,
    limit: int = Query(200, ge=1, le=500),
    tail: bool = False,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项已落库事件：运行结束后仍可按 seq 追溯。"""
    bot_service.require_enabled()
    _require_user(user)
    events = await bot_service.list_item_events(
        db,
        user=user,
        item_id=item_id,
        after_seq=after_seq,
        limit=limit,
        tail=tail,
    )
    return {"events": events}


@bot_compat.post("/bot-items/{item_id}/answer")
async def answer_item(
    item_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """回答决策。"""
    _require_user(user)
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    item = await bot_service.answer_item(
        db,
        user=user,
        item=item,
        request_id=str(payload.get("request_id") or ""),
        payload=payload.get("payload") if isinstance(payload.get("payload"), dict) else {},
        expected_revision=payload.get("expected_revision", payload.get("interaction_revision")),
    )
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_compat.post("/bot-items/{item_id}/close")
async def close_item(
    item_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """关闭事项（取消运行或忽略建议）。"""
    _require_user(user)
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    item = await bot_service.close_item_action(
        db,
        user=user,
        item=item,
        request_id=str(payload.get("request_id") or ""),
        reason=str(payload.get("reason") or "cancelled"),
        close_note=payload.get("close_note"),
    )
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_compat.post("/bot-items/{item_id}/accept")
async def accept_item(
    item_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """接受建议并起跑。"""
    bot_service.require_enabled()
    _require_user(user)
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    item = await bot_service.accept_suggestion(
        db,
        user=user,
        item=item,
        request_id=str(payload.get("request_id") or ""),
    )
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_compat.post("/bot-items/{item_id}/rerun")
async def rerun_item(
    item_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """重跑（新建事项）。"""
    _require_user(user)
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    new_item = await bot_service.rerun_item(
        db,
        user=user,
        item=item,
        request_id=str(payload.get("request_id") or ""),
        intent=payload.get("intent"),
    )
    return bot_service.serialize_item(new_item, viewer_uid=str(user.uid))


# ---------------------------------------------------------------------------
# 运行与触发
# ---------------------------------------------------------------------------


@bot_compat.get("/bot-runs")
async def list_runs(
    instance_id: str,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """运行列表。"""
    bot_service.require_enabled()
    _require_user(user)
    runs, next_cursor = await bot_service.list_runs(
        db,
        user=user,
        instance_id=instance_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return {"runs": runs, "next_cursor": next_cursor}


@bot_compat.get("/bot-runs/{run_id}")
async def get_run(
    run_id: str,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """运行详情。"""
    bot_service.require_enabled()
    _require_user(user)
    return await bot_service.get_run(db, user=user, run_id=run_id)


@bot_compat.get("/bot-runs/{run_id}/events")
async def get_run_events(
    run_id: str,
    after_seq: str | None = None,
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """运行事件。"""
    bot_service.require_enabled()
    _require_user(user)
    events = await bot_service.list_run_events(db, user=user, run_id=run_id, after_seq=after_seq)
    return {"events": events}


@bot_compat.post("/bot-runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    payload: dict = Body(...),
    user: User | None = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """取消运行。"""
    _require_user(user)
    return await bot_service.cancel_run(
        db,
        user=user,
        run_id=run_id,
        request_id=str(payload.get("request_id") or ""),
    )


@bot_compat.post("/bot-triggers")
async def receive_trigger(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """接收 Plane 业务事件（服务令牌 + 签名）。"""
    bot_service.require_enabled()
    _require_service_token(request)
    raw_body = await request.body()
    if not _verify_trigger_signature(raw_body, request.headers.get("X-Plane-Signature", "")):
        raise BotError("bot_forbidden", "触发签名校验失败")
    try:
        body = json.loads(raw_body or b"{}")
    except ValueError:
        raise BotError("bot_invalid_request", "触发体不是合法 JSON") from None
    if not isinstance(body, dict):
        raise BotError("bot_invalid_request", "触发体必须是对象")
    trigger = _validate_trigger(body)
    return await bot_scheduler.process_bot_trigger(db, trigger=trigger)
