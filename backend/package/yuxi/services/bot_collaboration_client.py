"""Synlora 到 Plane 协作领域接口的适配层。

本模块独立拥有 Provider 路由与服务凭证；返回给通用层的只有已验证的引用与
领域结果，不包含 Token、Cookie、请求头或宿主路径。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import BOT_EVENT_KEYS
from yuxi.services.bot_collaboration_contract import collaboration_digest
from yuxi.services.bot_config import PLANE_BOT_TIMEOUT_SECONDS
from yuxi.services.bot_errors import BotError
from yuxi.services.plane_auth_service import plane_config
from yuxi.services.plane_bot_client import resolve_plane_user_id
from yuxi.storage.postgres.models_business import User

COLLABORATION_API_PROTOCOL_VERSION = 1
APPROVAL_SCHEMA_VERSION = "plane-bot-unattended-approval.v1"
NOTIFICATION_DIRECTORY_SCHEMA_VERSION = "plane-bot-notification-directory.v1"
MAX_NOTIFICATION_MEMBERS = 1000
MAX_NOTIFICATION_RESOLUTIONS = 100
# 批准约束的字段集合与 Plane 的 ``_APPROVAL_CONSTRAINT_KEYS`` 一致；语义校验仍由 Plane 拥有。
APPROVAL_CONSTRAINT_KEYS = frozenset(
    {
        "scope_relation_modes",
        "target_kinds",
        "target_object_ids",
        "delivery_kinds",
        "delivery_object_ids",
    }
)
_TERMINAL_PLANE_CODES = frozenset(
    {
        "bot_collaboration_capability_unavailable",
        "bot_collaboration_capability_denied",
        "bot_collaboration_invalid_request",
        "bot_collaboration_request_conflict",
        "bot_collaboration_delivery_busy",
        "bot_collaboration_delivery_unavailable",
        "bot_collaboration_target_changed",
        "bot_collaboration_scope_denied",
        "bot_collaboration_target_denied",
        "bot_collaboration_target_not_allowed",
        "bot_collaboration_delivery_not_allowed",
        "bot_collaboration_proposal_not_found",
        "bot_collaboration_proposal_invalid",
        "bot_collaboration_proposal_not_executable",
        "bot_collaboration_proposal_expired",
        "bot_collaboration_domain_permission_denied",
        "bot_collaboration_instance_not_bound",
        "bot_collaboration_instance_not_askable",
        "bot_collaboration_invalid_cursor",
        "bot_collaboration_event_snapshot_invalid",
        "bot_collaboration_subscription_denied",
        "bot_collaboration_delivery_unverified",
        "bot_collaboration_admin_required",
        "bot_collaboration_approval_not_found",
        "bot_collaboration_unattended_forbidden",
    }
)
_TERMINAL_PLANE_MESSAGES = {
    "bot_collaboration_admin_required": "只有平台管理员可以管理无人值守写入批准",
    "bot_collaboration_approval_not_found": "无人值守写入批准不存在",
    "bot_collaboration_unattended_forbidden": "该能力不允许无人值守写入",
}
_SAFE_REASON = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_APPROVAL_STATUSES = frozenset({"ACTIVE", "REVOKED"})
_APPROVAL_EFFECTIVE_STATUSES = frozenset({"ACTIVE", "REVOKED", "INVALID"})
_APPROVAL_ADMIN_KEYS = frozenset(
    {
        "schema_version",
        "approval_id",
        "instance_id",
        "capability_id",
        "capability_version",
        "policy_revision",
        "catalog_revision",
        "constraints",
        "status",
        "effective_status",
        "approved_by",
        "approved_at",
        "revoked_by",
        "revoked_at",
        "revoke_reason",
    }
)
_APPROVAL_STATUS_KEYS = frozenset(
    {
        "schema_version",
        "approval_id",
        "instance_id",
        "capability_id",
        "capability_version",
        "status",
        "effective_status",
        "revoked_at",
        "revoke_reason",
    }
)
_PROPOSAL_RESPONSE_REQUIRED = {
    "schema_version",
    "proposal_id",
    "proposal_version",
    "instance_id",
    "capability",
    "action_key",
    "target",
    "delivery",
    "input",
    "input_hash",
    "policy_revision",
    "catalog_revision",
    "required_confirmation_rules",
    "expires_at",
    "status",
}


def _base_url(workspace_id: str) -> str:
    """构造工作区协作领域接口根地址。"""
    base = (plane_config.plane_base_url or "").rstrip("/")
    if not base:
        raise BotError("plane_unavailable", "Plane 集成未配置")
    return f"{base}/api/research/workspaces/{workspace_id}/synlora/bot-collaboration"


def _service_token() -> str:
    """读取服务间调用凭据；缺失时按服务不可用处理。"""
    token = (plane_config.plane_service_token or "").strip()
    if not token:
        raise BotError("plane_unavailable", "Plane 服务凭证未配置")
    return token


def _headers(plane_user_id: str) -> dict[str, str]:
    """构造一次服务间调用请求头；请求头不进入日志或持久化对象。"""
    return {
        "Authorization": f"Bearer {_service_token()}",
        "X-Plane-User-ID": str(plane_user_id),
        "Content-Type": "application/json",
    }


def _json_body(response: httpx.Response) -> dict[str, Any]:
    """安全解析 JSON 对象，不把原始响应体带入错误消息。"""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _command_error(response: httpx.Response) -> BotError:
    """把 Plane 拒绝映射成稳定 BotError，只保留稳定错误码与原因。"""
    body = _json_body(response)
    code = str(body.get("code") or "")
    details = body.get("details")
    reason_value = details.get("reason") if isinstance(details, dict) else None
    raw_reason = str(reason_value or body.get("reason") or "")
    reason = raw_reason if _SAFE_REASON.match(raw_reason) else ""
    if code == "bot_collaboration_notification_directory_denied":
        return BotError("bot_forbidden", "只有启用者或管理员可以读取通知收件人", status_code=403)
    if code in _TERMINAL_PLANE_CODES:
        return BotError(
            code,
            _TERMINAL_PLANE_MESSAGES.get(code, "Plane 拒绝了本次协作操作"),
            details={"reason": reason} if reason else None,
            status_code=response.status_code,
        )
    if response.status_code == 403:
        return BotError(
            "bot_collaboration_capability_denied",
            "当前执行者或 Bot 无权执行该协作操作",
            details={"reason": reason} if reason else None,
            status_code=403,
        )
    if response.status_code == 404:
        return BotError("bot_collaboration_proposal_not_found", "协作对象不存在", status_code=404)
    if response.status_code == 409:
        return BotError("bot_collaboration_target_changed", "目标或策略已经变化", status_code=409)
    if response.status_code in (400, 422):
        return BotError("bot_collaboration_invalid_request", "协作请求不合法", status_code=response.status_code)
    if response.status_code == 503:
        return BotError("bot_collaboration_unavailable", "Plane 协作服务暂不可用", status_code=503)
    return BotError("bot_collaboration_unavailable", "Plane 协作服务不可用", status_code=503)


async def _request(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """带服务凭证和委托用户执行一次协作领域请求。"""
    plane_user_id = await resolve_plane_user_id(db, user, workspace_id)
    try:
        async with httpx.AsyncClient(timeout=PLANE_BOT_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = await client.request(
                method,
                f"{_base_url(workspace_id)}/{path.lstrip('/')}",
                headers=_headers(plane_user_id),
                json=payload,
                params=params,
            )
    except httpx.HTTPError as exc:
        raise BotError("bot_collaboration_unavailable", "Plane 协作服务不可达", status_code=503) from exc
    if response.status_code >= 400:
        raise _command_error(response)
    body = _json_body(response)
    if not body:
        raise BotError("bot_collaboration_unavailable", "Plane 协作服务响应不完整", status_code=503)
    return body


def _require_keys(body: dict[str, Any], keys: set[str], *, error_message: str) -> None:
    """确认响应至少包含约定字段；缺失时失败关闭。"""
    if not keys.issubset(body):
        raise BotError("bot_collaboration_unavailable", error_message, status_code=503)


def _validate_proposal_id(proposal_id: str) -> str:
    """拒绝非 UUID 提案路径，避免由模型输入拼接服务路径。"""
    try:
        return str(UUID(str(proposal_id)))
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_invalid_request", "提案 ID 不合法") from exc


async def fetch_catalog(db: AsyncSession, *, user: User, workspace_id: str) -> dict[str, Any]:
    """读取当前工作区不可变能力目录及目录修订。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="GET",
        path="catalog/",
    )
    _require_keys(
        body,
        {"schema_version", "catalog_revision", "capabilities"},
        error_message="能力目录响应不完整",
    )
    return body


