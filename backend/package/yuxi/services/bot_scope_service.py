"""常驻 Bot 可见范围治理：范围解析、快照、审批与平台权限判定。

范围来源是 Plane 的组织树：普通成员只能直接启用自己担任 ``OWNER``、``PI`` 或
``UNIT_ADMIN`` 的科研小组；超出部分与全员可见都要先落成审批申请，批准前实例只对
owner 可见。读取与派发使用本地快照，只有写入与过期复核才实时访问 Plane。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.repositories.bot_repository import BotRepository
from yuxi.repositories.operation_log_repository import OperationLogRepository
from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository
from yuxi.services import plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.services.operation_log_service import log_operation
from yuxi.storage.postgres.models_business import (
    BotInstance,
    BotScopeApprovalRequest,
    User,
)
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive
from yuxi.utils.logging_config import logger

SCOPE_STALE_DAYS = 7
MAX_SCOPE_ORG_UNITS = 50
SCOPE_UNIT_TYPE = "TEAM"
ADMIN_ARCHIVE_OPERATION = "bot_instance_admin_archive"
SCOPE_APPROVAL_OPERATION = "bot_scope_approval_decided"


def scope_key_for(
    *,
    visibility: str,
    owner_uid: str,
    team: dict[str, Any] | None = None,
    org_unit_ids: list[str] | None = None,
    all_workspace: bool = False,
    pending: bool = False,
) -> str:
    """派生实例唯一作用域键：个人按 owner，团队按范围内容，工作区固定。

    待审批实例使用独立的作用域键，避免占位阻塞该范围上可以直接生效的创建；
    批准时再改回生效键并检查冲突。

    Args:
        visibility: 实例可见性。
        owner_uid: 实例所有者标识。
        team: 历史部门与成员名单范围，仅用于兼容存量实例。
        org_unit_ids: 引用的 Plane 科研小组。
        all_workspace: 是否覆盖工作区全部活跃用户。
        pending: 范围是否尚未生效。

    Returns:
        唯一作用域键。
    """
    if visibility == "personal":
        return f"user:{owner_uid}"
    if visibility == "team":
        scope = {
            "roster": {
                "department_ids": sorted({int(item) for item in (team or {}).get("department_ids", [])}),
                "user_uids": sorted({str(item) for item in (team or {}).get("user_uids", [])}),
            },
            "org_unit_ids": sorted({str(item) for item in (org_unit_ids or [])}),
            "all_workspace": bool(all_workspace),
            "pending": bool(pending),
        }
        serialized = json.dumps(scope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return f"team:{hashlib.sha256(serialized.encode('utf-8')).hexdigest()[:32]}"
    return "workspace"


def parse_scope(payload: dict[str, Any], *, visibility: str) -> dict[str, Any]:
    """解析并校验可见范围请求。

    Args:
        payload: 创建或变更请求体。
        visibility: 实例可见性。

    Returns:
        ``{"org_unit_ids": [...], "all_workspace": bool}``；非团队实例返回空范围。

    Raises:
        BotError: 团队实例缺少范围、同时指定小组与全员、仍在使用部门与成员名单，
            或非团队实例携带了范围。
    """
    if visibility != "team":
        scope = payload.get("scope")
        if isinstance(scope, dict) and (scope.get("org_unit_ids") or scope.get("all_workspace")):
            raise BotError("bot_scope_invalid", "只有团队实例可以设置可见范围")
        return {"org_unit_ids": [], "all_workspace": False}
    legacy = payload.get("team")
    if isinstance(legacy, dict) and (legacy.get("department_ids") or legacy.get("user_uids")):
        raise BotError("bot_scope_invalid", "部门与成员名单范围已停用，请改用科研小组范围")
    scope = payload.get("scope")
    if not isinstance(scope, dict):
        raise BotError("bot_scope_invalid", "团队实例必须提供 scope")
    raw_units = scope.get("org_unit_ids") or []
    if not isinstance(raw_units, list):
        raise BotError("bot_scope_invalid", "scope.org_unit_ids 必须是数组")
    normalized = dict.fromkeys(str(raw).strip() for raw in raw_units)
    org_unit_ids = [item for item in normalized if item]
    all_workspace = bool(scope.get("all_workspace"))
    if all_workspace and org_unit_ids:
        raise BotError("bot_scope_invalid", "scope 不能同时指定小组与全员")
    if not all_workspace and not org_unit_ids:
        raise BotError("bot_scope_invalid", "scope 至少需要小组或全员之一")
    if len(org_unit_ids) > MAX_SCOPE_ORG_UNITS:
        raise BotError("bot_scope_invalid", f"scope 最多引用 {MAX_SCOPE_ORG_UNITS} 个小组")
    return {"org_unit_ids": org_unit_ids, "all_workspace": all_workspace}


def has_platform_authority(user: User, scopes: dict[str, Any] | None) -> bool:
    """判断调用者是否具备平台级范围权限（Synlora 超级管理员或 Plane 主 PI 与管理员）。"""
    if str(getattr(user, "role", "")) == "superadmin":
        return True
    authority = (scopes or {}).get("authority") or {}
    return bool(authority.get("is_research_admin") or authority.get("is_main_pi"))


def is_administrative_account(scopes: dict[str, Any] | None) -> bool:
    """判断调用者是否为行政人员：不在任何科研组织的人。

    判定事实由 Plane 的 ``is_research_member`` 给出，只看真实组织成员关系，
    不看管理员标签。缺少该字段时按行政人员处理，不把不完整响应当成科研成员。

    Args:
        scopes: ``fetch_bot_scopes`` 的响应体。

    Returns:
        没有任何生效科研组织成员关系时为 True。
    """
    return not bool((scopes or {}).get("is_research_member"))


def _require_team_units(units: dict[str, Any], org_unit_ids: list[str]) -> None:
    """确认引用的节点都是科研小组；申请与生效两条路径都在此拒绝非科研节点。

    Args:
        units: 小组标识到判定字段的映射，必须覆盖全部 ``org_unit_ids``。
        org_unit_ids: 请求引用的全部小组标识。

    Raises:
        BotError: 存在非科研小组节点（``bot_scope_invalid``）。
    """
    invalid = [
        unit_id for unit_id in org_unit_ids if str(units[unit_id].get("unit_type")) != SCOPE_UNIT_TYPE
    ]
    if invalid:
        raise BotError("bot_scope_invalid", "可见范围只能引用科研小组", details={"invalid": invalid})


async def require_platform_authority(db: AsyncSession, *, user: User, workspace_id: str) -> dict[str, Any]:
    """确认调用者具备平台级范围权限，失败时按越权或不可判定拒绝。

    Args:
        db: 调用方事务的数据库会话。
        user: 当前用户。
        workspace_id: 实例绑定的 Plane 工作区；为空时只认 Synlora 超级管理员。

    Returns:
        Plane 组织范围响应；超级管理员且未绑定工作区时返回空字典。

    Raises:
        BotError: 越权（``bot_forbidden``）或组织身份不可判定（``bot_scope_unverified``）。
    """
    if str(getattr(user, "role", "")) == "superadmin":
        return {}
    if not workspace_id:
        raise BotError("bot_forbidden", "只有主 PI 或管理员可以执行该操作")
    try:
        scopes = await plane_bot_client.fetch_bot_scopes(db, user=user, workspace_id=str(workspace_id))
    except BotError as exc:
        if exc.code in {"plane_authorize_denied", "bot_forbidden"}:
            raise BotError("bot_forbidden", "只有主 PI 或管理员可以执行该操作") from exc
        raise BotError("bot_scope_unverified", "无法确认组织身份，操作已拒绝") from exc
    if not has_platform_authority(user, scopes):
        raise BotError("bot_forbidden", "只有主 PI 或管理员可以执行该操作")
    return scopes


async def resolve_scope(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    scope: dict[str, Any],
) -> dict[str, Any]:
    """判定范围能否直接生效，并解析成员快照。

    Args:
        db: 调用方事务的数据库会话。
        user: 发起创建或变更的用户。
        workspace_id: 实例绑定的 Plane 工作区。
        scope: ``parse_scope`` 的结果。

    Returns:
        ``{"pending": bool, "org_unit_ids": [...], "all_workspace": bool, "member_uids": [...]}``；
        待审批时 ``member_uids`` 为空。

    Raises:
        BotError: 没有工作区绑定、调用者是行政人员却请求小组范围、小组不在调用者所在或
            可管理范围内、引用了非科研小组、同一 Plane 账号关联多个 Synlora 账号，
            或 Plane 不可达。
    """
    org_unit_ids = list(scope.get("org_unit_ids") or [])
    all_workspace = bool(scope.get("all_workspace"))
    if not workspace_id:
        raise BotError("plane_workspace_required", "范围治理需要实例绑定 Plane 工作区")
    probe = await plane_bot_client.fetch_bot_scopes(db, user=user, workspace_id=str(workspace_id))
    platform = has_platform_authority(user, probe)
    if all_workspace:
        if not platform:
            return {"pending": True, "org_unit_ids": [], "all_workspace": True, "member_uids": []}
        return {
            "pending": False,
            "org_unit_ids": [],
            "all_workspace": True,
            "member_uids": await PlaneAccountLinkRepository(db).list_synlora_uids_for_workspace(
                str(workspace_id)
            ),
        }
    if platform:
        # 平台权限持有者可以管理任意小组，需要按请求读取成员。
        scoped = await plane_bot_client.fetch_bot_scopes(
            db, user=user, workspace_id=str(workspace_id), org_unit_ids=org_unit_ids
        )
        units = {
            str(item.get("org_unit_id")): item
            for item in scoped.get("requested_units") or []
            if isinstance(item, dict)
        }
        missing = [unit_id for unit_id in org_unit_ids if unit_id not in units]
        if missing:
            raise BotError("bot_scope_invalid", "小组不存在或不在当前工作区", details={"missing": missing})
        _require_team_units(units, org_unit_ids)
    else:
        if is_administrative_account(probe):
            raise BotError(
                "bot_scope_invalid",
                "你是行政人员（未加入任何科研小组），只能申请覆盖整个工作区并由主 PI 或管理员审批",
                details={"administrative": True},
            )
        # 普通成员只能申请自己所在或可管理的小组，避免对任意小组占位申请。
        manageable = {
            str(item.get("org_unit_id")): item
            for item in probe.get("manageable_units") or []
            if isinstance(item, dict)
        }
        # 仅所属的小组没有成员名单，只用于判定「能不能申请」；可管理条目优先。
        unit_meta = dict(manageable)
        for item in probe.get("memberships") or []:
            if isinstance(item, dict):
                unit_meta.setdefault(str(item.get("org_unit_id")), item)
        unknown = [
            unit_id for unit_id in org_unit_ids if unit_id not in unit_meta
        ]
        if unknown:
            raise BotError(
                "bot_scope_invalid", "只能选择你所在或可管理的小组", details={"unknown": unknown}
            )
        # 非科研小组在申请阶段就拒绝，不留到批准时才发现。
        _require_team_units(unit_meta, org_unit_ids)
        if any(unit_id not in manageable for unit_id in org_unit_ids):
            return {"pending": True, "org_unit_ids": org_unit_ids, "all_workspace": False, "member_uids": []}
        units = {unit_id: manageable[unit_id] for unit_id in org_unit_ids}
    plane_user_ids: list[str] = []
    for unit_id in org_unit_ids:
        plane_user_ids.extend(str(item) for item in units[unit_id].get("member_plane_user_ids") or [])
    mapping = await PlaneAccountLinkRepository(db).map_plane_users_to_synlora_uids(
        plane_user_ids, plane_workspace_id=str(workspace_id)
    )
    ambiguous = sorted(key for key, uids in mapping.items() if len(uids) > 1)
    if ambiguous:
        raise BotError(
            "bot_scope_unverified",
            "同一 Plane 账号关联了多个 Synlora 账号，无法解析范围成员",
            details={"plane_user_ids": ambiguous},
        )
    member_uids = sorted({uid for uids in mapping.values() for uid in uids})
    return {
        "pending": False,
        "org_unit_ids": org_unit_ids,
        "all_workspace": False,
        "member_uids": member_uids,
    }


def scope_is_stale(instance: BotInstance, *, now=None) -> bool:
    """判断范围快照是否已超过刷新阈值。"""
    if not list(getattr(instance, "team_org_unit_ids", None) or []) and not getattr(
        instance, "team_all_workspace", False
    ):
        return False
    refreshed_at = getattr(instance, "scope_refreshed_at", None)
    if refreshed_at is None:
        return True
    return (now or utc_now_naive()) - refreshed_at > timedelta(days=SCOPE_STALE_DAYS)


def apply_scope(instance: BotInstance, *, resolution: dict[str, Any]) -> None:
    """把已生效的范围与快照写入实例。

    Args:
        instance: 目标实例。
        resolution: ``resolve_scope`` 的结果，必须是已生效的范围。
    """
    instance.team_org_unit_ids = list(resolution.get("org_unit_ids") or [])
    instance.team_all_workspace = bool(resolution.get("all_workspace"))
    instance.team_member_uids = list(resolution.get("member_uids") or [])
    instance.scope_pending = False
    instance.scope_revision = int(getattr(instance, "scope_revision", 0) or 0) + 1
    instance.scope_refreshed_at = utc_now_naive()


def mark_scope_pending(instance: BotInstance) -> None:
    """把实例标记为范围待审批，期间只有 owner 可见；目标范围只保存在审批申请里。"""
    instance.team_org_unit_ids = []
    instance.team_all_workspace = False
    instance.team_member_uids = []
    instance.scope_pending = True


def reset_scope(instance: BotInstance) -> None:
    """清空实例的范围快照，用于不再是团队可见性的实例。"""
    instance.team_org_unit_ids = []
    instance.team_all_workspace = False
    instance.team_member_uids = []
    instance.scope_pending = False


async def refresh_instance_scope(
    db: AsyncSession, *, instance: BotInstance, user: User, commit: bool = True
) -> BotInstance:
    """按当前 Plane 组织成员重新解析并刷新实例范围快照。

    Args:
        db: 调用方事务的数据库会话。
        instance: 已生效的小组或全员范围实例。
        user: 触发刷新的 owner 或平台权限持有者。
        commit: 是否在刷新后提交事务；派发前复核由调用方事务负责提交。

    Returns:
        刷新后的实例。

    Raises:
        BotError: 实例没有可刷新的范围、用户已无权管理该范围或 Plane 不可达。
    """
    org_unit_ids = [str(item) for item in (instance.team_org_unit_ids or [])]
    all_workspace = bool(instance.team_all_workspace)
    if getattr(instance, "archived_at", None):
        raise BotError("bot_instance_archived", "该 Bot 已移除，不能刷新范围")
    if instance.visibility != "team" or (not org_unit_ids and not all_workspace):
        raise BotError("bot_scope_invalid", "只有已生效的范围实例可以刷新")
    workspace_id = str(instance.plane_workspace_id or "")
    if not workspace_id:
        raise BotError("plane_workspace_required", "范围治理需要实例绑定 Plane 工作区")
    if all_workspace:
        # 全员范围已获批准：刷新只重算工作区已关联账号，不再要求调用者具备平台权限。
        # 否则普通成员的全员实例在快照过期后无法复核，派发会被永久阻断。
        resolution = {
            "pending": False,
            "org_unit_ids": [],
            "all_workspace": True,
            "member_uids": await PlaneAccountLinkRepository(db).list_synlora_uids_for_workspace(workspace_id),
        }
    else:
        resolution = await resolve_scope(
            db,
            user=user,
            workspace_id=workspace_id,
            scope={"org_unit_ids": org_unit_ids, "all_workspace": False},
        )
    if resolution["pending"]:
        raise BotError("bot_forbidden", "当前账号已无权管理该范围，请提交范围审批")
    apply_scope(instance, resolution=resolution)
    if commit:
        await db.commit()
    logger.info(
        "bot scope refreshed: instance=%s actor=%s revision=%s members=%s",
        instance.id,
        user.uid,
        instance.scope_revision,
        len(instance.team_member_uids or []),
    )
    return instance


async def create_scope_approval(
    db: AsyncSession,
    *,
    instance: BotInstance,
    user: User,
    scope: dict[str, Any],
    reason: str,
    request_id: str,
) -> BotScopeApprovalRequest:
    """为超出直接权限的范围创建审批申请。

    Args:
        db: 调用方事务的数据库会话。
        instance: 目标实例。
        user: 申请人。
        scope: 目标范围。
        reason: 申请理由。
        request_id: 幂等键。

    Returns:
        新建或同键重放的申请。

    Raises:
        BotError: 幂等键已被其他实例的范围申请使用，或同一实例已存在待裁决申请。
    """
    existing = await db.scalar(
        select(BotScopeApprovalRequest).where(BotScopeApprovalRequest.request_id == str(request_id))
    )
    if existing is not None:
        if str(existing.instance_id) != str(instance.id):
            raise BotError("bot_request_conflict", "request_id 已被其他实例的范围申请使用")
        return existing
    await supersede_pending_approvals(db, instance_id=str(instance.id))
    now = utc_now_naive()
    approval = BotScopeApprovalRequest(
        id=str(uuid.uuid4()),
        request_id=str(request_id),
        instance_id=str(instance.id),
        requester_uid=str(user.uid),
        requested_org_unit_ids=list(scope.get("org_unit_ids") or []),
        requested_all_workspace=bool(scope.get("all_workspace")),
        reason=str(reason or ""),
        status="PENDING",
        created_at=now,
        updated_at=now,
    )
    db.add(approval)
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError as exc:
        # 并发申请撞上「同一实例只允许一份待裁决」的部分唯一索引。
        raise BotError("bot_request_conflict", "该实例已有待裁决的范围申请，请刷新后重试") from exc
    return approval


async def supersede_pending_approvals(
    db: AsyncSession, *, instance_id: str, note: str = "已被新的范围申请取代"
) -> None:
    """把实例上仍待裁决的申请置为已取代，避免旧范围在批准时覆盖当前范围。

    Args:
        db: 调用方事务的数据库会话。
        instance_id: 实例标识。
        note: 写入 ``decision_note`` 的说明。
    """
    now = utc_now_naive()
    rows = (
        await db.execute(
            select(BotScopeApprovalRequest).where(
                BotScopeApprovalRequest.instance_id == str(instance_id),
                BotScopeApprovalRequest.status == "PENDING",
            )
        )
    ).scalars().all()
    for row in rows:
        row.status = "SUPERSEDED"
        row.decision_note = note
        row.decided_at = now


async def decide_scope_approval(
    db: AsyncSession,
    *,
    instance: BotInstance,
    reviewer: User,
    approval_id: str,
    approve: bool,
    note: str = "",
) -> BotScopeApprovalRequest:
    """裁决范围审批申请；批准时写入范围与快照并清除待审批标记。

    Args:
        db: 调用方事务的数据库会话。
        instance: 目标实例。
        reviewer: 裁决人，必须具备平台级范围权限。
        approval_id: 申请标识。
        approve: 是否批准。
        note: 裁决说明。

    Returns:
        裁决后的申请。

    Raises:
        BotError: 申请不存在、已裁决、裁决人越权、实例已归档或不再是团队实例，
            或批准时范围不可解析。
    """
    # 先判权限再查申请，避免用 404 与 403 的差异泄露他人申请是否存在。
    await require_platform_authority(db, user=reviewer, workspace_id=str(instance.plane_workspace_id or ""))
    # 与归档同序（先实例后申请）加行锁并刷新身份映射，避免归档与裁决并发时覆盖状态。
    locked_instance = await BotRepository(db).get_instance(str(instance.id), lock=True)
    if locked_instance is not None:
        instance = locked_instance
    approval = await db.scalar(
        select(BotScopeApprovalRequest).where(
            BotScopeApprovalRequest.id == str(approval_id),
            BotScopeApprovalRequest.instance_id == str(instance.id),
        ).with_for_update()
    )
    if approval is None:
        raise BotError("bot_scope_approval_not_found", "范围审批申请不存在")
    if approval.status != "PENDING":
        raise BotError("bot_scope_approval_decided", "范围审批申请已裁决")
    if getattr(instance, "archived_at", None):
        raise BotError("bot_instance_archived", "该 Bot 已移除，不能再裁决范围申请")
    if instance.visibility != "team":
        raise BotError("bot_scope_invalid", "只有团队实例可以裁决范围申请")
    if approve:
        try:
            resolution = await resolve_scope(
                db,
                user=reviewer,
                workspace_id=str(instance.plane_workspace_id or ""),
                scope={
                    "org_unit_ids": list(approval.requested_org_unit_ids or []),
                    "all_workspace": bool(approval.requested_all_workspace),
                },
            )
        except BotError as exc:
            if exc.code == "plane_authorize_denied":
                raise BotError(
                    "bot_scope_unverified", "审批人未关联该 Plane 工作区，无法解析范围成员"
                ) from exc
            raise
        if resolution["pending"]:
            raise BotError("bot_scope_unverified", "审批人无法解析该范围成员，批准已拒绝")
        effective_key = scope_key_for(
            visibility="team",
            owner_uid=str(instance.owner_uid),
            team={
                "department_ids": list(instance.team_department_ids or []),
                "user_uids": list(instance.team_user_uids or []),
            },
            org_unit_ids=list(resolution.get("org_unit_ids") or []),
            all_workspace=bool(resolution.get("all_workspace")),
        )
        # 已归档实例仍占用 (bot_slug, scope_key, plane_workspace_key) 唯一约束，
        # 因此冲突检查必须包含归档行：漏掉会把唯一约束冲突变成 500。
        conflict = await db.scalar(
            select(BotInstance).where(
                BotInstance.bot_slug == instance.bot_slug,
                BotInstance.scope_key == effective_key,
                BotInstance.plane_workspace_key == str(instance.plane_workspace_key or ""),
                BotInstance.id != instance.id,
            )
        )
        if conflict is not None:
            conflict_archived = bool(getattr(conflict, "archived_at", None))
            raise BotError(
                "bot_request_conflict",
                (
                    "同一作用域已存在已移除的实例，请先让 owner 重新启用原实例或改用其它范围"
                    if conflict_archived
                    else "同一作用域已存在该 Bot 的实例，批准已拒绝"
                ),
                details={
                    "conflict_instance_id": str(conflict.id),
                    "conflict_archived": conflict_archived,
                },
            )
        apply_scope(instance, resolution=resolution)
        # 待审批实例不占用生效作用域键，批准时才改回并确认没有冲突。
        instance.scope_key = effective_key
        instance.revision = int(instance.revision or 1) + 1
        instance.updated_at = utc_now_naive()
    approval.status = "APPROVED" if approve else "REJECTED"
    approval.reviewer_uid = str(reviewer.uid)
    approval.decision_note = str(note or "")
    approval.decided_at = utc_now_naive()
    await log_operation(
        db,
        int(reviewer.id),
        SCOPE_APPROVAL_OPERATION,
        json.dumps(
            {
                "instance_id": str(instance.id),
                "owner_uid": str(instance.owner_uid),
                "request_id": str(approval.request_id),
                "decision": approval.status,
                "all_workspace": bool(approval.requested_all_workspace),
                "org_unit_ids": list(approval.requested_org_unit_ids or []),
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    await db.commit()
    logger.info(
        "bot scope approval decided: instance=%s reviewer=%s decision=%s",
        instance.id,
        reviewer.uid,
        approval.status,
    )
    return approval


async def latest_admin_archive(
    db: AsyncSession, *, instance_id: str, since: Any = None
) -> dict[str, Any] | None:
    """读取实例最近一次管理员代归档的审计摘要。

    Args:
        db: 调用方事务的数据库会话。
        instance_id: 实例标识。
        since: 可选的最早时间；早于它的代归档记录不视为当前归档的来源。

    Returns:
        ``{"actor_uid", "reason", "archived_at"}``；没有代归档记录时返回 ``None``。
    """
    row = await OperationLogRepository(db).latest_for_instance(
        operation=ADMIN_ARCHIVE_OPERATION, instance_id=str(instance_id)
    )
    if row is None or not row.details:
        return None
    try:
        payload = json.loads(row.details)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    if since is not None and row.timestamp is not None and row.timestamp < since:
        # owner 重新启用后又自行归档时，不能把更早的代归档原因当成当前归档来源。
        return None
    return {
        "actor_uid": str(payload.get("actor_uid") or ""),
        "reason": str(payload.get("reason") or ""),
        "archived_at": row.timestamp.isoformat() if row.timestamp else "",
    }


def serialize_approval(approval: BotScopeApprovalRequest) -> dict[str, Any]:
    """序列化一条范围审批申请；只含判定字段，不含任何成员名单。

    Args:
        approval: 审批申请行。

    Returns:
        申请的目标范围、理由、状态与裁决摘要。
    """
    return {
        "approval_id": str(approval.id),
        "request_id": str(approval.request_id),
        "instance_id": str(approval.instance_id),
        "requester_uid": str(approval.requester_uid),
        "requested_org_unit_ids": list(approval.requested_org_unit_ids or []),
        "requested_all_workspace": bool(approval.requested_all_workspace),
        "reason": str(approval.reason or ""),
        "status": str(approval.status),
        "reviewer_uid": str(approval.reviewer_uid or ""),
        "decision_note": str(approval.decision_note or ""),
        "decided_at": format_utc_datetime(approval.decided_at),
        "created_at": format_utc_datetime(approval.created_at),
    }


async def latest_approval(db: AsyncSession, *, instance_id: str) -> BotScopeApprovalRequest | None:
    """读取实例最近一条范围审批申请。

    Args:
        db: 调用方事务的数据库会话。
        instance_id: 实例标识。

    Returns:
        最近一条申请；没有时返回 ``None``。
    """
    return await db.scalar(
        select(BotScopeApprovalRequest)
        .where(BotScopeApprovalRequest.instance_id == str(instance_id))
        .order_by(BotScopeApprovalRequest.created_at.desc(), BotScopeApprovalRequest.id.desc())
        .limit(1)
    )


async def find_pending_approval(
    db: AsyncSession, *, instance_id: str, scope: dict[str, Any]
) -> BotScopeApprovalRequest | None:
    """读取实例上目标范围一致的待裁决申请，用于重复创建时保持幂等。

    Args:
        db: 调用方事务的数据库会话。
        instance_id: 实例标识。
        scope: ``parse_scope`` 的结果。

    Returns:
        目标范围一致的待裁决申请；没有时返回 ``None``。
    """
    wanted_units = sorted({str(item) for item in (scope.get("org_unit_ids") or [])})
    wanted_all_workspace = bool(scope.get("all_workspace"))
    rows = (
        await db.execute(
            select(BotScopeApprovalRequest).where(
                BotScopeApprovalRequest.instance_id == str(instance_id),
                BotScopeApprovalRequest.status == "PENDING",
            )
        )
    ).scalars().all()
    for row in rows:
        if bool(row.requested_all_workspace) != wanted_all_workspace:
            continue
        if sorted(str(item) for item in (row.requested_org_unit_ids or [])) == wanted_units:
            return row
    return None


async def list_pending_approvals(
    db: AsyncSession, *, plane_workspace_id: str = "", limit: int = 50
) -> list[dict[str, Any]]:
    """列出待裁决的范围申请，并附上实例摘要供审批人定位。

    Args:
        db: 调用方事务的数据库会话。
        plane_workspace_id: 限定的工作区；为空时不过滤。
        limit: 最多返回条数。

    Returns:
        按创建时间升序排列的申请摘要。
    """
    statement = (
        select(BotScopeApprovalRequest, BotInstance)
        .join(BotInstance, BotInstance.id == BotScopeApprovalRequest.instance_id)
        .where(
            BotScopeApprovalRequest.status == "PENDING",
            BotInstance.archived_at.is_(None),
        )
        .order_by(BotScopeApprovalRequest.created_at.asc())
        .limit(max(1, min(int(limit), 200)))
    )
    if plane_workspace_id:
        statement = statement.where(BotInstance.plane_workspace_id == str(plane_workspace_id))
    rows = (await db.execute(statement)).all()
    return [
        {
            **serialize_approval(approval),
            "bot_slug": str(instance.bot_slug),
            "owner_uid": str(instance.owner_uid),
            "visibility": str(instance.visibility),
            "plane_workspace_id": str(instance.plane_workspace_id or ""),
        }
        for approval, instance in rows
    ]


async def governance_state(db: AsyncSession, *, instance: BotInstance) -> dict[str, Any]:
    """读取实例的范围治理事实：生效范围、最近申请与最近一次代归档。

    Args:
        db: 调用方事务的数据库会话。
        instance: 目标实例。

    Returns:
        范围快照元数据、审批申请与代归档摘要；不含成员名单。
    """
    approval = await latest_approval(db, instance_id=str(instance.id))
    return {
        "instance_id": str(instance.id),
        "bot_slug": str(instance.bot_slug),
        "visibility": str(instance.visibility),
        "owner_uid": str(instance.owner_uid),
        "status": str(instance.status),
        "revision": int(instance.revision or 1),
        "archived_at": format_utc_datetime(getattr(instance, "archived_at", None)),
        "scope": {
            "org_unit_ids": [str(item) for item in (instance.team_org_unit_ids or [])],
            "all_workspace": bool(instance.team_all_workspace),
            "member_count": len(instance.team_member_uids or []),
            "pending": bool(instance.scope_pending),
            "revision": int(instance.scope_revision or 0),
            "refreshed_at": format_utc_datetime(instance.scope_refreshed_at),
            "stale": scope_is_stale(instance),
            "legacy_roster": {
                "department_ids": [int(item) for item in (instance.team_department_ids or [])],
                "user_uid_count": len(instance.team_user_uids or []),
            },
        },
        "approval": serialize_approval(approval) if approval is not None else None,
        # 只有当前仍处于归档状态时才回显代归档原因，避免重新启用后显示过期记录。
        "admin_archive": (
            await latest_admin_archive(
                db, instance_id=str(instance.id), since=getattr(instance, "archived_at", None)
            )
            if getattr(instance, "archived_at", None)
            else None
        ),
    }
