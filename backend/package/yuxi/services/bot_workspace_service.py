"""工作区 Bot 配置编排：Plane 绑定为授权权威，Synlora 负责实例与操作追踪。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_service, plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotInstance, BotWorkspaceOperation, User
from yuxi.utils.datetime_utils import utc_now_naive
from yuxi.utils.logging_config import logger

_COMPLETED_OPERATION_PHASES = ("completed", "conflict")


def _require_request_id(value: Any) -> str:
    """校验并返回稳定的跨服务操作编号。"""
    request_id = str(value or "").strip()
    if not 8 <= len(request_id) <= 64:
        raise BotError("bot_invalid_request", "request_id 必须是 8 到 64 个字符")
    return request_id


def _require_expected_revision(value: Any) -> int:
    """校验调用方提交的期望绑定版本。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BotError("bot_invalid_request", "expected_revision 必须是非负整数")
    return value


def _request_hash(
    *,
    action: str,
    workspace_id: str,
    payload: dict[str, Any],
) -> str:
    """计算操作业务意图摘要，幂等重试必须保持同一摘要。"""
    canonical = {
        "action": action,
        "workspace_id": str(workspace_id),
        "expected_revision": payload.get("expected_revision"),
    }
    if action == "publish":
        canonical["bot_slug"] = str(payload.get("bot_slug") or "")
        if "notification" in payload:
            canonical["notification"] = payload.get("notification")
    if action in ("publish", "set_scope"):
        canonical["ask_scope"] = str(payload.get("ask_scope") or "")
        canonical["ask_user_ids"] = payload.get("ask_user_ids") or []
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _binding_map(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """按实例标识索引 Plane 管理视图中的实时绑定。"""
    return {
        str(item.get("instance_id") or ""): item
        for item in view.get("bindings") or []
        if isinstance(item, dict) and item.get("instance_id")
    }


def _validate_scope(
    view: dict[str, Any],
    ask_scope: Any,
    raw_user_ids: Any,
) -> tuple[str, list[str]]:
    """按 Plane 返回的有效成员校验提问范围。"""
    scope = str(ask_scope or "members").strip()
    if scope not in ("members", "users"):
        raise BotError("bot_invalid_request", "ask_scope 只能是 members 或 users")
    if scope == "members":
        return "members", []
    if not isinstance(raw_user_ids, list):
        raise BotError("bot_invalid_request", "ask_user_ids 必须是数组")
    user_ids = list(dict.fromkeys(str(item).strip() for item in raw_user_ids if str(item or "").strip()))
    if not user_ids:
        raise BotError("bot_invalid_request", "指定成员模式至少选择一位成员")
    allowed = {str(item.get("id") or "") for item in view.get("members") or [] if isinstance(item, dict)}
    if any(item not in allowed for item in user_ids):
        raise BotError("bot_invalid_request", "指定成员必须是当前工作区的有效成员")
    return "users", user_ids


def _operation_request(operation: BotWorkspaceOperation) -> dict[str, Any]:
    """读取未完成操作保存的原始业务意图。"""
    if not isinstance(operation.result, dict):
        return {}
    request = operation.result.get("request")
    return request if isinstance(request, dict) else {}


async def _owner_plane_user_id(
    db: AsyncSession,
    *,
    instance: BotInstance,
    workspace_id: str,
    binding: dict[str, Any] | None,
) -> str:
    """解析实例所有者在 Plane 的用户标识，保留跨管理员接续的绑定归属。"""
    if isinstance(binding, dict) and binding.get("owner_id"):
        return str(binding["owner_id"])
    owner = await db.scalar(select(User).where(User.uid == str(instance.owner_uid), User.is_deleted == 0))
    if owner is None:
        raise BotError("bot_instance_invalid", "实例所有者不存在或已停用")
    try:
        return await plane_bot_client.resolve_plane_user_id(
            db,
            user=owner,
            workspace_id=workspace_id,
        )
    except BotError as exc:
        if exc.code in {"plane_authorize_denied", "plane_account_not_linked"}:
            raise BotError(
                "plane_account_not_linked",
                "实例所有者尚未关联该 Plane 工作区，无法上架",
            ) from exc
        raise


def _operation_snapshot(operation: BotWorkspaceOperation | None) -> dict[str, Any] | None:
    """把操作账本投影为前端可恢复的操作摘要。"""
    if operation is None:
        return None
    snapshot = {
        "request_id": operation.request_id,
        "action": operation.action,
        "phase": operation.phase,
        "expected_revision": operation.expected_revision,
        "plane_revision": operation.plane_revision,
        "last_error": operation.last_error,
        "updated_at": operation.updated_at.isoformat() if operation.updated_at else None,
    }
    if operation.phase not in _COMPLETED_OPERATION_PHASES and isinstance(operation.result, dict):
        request = operation.result.get("request")
        if isinstance(request, dict):
            snapshot["request"] = request
    return snapshot


def _latest_incomplete_operations(
    operations: list[BotWorkspaceOperation],
) -> dict[str, BotWorkspaceOperation]:
    """按实例保留最新一条未完成操作。"""
    latest: dict[str, BotWorkspaceOperation] = {}
    for operation in operations:
        if not operation.instance_id or operation.phase in _COMPLETED_OPERATION_PHASES:
            continue
        latest.setdefault(str(operation.instance_id), operation)
    return latest


def _effective_status(
    *,
    binding: dict[str, Any] | None,
    instance: BotInstance | None,
    feature_enabled: bool,
    operation: BotWorkspaceOperation | None,
) -> str:
    """把 Plane 绑定、Synlora 实例与操作阶段归并为有效可用状态。"""
    if operation is not None and operation.action == "unpublish" and operation.phase not in _COMPLETED_OPERATION_PHASES:
        if operation.phase in ("plane_blocked", "synlora_paused"):
            return "unpublish_incomplete"
        return "unpublish_pending"
    if binding is None:
        return "binding_missing"
    if instance is None:
        return "instance_missing"
    binding_status = str(binding.get("status") or "")
    if binding_status == "REVOKED":
        return "revoked"
    if binding_status == "REVOKING":
        return "revoking"
    if binding_status == "PENDING":
        if instance.status == "ACTIVE":
            return "awaiting_activation"
        if instance.status == "PENDING_BINDING":
            return "publishing"
        return "binding_pending"
    if binding_status == "PAUSED":
        if instance.status == "PAUSED":
            return "paused"
        if instance.status == "ACTIVE":
            return "pause_incomplete"
        return "binding_paused"
    if binding_status == "ACTIVE":
        if not feature_enabled:
            return "workspace_disabled"
        if instance.status == "ACTIVE":
            return "active"
        if instance.status == "PENDING_BINDING":
            return "activating"
        if instance.status == "PAUSED":
            return "synlora_paused"
        return "unavailable"
    return "unknown"


def _allowed_actions(
    *,
    binding: dict[str, Any] | None,
    instance: BotInstance | None,
    feature_enabled: bool,
    operation: BotWorkspaceOperation | None,
) -> list[str]:
    """按当前状态计算唯一的可继续动作集合。"""
    if operation is not None and operation.phase not in _COMPLETED_OPERATION_PHASES:
        if operation.action in {"publish", "set_scope", "pause", "resume", "unpublish"}:
            return [operation.action]
    if binding is None:
        if instance is not None and feature_enabled:
            return ["publish"]
        return []
    binding_status = str(binding.get("status") or "")
    if binding_status == "REVOKED":
        return ["publish"] if instance is not None and feature_enabled else []
    if binding_status in ("REVOKING",):
        return ["unpublish"]
    if binding_status == "PENDING":
        return ["publish"] if feature_enabled else ["unpublish"]
    if instance is None:
        return ["unpublish"]
    if binding_status == "ACTIVE":
        if not feature_enabled:
            return ["set_scope", "pause", "unpublish"]
        if instance.status == "PAUSED":
            return ["set_scope", "resume", "unpublish"]
        if instance.status == "ACTIVE":
            return ["set_scope", "pause", "unpublish"]
        return ["publish", "unpublish"] if feature_enabled else ["unpublish"]
    if binding_status == "PAUSED":
        if instance.status == "ACTIVE":
            return ["set_scope", "pause", "unpublish"]
        return ["set_scope", *(["resume"] if feature_enabled else []), "unpublish"]
    return ["unpublish"]


async def _serialize_instance(
    db: AsyncSession,
    *,
    instance: BotInstance,
    counts: dict[str, int] | None = None,
    can_manage: bool = True,
) -> dict[str, Any]:
    """把本地实例序列化为管理视图中的 Bot 项。"""
    metadata = await bot_service.bot_metadata_for_instances(db, [instance])
    bot, state = metadata[str(instance.id)]
    return bot_service.serialize_instance(
        instance,
        counts=counts,
        can_manage=can_manage,
        bot=bot,
        automation_state=state,
    )


def _serialize_binding_only(binding: dict[str, Any], *, can_manage: bool) -> dict[str, Any]:
    """序列化只有 Plane 绑定、而本地实例缺失的工作区 Bot。"""
    return {
        "instance_id": str(binding.get("instance_id") or ""),
        "bot_slug": str(binding.get("bot_slug") or ""),
        "visibility": "workspace",
        "status": "MISSING",
        "display": {"name": str(binding.get("bot_slug") or "Bot")},
        "can_manage": can_manage,
        "binding": binding,
    }


def _result_payload(
    *,
    workspace_id: str,
    instance: BotInstance | None,
    binding: dict[str, Any] | None,
    operation: BotWorkspaceOperation | None,
    feature_enabled: bool,
    instance_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造管理命令的统一响应。"""
    status = _effective_status(
        binding=binding,
        instance=instance,
        feature_enabled=feature_enabled,
        operation=operation,
    )
    return {
        "workspace_id": str(workspace_id),
        "instance": instance_payload,
        "binding": binding,
        "operation": _operation_snapshot(operation),
        "effective_status": status,
        "effective": bool(status == "active"),
        "allowed_actions": _allowed_actions(
            binding=binding,
            instance=instance,
            feature_enabled=feature_enabled,
            operation=operation,
        ),
    }


async def list_manageable_workspaces(db: AsyncSession, *, user: User) -> dict[str, Any]:
    """列出当前账号在 Synlora 已关联身份下可管理的 Plane 工作区。"""
    bot_service.require_enabled()
    workspaces = await plane_bot_client.list_manageable_workspaces(db, user=user)
    return {"workspaces": workspaces}


async def get_workspace_management(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str | None = None,
) -> dict[str, Any]:
    """合并 Plane 权威绑定与 Synlora 实例，返回一个工作区的管理视图。"""
    bot_service.require_enabled()
    if instance_id:
        view = await plane_bot_client.workspace_management(
            db,
            user=user,
            workspace_id=workspace_id,
            instance_id=instance_id,
        )
    else:
        view = await plane_bot_client.workspace_management(
            db,
            user=user,
            workspace_id=workspace_id,
        )
    repo = BotRepository(db)
    workspace = dict(view["workspace"])
    feature_enabled = bool(workspace.get("feature_enabled"))
    can_manage = bool(view.get("can_manage"))
    local = [
        item for item in await repo.list_instances_for_workspace(str(workspace_id)) if item.visibility == "workspace"
    ]
    if instance_id:
        local = [item for item in local if str(item.id) == str(instance_id)]
    local_by_id = {str(item.id): item for item in local}
    bindings = _binding_map(view)
    if instance_id:
        bindings = {key: value for key, value in bindings.items() if key == str(instance_id)}
    operations = await repo.list_workspace_operations(workspace_id=str(workspace_id), incomplete_only=True)
    operations_by_instance = _latest_incomplete_operations(operations)
    instance_ids = list(dict.fromkeys([*bindings.keys(), *local_by_id.keys()]))
    if instance_id:
        instance_ids = [value for value in instance_ids if value == str(instance_id)]
    counts = await repo.counts_for_instances(instance_ids)

    bots: list[dict[str, Any]] = []
    for instance_id in instance_ids:
        instance = local_by_id.get(instance_id)
        binding = bindings.get(instance_id)
        operation = operations_by_instance.get(instance_id)
        if instance is not None:
            payload = await _serialize_instance(
                db,
                instance=instance,
                counts=counts.get(str(instance.id)),
                can_manage=can_manage,
            )
        elif binding is not None:
            payload = _serialize_binding_only(binding, can_manage=can_manage)
        else:
            continue
        effective_status = _effective_status(
            binding=binding,
            instance=instance,
            feature_enabled=feature_enabled,
            operation=operation,
        )
        payload = {
            **payload,
            "binding": binding,
            "operation": _operation_snapshot(operation),
            "effective_status": effective_status,
            "effective": bool(effective_status == "active"),
            "allowed_actions": (
                _allowed_actions(
                    binding=binding,
                    instance=instance,
                    feature_enabled=feature_enabled,
                    operation=operation,
                )
                if can_manage
                else []
            ),
        }
        bots.append(payload)

    bots.sort(
        key=lambda item: (
            str(item.get("updated_at") or ""),
            str((item.get("binding") or {}).get("updated_at") or ""),
        ),
        reverse=True,
    )
    return {
        "workspace": workspace,
        "can_manage": can_manage,
        "members": view.get("members") or [] if can_manage else [],
        "bots": bots,
    }


async def _load_operation(
    db: AsyncSession,
    *,
    request_id: str,
    action: str,
    workspace_id: str,
    instance_id: str,
    request_hash: str,
) -> BotWorkspaceOperation | None:
    """按操作编号加载账本并拒绝不同业务意图复用。"""
    repo = BotRepository(db)
    existing = await repo.get_workspace_operation(request_id)
    if existing is None:
        return None
    if (
        existing.action != action
        or str(existing.workspace_id) != str(workspace_id)
        or (instance_id and existing.instance_id and str(existing.instance_id) != str(instance_id))
        or existing.request_hash != request_hash
    ):
        raise BotError("bot_request_conflict", "request_id 已被其他操作或载荷使用")
    return existing


async def _create_operation(
    db: AsyncSession,
    *,
    request_id: str,
    workspace_id: str,
    instance_id: str | None,
    action: str,
    actor_uid: str,
    expected_revision: int | None,
    request_hash: str,
    initial_result: dict[str, Any] | None = None,
) -> BotWorkspaceOperation:
    """幂等创建操作账本；并发同编号时返回既有记录。"""
    repo = BotRepository(db)
    operation = BotWorkspaceOperation(
        request_id=request_id,
        workspace_id=str(workspace_id),
        instance_id=str(instance_id) if instance_id else None,
        action=action,
        actor_uid=str(actor_uid),
        expected_revision=expected_revision,
        request_hash=request_hash,
        phase="started",
        plane_revision=None,
        last_error="",
        result=initial_result or {},
        created_at=utc_now_naive(),
        updated_at=utc_now_naive(),
    )
    try:
        await repo.add_workspace_operation(operation)
        await db.commit()
        return operation
    except IntegrityError:
        await db.rollback()
        existing = await repo.get_workspace_operation(request_id)
        if existing is None or existing.request_hash != request_hash:
            raise BotError("bot_request_conflict", "request_id 已被其他操作或载荷使用")
        return existing


async def _save_operation(
    db: AsyncSession,
    *,
    operation: BotWorkspaceOperation,
    phase: str,
    plane_revision: int | None = None,
    last_error: str = "",
    result: dict[str, Any] | None = None,
    instance_id: str | None = None,
) -> None:
    """持久化操作阶段、Plane 版本与最新结果。"""
    operation.phase = phase
    if plane_revision is not None:
        operation.plane_revision = int(plane_revision)
    operation.last_error = last_error[:64]
    if result is not None:
        operation.result = result
    if instance_id is not None:
        operation.instance_id = str(instance_id)
    operation.updated_at = utc_now_naive()
    await db.commit()


def _set_instance_state(
    instance: BotInstance,
    *,
    status: str,
    binding_error: str = "",
) -> None:
    """写入实例运行状态并同步版本与接入时间。"""
    now = utc_now_naive()
    instance.status = status
    instance.pending_binding_since = now if status == "PENDING_BINDING" else None
    instance.binding_error = binding_error[:48]
    instance.revision = int(instance.revision or 1) + 1
    instance.updated_at = now


def _mark_operation_conflict(
    operation: BotWorkspaceOperation,
    error: BotError,
) -> None:
    """把操作标记为需要用户确认的版本或载荷冲突。"""
    operation.phase = "conflict"
    operation.last_error = error.code[:64]
    operation.updated_at = utc_now_naive()


async def _raise_plane_error(
    db: AsyncSession,
    *,
    operation: BotWorkspaceOperation,
    error: BotError,
    blocking_message: str | None = None,
) -> None:
    """记录 Plane 拒绝结果，并只在确认阻断时投影下架提示。"""
    if error.code in {
        "bot_binding_revision_conflict",
        "bot_binding_state_conflict",
        "bot_workspace_conflict",
        "bot_request_conflict",
        "bot_invalid_request",
        "bot_workspace_feature_disabled",
    }:
        _mark_operation_conflict(operation, error)
    else:
        operation.last_error = error.code[:64]
        operation.updated_at = utc_now_naive()
    await db.commit()
    if blocking_message and operation.action == "unpublish":
        raise BotError(
            error.code,
            blocking_message,
            details={"operation_id": operation.request_id, "blocking": True},
            status_code=error.status_code,
        ) from error
    raise error


def _operation_result(
    *,
    workspace_id: str,
    instance: BotInstance | None,
    binding: dict[str, Any] | None,
    operation: BotWorkspaceOperation,
    feature_enabled: bool,
    instance_payload: dict[str, Any] | None,
) -> dict[str, Any]:
    """补充实例载荷后返回操作结果。"""
    return _result_payload(
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=feature_enabled,
        instance_payload=instance_payload,
    )


async def _serialize_result(
    db: AsyncSession,
    *,
    workspace_id: str,
    instance: BotInstance | None,
    binding: dict[str, Any] | None,
    operation: BotWorkspaceOperation,
    feature_enabled: bool,
) -> dict[str, Any]:
    """从当前实例与绑定生成已完成操作的结果快照。"""
    payload = None
    if instance is not None:
        counts = await BotRepository(db).counts_for_instances([str(instance.id)])
        payload = await _serialize_instance(
            db,
            instance=instance,
            counts=counts.get(str(instance.id)),
        )
        payload = {
            **payload,
            "binding": binding,
            "operation": _operation_snapshot(operation),
        }
    return _operation_result(
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=feature_enabled,
        instance_payload=payload,
    )


async def _finish_operation(
    db: AsyncSession,
    *,
    workspace_id: str,
    instance: BotInstance,
    binding: dict[str, Any],
    operation: BotWorkspaceOperation,
    feature_enabled: bool,
) -> dict[str, Any]:
    """把操作标记为完成并保存可重放结果。"""
    operation.phase = "completed"
    operation.plane_revision = int(binding.get("revision") or 0)
    operation.instance_id = str(instance.id)
    operation.last_error = ""
    operation.updated_at = utc_now_naive()
    result = await _serialize_result(
        db,
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=feature_enabled,
    )
    operation.result = result
    await db.commit()
    return result


async def _binding_for(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    instance_id: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """读取 Plane 管理视图并确认当前用户仍是实时管理员。"""
    view = await plane_bot_client.workspace_management(db, user=user, workspace_id=workspace_id)
    if view.get("can_manage") is not True:
        raise BotError("bot_forbidden", "只有实时 Plane 工作区管理员可以管理该工作区 Bot")
    return view, _binding_map(view).get(str(instance_id))


async def publish_workspace_bot(
    db: AsyncSession,
    *,
    user: User,
    workspace_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """从模板新建工作区实例，或复用已下架实例完成两阶段上架。"""
    bot_service.require_enabled()
    request_id = _require_request_id(payload.get("request_id"))
    expected_revision = _require_expected_revision(payload.get("expected_revision", 0))
    requested_instance_id = str(payload.get("instance_id") or "").strip()
    request_hash = _request_hash(
        action="publish",
        workspace_id=workspace_id,
        payload=payload,
    )
    repo = BotRepository(db)
    view = await plane_bot_client.workspace_management(db, user=user, workspace_id=workspace_id)
    if view.get("can_manage") is not True:
        raise BotError("bot_forbidden", "只有实时 Plane 工作区管理员可以上架该工作区 Bot")
    feature_enabled = bool((view.get("workspace") or {}).get("feature_enabled"))
    operation = await _load_operation(
        db,
        request_id=request_id,
        action="publish",
        workspace_id=workspace_id,
        instance_id=requested_instance_id,
        request_hash=request_hash,
    )
    if operation is not None and operation.phase == "completed":
        return dict(operation.result or {})
    if operation is not None and operation.phase == "conflict":
        raise BotError("bot_binding_revision_conflict", "上次上架因版本冲突未完成，请刷新后确认")

    if not feature_enabled:
        raise BotError("bot_workspace_feature_disabled", "当前工作区未开启 Bot 使用的科研能力")
    if operation is None:
        ask_scope, ask_user_ids = _validate_scope(
            view,
            payload.get("ask_scope", "members"),
            payload.get("ask_user_ids") or [],
        )
        instance: BotInstance | None = None
        if requested_instance_id:
            instance = await repo.get_instance(requested_instance_id, lock=True)
            if instance is None or instance.visibility != "workspace":
                raise BotError("bot_instance_not_found", "工作区 Bot 实例不存在")
            if str(instance.plane_workspace_id or "") != str(workspace_id):
                raise BotError("bot_workspace_conflict", "实例绑定的工作区不一致")
            if getattr(instance, "archived_at", None):
                raise BotError("bot_instance_archived", "该 Bot 已移除，不能重新上架")
            binding = _binding_map(view).get(str(instance.id))
            binding_revision = int((binding or {}).get("revision") or 0)
            if binding_revision != expected_revision:
                raise BotError(
                    "bot_binding_revision_conflict",
                    "工作区绑定版本已变化，请刷新后确认",
                    details={"binding_revision": binding_revision},
                )
            await _require_no_other_operation(
                db,
                workspace_id=workspace_id,
                instance_id=str(instance.id),
            )
            instance.plane_ask_scope = ask_scope
            instance.plane_ask_user_ids = ask_user_ids
            _set_instance_state(instance, status="PENDING_BINDING")
            await db.commit()
        else:
            bot_slug = str(payload.get("bot_slug") or "").strip()
            if not bot_slug:
                raise BotError("bot_invalid_request", "上架需要 bot_slug")
            existing = await repo.get_instance_by_scope(
                bot_slug=bot_slug,
                scope_key="workspace",
                plane_workspace_key=str(workspace_id),
            )
            if existing is not None:
                if existing.creation_request_id == request_id:
                    instance = existing
                else:
                    binding = _binding_map(view).get(str(existing.id))
                    raise BotError(
                        "bot_workspace_instance_exists",
                        "该工作区已存在这个 Bot 的实例，请在设置中继续或重新上架",
                        details={
                            "instance_id": str(existing.id),
                            "binding_revision": int((binding or {}).get("revision") or 0),
                        },
                    )
            if instance is None:
                create_payload: dict[str, Any] = {
                    "request_id": request_id,
                    "bot_slug": bot_slug,
                    "visibility": "workspace",
                    "plane_workspace": {
                        "workspace_id": str(workspace_id),
                        "workspace_slug": str((view.get("workspace") or {}).get("workspace_slug") or ""),
                        "ask_scope": ask_scope,
                        "ask_user_ids": ask_user_ids,
                    },
                }
                for key in (
                    "approval_mode",
                    "display",
                    "memory_enabled",
                    "look_around_enabled",
                    "memory_upkeep_enabled",
                    "concurrency_limit",
                    "daily_unattended_limit",
                    "notification",
                ):
                    if key in payload and payload.get(key) is not None:
                        create_payload[key] = payload[key]
                instance = await bot_service.create_instance(
                    db,
                    user=user,
                    payload=create_payload,
                    commit=False,
                )
                instance.plane_ask_scope = ask_scope
                instance.plane_ask_user_ids = ask_user_ids
                instance.status = "PENDING_BINDING"
                instance.pending_binding_since = utc_now_naive()
                instance.revision = max(1, int(instance.revision or 1))
                await db.commit()
        await _require_no_other_operation(
            db,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
        )
        instance_binding = _binding_map(view).get(str(instance.id))
        notification_snapshot = bot_service.effective_notification_config(instance)
        owner_plane_user_id = await _owner_plane_user_id(
            db,
            instance=instance,
            workspace_id=workspace_id,
            binding=instance_binding,
        )
        operation = await _create_operation(
            db,
            request_id=request_id,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
            action="publish",
            actor_uid=str(user.uid),
            expected_revision=expected_revision,
            request_hash=request_hash,
            initial_result={
                "request": {
                    "ask_scope": ask_scope,
                    "ask_user_ids": ask_user_ids,
                    "notification": notification_snapshot,
                    "owner_plane_user_id": owner_plane_user_id,
                }
            },
        )
    else:
        instance = await repo.get_instance(str(operation.instance_id or ""))
        if instance is None:
            instance = await repo.get_instance_by_creation_request(request_id)
        if instance is None:
            raise BotError("bot_instance_not_found", "上架实例不存在，无法继续")
        if operation.instance_id is None:
            await _save_operation(
                db,
                operation=operation,
                phase=operation.phase,
                instance_id=str(instance.id),
            )
        expected_revision = int(operation.expected_revision or 0)
        saved_request = _operation_request(operation)
        ask_scope = str(saved_request.get("ask_scope") or instance.plane_ask_scope or "members")
        ask_user_ids = list(saved_request.get("ask_user_ids") or instance.plane_ask_user_ids or [])
        if "notification" in saved_request:
            notification_snapshot = saved_request.get("notification") or {}
        else:
            notification_snapshot = bot_service.effective_notification_config(instance)
        owner_plane_user_id = str(saved_request.get("owner_plane_user_id") or "")
        if not owner_plane_user_id:
            instance_binding = _binding_map(view).get(str(instance.id))
            owner_plane_user_id = await _owner_plane_user_id(
                db,
                instance=instance,
                workspace_id=workspace_id,
                binding=instance_binding,
            )
            updated_result = dict(operation.result) if isinstance(operation.result, dict) else {}
            updated_request = dict(updated_result.get("request") or {})
            updated_request.update(
                {
                    "ask_scope": ask_scope,
                    "ask_user_ids": ask_user_ids,
                    "notification": notification_snapshot,
                    "owner_plane_user_id": owner_plane_user_id,
                }
            )
            updated_result["request"] = updated_request
            await _save_operation(
                db,
                operation=operation,
                phase=operation.phase,
                result=updated_result,
            )

    if operation.plane_revision is None or operation.phase in ("instance_ready", "started"):
        try:
            response = await plane_bot_client.execute_workspace_command(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "action": "publish",
                    "request_id": request_id,
                    "expected_revision": expected_revision,
                    "instance_id": str(instance.id),
                    "bot_slug": instance.bot_slug,
                    "visibility": "workspace",
                    "ask_scope": ask_scope,
                    "ask_user_ids": ask_user_ids,
                    "manifest_revision": instance.manifest_revision,
                    "owner_user_id": owner_plane_user_id,
                    "notification": notification_snapshot,
                },
            )
        except BotError as exc:
            await _raise_plane_error(db, operation=operation, error=exc)
        binding = response["binding"]
        instance.plane_ask_scope = str(binding.get("ask_scope") or instance.plane_ask_scope or "members")
        instance.plane_ask_user_ids = list(binding.get("ask_user_ids") or instance.plane_ask_user_ids or [])
        await _save_operation(
            db,
            operation=operation,
            phase="binding_pending",
            plane_revision=int(binding.get("revision") or 0),
            instance_id=str(instance.id),
        )
    else:
        binding = None

    if instance.status != "ACTIVE":
        _set_instance_state(instance, status="ACTIVE")
        instance.plane_ask_scope = str((binding or {}).get("ask_scope") or instance.plane_ask_scope or "members")
        instance.plane_ask_user_ids = list((binding or {}).get("ask_user_ids") or instance.plane_ask_user_ids or [])
        await db.commit()
        await _save_operation(
            db,
            operation=operation,
            phase="synlora_active",
            plane_revision=operation.plane_revision,
            instance_id=str(instance.id),
        )

    try:
        response = await plane_bot_client.execute_workspace_command(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "action": "activate",
                "request_id": request_id,
                "expected_revision": int(operation.plane_revision or expected_revision),
                "instance_id": str(instance.id),
                "bot_slug": instance.bot_slug,
                "visibility": "workspace",
                "ask_scope": str(instance.plane_ask_scope or "members"),
                "ask_user_ids": list(instance.plane_ask_user_ids or []),
                "notification": notification_snapshot,
            },
        )
    except BotError as exc:
        await _raise_plane_error(db, operation=operation, error=exc)
    binding = response["binding"]
    instance.plane_ask_scope = str(binding.get("ask_scope") or instance.plane_ask_scope or "members")
    instance.plane_ask_user_ids = list(binding.get("ask_user_ids") or instance.plane_ask_user_ids or [])
    await db.commit()
    await _save_operation(
        db,
        operation=operation,
        phase="activated",
        plane_revision=int(binding.get("revision") or 0),
        instance_id=str(instance.id),
    )
    await bot_service.sync_instance_subscriptions(db, instance=instance)
    result = await _finish_operation(
        db,
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=feature_enabled,
    )
    logger.info(
        "bot workspace published: workspace=%s instance=%s operation=%s",
        workspace_id,
        instance.id,
        request_id,
    )
    return result


async def _load_local_instance(
    db: AsyncSession,
    *,
    instance_id: str,
    expected_workspace_id: str = "",
) -> tuple[BotInstance, str]:
    """加载工作区实例并校验工作区一致性。"""
    repo = BotRepository(db)
    instance = await repo.get_instance(str(instance_id))
    if instance is None or instance.visibility != "workspace":
        raise BotError("bot_instance_not_found", "工作区 Bot 实例不存在")
    if getattr(instance, "archived_at", None):
        raise BotError("bot_instance_archived", "该 Bot 已移除")
    workspace_id = str(instance.plane_workspace_id or "")
    if not workspace_id or (expected_workspace_id and workspace_id != str(expected_workspace_id)):
        raise BotError("bot_workspace_conflict", "实例绑定的工作区不一致")
    return instance, workspace_id


async def _require_no_other_operation(
    db: AsyncSession,
    *,
    workspace_id: str,
    instance_id: str,
) -> None:
    """要求同一实例没有另一条未完成操作，避免新编号覆盖可恢复阶段。"""
    operations = await BotRepository(db).list_workspace_operations(
        workspace_id=workspace_id,
        instance_ids=[instance_id],
        incomplete_only=True,
    )
    if not operations:
        return
    operation = operations[0]
    raise BotError(
        "bot_workspace_operation_in_progress",
        "该 Bot 还有未完成操作，请先从当前打开的管理界面继续处理",
        details={"operation_id": operation.request_id, "action": operation.action},
        status_code=409,
    )


async def set_workspace_scope(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """通过专用命令修改工作区 Bot 的提问范围。"""
    bot_service.require_enabled()
    request_id = _require_request_id(payload.get("request_id"))
    expected_revision = _require_expected_revision(payload.get("expected_revision"))
    instance, workspace_id = await _load_local_instance(db, instance_id=instance_id)
    request_hash = _request_hash(
        action="set_scope",
        workspace_id=workspace_id,
        payload=payload,
    )
    view, binding = await _binding_for(
        db,
        user=user,
        workspace_id=workspace_id,
        instance_id=str(instance.id),
    )
    operation = await _load_operation(
        db,
        request_id=request_id,
        action="set_scope",
        workspace_id=workspace_id,
        instance_id=instance_id,
        request_hash=request_hash,
    )
    if operation is not None and operation.phase == "completed":
        return dict(operation.result or {})
    if operation is not None and operation.phase == "conflict":
        raise BotError("bot_binding_revision_conflict", "上次修改因版本冲突未完成，请刷新后确认")
    if operation is None:
        if binding is None:
            raise BotError("bot_instance_not_found", "Plane 中没有该工作区绑定")
        if int(binding.get("revision") or 0) != expected_revision:
            raise BotError("bot_binding_revision_conflict", "工作区绑定版本已变化，请刷新后确认")
        ask_scope, ask_user_ids = _validate_scope(
            view,
            payload.get("ask_scope"),
            payload.get("ask_user_ids") or [],
        )
        await _require_no_other_operation(
            db,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
        )
        operation = await _create_operation(
            db,
            request_id=request_id,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
            action="set_scope",
            actor_uid=str(user.uid),
            expected_revision=expected_revision,
            request_hash=request_hash,
            initial_result={
                "request": {
                    "ask_scope": ask_scope,
                    "ask_user_ids": ask_user_ids,
                }
            },
        )
    else:
        ask_scope = str(payload.get("ask_scope") or "members")
        ask_user_ids = list(payload.get("ask_user_ids") or [])
    try:
        response = await plane_bot_client.execute_workspace_command(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "action": "set_scope",
                "request_id": request_id,
                "expected_revision": expected_revision,
                "instance_id": str(instance.id),
                "bot_slug": instance.bot_slug,
                "visibility": "workspace",
                "ask_scope": ask_scope,
                "ask_user_ids": ask_user_ids,
            },
        )
    except BotError as exc:
        await _raise_plane_error(db, operation=operation, error=exc)
    binding = response["binding"]
    instance.plane_ask_scope = str(binding.get("ask_scope") or "members")
    instance.plane_ask_user_ids = list(binding.get("ask_user_ids") or [])
    instance.revision = int(instance.revision or 1) + 1
    instance.updated_at = utc_now_naive()
    await db.commit()
    result = await _finish_operation(
        db,
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=bool((view.get("workspace") or {}).get("feature_enabled")),
    )
    return result


async def pause_workspace_bot(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Plane 先冻结访问，再暂停 Synlora 运行。"""
    bot_service.require_enabled()
    request_id = _require_request_id(payload.get("request_id"))
    expected_revision = _require_expected_revision(payload.get("expected_revision"))
    instance, workspace_id = await _load_local_instance(db, instance_id=instance_id)
    request_hash = _request_hash(
        action="pause",
        workspace_id=workspace_id,
        payload=payload,
    )
    view, binding = await _binding_for(
        db,
        user=user,
        workspace_id=workspace_id,
        instance_id=str(instance.id),
    )
    operation = await _load_operation(
        db,
        request_id=request_id,
        action="pause",
        workspace_id=workspace_id,
        instance_id=instance_id,
        request_hash=request_hash,
    )
    if operation is not None and operation.phase == "completed":
        return dict(operation.result or {})
    if operation is not None and operation.phase == "conflict":
        raise BotError("bot_binding_revision_conflict", "上次暂停因版本冲突未完成，请刷新后确认")
    if operation is None:
        if binding is None:
            raise BotError("bot_instance_not_found", "Plane 中没有该工作区绑定")
        if int(binding.get("revision") or 0) != expected_revision:
            raise BotError("bot_binding_revision_conflict", "工作区绑定版本已变化，请刷新后确认")
        await _require_no_other_operation(
            db,
            workspace_id=workspace_id,
            instance_id=instance_id,
        )
        operation = await _create_operation(
            db,
            request_id=request_id,
            workspace_id=workspace_id,
            instance_id=instance_id,
            action="pause",
            actor_uid=str(user.uid),
            expected_revision=expected_revision,
            request_hash=request_hash,
        )
    try:
        response = await plane_bot_client.execute_workspace_command(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "action": "pause",
                "request_id": request_id,
                "expected_revision": expected_revision,
                "instance_id": str(instance.id),
                "bot_slug": instance.bot_slug,
                "visibility": "workspace",
            },
        )
    except BotError as exc:
        await _raise_plane_error(db, operation=operation, error=exc)
    binding = response["binding"]
    if instance.status != "PAUSED":
        _set_instance_state(instance, status="PAUSED")
        await db.commit()
    await _save_operation(
        db,
        operation=operation,
        phase="synlora_paused",
        plane_revision=int(binding.get("revision") or 0),
        instance_id=str(instance.id),
    )
    result = await _finish_operation(
        db,
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=bool((view.get("workspace") or {}).get("feature_enabled")),
    )
    return result


async def resume_workspace_bot(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Plane 先恢复访问，再恢复 Synlora 实例。"""
    bot_service.require_enabled()
    request_id = _require_request_id(payload.get("request_id"))
    expected_revision = _require_expected_revision(payload.get("expected_revision"))
    instance, workspace_id = await _load_local_instance(db, instance_id=instance_id)
    request_hash = _request_hash(
        action="resume",
        workspace_id=workspace_id,
        payload=payload,
    )
    view, binding = await _binding_for(
        db,
        user=user,
        workspace_id=workspace_id,
        instance_id=str(instance.id),
    )
    operation = await _load_operation(
        db,
        request_id=request_id,
        action="resume",
        workspace_id=workspace_id,
        instance_id=instance_id,
        request_hash=request_hash,
    )
    if operation is not None and operation.phase == "completed":
        return dict(operation.result or {})
    if operation is not None and operation.phase == "conflict":
        raise BotError("bot_binding_revision_conflict", "上次恢复因版本冲突未完成，请刷新后确认")
    if operation is None:
        if binding is None:
            raise BotError("bot_instance_not_found", "Plane 中没有该工作区绑定")
        if int(binding.get("revision") or 0) != expected_revision:
            raise BotError("bot_binding_revision_conflict", "工作区绑定版本已变化，请刷新后确认")
        await _require_no_other_operation(
            db,
            workspace_id=workspace_id,
            instance_id=instance_id,
        )
        operation = await _create_operation(
            db,
            request_id=request_id,
            workspace_id=workspace_id,
            instance_id=instance_id,
            action="resume",
            actor_uid=str(user.uid),
            expected_revision=expected_revision,
            request_hash=request_hash,
        )
    try:
        response = await plane_bot_client.execute_workspace_command(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "action": "resume",
                "request_id": request_id,
                "expected_revision": expected_revision,
                "instance_id": str(instance.id),
                "bot_slug": instance.bot_slug,
                "visibility": "workspace",
            },
        )
    except BotError as exc:
        await _raise_plane_error(db, operation=operation, error=exc)
    binding = response["binding"]
    if instance.status != "ACTIVE":
        _set_instance_state(instance, status="ACTIVE")
        await db.commit()
    await bot_service.sync_instance_subscriptions(db, instance=instance)
    result = await _finish_operation(
        db,
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=bool((view.get("workspace") or {}).get("feature_enabled")),
    )
    return result


async def unpublish_workspace_bot(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """三阶段下架：Plane 阻断、Synlora 暂停、Plane 完成撤销。"""
    bot_service.require_enabled()
    request_id = _require_request_id(payload.get("request_id"))
    expected_revision = _require_expected_revision(payload.get("expected_revision"))
    instance, workspace_id = await _load_local_instance(db, instance_id=instance_id)
    request_hash = _request_hash(
        action="unpublish",
        workspace_id=workspace_id,
        payload=payload,
    )
    view, binding = await _binding_for(
        db,
        user=user,
        workspace_id=workspace_id,
        instance_id=str(instance.id),
    )
    operation = await _load_operation(
        db,
        request_id=request_id,
        action="unpublish",
        workspace_id=workspace_id,
        instance_id=instance_id,
        request_hash=request_hash,
    )
    if operation is not None and operation.phase == "completed":
        return dict(operation.result or {})
    if operation is not None and operation.phase == "conflict":
        raise BotError("bot_binding_revision_conflict", "上次下架因版本冲突未完成，请刷新后确认")
    if operation is None:
        if binding is None:
            raise BotError("bot_instance_not_found", "Plane 中没有该工作区绑定")
        if int(binding.get("revision") or 0) != expected_revision:
            raise BotError("bot_binding_revision_conflict", "工作区绑定版本已变化，请刷新后确认")
        await _require_no_other_operation(
            db,
            workspace_id=workspace_id,
            instance_id=instance_id,
        )
        operation = await _create_operation(
            db,
            request_id=request_id,
            workspace_id=workspace_id,
            instance_id=instance_id,
            action="unpublish",
            actor_uid=str(user.uid),
            expected_revision=expected_revision,
            request_hash=request_hash,
        )
    blocking_known = operation.phase in ("plane_blocked", "synlora_paused")
    try:
        response = await plane_bot_client.execute_workspace_command(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "action": "unpublish_begin",
                "request_id": request_id,
                "expected_revision": expected_revision,
                "instance_id": str(instance.id),
                "bot_slug": instance.bot_slug,
                "visibility": "workspace",
            },
        )
    except BotError as exc:
        blocking = blocking_known
        if not blocking and exc.code not in {
            "bot_binding_revision_conflict",
            "bot_request_conflict",
            "bot_invalid_request",
            "bot_workspace_feature_disabled",
        }:
            try:
                _current_view, current_binding = await _binding_for(
                    db,
                    user=user,
                    workspace_id=workspace_id,
                    instance_id=str(instance.id),
                )
            except BotError:
                current_binding = None
            if isinstance(current_binding, dict) and str(current_binding.get("status") or "") == "REVOKING":
                blocking = True
                await _save_operation(
                    db,
                    operation=operation,
                    phase="plane_blocked",
                    plane_revision=int(current_binding.get("revision") or 0),
                    instance_id=str(instance.id),
                )
        await _raise_plane_error(
            db,
            operation=operation,
            error=exc,
            blocking_message=("已禁止新运行，下架未完成，请稍后重试" if blocking else None),
        )
    binding = response["binding"]
    await _save_operation(
        db,
        operation=operation,
        phase="plane_blocked",
        plane_revision=int(binding.get("revision") or 0),
        instance_id=str(instance.id),
    )
    if instance.status != "PAUSED":
        _set_instance_state(instance, status="PAUSED")
        await db.commit()
    await _save_operation(
        db,
        operation=operation,
        phase="synlora_paused",
        plane_revision=int(binding.get("revision") or 0),
        instance_id=str(instance.id),
    )
    try:
        response = await plane_bot_client.execute_workspace_command(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "action": "unpublish_finish",
                "request_id": request_id,
                "expected_revision": int(binding.get("revision") or 0),
                "instance_id": str(instance.id),
                "bot_slug": instance.bot_slug,
                "visibility": "workspace",
            },
        )
    except BotError as exc:
        await _raise_plane_error(
            db,
            operation=operation,
            error=exc,
            blocking_message="已禁止新运行，下架未完成，请稍后重试",
        )
    binding = response["binding"]
    await bot_service.sync_instance_subscriptions(db, instance=instance)
    result = await _finish_operation(
        db,
        workspace_id=workspace_id,
        instance=instance,
        binding=binding,
        operation=operation,
        feature_enabled=bool((view.get("workspace") or {}).get("feature_enabled")),
    )
    logger.info(
        "bot workspace unpublished: workspace=%s instance=%s operation=%s",
        workspace_id,
        instance.id,
        request_id,
    )
    return result