async def fetch_notification_directory(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str,
) -> dict[str, Any]:
    """读取 Plane 当前可选择的 Bot 通知成员、角色与选择器。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="GET",
        path="notification-recipients/",
        params={"instance_id": str(instance_id)},
    )
    return _validate_notification_directory(body, instance_id=str(instance_id))


async def resolve_notification_selection(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """只读解析保存或待保存的通知选择，不冻结投递名单。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="notification-recipients/resolve/",
        payload=payload,
    )
    return _validate_notification_resolution(body, selector=str(payload.get("mode") or "owner"))


def _validate_notification_directory(body: dict[str, Any], *, instance_id: str) -> dict[str, Any]:
    """严格校验 Plane 通知目录，只保留当前 UI 需要的安全字段。"""
    if str(body.get("schema_version") or "") != NOTIFICATION_DIRECTORY_SCHEMA_VERSION:
        raise BotError("bot_collaboration_protocol_unsupported", "通知目录协议版本不受支持", status_code=409)
    if set(body) != {"schema_version", "instance_id", "members", "selectors", "roles", "delivery_recheck"}:
        raise BotError("bot_collaboration_unavailable", "通知目录响应字段不合法", status_code=503)
    if str(body.get("instance_id") or "") != str(instance_id):
        raise BotError("bot_collaboration_unavailable", "通知目录实例不匹配", status_code=503)
    if body.get("delivery_recheck") != "workspace_membership_active":
        raise BotError("bot_collaboration_unavailable", "通知目录资格规则不受支持", status_code=503)
    return {
        "schema_version": NOTIFICATION_DIRECTORY_SCHEMA_VERSION,
        "instance_id": str(instance_id),
        "members": _notification_members(
            body.get("members"),
            field="members",
            limit=MAX_NOTIFICATION_MEMBERS,
        ),
        "selectors": _notification_selectors(body.get("selectors")),
        "roles": _notification_roles(body.get("roles")),
        "delivery_recheck": "workspace_membership_active",
    }


