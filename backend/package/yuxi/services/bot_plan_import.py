"""Plane 旧定时计划到 Synlora 个人 Bot 与定时自动化的幂等迁移。"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_import_repository import BotImportRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository
from yuxi.services import bot_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    BotInstance,
    BotPlanImport,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

PLAN_SCHEMA = "bot-plan-import.v1"
RESULT_SCHEMA = "bot-plan-import-result.v1"
MAX_IMPORT_PLANS = 200
_PLAN_FIELDS = {
    "schema",
    "plan_id",
    "idempotency_key",
    "plane_workspace_id",
    "workspace_slug",
    "creator_plane_user_id",
    "bot_slug",
    "schedule",
    "params",
    "enabled",
    "source_digest",
}


def _canonical_hash(value: Any) -> str:
    """计算规范化 JSON 的 SHA-256。"""
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _plan_digest(plan: dict[str, Any]) -> str:
    """计算旧计划载荷摘要；摘要字段自身不参与计算。"""
    body = {key: value for key, value in plan.items() if key != "source_digest"}
    return _canonical_hash(body)


def _request_id(value: Any) -> str:
    """校验导入请求的调用方幂等键。"""
    request_id = str(value or "").strip()
    if not 8 <= len(request_id) <= 64:
        raise BotError("bot_invalid_request", "request_id 必须是 8 到 64 个字符")
    return request_id


def _stable_request_id(prefix: str, idempotency_key: str) -> str:
    """把旧计划幂等键稳定映射为 bot_instances/bot_automations 的创建键。"""
    digest = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:40]
    return f"{prefix}-{digest}"


def _require_uuid(value: Any, field: str) -> str:
    """校验旧计划中的 Plane 标识为 UUID，并返回规范文本。"""
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        raise BotError("bot_invalid_request", f"{field} 必须是 UUID") from None


def _validate_import_plans(plans: Any) -> list[dict[str, Any]]:
    """先校验整批结构和摘要，避免结构性错误产生任何迁移记录。"""
    if not isinstance(plans, list) or not 1 <= len(plans) <= MAX_IMPORT_PLANS:
        raise BotError("bot_invalid_request", f"plans 必须包含 1 到 {MAX_IMPORT_PLANS} 项")
    validated: list[dict[str, Any]] = []
    for raw in plans:
        if not isinstance(raw, dict) or set(raw) != _PLAN_FIELDS:
            raise BotError("bot_invalid_request", "旧计划载荷字段不完整或含未知字段")
        if raw.get("schema") != PLAN_SCHEMA:
            raise BotError("bot_invalid_request", "旧计划 schema 必须是 bot-plan-import.v1")
        plan = {
            **raw,
            "plan_id": _require_uuid(raw.get("plan_id"), "plan_id"),
            "plane_workspace_id": _require_uuid(raw.get("plane_workspace_id"), "plane_workspace_id"),
            "creator_plane_user_id": _require_uuid(raw.get("creator_plane_user_id"), "creator_plane_user_id"),
        }
        for field, maximum in (
            ("idempotency_key", 96),
            ("workspace_slug", 80),
            ("bot_slug", 64),
            ("source_digest", 64),
        ):
            value = str(plan.get(field) or "").strip()
            if not value or len(value) > maximum:
                raise BotError("bot_invalid_request", f"{field} 必须为 1 到 {maximum} 个字符")
            plan[field] = value
        if not isinstance(plan.get("schedule"), dict) or not isinstance(plan.get("params"), dict):
            raise BotError("bot_invalid_request", "schedule 与 params 必须是对象")
        if not isinstance(plan.get("enabled"), bool):
            raise BotError("bot_invalid_request", "enabled 必须是布尔值")
        if _plan_digest(plan) != plan["source_digest"]:
            raise BotError("bot_invalid_request", "source_digest 与载荷不一致")
        validated.append(plan)
    return validated


def _validate_rollback_items(items: Any) -> list[dict[str, str]]:
    """校验回滚请求只包含稳定旧 ID、幂等键与摘要。"""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_IMPORT_PLANS:
        raise BotError("bot_invalid_request", f"plans 必须包含 1 到 {MAX_IMPORT_PLANS} 项")
    validated: list[dict[str, str]] = []
    for raw in items:
        if not isinstance(raw, dict) or set(raw) != {"plan_id", "idempotency_key", "source_digest"}:
            raise BotError("bot_invalid_request", "回滚项只接受 plan_id、idempotency_key 与 source_digest")
        validated.append(
            {
                "plan_id": _require_uuid(raw.get("plan_id"), "plan_id"),
                "idempotency_key": str(raw.get("idempotency_key") or "").strip(),
                "source_digest": str(raw.get("source_digest") or "").strip(),
            }
        )
        key = validated[-1]["idempotency_key"]
        digest = validated[-1]["source_digest"]
        if not 1 <= len(key) <= 96 or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise BotError("bot_invalid_request", "回滚项幂等键或摘要不合法")
    return validated


def _result(
    plan: dict[str, Any],
    *,
    status: str,
    reason_code: str = "",
    instance_id: str | None = None,
    automation_id: str | None = None,
    created: bool = False,
    restored: bool = False,
) -> dict[str, Any]:
    """构造稳定的逐项迁移结果。"""
    payload: dict[str, Any] = {
        "schema": RESULT_SCHEMA,
        "plan_id": str(plan.get("plan_id") or ""),
        "idempotency_key": str(plan.get("idempotency_key") or ""),
        "source_digest": str(plan.get("source_digest") or ""),
        "status": status,
        "created": bool(created),
        "restored": bool(restored),
    }
    if instance_id:
        payload["instance_id"] = str(instance_id)
    if automation_id:
        payload["automation_id"] = str(automation_id)
    if reason_code:
        payload["reason_code"] = str(reason_code)
    return payload


def _summary(results: list[dict[str, Any]]) -> dict[str, int]:
    """汇总逐项结果，供调用方判断是否需要人工处理。"""
    return {
        "imported": sum(item["status"] == "imported" for item in results),
        "rolled_back": sum(item["status"] == "rolled_back" for item in results),
        "needs_attention": sum(item["status"] == "needs_attention" for item in results),
        "conflict": sum(item["status"] == "conflict" for item in results),
    }


async def import_plans(
    db: AsyncSession,
    *,
    request_id: str,
    plans: list[dict[str, Any]],
) -> dict[str, Any]:
    """按单项原子事务导入旧计划；请求级重放返回同一结果且不重复创建实例。"""
    bot_service.require_enabled()
    request_id = _request_id(request_id)
    validated = _validate_import_plans(plans)
    request_hash = _canonical_hash({"operation": "import", "plans": validated})
    imports = BotImportRepository(db)
    await imports.lock_request(request_id)
    existing_request = await imports.get_request(request_id)
    if existing_request is not None:
        if existing_request.operation != "import" or existing_request.request_hash != request_hash:
            raise BotError("bot_request_conflict", "request_id 已被不同载荷复用")
        return dict(existing_request.result or {})

    results: list[dict[str, Any]] = []
    try:
        for plan in sorted(validated, key=lambda item: (item["plan_id"], item["idempotency_key"])):
            await imports.lock_plan(plan["plan_id"])
            try:
                async with db.begin_nested():
                    result = await _import_one(db, plan)
            except IntegrityError:
                result = _result(plan, status="conflict", reason_code="concurrent_conflict")
            except BotError as exc:
                result = _result(plan, status="needs_attention", reason_code=exc.code)
            results.append(result)
        response = {"request_id": request_id, "summary": _summary(results), "results": results}
        await imports.add_request(
            request_id=request_id,
            operation="import",
            request_hash=request_hash,
            result=response,
        )
        await db.commit()
        return response
    except Exception:
        await db.rollback()
        raise


async def _import_one(db: AsyncSession, plan: dict[str, Any]) -> dict[str, Any]:
    """在保存点内导入一项；任何已知错误都回滚该项且保留其他项结果。"""
    imports = BotImportRepository(db)
    mapping = await imports.get_import_by_plan(plan["plan_id"])
    if mapping is not None:
        return await _existing_mapping_result(db, mapping, plan)
    by_key = await imports.get_import_by_key(plan["idempotency_key"])
    if by_key is not None:
        return _result(plan, status="conflict", reason_code="idempotency_conflict")

    creator, creator_error = await _resolve_creator(db, plan)
    if creator_error:
        return _result(plan, status="needs_attention", reason_code=creator_error)
    try:
        _agent, _published, automation_state = await bot_service.resolve_bot(
            db,
            bot_slug=plan["bot_slug"],
            user=creator,
        )
    except BotError:
        return _result(plan, status="needs_attention", reason_code="bot_not_found")
    if automation_state != "approved":
        return _result(plan, status="needs_attention", reason_code="bot_unattended_not_approved")

    instance_request_id = _stable_request_id("import-instance", plan["idempotency_key"])
    automation_request_id = _stable_request_id("import-automation", plan["idempotency_key"])
    repository = BotRepository(db)
    scoped = await repository.get_instance_by_scope(
        bot_slug=plan["bot_slug"],
        scope_key=f"user:{creator.uid}",
        plane_workspace_key=plan["plane_workspace_id"],
    )
    if scoped is not None and scoped.creation_request_id != instance_request_id:
        return _result(plan, status="conflict", reason_code="instance_conflict")
    try:
        automation_schedule = bot_service.validate_schedule(plan["schedule"])
        async with db.begin_nested():
            instance = await bot_service.create_instance(
                db,
                user=creator,
                commit=False,
                payload={
                    "request_id": instance_request_id,
                    "bot_slug": plan["bot_slug"],
                    "visibility": "personal",
                    "plane_workspace": {
                        "workspace_id": plan["plane_workspace_id"],
                        "workspace_slug": plan["workspace_slug"],
                        "ask_scope": "members",
                    },
                },
            )
            automation = await bot_service.create_automation(
                db,
                user=creator,
                instance=instance,
                commit=False,
                allow_pending_binding=True,
                payload={
                    "request_id": automation_request_id,
                    "kind": "SCHEDULE",
                    "schedule": automation_schedule,
                    "params": plan["params"],
                    "enabled": plan["enabled"],
                },
            )
            now = utc_now_naive()
            await imports.add_import(
                BotPlanImport(
                    id=str(uuid.uuid4()),
                    plan_id=plan["plan_id"],
                    idempotency_key=plan["idempotency_key"],
                    source_digest=plan["source_digest"],
                    plane_workspace_id=plan["plane_workspace_id"],
                    creator_plane_user_id=plan["creator_plane_user_id"],
                    synlora_user_uid=str(creator.uid),
                    instance_id=str(instance.id),
                    automation_id=str(automation.id),
                    status="IMPORTED",
                    created_at=now,
                    updated_at=now,
                )
            )
            await _enqueue_bind(repository, instance=instance, now=now)
    except BotError as exc:
        return _result(plan, status="needs_attention", reason_code=exc.code)
    return _result(
        plan,
        status="imported",
        instance_id=str(instance.id),
        automation_id=str(automation.id),
        created=True,
    )


async def _resolve_creator(
    db: AsyncSession,
    plan: dict[str, Any],
) -> tuple[User | None, str]:
    """按 Plane 账户绑定解析唯一活跃的 Synlora 用户。"""
    links = await PlaneAccountLinkRepository(db).list_for_binding(
        plane_workspace_id=plan["plane_workspace_id"],
        plane_user_id=plan["creator_plane_user_id"],
    )
    synlora_ids = {int(link.synlora_user_id) for link in links}
    if not synlora_ids:
        return None, "creator_unresolved"
    if len(synlora_ids) != 1:
        return None, "creator_ambiguous"
    user = await db.scalar(select(User).where(User.id == next(iter(synlora_ids)), User.is_deleted == 0))
    if user is None:
        return None, "creator_inactive"
    return user, ""


async def _existing_mapping_result(
    db: AsyncSession,
    mapping: BotPlanImport,
    plan: dict[str, Any],
) -> dict[str, Any]:
    """区分重复导入、幂等键冲突与回滚后的恢复。"""
    if mapping.idempotency_key != plan["idempotency_key"]:
        return _result(plan, status="conflict", reason_code="idempotency_conflict")
    if mapping.source_digest != plan["source_digest"]:
        return _result(plan, status="conflict", reason_code="source_changed_after_import")
    if mapping.status == "IMPORTED":
        return _result(
            plan,
            status="imported",
            instance_id=mapping.instance_id,
            automation_id=mapping.automation_id,
            created=False,
        )
    return await _restore_mapping(db, mapping, plan)


async def _restore_mapping(
    db: AsyncSession,
    mapping: BotPlanImport,
    plan: dict[str, Any],
) -> dict[str, Any]:
    """恢复已回滚的映射，复用原实例与自动化，不删除或新建重复记录。"""
    repository = BotRepository(db)
    instance = await repository.get_instance(mapping.instance_id, lock=True)
    automation = await repository.get_automation(mapping.automation_id, lock=True)
    if instance is None or automation is None:
        return _result(plan, status="conflict", reason_code="mapping_target_missing")
    if instance.archived_at:
        return _result(plan, status="conflict", reason_code="instance_archived")
    if instance.status == "INVALID":
        return _result(plan, status="conflict", reason_code="instance_invalid")
    now = utc_now_naive()
    automation.enabled = bool(plan["enabled"])
    automation.next_run_at = (
        bot_service.next_run_at(automation.schedule or {}, after=now) if automation.enabled else None
    )
    automation.revision = int(automation.revision) + 1
    automation.updated_at = now
    if instance.status == "PAUSED":
        instance.status = "PENDING_BINDING"
        instance.pending_binding_since = now
        instance.revision = int(instance.revision) + 1
        instance.updated_at = now
    mapping.status = "IMPORTED"
    mapping.restored_at = now
    mapping.updated_at = now
    await _enqueue_bind(repository, instance=instance, now=now)
    await db.flush()
    return _result(
        plan,
        status="imported",
        instance_id=mapping.instance_id,
        automation_id=mapping.automation_id,
        created=False,
        restored=True,
    )


async def _enqueue_bind(repository: BotRepository, *, instance: BotInstance, now) -> None:
    """把工作区绑定交给既有 outbox 重试；导入本身不取 grant、不启动运行。"""
    if not instance.plane_workspace_id:
        return
    await repository.enqueue_call(
        call_id=f"bind:{instance.id}",
        kind="bind",
        payload={
            "uid": str(instance.owner_uid),
            "workspace_id": str(instance.plane_workspace_id),
            "instance_id": str(instance.id),
        },
        next_attempt_at=now,
    )


async def rollback_plans(
    db: AsyncSession,
    *,
    request_id: str,
    plans: list[dict[str, Any]],
) -> dict[str, Any]:
    """暂停导入实例并停用自动化，保留映射与历史供后续恢复。"""
    bot_service.require_enabled()
    request_id = _request_id(request_id)
    validated = _validate_rollback_items(plans)
    request_hash = _canonical_hash({"operation": "rollback", "plans": validated})
    imports = BotImportRepository(db)
    await imports.lock_request(request_id)
    existing_request = await imports.get_request(request_id)
    if existing_request is not None:
        if existing_request.operation != "rollback" or existing_request.request_hash != request_hash:
            raise BotError("bot_request_conflict", "request_id 已被不同载荷复用")
        return dict(existing_request.result or {})

    results: list[dict[str, Any]] = []
    try:
        for plan in sorted(validated, key=lambda item: item["plan_id"]):
            await imports.lock_plan(plan["plan_id"])
            results.append(await _rollback_one(db, plan))
        response = {"request_id": request_id, "summary": _summary(results), "results": results}
        await imports.add_request(
            request_id=request_id,
            operation="rollback",
            request_hash=request_hash,
            result=response,
        )
        await db.commit()
        return response
    except Exception:
        await db.rollback()
        raise


async def _rollback_one(db: AsyncSession, plan: dict[str, Any]) -> dict[str, Any]:
    """回滚单个映射；只停用与暂停，不删除历史。"""
    imports = BotImportRepository(db)
    mapping = await imports.get_import_by_plan(plan["plan_id"])
    if mapping is None:
        return _result(plan, status="needs_attention", reason_code="mapping_not_found")
    if mapping.idempotency_key != plan["idempotency_key"]:
        return _result(plan, status="conflict", reason_code="idempotency_conflict")
    if mapping.source_digest != plan["source_digest"]:
        return _result(plan, status="conflict", reason_code="source_changed_after_import")
    if mapping.status != "ROLLED_BACK":
        repository = BotRepository(db)
        instance = await repository.get_instance(mapping.instance_id, lock=True)
        automation = await repository.get_automation(mapping.automation_id, lock=True)
        if instance is None or automation is None:
            return _result(plan, status="conflict", reason_code="mapping_target_missing")
        now = utc_now_naive()
        automation.enabled = False
        automation.next_run_at = None
        automation.revision = int(automation.revision) + 1
        automation.updated_at = now
        if instance.status in ("ACTIVE", "PENDING_BINDING"):
            instance.status = "PAUSED"
            instance.pending_binding_since = None
            instance.revision += 1
            instance.updated_at = now
            await _enqueue_bind(repository, instance=instance, now=now)
        mapping.status = "ROLLED_BACK"
        mapping.rolled_back_at = now
        mapping.updated_at = now
        await db.flush()
    return _result(
        plan,
        status="rolled_back",
        instance_id=mapping.instance_id,
        automation_id=mapping.automation_id,
    )
