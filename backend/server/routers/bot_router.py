"""Synlora 原生常驻 Bot 接口（``/api/bots``）。

语义与 ``/api/v1/bots*`` 的同名端点一致，用 Synlora 会话鉴权；Plane 不调用这些端点。
路由保持薄：用例流程在 ``yuxi.services.bot_service``，持久化查询在 ``yuxi.repositories.bot_repository``。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, File, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import BOT_TOOL_TIERS, BOT_TOOL_TIER_LABELS
from yuxi.repositories.agent_repository import AgentRepository, is_published_template, published_bot
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import (
    bot_avatar_service,
    bot_collaboration_service,
    bot_continuity_service,
    bot_draft_service,
    bot_execution_projection_service,
    bot_memory_service,
    bot_notification_service,
    bot_observability_service,
    bot_run_contract_service,
    bot_service,
    bot_workspace_service,
)
from yuxi.services import plane_bot_client
from yuxi.services.bot_config import bots_enabled
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import User
from yuxi.utils.datetime_utils import format_utc_datetime

from server.utils.auth_middleware import get_db, get_required_user

bot_router = APIRouter(prefix="/bots", tags=["bots"])

_DELEGATED_BINDING_FIELDS = ("plane_workspace", "ask_scope", "ask_user_ids")


def _require_enabled() -> None:
    bot_service.require_enabled()


def _reject_delegated_binding_fields(payload: dict, *, instance=None) -> None:
    """工作区绑定与提问范围只能由 Plane 委托接口维护。"""
    if any(key in payload for key in _DELEGATED_BINDING_FIELDS):
        raise BotError("bot_forbidden", "工作区绑定与谁能问只能由 Plane 工作区设置管理")
    if payload.get("visibility") == "workspace":
        raise BotError("bot_forbidden", "工作区实例只能在 Plane 工作区设置中上架")
    if instance is not None and instance.visibility == "workspace" and "visibility" in payload:
        raise BotError("bot_forbidden", "工作区实例的可见性只能由 Plane 工作区设置调整")
    if instance is not None and instance.visibility == "workspace" and "status" in payload:
        raise BotError("bot_binding_command_required", "工作区实例的暂停与恢复必须使用专用绑定命令")


async def _instance_with_counts(db: AsyncSession, instance, *, user) -> dict[str, Any]:
    counts = await BotRepository(db).counts_for_instances([str(instance.id)], requester_uid=str(user.uid))
    return await bot_service.serialize_instance_detail(
        db,
        instance,
        counts=counts.get(str(instance.id)),
        user=user,
    )


@bot_router.get("")
async def list_bots(
    plane_workspace_id: str | None = None,
    archived: str = "exclude",
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前用户可见的实例与计数。"""
    _require_enabled()
    instances, next_cursor = await bot_service.list_visible_instances(
        db,
        user=user,
        plane_workspace_id=plane_workspace_id,
        archived=archived,
        limit=limit,
        cursor=cursor,
    )
    from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository

    links = await PlaneAccountLinkRepository(db).list_for_synlora_user(int(user.id))
    plane_account_linked = any(str(link.plane_workspace_id or "") for link in links)
    return {
        "instances": instances,
        "next_cursor": next_cursor,
        "plane_account_linked": plane_account_linked,
    }