def _validate_notification_resolution(body: dict[str, Any], *, selector: str) -> dict[str, Any]:
    """严格校验 Plane 通知资格解析结果，保留收件人与稳定跳过原因。"""
    if str(body.get("schema_version") or "") != NOTIFICATION_DIRECTORY_SCHEMA_VERSION:
        raise BotError("bot_collaboration_protocol_unsupported", "通知解析协议版本不受支持", status_code=409)
    allowed = {
        "schema_version",
        "selector",
        "status",
        "reason",
        "recipients",
        "skipped",
        "skipped_user_ids",
        "context",
        "resolved_at",
    }
    if set(body) != allowed:
        raise BotError("bot_collaboration_unavailable", "通知解析响应字段不合法", status_code=503)
    if str(body.get("selector") or "") != str(selector):
        raise BotError("bot_collaboration_unavailable", "通知解析选择器不匹配", status_code=503)
    status = str(body.get("status") or "")
    if status not in {"resolved", "needs_context", "no_match"}:
        raise BotError("bot_collaboration_unavailable", "通知解析状态不合法", status_code=503)
    reason = str(body.get("reason") or "")
    if reason and not _SAFE_REASON.match(reason):
        raise BotError("bot_collaboration_unavailable", "通知解析原因不合法", status_code=503)
    recipients = _notification_members(
        body.get("recipients"),
        field="recipients",
        limit=MAX_NOTIFICATION_RESOLUTIONS,
    )
    skipped = _notification_skips(body.get("skipped"))
    skipped_user_ids = _notification_uuid_list(body.get("skipped_user_ids"), field="skipped_user_ids")
    if selector == "users" and skipped_user_ids != [item["user_id"] for item in skipped]:
        raise BotError("bot_collaboration_unavailable", "通知解析跳过成员不一致", status_code=503)
    context = body.get("context")
    if context is not None:
        if not isinstance(context, dict) or set(context) != {
            "item_id",
            "subject_user_id",
            "subject_source",
        }:
            raise BotError("bot_collaboration_unavailable", "通知解析上下文不合法", status_code=503)
        _notification_uuid(context.get("item_id"), field="context.item_id")
        if context.get("subject_user_id") is not None:
            _notification_uuid(context["subject_user_id"], field="context.subject_user_id")
        source = str(context.get("subject_source") or "")
        if source and not _SAFE_REASON.match(source):
            raise BotError("bot_collaboration_unavailable", "通知解析上下文来源不合法", status_code=503)
    _require_aware_time(body.get("resolved_at"), "resolved_at")
    return {
        "schema_version": NOTIFICATION_DIRECTORY_SCHEMA_VERSION,
        "selector": selector,
        "status": status,
        "reason": reason,
        "recipients": recipients,
        "skipped": skipped,
        "skipped_user_ids": skipped_user_ids,
        "context": (
            {
                "item_id": _notification_uuid(context["item_id"], field="context.item_id"),
                "subject_user_id": (
                    _notification_uuid(context["subject_user_id"], field="context.subject_user_id")
                    if context.get("subject_user_id") is not None
                    else None
                ),
                "subject_source": str(context.get("subject_source") or ""),
            }
            if context is not None
            else None
        ),
        "resolved_at": str(body["resolved_at"]),
    }


