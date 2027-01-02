"""常驻 Bot 通知设置投影：Plane 目录、当前收件人与资格跳过原因。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.bot_manifest import BotDeclarationError, parse_notification_config
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_collaboration_client, bot_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotInstance, User

NOTIFICATION_PROJECTION_SCHEMA_VERSION = "synlora-bot-notification-settings.v1"
_STATUS_REASONS = {
    "resolved": "当前可投递",
    "needs_context": "角色收件人会在具体事项上解析",
    "no_match": "当前没有仍具备资格的收件人",
}
_STATUS_REASON_CODES = {
    "roles_required": "请先选择角色",
    "subject_required": "角色收件人需要在具体事项上解析",
    "subject_unresolved": "当前事项无法确定负责人",
    "no_current_recipients": "没有仍具备资格的收件人",
}
_SKIP_REASONS = {
    "bot_user": "Bot 账号不能接收通知",
    "subject_excluded": "不会通知当前事项的负责人本人",
    "user_inactive": "账号已停用",
    "user_not_found": "成员不存在",
    "workspace_membership_inactive": "已不是当前工作区成员",
}
_UNAVAILABLE_REASONS = {
    "notification_binding_missing": "实例尚未在当前 Plane 工作区形成有效绑定。",
    "notification_directory_unavailable": "通知目录暂时无法读取。",
    "notification_protocol_unsupported": "通知目录协议版本不受支持。",
    "plane_binding_required": "通知选择器需要实例先接入 Plane 工作区。",
}


async def get_instance_notification_settings(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
) -> dict[str, Any]:
    """读取管理者可见的实例通知目录、当前收件人与资格跳过原因。"""
    bot_service.require_enabled()
    instance = await bot_service.get_instance(
        db,
        user=user,
        instance_id=instance_id,
        for_manage=True,
    )
    return await _notification_projection(db, user=user, instance=instance)


async def get_item_notification_settings(
    db: AsyncSession,
    *,
    user: User,
    item_id: str,
) -> dict[str, Any]:
    """以事项为上下文投影当前收件人；只有启用者或管理员可读跳过记录。"""
    bot_service.require_enabled()
    repository = BotRepository(db)
    item = await repository.get_item(str(item_id))
    if item is None:
        raise BotError("bot_item_not_found", "事项不存在或不可见")
    instance = await repository.get_instance(str(item.instance_id))
    if instance is None:
        raise BotError("bot_item_not_found", "事项不存在或不可见")
    # 先按管理资格加载实例：工作区启用者与实时管理员不一定在 ask_scope 内。
    instance = await bot_service.get_instance(
        db,
        user=user,
        instance_id=str(instance.id),
        for_manage=True,
    )
    return await _notification_projection(
        db,
        user=user,
        instance=instance,
        item_id=str(item.id),
    )


async def resolve_instance_notification_selection(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """只读预览一个待保存的通知选择；不写入实例或冻结名单。"""
    bot_service.require_enabled()
    instance = await bot_service.get_instance(
        db,
        user=user,
        instance_id=instance_id,
        for_manage=True,
    )
    workspace_id = str(instance.plane_workspace_id or "")
    if not workspace_id:
        raise BotError("bot_plane_binding_required", "通知选择器需要实例先接入 Plane 工作区")
    section, selection = _validated_preview(payload)
    result = await bot_collaboration_client.resolve_notification_selection(
        db,
        user=user,
        workspace_id=workspace_id,
        payload=_resolution_payload(
            instance_id=str(instance.id),
            section=section,
            selection=selection,
        ),
    )
    return {
        "section": section,
        "resolution": _resolution_view(result),
        "directory_delivery_recheck": "workspace_membership_active",
    }


async def _notification_projection(
    db: AsyncSession,
    *,
    user: User,
    instance: BotInstance,
    item_id: str | None = None,
) -> dict[str, Any]:
    """组装通知设置投影；Plane 暂时不可达时保留稳定不可用原因。"""
    workspace_id = str(instance.plane_workspace_id or "")
    if not workspace_id:
        return _unavailable_projection(
            instance,
            item_id=item_id,
            code="plane_binding_required",
        )
    try:
        directory = await bot_collaboration_client.fetch_notification_directory(
            db,
            user=user,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
        )
    except BotError as exc:
        if exc.code == "bot_forbidden":
            raise
        if exc.code == "bot_collaboration_instance_not_bound":
            return _unavailable_projection(
                instance,
                item_id=item_id,
                code="notification_binding_missing",
            )
        if exc.code in {
            "bot_collaboration_unavailable",
            "bot_collaboration_protocol_unsupported",
            "plane_unavailable",
        }:
            code = (
                "notification_protocol_unsupported"
                if exc.code == "bot_collaboration_protocol_unsupported"
                else "notification_directory_unavailable"
            )
            return _unavailable_projection(instance, item_id=item_id, code=code)
        raise
    recipients, escalation = _current_sections(instance)
    current = {
        "recipients": await _resolve_saved_section(
            db,
            user=user,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
            section="recipients",
            selection=recipients,
            item_id=item_id,
        ),
        "escalation": await _resolve_saved_section(
            db,
            user=user,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
            section="escalation",
            selection=escalation,
            item_id=item_id,
        ),
    }
    return {
        "schema_version": NOTIFICATION_PROJECTION_SCHEMA_VERSION,
        "instance_id": str(instance.id),
        **({"item_id": item_id} if item_id else {}),
        "available": True,
        "reason_code": "",
        "reason": "",
        "delivery_recheck": directory["delivery_recheck"],
        "directory": {
            "members": directory["members"],
            "selectors": directory["selectors"],
            "roles": directory["roles"],
        },
        "current": current,
    }


async def _resolve_saved_section(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str,
    section: str,
    selection: dict[str, Any],
    item_id: str | None,
) -> dict[str, Any]:
    """解析一个已保存节；单个解析失败不伪装成空收件人列表。"""
    try:
        result = await bot_collaboration_client.resolve_notification_selection(
            db,
            user=user,
            workspace_id=workspace_id,
            payload=_resolution_payload(
                instance_id=instance_id,
                section=section,
                selection=selection,
                item_id=item_id,
            ),
        )
    except BotError as exc:
        if exc.code == "bot_forbidden":
            raise
        return _unavailable_resolution(
            code="notification_resolution_unavailable",
            reason="当前收件人资格暂时无法解析。",
            enabled=bool(selection.get("enabled", True)),
        )
    return _resolution_view(
        result,
        enabled=bool(selection.get("enabled", True)),
    )


def _current_sections(instance: BotInstance) -> tuple[dict[str, Any], dict[str, Any]]:
    """返回生效通知配置中的收件人与升级节，缺失字段使用清单默认口径。"""
    config = bot_service.effective_notification_config(instance)
    raw_recipients = config.get("recipients") if isinstance(config.get("recipients"), dict) else {}
    raw_escalation = config.get("escalation") if isinstance(config.get("escalation"), dict) else {}
    recipients = {
        "mode": str(raw_recipients.get("mode") or "owner"),
        "roles": [str(item) for item in raw_recipients.get("roles") or []],
        "user_ids": [str(item) for item in raw_recipients.get("user_ids") or []],
        "include_owner": bool(raw_recipients.get("include_owner", True)),
    }
    escalation = {
        "enabled": bool(raw_escalation.get("enabled", True)),
        "after_hours": int(raw_escalation.get("after_hours", 24)),
        "mode": str(raw_escalation.get("mode") or "owner"),
        "roles": [str(item) for item in raw_escalation.get("roles") or []],
    }
    return recipients, escalation


def _validated_preview(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """校验预览请求，只接受两个通知节与冻结实例契约允许的字段。"""
    if not isinstance(payload, dict) or set(payload) != {"section", "selection"}:
        raise BotError("bot_invalid_request", "通知预览请求不合法")
    section = str(payload.get("section") or "")
    if section not in {"recipients", "escalation"}:
        raise BotError("bot_invalid_request", "通知预览节不合法")
    selection = payload.get("selection")
    if not isinstance(selection, dict):
        raise BotError("bot_invalid_request", "通知选择不合法")
    allowed = {"mode", "roles", "user_ids", "include_owner"} if section == "recipients" else {"mode", "roles"}
    if set(selection) - allowed:
        raise BotError("bot_invalid_request", "通知选择含未知字段")
    try:
        normalized = parse_notification_config({section: selection}).get(section) or {}
    except BotDeclarationError as exc:
        raise BotError("bot_invalid_request", f"通知选择不合法：{exc}") from exc
    return section, normalized


def _resolution_payload(
    *,
    instance_id: str,
    section: str,
    selection: dict[str, Any],
    item_id: str | None = None,
) -> dict[str, Any]:
    """构造 Plane 只读解析请求；不发送未使用字段与内部配置。"""
    mode = str(selection.get("mode") or "owner")
    payload: dict[str, Any] = {"instance_id": instance_id, "mode": mode}
    if mode == "roles":
        payload["roles"] = [str(item) for item in selection.get("roles") or []]
    if mode == "users" and section == "recipients":
        payload["user_ids"] = [str(item) for item in selection.get("user_ids") or []]
    if item_id:
        payload["item_id"] = str(item_id)
    return payload


def _resolution_view(
    result: dict[str, Any],
    *,
    enabled: bool = True,
) -> dict[str, Any]:
    """把 Plane 解析结果转为带稳定中文原因的投影。"""
    status = str(result.get("status") or "no_match")
    reason_code = str(result.get("reason") or "")
    skipped = [
        {
            "user_id": item["user_id"],
            "display_name": item["display_name"],
            "reason_code": item["reason"],
            "reason": _SKIP_REASONS.get(item["reason"], "该成员当前不具备收件资格"),
            **({"role": item["role"]} if item.get("role") else {}),
        }
        for item in result.get("skipped") or []
    ]
    return {
        "available": True,
        "enabled": bool(enabled),
        "selector": result.get("selector") or "",
        "status": status,
        "reason_code": reason_code,
        "reason": _STATUS_REASON_CODES.get(reason_code, _STATUS_REASONS.get(status, "当前无法解析收件人")),
        "recipients": result.get("recipients") or [],
        "skipped": skipped,
        "context": result.get("context"),
        "resolved_at": result.get("resolved_at"),
    }


def _unavailable_resolution(
    *,
    code: str,
    reason: str,
    enabled: bool,
) -> dict[str, Any]:
    """构造单节解析不可用结果，保留稳定原因而非空名单。"""
    return {
        "available": False,
        "enabled": bool(enabled),
        "selector": "",
        "status": "unavailable",
        "reason_code": code,
        "reason": reason,
        "recipients": [],
        "skipped": [],
        "context": None,
        "resolved_at": None,
    }


def _unavailable_projection(
    instance: BotInstance,
    *,
    item_id: str | None,
    code: str,
) -> dict[str, Any]:
    """目录不可用时保留管理入口与稳定原因，不返回空目录冒充成功。"""
    _recipients, escalation = _current_sections(instance)
    reason = _UNAVAILABLE_REASONS.get(code, "通知目录暂时无法读取。")
    return {
        "schema_version": NOTIFICATION_PROJECTION_SCHEMA_VERSION,
        "instance_id": str(instance.id),
        **({"item_id": item_id} if item_id else {}),
        "available": False,
        "reason_code": code,
        "reason": reason,
        "delivery_recheck": "",
        "directory": {"members": [], "selectors": [], "roles": []},
        "current": {
            "recipients": _unavailable_resolution(
                code=code,
                reason=reason,
                enabled=True,
            ),
            "escalation": _unavailable_resolution(
                code=code,
                reason=reason,
                enabled=bool(escalation.get("enabled", True)),
            ),
        },
    }


__all__ = [
    "get_instance_notification_settings",
    "get_item_notification_settings",
    "resolve_instance_notification_selection",
]