@bot_router.get("/workbench-projection")
async def get_bot_workbench_projection(
    instance_id: str | None = None,
    instance_ids: str | None = None,
    manage: bool = Query(False),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """按调用者可见性读取单个或批量工作台只读投影。"""
    _require_enabled()
    ids = instance_ids.split(",") if instance_ids is not None else None
    projections = await bot_service.get_workbench_projections(
        db,
        user=user,
        instance_id=instance_id,
        instance_ids=ids,
        manage=manage,
    )
    return {"projections": projections}


@bot_router.get("/{instance_id}/task-brief-form")
async def get_bot_task_brief_form(
    instance_id: str,
    surface: str = Query("dispatch"),
    automation_id: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取任务简报表单的目录与适用性。"""
    _require_enabled()
    return await bot_service.get_task_brief_form(
        db,
        user=user,
        instance_id=instance_id,
        surface=surface,
        automation_id=automation_id,
    )


@bot_router.post("/{instance_id}/task-brief-form/resolve")
async def resolve_bot_task_brief_form(
    instance_id: str,
    payload: dict = Body(...),
    surface: str = Query("dispatch"),
    automation_id: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """只读预览任务简报表单当前选择；不创建运行或自动化。"""
    _require_enabled()
    return await bot_service.get_task_brief_form(
        db,
        user=user,
        instance_id=instance_id,
        surface=surface,
        automation_id=automation_id,
        payload=payload,
    )


@bot_router.get("/{instance_id}/notification-settings")
async def get_bot_notification_settings(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取通知选择器目录、当前收件人与资格跳过原因。"""
    _require_enabled()
    return await bot_notification_service.get_instance_notification_settings(
        db,
        user=user,
        instance_id=instance_id,
    )


@bot_router.post("/{instance_id}/notification-settings/resolve")
async def resolve_bot_notification_selection(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """只读预览待保存的通知选择。"""
    _require_enabled()
    return await bot_notification_service.resolve_instance_notification_selection(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_router.get("/{instance_id}/execution-queue")
async def get_bot_execution_queue(
    instance_id: str,
    limit: int = Query(100, ge=1, le=100),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取实例等待启动的运行队列。"""
    _require_enabled()
    return await bot_execution_projection_service.list_execution_queue(
        db,
        user=user,
        instance_id=instance_id,
        limit=limit,
    )


@bot_router.post("", status_code=201)
async def create_bot(
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """启用实例（个人、团队或工作区）。"""
    _reject_delegated_binding_fields(payload)
    instance = await bot_service.create_instance(
        db,
        user=user,
        payload=payload,
        inherit_plane_workspace=True,
    )
    return await _instance_with_counts(db, instance, user=user)


@bot_router.get("/templates")
async def list_templates(
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """模板库：目录里发布 Bot 声明的主智能体（只描述、不授权）。"""
    _require_enabled()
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
    return {
        "templates": rows,
        "tool_tiers": [{"key": tier, "label": BOT_TOOL_TIER_LABELS.get(tier, tier)} for tier in BOT_TOOL_TIERS],
    }


@bot_router.get("/avatars")
async def list_avatars(user: User = Depends(get_required_user)) -> dict[str, Any]:
    """内置头像目录与分类。"""
    _require_enabled()
    del user
    return bot_avatar_service.list_avatars()


@bot_router.get("/observability")
async def get_observability(
    window_hours: int = Query(24, ge=1, le=720),
    pending_threshold_seconds: int | None = Query(None, ge=60, le=2592000),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """平台管理员读取聚合指标与当前告警状态。"""
    _require_enabled()
    if str(user.role) not in {"admin", "superadmin"}:
        raise BotError("bot_forbidden", "只有平台管理员可以读取 Bot 观测指标")
    return await bot_observability_service.collect_metrics(
        db,
        window_hours=window_hours,
        pending_threshold_seconds=pending_threshold_seconds,
    )


@bot_router.post("/observability/dispatch-samples", status_code=201)
async def create_dispatch_sample(
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """记录人工派发准确率抽检；只保存标识、标签和稳定原因码。"""
    _require_enabled()
    return await bot_observability_service.record_dispatch_sample(
        db,
        user=user,
        item_id=str(payload.get("item_id") or ""),
        payload=payload,
    )


@bot_router.get("/team-options")
async def list_team_options(
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """团队可见性的部门与成员候选项（只返回展示所需字段）。"""
    _require_enabled()
    del user
    return await bot_service.list_team_options(db)


@bot_router.get("/scope-options")
async def list_scope_options(
    workspace_id: str = "",
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """可见范围候选项：当前用户可管理的科研小组与全员可见资格。"""
    return await bot_service.list_scope_options(db, user=user, workspace_id=workspace_id)


@bot_router.get("/scope-approvals")
async def list_scope_approvals(
    workspace_id: str = "",
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """待裁决的可见范围申请；只有主 PI、管理员与超级管理员可读。"""
    approvals = await bot_service.list_scope_approvals(
        db, user=user, workspace_id=workspace_id, limit=limit
    )
    return {"approvals": approvals}


@bot_router.post("/avatar", status_code=201)
async def upload_avatar(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_required_user),
) -> dict[str, Any]:
    """上传自定义头像（PNG/SVG/JPG，≤1 MB）。"""
    _require_enabled()
    return await bot_avatar_service.upload_avatar(file, user=user, request=request)


@bot_router.post("/drafts", status_code=201)
async def create_draft(
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """对话式创建草稿：不落库，刷新即消失。"""
    _require_enabled()
    _reject_delegated_binding_fields(payload)
    return await bot_draft_service.create_draft(user=user, payload=payload, db=db)


@bot_router.post("/drafts/{draft_id}/apply", status_code=201)
async def apply_draft(
    draft_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """确认草稿：创建自建 Bot 并启用实例。"""
    _require_enabled()
    _reject_delegated_binding_fields(payload)
    return await bot_draft_service.apply_draft(db, user=user, draft_id=draft_id, payload=payload)


@bot_router.get("/drafts/{draft_id}")
async def get_draft(draft_id: str, user: User = Depends(get_required_user)) -> dict[str, Any]:
    """读取草稿。"""
    _require_enabled()
    draft = await bot_draft_service.get_draft(draft_id)
    if str(draft.get("created_by") or "") != str(user.uid):
        raise BotError("bot_draft_not_found", "草稿不存在或已过期")
    return draft


@bot_router.get("/items/{item_id}")
async def get_item(
    item_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项详情。"""
    _require_enabled()
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    await bot_service.project_item(db, item=item)
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_router.get("/items/{item_id}/events")
async def get_item_events(
    item_id: str,
    after_seq: int = 0,
    limit: int = Query(200, ge=1, le=500),
    tail: bool = False,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项已落库事件；运行结束后仍可追溯。"""
    _require_enabled()
    events = await bot_service.list_item_events(
        db,
        user=user,
        item_id=item_id,
        after_seq=after_seq,
        limit=limit,
        tail=tail,
    )
    return {"events": events}


@bot_router.get("/items/{item_id}/notification-settings")
async def get_item_notification_settings(
    item_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取当前事项的通知命中与资格跳过原因。"""
    _require_enabled()
    return await bot_notification_service.get_item_notification_settings(
        db,
        user=user,
        item_id=item_id,
    )


@bot_router.get("/items/{item_id}/execution-detail")
async def get_item_execution_detail(
    item_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取事项的待启动队列、Run 与 Worker attempt 技术详情。"""
    _require_enabled()
    return await bot_execution_projection_service.get_execution_detail(
        db,
        user=user,
        item_id=item_id,
    )


@bot_router.post("/items/{item_id}/answer")
async def answer_item(
    item_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """回答决策。"""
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


@bot_router.post("/items/{item_id}/close")
async def close_item(
    item_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """关闭事项（取消运行或忽略建议）。"""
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


@bot_router.post("/items/{item_id}/rerun")
async def rerun_item(
    item_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """重跑（新建事项）。"""
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    new_item = await bot_service.rerun_item(
        db,
        user=user,
        item=item,
        request_id=str(payload.get("request_id") or ""),
        intent=payload.get("intent"),
    )
    return bot_service.serialize_item(new_item, viewer_uid=str(user.uid))


@bot_router.post("/items/{item_id}/accept")
async def accept_item(
    item_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """兼容旧入口并拒绝把只读发现当成领域操作执行。"""
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    item = await bot_service.accept_suggestion(
        db,
        user=user,
        item=item,
        request_id=str(payload.get("request_id") or ""),
    )
    return bot_service.serialize_item(item, viewer_uid=str(user.uid))


@bot_router.get("/runs")
async def list_runs(
    instance_id: str,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """运行列表。"""
    _require_enabled()
    runs, next_cursor = await bot_service.list_runs(
        db,
        user=user,
        instance_id=instance_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return {"runs": runs, "next_cursor": next_cursor}


@bot_router.get("/runs/{run_id}")
async def get_run(
    run_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """运行详情。"""
    _require_enabled()
    return await bot_service.get_run(db, user=user, run_id=run_id)


@bot_router.get("/runs/{run_id}/events")
async def get_run_events(
    run_id: str,
    after_seq: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """运行事件。"""
    _require_enabled()
    events = await bot_service.list_run_events(db, user=user, run_id=run_id, after_seq=after_seq)
    return {"events": events}


@bot_router.post("/runs/{run_id}/cancel")
async def cancel_run(
    run_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """取消运行。"""
    return await bot_service.cancel_run(
        db,
        user=user,
        run_id=run_id,
        request_id=str(payload.get("request_id") or ""),
    )


async def _require_collaboration_run_access(db: AsyncSession, *, user: User, run_id: str):
    """契约与恢复只对运行发起者或实例启用者开放。"""
    item, run = await bot_service.get_item_for_run(db, user=user, run_id=run_id)
    instance = await BotRepository(db).get_instance(str(item.instance_id))
    if str(run.uid) != str(user.uid) and (instance is None or str(instance.owner_uid) != str(user.uid)):
        raise BotError("bot_run_not_found", "运行不存在或不可见")
    return item, run


@bot_router.get("/items/{item_id}/proposals")
async def list_item_proposals(
    item_id: str,
    run_id: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取事项关联的提案引用、确认绑定与执行结果。"""
    _require_enabled()
    await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    proposals = await bot_collaboration_service.list_item_proposals(
        db,
        user=user,
        item_id=item_id,
        run_id=run_id,
    )
    return {"proposals": proposals}


@bot_router.get("/runs/{run_id}/contract")
async def get_run_contract(
    run_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取运行的最新追加式契约、修订历史与提案执行尝试。"""
    _require_enabled()
    await _require_collaboration_run_access(db, user=user, run_id=run_id)
    contract = await bot_run_contract_service.get_run_contract(db, run_id=run_id)
    return {
        **contract,
        "proposals": await bot_collaboration_service.list_run_proposals(
            db,
            run_id=run_id,
            viewer_uid=str(user.uid),
        ),
    }


@bot_router.post("/runs/{run_id}/recover")
async def recover_run_collaboration(
    run_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """恢复到期的提案执行尝试，并返回最新的持久事实。"""
    _require_enabled()
    await _require_collaboration_run_access(db, user=user, run_id=run_id)
    recovered = await bot_collaboration_service.recover_pending_executions(db, run_id=run_id)
    await db.commit()
    contract = await bot_run_contract_service.get_run_contract(db, run_id=run_id)
    return {
        **contract,
        "recovered": recovered,
        "proposals": await bot_collaboration_service.list_run_proposals(
            db,
            run_id=run_id,
            viewer_uid=str(user.uid),
        ),
    }


@bot_router.get("/proposals/{proposal_id}")
async def get_proposal(
    proposal_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取一项提案的差异、确认与执行状态。"""
    _require_enabled()
    return await bot_collaboration_service.get_proposal_for_user(
        db,
        user=user,
        proposal_id=proposal_id,
    )


@bot_router.post("/proposals/{proposal_id}/accept")
async def accept_proposal(
    proposal_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """接受精确提案并登记唯一持久执行尝试；不再次调用模型。"""
    _require_enabled()
    return await bot_collaboration_service.accept_proposal(
        db,
        user=user,
        proposal_id=proposal_id,
        request_id=str(payload.get("request_id") or ""),
        proposal_version=payload.get("proposal_version"),
        confirmation_digest=payload.get("confirmation_digest"),
        confirmed_rules=payload.get("confirmed_rules"),
        expected_revision=payload.get("expected_revision", payload.get("interaction_revision")),
    )


@bot_router.post("/proposals/{proposal_id}/reject")
async def reject_proposal(
    proposal_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """拒绝对应的提案并取消尚未执行的尝试。"""
    _require_enabled()
    return await bot_collaboration_service.reject_proposal(
        db,
        user=user,
        proposal_id=proposal_id,
        request_id=str(payload.get("request_id") or ""),
        expected_revision=payload.get("expected_revision", payload.get("interaction_revision")),
    )


@bot_router.get("/plane-workspaces")
async def list_plane_workspaces(
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前用户可接入的 Plane 工作区；供多工作区账号选择。"""
    _require_enabled()
    from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository

    links = await PlaneAccountLinkRepository(db).list_for_synlora_user(int(user.id))
    workspace_ids = [item for item in dict.fromkeys(str(link.plane_workspace_id or "") for link in links) if item]
    workspaces: list[dict[str, Any]] = []
    first_error: BotError | None = None
    for workspace_id in workspace_ids:
        try:
            workspaces.append(await plane_bot_client.resolve_workspace(db, user=user, workspace_id=workspace_id))
        except BotError as exc:
            first_error = first_error or exc
            continue
    if not workspaces and first_error is not None:
        raise first_error
    return {"workspaces": workspaces}


@bot_router.get("/workspace-management/workspaces")
async def list_manageable_workspaces(
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前账号可管理的 Plane 工作区。"""
    return await bot_workspace_service.list_manageable_workspaces(db, user=user)


@bot_router.get("/workspace-management/workspaces/{workspace_id}")
async def get_workspace_management(
    workspace_id: str,
    instance_id: str | None = Query(None),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """一个 Plane 工作区的 Bot 管理视图。"""
    return await bot_workspace_service.get_workspace_management(
        db,
        user=user,
        workspace_id=workspace_id,
        instance_id=instance_id,
    )


@bot_router.post("/workspace-management/workspaces/{workspace_id}/publish")
async def publish_workspace_bot(
    workspace_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """新建或复用原实例，经两阶段绑定上架到工作区。"""
    return await bot_workspace_service.publish_workspace_bot(
        db,
        user=user,
        workspace_id=workspace_id,
        payload=payload,
    )


@bot_router.post("/workspace-management/bindings/{instance_id}/scope")
async def update_workspace_scope(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """通过 Plane 专用命令修改工作区 Bot 提问范围。"""
    return await bot_workspace_service.set_workspace_scope(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_router.post("/workspace-management/bindings/{instance_id}/pause")
async def pause_workspace_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """先冻结 Plane 访问，再暂停 Synlora 实例。"""
    return await bot_workspace_service.pause_workspace_bot(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_router.post("/workspace-management/bindings/{instance_id}/resume")
async def resume_workspace_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """先恢复 Plane 访问，再恢复 Synlora 实例。"""
    return await bot_workspace_service.resume_workspace_bot(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_router.post("/workspace-management/bindings/{instance_id}/unpublish")
async def unpublish_workspace_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """经阻断、暂停与撤销三阶段下架工作区 Bot。"""
    return await bot_workspace_service.unpublish_workspace_bot(
        db,
        user=user,
        instance_id=instance_id,
        payload=payload,
    )


@bot_router.get("/overview/items")
async def list_overview_items(
    status: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前用户可问实例的跨 Bot 事项（待你处理 / 正在负责）。"""
    _require_enabled()
    items, next_cursor = await bot_service.list_overview_items(
        db,
        user=user,
        status=status or "",
        limit=limit,
        cursor=cursor,
    )
    return {"items": items, "next_cursor": next_cursor}


@bot_router.get("/threads/{thread_id}")
async def get_thread(
    thread_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取当前用户某个持续协作 Thread 的可重建投影。"""
    _require_enabled()
    return await bot_continuity_service.get_thread_projection_for_user(
        db,
        thread_id=thread_id,
        user_uid=str(user.uid),
    )


@bot_router.get("/{instance_id}/threads")
async def list_threads(
    instance_id: str,
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """列出当前用户在该 Bot 上的 Thread 引用。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    return {
        "threads": await bot_continuity_service.list_threads(
            db,
            instance_id=str(instance.id),
            owner_uid=str(user.uid),
            limit=limit,
        )
    }


@bot_router.post("/{instance_id}/threads", status_code=201)
async def create_thread(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """为当前用户创建一个可继续追加 Turn 的 Thread。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    await bot_service.require_askable(db, user=user, instance=instance)
    thread = await bot_continuity_service.create_thread_for_user(
        db,
        instance=instance,
        owner_uid=str(user.uid),
        request_id=str(payload.get("request_id") or ""),
        title=str(payload.get("title") or ""),
    )
    return {
        "thread": bot_continuity_service.serialize_thread_ref(thread),
        "thread_id": str(thread.id),
        "title": thread.title,
        "status": thread.status,
        "created_at": format_utc_datetime(thread.created_at),
        "updated_at": format_utc_datetime(thread.updated_at),
    }


@bot_router.get("/{instance_id}")
async def get_bot(
    instance_id: str,
    manage: bool = Query(False),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """实例详情。"""
    _require_enabled()
    instance = await bot_service.get_instance(
        db,
        user=user,
        instance_id=instance_id,
        for_manage=manage,
    )
    return await _instance_with_counts(db, instance, user=user)


@bot_router.patch("/{instance_id}")
async def patch_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """设置、暂停与恢复。"""
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    _reject_delegated_binding_fields(payload, instance=instance)
    instance = await bot_service.update_instance(db, user=user, instance=instance, payload=payload)
    return await _instance_with_counts(db, instance, user=user)


@bot_router.post("/{instance_id}/attach-workspace")
async def attach_workspace(
    instance_id: str,
    payload: dict = Body(default={}),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """把未接入的个人/团队实例接入当前用户的 Plane 工作区。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    workspace_id = str((payload or {}).get("workspace_id") or "")
    instance = await bot_service.attach_plane_workspace(
        db,
        instance=instance,
        user=user,
        workspace_id=workspace_id,
    )
    return await _instance_with_counts(db, instance, user=user)


@bot_router.post("/{instance_id}/archive")
async def archive_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """移除个人或团队实例；历史与记忆保留。"""
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    instance = await bot_service.archive_instance(db, user=user, instance=instance, payload=payload)
    return await _instance_with_counts(db, instance, user=user)


@bot_router.post("/{instance_id}/admin-archive")
async def admin_archive_bot(
    instance_id: str,
    request: Request,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """主 PI 与管理员按显式实例标识代 owner 归档；必填原因并写强制审计。"""
    # 只回传治理事实，不把实例内容（声明、通知配置、提问名单等）返回给平台管理员。
    return await bot_service.admin_archive_governance(
        db, user=user, instance_id=instance_id, payload=payload, request=request
    )


@bot_router.get("/{instance_id}/governance")
async def get_bot_governance(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """范围治理事实：生效范围、最近申请与最近一次代归档（owner 与平台权限持有者）。"""
    return await bot_service.get_instance_governance(db, user=user, instance_id=instance_id)


@bot_router.post("/{instance_id}/scope/refresh")
async def refresh_bot_scope(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """按当前 Plane 组织成员显式刷新范围快照。"""
    return await bot_service.refresh_instance_scope_now(db, user=user, instance_id=instance_id)


@bot_router.post("/{instance_id}/scope-approval/decide")
async def decide_bot_scope_approval(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """批准或驳回一条可见范围申请。"""
    return await bot_service.decide_instance_scope_approval(
        db, user=user, instance_id=instance_id, payload=payload
    )


@bot_router.get("/{instance_id}/unattended-approvals")
async def list_bot_unattended_approvals(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """无人值守写入批准：启用者只读状态，平台权限持有者读取完整记录。"""
    return await bot_service.list_instance_unattended_approvals(db, user=user, instance_id=instance_id)


@bot_router.get("/{instance_id}/capability-catalog")
async def get_bot_capability_catalog(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """实例所在工作区的精确能力目录；用于选择要批准的无人值守命令。"""
    return await bot_service.list_instance_capability_catalog(db, user=user, instance_id=instance_id)


@bot_router.post("/{instance_id}/unattended-approvals", status_code=201)
async def create_bot_unattended_approval(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """平台管理员为实例创建绑定确切能力版本与约束的无人值守写入批准。"""
    return await bot_service.create_instance_unattended_approval(
        db, user=user, instance_id=instance_id, payload=payload
    )


@bot_router.post("/{instance_id}/unattended-approvals/{approval_id}/revoke")
async def revoke_bot_unattended_approval(
    instance_id: str,
    approval_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """平台管理员立即撤销实例的一项无人值守写入批准。"""
    return await bot_service.revoke_instance_unattended_approval(
        db, user=user, instance_id=instance_id, approval_id=approval_id, payload=payload
    )


@bot_router.post("/{instance_id}/reactivate")
async def reactivate_bot(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """重新启用已移除或旧接入失败的实例，保留原历史。"""
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    instance = await bot_service.reactivate_instance(db, user=user, instance=instance, payload=payload)
    return await _instance_with_counts(db, instance, user=user)


@bot_router.get("/{instance_id}/definition")
async def get_definition(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Bot 定义概要（owner 与管理员）。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_service.get_bot_definition(db, user=user, instance=instance)


@bot_router.patch("/{instance_id}/definition")
async def patch_definition(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """修改自建 Bot 的定义与高级运行参数。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    instance = await bot_service.update_bot_definition(db, user=user, instance=instance, payload=payload)
    return {
        "instance": await _instance_with_counts(db, instance, user=user),
        "definition": await bot_service.get_bot_definition(db, user=user, instance=instance),
    }


@bot_router.get("/{instance_id}/items")
async def list_items(
    instance_id: str,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = None,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """事项列表。"""
    _require_enabled()
    items, next_cursor = await bot_service.list_items(
        db,
        user=user,
        instance_id=instance_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return {"items": items, "next_cursor": next_cursor}


@bot_router.get("/{instance_id}/proposals")
async def list_instance_proposals(
    instance_id: str,
    limit: int = Query(100, ge=1, le=100),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取实例内当前用户可处理的提案引用与执行状态。"""
    _require_enabled()
    return {
        "proposals": await bot_collaboration_service.list_instance_proposals(
            db,
            user=user,
            instance_id=instance_id,
            limit=limit,
        )
    }


@bot_router.get("/{instance_id}/chat")
async def list_chat(
    instance_id: str,
    limit: int = Query(50, ge=1, le=100),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """当前用户与实例的私密主对话。"""
    _require_enabled()
    return {
        "items": await bot_service.list_chat(
            db,
            user=user,
            instance_id=instance_id,
            limit=limit,
        )
    }


@bot_router.post("/{instance_id}/dispatch", status_code=201)
async def dispatch(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """直接派发一件事。"""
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


@bot_router.get("/{instance_id}/automations")
async def list_automations(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """自动化列表。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    return {"automations": await bot_service.list_automations(db, instance=instance)}


@bot_router.post("/{instance_id}/automations", status_code=201)
async def create_automation(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """新建自动化。"""
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await bot_service.create_automation(db, user=user, instance=instance, payload=payload)
    return bot_service.serialize_automation(automation)


@bot_router.patch("/{instance_id}/automations/{automation_id}")
async def patch_automation(
    instance_id: str,
    automation_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """修改、暂停与恢复自动化。"""
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await BotRepository(db).get_automation(automation_id)
    if automation is None or str(automation.instance_id) != str(instance.id):
        raise BotError("bot_automation_invalid", "自动化不存在")
    automation = await bot_service.update_automation(
        db, user=user, instance=instance, automation=automation, payload=payload
    )
    return bot_service.serialize_automation(automation)


@bot_router.delete("/{instance_id}/automations/{automation_id}")
async def delete_automation(
    instance_id: str,
    automation_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """删除自动化。"""
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    automation = await BotRepository(db).get_automation(automation_id)
    if automation is None or str(automation.instance_id) != str(instance.id):
        raise BotError("bot_automation_invalid", "自动化不存在")
    await bot_service.delete_automation(db, user=user, instance=instance, automation=automation)
    return {"deleted": True}


@bot_router.post("/{instance_id}/automations/{automation_id}/run-now")
async def run_automation_now(
    instance_id: str,
    automation_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """立即运行一次自动化。"""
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


@bot_router.get("/{instance_id}/memory")
async def get_memory(
    instance_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """记忆正文与修订列表。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.read_memory(db, instance=instance, user=user)


@bot_router.get("/{instance_id}/memory/revisions/{revision}")
async def get_memory_revision(
    instance_id: str,
    revision: int,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取指定版本的记忆正文（owner 与管理员）。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.read_memory_revision(db, instance=instance, user=user, revision=revision)


@bot_router.put("/{instance_id}/memory")
async def put_memory(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """写入记忆新修订（owner 与管理员）。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.write_memory(
        db,
        instance=instance,
        user=user,
        content=str(payload.get("content") or ""),
        request_id=str(payload.get("request_id") or ""),
    )


@bot_router.post("/{instance_id}/memory/restore")
async def restore_memory(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """撤销到指定修订。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.restore_memory(
        db,
        instance=instance,
        user=user,
        revision=int(payload.get("revision") or 0),
        request_id=str(payload.get("request_id") or ""),
    )


@bot_router.post("/{instance_id}/memory/review")
async def review_memory(
    instance_id: str,
    payload: dict = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """应用或退回一次夜间整理修订。"""
    _require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id, for_manage=True)
    return await bot_memory_service.acknowledge_memory_review(
        db,
        instance=instance,
        user=user,
        revision=int(payload.get("revision") or 0),
        request_id=str(payload.get("request_id") or ""),
        accepted=payload.get("accepted", True),
    )


def bots_feature_enabled() -> bool:
    """供路由注册与健康检查读取总开关。"""
    return bots_enabled()