def _notification_members(value: Any, *, field: str, limit: int) -> list[dict[str, str]]:
    """校验通知成员列表并移除头像等本次界面不消费的字段。"""
    if not isinstance(value, list) or len(value) > limit:
        raise BotError("bot_collaboration_unavailable", f"通知目录 {field} 不合法", status_code=503)
    members: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"user_id", "display_name", "avatar_url"}:
            raise BotError("bot_collaboration_unavailable", f"通知目录 {field} 字段不合法", status_code=503)
        user_id = _notification_uuid(item.get("user_id"), field=f"{field}.user_id")
        display_name = _notification_text(item.get("display_name"), field=f"{field}.display_name")
        avatar_url = item.get("avatar_url")
        if not isinstance(avatar_url, str) or len(avatar_url) > 2048:
            raise BotError("bot_collaboration_unavailable", f"通知目录 {field} 头像字段不合法", status_code=503)
        if user_id in seen:
            raise BotError("bot_collaboration_unavailable", f"通知目录 {field} 含重复成员", status_code=503)
        seen.add(user_id)
        members.append({"user_id": user_id, "display_name": display_name})
    return members


def _notification_selectors(value: Any) -> list[dict[str, Any]]:
    """校验稳定选择器词表，未知协议项失败关闭。"""
    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise BotError("bot_collaboration_unavailable", "通知选择器目录不合法", status_code=503)
    selectors: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"key", "label", "kind", "subject_required"}:
            raise BotError("bot_collaboration_unavailable", "通知选择器字段不合法", status_code=503)
        key = str(item.get("key") or "")
        if not _SAFE_REASON.match(key) or not isinstance(item.get("subject_required"), bool):
            raise BotError("bot_collaboration_unavailable", "通知选择器不合法", status_code=503)
        if item.get("kind") not in {"dynamic", "members"} or key in seen:
            raise BotError("bot_collaboration_unavailable", "通知选择器不合法", status_code=503)
        seen.add(key)
        selectors.append(
            {
                "key": key,
                "label": _notification_text(item.get("label"), field="selector.label"),
                "kind": str(item["kind"]),
                "subject_required": bool(item["subject_required"]),
            }
        )
    return selectors


def _notification_roles(value: Any) -> list[dict[str, Any]]:
    """校验 Plane 提供的通知角色词表。"""
    if not isinstance(value, list) or len(value) > 20:
        raise BotError("bot_collaboration_unavailable", "通知角色目录不合法", status_code=503)
    roles: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"key", "label", "subject_required"}:
            raise BotError("bot_collaboration_unavailable", "通知角色字段不合法", status_code=503)
        key = str(item.get("key") or "")
        if not _SAFE_REASON.match(key) or not isinstance(item.get("subject_required"), bool) or key in seen:
            raise BotError("bot_collaboration_unavailable", "通知角色不合法", status_code=503)
        seen.add(key)
        roles.append(
            {
                "key": key,
                "label": _notification_text(item.get("label"), field="role.label"),
                "subject_required": bool(item["subject_required"]),
            }
        )
    return roles


def _notification_skips(value: Any) -> list[dict[str, str]]:
    """校验被跳过的成员与稳定原因。"""
    if not isinstance(value, list) or len(value) > MAX_NOTIFICATION_RESOLUTIONS:
        raise BotError("bot_collaboration_unavailable", "通知跳过列表不合法", status_code=503)
    skipped: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict) or not {"user_id", "display_name", "reason"} <= set(item) <= {
            "user_id",
            "display_name",
            "reason",
            "role",
        }:
            raise BotError("bot_collaboration_unavailable", "通知跳过项字段不合法", status_code=503)
        reason = str(item.get("reason") or "")
        if not _SAFE_REASON.match(reason):
            raise BotError("bot_collaboration_unavailable", "通知跳过原因不合法", status_code=503)
        entry = {
            "user_id": _notification_uuid(item.get("user_id"), field="skipped.user_id"),
            "display_name": _notification_text(item.get("display_name"), field="skipped.display_name"),
            "reason": reason,
        }
        if item.get("role") is not None:
            role = str(item["role"])
            if not _SAFE_REASON.match(role):
                raise BotError("bot_collaboration_unavailable", "通知跳过角色不合法", status_code=503)
            entry["role"] = role
        skipped.append(entry)
    return skipped


def _notification_uuid_list(value: Any, *, field: str) -> list[str]:
    """校验 UUID 列表并保持顺序。"""
    if not isinstance(value, list) or len(value) > MAX_NOTIFICATION_RESOLUTIONS:
        raise BotError("bot_collaboration_unavailable", f"{field} 不合法", status_code=503)
    normalized = [_notification_uuid(item, field=field) for item in value]
    if len(normalized) != len(set(normalized)):
        raise BotError("bot_collaboration_unavailable", f"{field} 含重复成员", status_code=503)
    return normalized


def _notification_uuid(value: Any, *, field: str) -> str:
    """要求通知协议标识为规范 UUID，避免把任意文本交给界面。"""
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_unavailable", f"{field} 不合法", status_code=503) from exc


def _notification_text(value: Any, *, field: str) -> str:
    """限制展示名长度并拒绝空字符串。"""
    text = str(value or "").strip()
    if not text or len(text) > 200:
        raise BotError("bot_collaboration_unavailable", f"{field} 不合法", status_code=503)
    return text


def _require_aware_time(value: Any, field: str) -> None:
    """要求协议时间带时区，避免把本地时间误当 UTC。"""
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError as exc:
        raise BotError("bot_collaboration_unavailable", f"{field} 不合法", status_code=503) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BotError("bot_collaboration_unavailable", f"{field} 缺少时区", status_code=503)


async def resolve_scope(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """解析当前用户真实科研关系范围。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="scopes/resolve/",
        payload=payload,
    )
    _require_keys(
        body,
        {"provider", "relation_modes", "objects", "truncated", "policy_revision"},
        error_message="范围解析响应不完整",
    )
    return body


async def resolve_target(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """解析或询问唯一领域目标。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="targets/resolve/",
        payload=payload,
    )
    _require_keys(body, {"status", "policy_revision"}, error_message="目标解析响应不完整")
    return body


async def resolve_delivery(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """解析显式领域对象或项目文件交付位置。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="deliveries/resolve/",
        payload=payload,
    )
    _require_keys(body, {"status", "policy_revision"}, error_message="交付解析响应不完整")
    return body


async def authorize_capabilities(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """请求 Plane 按实时权限计算精确有效能力。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="authorize/",
        payload=payload,
    )
    _require_keys(
        body,
        {"catalog_revision", "policy_revision", "effective_capabilities", "denied", "authorization_ref"},
        error_message="能力授权响应不完整",
    )
    return body


async def resolve_incremental(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """按检查点拉取 Plane 领域事件快照并校验稳定摘要。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="incremental/resolve/",
        payload=payload,
    )
    allowed = {
        "schema_version",
        "resolver_version",
        "provider",
        "instance_id",
        "scope_revision",
        "subscriptions_count",
        "events",
        "next_cursor",
        "truncated",
        "resolved_at",
    }
    required = allowed - {"subscriptions_count"}
    if set(body) - allowed:
        raise BotError("bot_collaboration_unavailable", "增量解析响应含未知字段", status_code=503)
    _require_keys(body, required, error_message="增量解析响应不完整")
    if body.get("schema_version") != "plane-bot-incremental-resolution.v1":
        raise BotError("bot_collaboration_protocol_unsupported", "增量解析协议版本不受支持", status_code=409)
    if str(body.get("instance_id") or "") != str(payload.get("instance_id") or ""):
        raise BotError("bot_collaboration_unavailable", "增量解析响应实例不匹配", status_code=503)
    events = body.get("events")
    if not isinstance(events, list) or len(events) > 50:
        raise BotError("bot_collaboration_unavailable", "增量事件快照不合法", status_code=503)
    event_keys = {
        "trigger_id",
        "event_key",
        "dedup_key",
        "occurred_at",
        "target",
        "actor_user_id",
        "payload",
        "snapshot_digest",
        "cursor",
    }
    for event in events:
        if not isinstance(event, dict) or set(event) != event_keys:
            raise BotError("bot_collaboration_unavailable", "增量事件快照字段不完整", status_code=503)
        if str(event.get("event_key") or "") not in BOT_EVENT_KEYS:
            raise BotError("bot_collaboration_unavailable", "增量事件键不受支持", status_code=503)
        target = event.get("target")
        if (
            not isinstance(target, dict)
            or set(target) != {"type", "id"}
            or not str(target.get("type") or "")
            or not str(target.get("id") or "")
        ):
            raise BotError("bot_collaboration_unavailable", "增量事件目标不合法", status_code=503)
        try:
            occurred_at = datetime.fromisoformat(str(event.get("occurred_at") or "").replace("Z", "+00:00"))
        except ValueError as exc:
            raise BotError("bot_collaboration_unavailable", "增量事件时间不合法", status_code=503) from exc
        if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise BotError("bot_collaboration_unavailable", "增量事件时间缺少时区", status_code=503)
        snapshot = {key: event[key] for key in event if key not in {"snapshot_digest", "cursor"}}
        if collaboration_digest(snapshot) != str(event.get("snapshot_digest") or ""):
            raise BotError("bot_collaboration_unavailable", "增量事件摘要不匹配", status_code=503)
    if not isinstance(body.get("truncated"), bool):
        raise BotError("bot_collaboration_unavailable", "增量解析截断标记不合法", status_code=503)
    if body.get("next_cursor") is not None and (
        not isinstance(body.get("next_cursor"), str) or len(body["next_cursor"]) > 2048
    ):
        raise BotError("bot_collaboration_unavailable", "增量解析游标不合法", status_code=503)
    return body


async def create_proposal(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """调用 Plane 创建一项不可变领域提案。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="proposals/",
        payload=payload,
    )
    _require_keys(
        body,
        _PROPOSAL_RESPONSE_REQUIRED,
        error_message="提案创建响应不完整",
    )
    return body


async def get_proposal(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    proposal_id: str,
) -> dict[str, Any]:
    """读取 Plane 提案当前版本与执行状态。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="GET",
        path=f"proposals/{_validate_proposal_id(proposal_id)}/",
    )
    _require_keys(body, _PROPOSAL_RESPONSE_REQUIRED, error_message="提案查询响应不完整")
    return body


async def execute_proposal(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    proposal_id: str,
) -> dict[str, Any]:
    """调用 Plane 幂等执行已接受的精确提案。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path=f"proposals/{_validate_proposal_id(proposal_id)}/execute/",
        payload={},
    )
    _require_keys(body, _PROPOSAL_RESPONSE_REQUIRED, error_message="提案执行响应不完整")
    return body


async def list_unattended_approvals(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str,
) -> dict[str, Any]:
    """读取实例的无人值守写入批准；平台管理员拿到完整记录，启用者只拿到状态。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="GET",
        path="unattended-approvals/",
        params={"instance_id": str(instance_id)},
    )
    return _validate_approval_list(body, instance_id=str(instance_id))


async def create_unattended_approval(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """由平台管理员创建绑定确切能力版本与约束的无人值守写入批准。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path="unattended-approvals/",
        payload=payload,
    )
    return _validate_approval(body, instance_id=str(payload.get("instance_id") or ""))


async def revoke_unattended_approval(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    approval_id: str,
    reason: str,
) -> dict[str, Any]:
    """由平台管理员立即撤销一项无人值守写入批准。"""
    body = await _request(
        db,
        user=user,
        workspace_id=workspace_id,
        method="POST",
        path=f"unattended-approvals/{_require_uuid_text(approval_id, 'approval_id')}/revoke/",
        payload={"reason": str(reason)},
    )
    return _validate_approval(body, instance_id=None)


def _validate_approval_list(body: dict[str, Any], *, instance_id: str) -> dict[str, Any]:
    """校验批准目录响应；协议、字段集合或实例不一致时失败关闭。"""
    if str(body.get("schema_version") or "") != APPROVAL_SCHEMA_VERSION:
        raise BotError("bot_collaboration_protocol_unsupported", "无人值守批准协议版本不受支持", status_code=409)
    if set(body) != {"schema_version", "can_manage", "approvals"}:
        raise BotError("bot_collaboration_unavailable", "无人值守批准目录响应不合法", status_code=503)
    if not isinstance(body.get("can_manage"), bool):
        raise BotError("bot_collaboration_unavailable", "无人值守批准管理标记不合法", status_code=503)
    approvals = body.get("approvals")
    if not isinstance(approvals, list) or len(approvals) > 200:
        raise BotError("bot_collaboration_unavailable", "无人值守批准目录不合法", status_code=503)
    return {
        **body,
        "approvals": [_validate_approval(item, instance_id=instance_id) for item in approvals],
    }


def _validate_approval(item: Any, *, instance_id: str | None) -> dict[str, Any]:
    """校验一条批准记录；未知字段、非法标识或状态直接失败关闭，撤销相关字段允许为空。"""
    if not isinstance(item, dict):
        raise BotError("bot_collaboration_unavailable", "无人值守批准记录不合法", status_code=503)
    keys = set(item)
    if not _APPROVAL_STATUS_KEYS <= keys <= _APPROVAL_ADMIN_KEYS:
        raise BotError("bot_collaboration_unavailable", "无人值守批准记录字段不合法", status_code=503)
    if str(item.get("schema_version") or "") != APPROVAL_SCHEMA_VERSION:
        raise BotError("bot_collaboration_protocol_unsupported", "无人值守批准协议版本不受支持", status_code=409)
    _require_uuid_text(item.get("approval_id"), "approval_id")
    record_instance_id = _require_uuid_text(item.get("instance_id"), "instance_id")
    if instance_id is not None and record_instance_id != _require_uuid_text(instance_id, "instance_id"):
        raise BotError("bot_collaboration_unavailable", "无人值守批准实例不匹配", status_code=503)
    capability_id = str(item.get("capability_id") or "")
    capability_version = str(item.get("capability_version") or "")
    if not capability_id or len(capability_id) > 128 or not capability_version or len(capability_version) > 32:
        raise BotError("bot_collaboration_unavailable", "无人值守批准能力版本不合法", status_code=503)
    if (
        str(item.get("status") or "") not in _APPROVAL_STATUSES
        or str(item.get("effective_status") or "") not in _APPROVAL_EFFECTIVE_STATUSES
    ):
        raise BotError("bot_collaboration_unavailable", "无人值守批准状态不合法", status_code=503)
    for field in ("policy_revision", "catalog_revision"):
        if field in item and not 1 <= len(str(item[field] or "")) <= 128:
            raise BotError("bot_collaboration_unavailable", "无人值守批准修订不合法", status_code=503)
    if "constraints" in item and not isinstance(item["constraints"], dict):
        raise BotError("bot_collaboration_unavailable", "无人值守批准约束不合法", status_code=503)
    for field in ("approved_by", "revoked_by"):
        if item.get(field) is not None:
            _require_uuid_text(item[field], field)
    if "approved_at" in item:
        _require_optional_aware_time(item["approved_at"], "approved_at", allow_none=False)
    if "revoked_at" in item:
        _require_optional_aware_time(item["revoked_at"], "revoked_at", allow_none=True)
    if item.get("revoke_reason") is not None and not isinstance(item["revoke_reason"], str):
        raise BotError("bot_collaboration_unavailable", "无人值守批准撤销原因不合法", status_code=503)
    return item


def _require_uuid_text(value: Any, field: str) -> str:
    """要求标识是 UUID 文本，避免由请求内容拼接服务路径或跨实例匹配。"""
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_unavailable", f"无人值守批准 {field} 不合法", status_code=503) from exc


def _require_optional_aware_time(value: Any, field: str, *, allow_none: bool) -> None:
    """要求时间字段是带时区的 ISO 文本；``allow_none`` 决定是否接受空值。"""
    if value is None:
        if allow_none:
            return
        raise BotError("bot_collaboration_unavailable", f"无人值守批准 {field} 缺失", status_code=503)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise BotError("bot_collaboration_unavailable", f"无人值守批准 {field} 不合法", status_code=503) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BotError("bot_collaboration_unavailable", f"无人值守批准 {field} 缺少时区", status_code=503)
