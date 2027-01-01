"""Bot 调度：到期领取、并发与配额、跳过记录、决策过期、Plane 调用重试与事件触发。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import InvalidRequestError, MissingGreenlet
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import ObjectDeletedError
from yuxi.repositories.agent_run_repository import AgentRunRepository
from yuxi.repositories.bot_automation_repository import BotAutomationRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import (
    bot_automation_service,
    bot_collaboration_service,
    bot_memory_service,
    bot_run_service,
    bot_service,
    plane_bot_client,
)
from yuxi.services.bot_config import (
    BIND_MAX_ATTEMPTS,
    DECISION_SWEEP_LIMIT,
    DEFAULT_USER_CONCURRENCY_LIMIT,
    INCREMENTAL_LEASE_SECONDS,
    INCREMENTAL_MAX_ATTEMPTS,
    INCREMENTAL_RETRY_SECONDS,
    OUTBOX_MAX_ATTEMPTS,
    OUTBOX_RETRY_SECONDS,
    bots_enabled,
)
from yuxi.services.bot_errors import BotError, BotStartFailed
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import (
    BotAutomation,
    BotAutomationEvent,
    BotEventSnapshot,
    BotInstance,
    BotOutboxCall,
    BotItem,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive
from yuxi.utils.logging_config import logger


def _stable_id(prefix: str, value: str) -> str:
    """生成稳定且长度受限的幂等键。"""
    return f"{prefix[:16]}-{hashlib.sha256(value.encode()).hexdigest()[:47]}"


async def _refresh_if_present(db: AsyncSession, obj: BotInstance | BotAutomation) -> bool:
    """显式重新加载对象；行已被并发删除时返回 False，由调用方跳过。

    Args:
        db: 当前数据库会话。
        obj: 需要重新加载的实例或自动化对象。

    Returns:
        True 表示已重新加载；False 表示行已消失，对象保持过期。

    Raises:
        MissingGreenlet: 过期加载在异步上下文失败时原样抛出，不当作「行已消失」。
    """
    try:
        await db.refresh(obj)
    except MissingGreenlet:
        raise
    except InvalidRequestError as exc:
        logger.info("bot trigger match vanished: %s error=%s", type(obj).__name__, type(exc).__name__)
        return False
    return True


def _utc_day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


_DEFERRED_AUTOMATION_REASONS = frozenset(
    {
        "instance_unpublishing",
        "instance_inactive",
        "bot_not_found",
        "automation_not_approved",
        "plane_binding_required",
        "look_around_disabled",
        "memory_disabled",
        "memory_upkeep_disabled",
        "instance_busy",
        "concurrency_limit",
        "unattended_running",
        "user_concurrency_limit",
        "quota_disabled",
        "quota_exceeded",
    }
)


async def _skip_reason(db, *, instance: BotInstance, automation: BotAutomation, now: datetime) -> str | None:
    """并发、每日配额与实例开关判断；返回跳过原因或 None。"""
    repo = BotRepository(db)
    if await repo.has_blocking_workspace_operation(str(instance.id)):
        return "instance_unpublishing"
    if instance.status != "ACTIVE":
        return "instance_inactive"
    try:
        _agent, _published, state = await bot_service.resolve_bot(db, bot_slug=instance.bot_slug)
    except BotError:
        return "bot_not_found"
    if state != "approved":
        return "automation_not_approved"
    if (
        automation.kind in bot_service.PLANE_AUTOMATION_KINDS
        and bot_service.requires_plane_workspace(instance)
        and not instance.plane_workspace_id
    ):
        return "plane_binding_required"
    if automation.kind == "LOOK_AROUND" and not instance.look_around_enabled:
        return "look_around_disabled"
    if automation.kind == "MEMORY_UPKEEP" and not instance.memory_enabled:
        return "memory_disabled"
    if automation.kind == "MEMORY_UPKEEP" and not instance.memory_upkeep_enabled:
        return "memory_upkeep_disabled"
    await repo.lock_user_runs(str(instance.owner_uid))
    await repo.lock_instance_runs(str(instance.id))
    active_total = await repo.count_active_runs(str(instance.id))
    if automation.kind == "MEMORY_UPKEEP" and active_total > 0:
        return "instance_busy"
    if active_total >= int(instance.concurrency_limit):
        return "concurrency_limit"
    if automation.kind != "EVENT" and await repo.count_active_unattended_runs(str(instance.id)) > 0:
        return "unattended_running"
    if await repo.count_active_runs_for_user(str(instance.owner_uid)) >= DEFAULT_USER_CONCURRENCY_LIMIT:
        return "user_concurrency_limit"
    if int(instance.daily_unattended_limit) <= 0:
        return "quota_disabled"
    used = await repo.count_unattended_runs_since(str(instance.id), _utc_day_start(now))
    if used >= int(instance.daily_unattended_limit):
        return "quota_exceeded"
    return None


async def _claim_due(db, *, now: datetime, maintenance: bool = False) -> tuple[BotAutomation, datetime] | None:
    """行锁领取一条到期计划并在同一事务内推进下次到期时间。

    Args:
        db: 当前数据库会话。
        now: 领取时间。
        maintenance: 为真时领取记忆维护计划；维护计划的水位由维护服务推进，这里不改 ``last_run_at``。

    Returns:
        到期计划与它原定的触发时间；没有到期计划时为 None。
    """
    repo = BotRepository(db)
    automation = await (
        repo.claim_due_memory_maintenance(now=now) if maintenance else repo.claim_due_automation(now=now)
    )
    if automation is None:
        return None
    scheduled_for = automation.next_run_at or now
    try:
        automation.next_run_at = bot_service.next_run_at(automation.schedule or {}, after=now)
    except BotError:
        automation.enabled = False
        automation.next_run_at = None
        logger.error("已停用无法计算下次触发时间的 Bot 自动化: automation=%s", automation.id)
    if not maintenance:
        automation.last_run_at = now
    automation.updated_at = now
    await db.commit()
    return automation, scheduled_for


async def claim_and_run_due_automations(*, limit: int = 20) -> dict[str, int]:
    """领取到期自动化并发起无值守运行；跳过与失败都记在自动化上，不排队。"""
    summary = {"due": 0, "started": 0, "skipped": 0, "failed": 0}
    if not bots_enabled():
        return summary
    for _ in range(max(0, limit)):
        async with pg_manager.get_async_session_context() as db:
            claimed = await _claim_due(db, now=utc_now_naive())
            if claimed is None:
                break
            automation, scheduled_for = claimed
            automation_id = str(automation.id)
        summary["due"] += 1
        async with pg_manager.get_async_session_context() as db:
            automation = await BotRepository(db).get_automation(automation_id, lock=True)
            if automation is None:
                continue
            instance = await BotRepository(db).get_instance(str(automation.instance_id))
            if instance is None:
                continue
            now = utc_now_naive()
            reason = await _skip_reason(db, instance=instance, automation=automation, now=now)
            if reason is not None:
                automation.last_status = "skipped"
                automation.last_item_id = None
                automation.last_run_at = now
                await db.commit()
                summary["skipped"] += 1
                continue
            try:
                item = await bot_service.start_unattended_run(
                    db,
                    instance=instance,
                    automation=automation,
                    request_id=_stable_id("botauto", f"{automation.id}:{scheduled_for.isoformat()}"),
                )
            except BotError as exc:
                try:
                    automation.last_status = exc.code
                    automation.last_item_id = None
                    automation.last_run_at = now
                    await db.commit()
                except ObjectDeletedError as vanished:
                    # 自动化行已被并发删除：丢弃本次记账，不中断后续到期领取。
                    await db.rollback()
                    summary["failed"] += 1
                    logger.info(
                        "bot automation vanished: automation=%s code=%s error=%s",
                        automation_id,
                        exc.code,
                        type(vanished).__name__,
                    )
                    continue
                summary["failed"] += 1
                logger.info("bot automation run denied: automation=%s code=%s", automation.id, exc.code)
                continue
            except Exception:
                automation.last_status = "run_failed"
                automation.last_item_id = None
                automation.last_run_at = now
                await db.commit()
                summary["failed"] += 1
                logger.error("bot automation run failed: automation=%s", automation.id, exc_info=True)
                continue
            automation.last_status = "queued" if item.status == "PLANNED" else "started"
            automation.last_item_id = str(item.id)
            automation.last_run_at = now
            await db.commit()
            summary["started"] += 1
    return summary


async def claim_and_run_memory_maintenance(*, limit: int = 20) -> dict[str, int]:
    """领取到期的记忆维护计划并按新增已确认候选决定是否运行；无候选时不创建事项或运行。"""
    summary = {"due": 0, "started": 0, "skipped": 0, "failed": 0}
    if not bots_enabled():
        return summary
    async with pg_manager.get_async_session_context() as db:
        await bot_memory_service.resume_paused_plans(db, now=utc_now_naive())
    for _ in range(max(0, limit)):
        async with pg_manager.get_async_session_context() as db:
            claimed = await _claim_due(db, now=utc_now_naive(), maintenance=True)
            if claimed is None:
                break
            automation, scheduled_for = claimed
            automation_id = str(automation.id)
        summary["due"] += 1
        async with pg_manager.get_async_session_context() as db:
            try:
                automation = await BotRepository(db).get_automation(automation_id, lock=True)
                if automation is None:
                    continue
                instance = await BotRepository(db).get_instance(str(automation.instance_id))
                if instance is None:
                    continue
                now = utc_now_naive()
                reason = await _skip_reason(db, instance=instance, automation=automation, now=now)
                if reason is not None:
                    # 推迟时保留候选水位，只记录原因并把下次检查推后。
                    automation.last_status = "skipped"
                    automation.last_item_id = None
                    if reason in ("instance_busy", "user_concurrency_limit"):
                        automation.next_run_at = now + timedelta(minutes=10)
                    await db.commit()
                    summary["skipped"] += 1
                    continue
                maintenance = await bot_memory_service.evaluate_maintenance(
                    db, instance=instance, automation=automation, now=now
                )
                if maintenance is None:
                    await db.commit()
                    summary["skipped"] += 1
                    continue
                item = await bot_service.start_unattended_run(
                    db,
                    instance=instance,
                    automation=automation,
                    request_id=_stable_id("botmem", f"{automation.id}:{scheduled_for.isoformat()}"),
                    maintenance=maintenance,
                )
            except BotError as exc:
                try:
                    automation.last_status = exc.code
                    automation.last_item_id = None
                    await db.commit()
                except ObjectDeletedError as vanished:
                    # 维护计划已被并发删除：丢弃本次记账，不中断后续到期领取。
                    await db.rollback()
                    summary["failed"] += 1
                    logger.info(
                        "bot memory maintenance vanished: automation=%s error=%s",
                        automation_id,
                        type(vanished).__name__,
                    )
                    continue
                summary["failed"] += 1
                logger.info("bot memory maintenance denied: automation=%s code=%s", automation_id, exc.code)
                continue
            except ObjectDeletedError as vanished:
                # 维护计划已被并发删除：丢弃本次记账，不中断后续到期领取。
                await db.rollback()
                summary["failed"] += 1
                logger.info(
                    "bot memory maintenance vanished: automation=%s error=%s",
                    automation_id,
                    type(vanished).__name__,
                )
                continue
            except Exception:
                await db.rollback()
                automation = await BotRepository(db).get_automation(automation_id, lock=True)
                if automation is not None:
                    automation.last_status = "run_failed"
                    automation.last_item_id = None
                    await db.commit()
                summary["failed"] += 1
                logger.error("bot memory maintenance failed: automation=%s", automation_id, exc_info=True)
                continue
            automation.last_status = "queued" if item.status == "PLANNED" else "started"
            automation.last_item_id = str(item.id)
            await db.commit()
            summary["started"] += 1
    return summary


async def run_decision_expiry(*, limit: int = DECISION_SWEEP_LIMIT) -> int:
    """收敛过期决策：取消仍在等待的运行并关闭事项。"""
    if not bots_enabled():
        return 0
    expired = 0
    async with pg_manager.get_async_session_context() as db:
        items = await bot_service.list_expired_decision_items(db, limit=limit)
        item_ids = [str(item.id) for item in items]
    for item_id in item_ids:
        async with pg_manager.get_async_session_context() as db:
            item = await BotRepository(db).get_item(item_id, lock=True)
            if item is None or not bot_service.decision_expired(item):
                continue
            try:
                await bot_service.expire_decision(db, item=item)
                expired += 1
            except Exception:
                await db.rollback()
                logger.warning("bot decision expiry failed: item=%s", item_id, exc_info=True)
    return expired


async def _execute_call(db, call: BotOutboxCall) -> None:
    """执行一次对 Plane 的异步调用；失败抛错由调用方计数与重试。"""
    payload = call.payload or {}
    workspace_id = str(payload.get("workspace_id") or "")
    if call.kind == "start_run":
        await bot_service.resume_queued_run(db, payload=payload)
        return
    if call.kind == bot_collaboration_service.EXECUTE_PROPOSAL_CALL_KIND:
        await bot_collaboration_service.execute_proposal_call(db, call)
        return
    if call.kind == "bind":
        instance = await BotRepository(db).get_instance(str(payload.get("instance_id") or ""))
        user = await db.scalar(select(User).where(User.uid == str(payload.get("uid") or ""), User.is_deleted == 0))
        if instance is None or user is None or not workspace_id:
            return
        if (
            str(instance.plane_workspace_id or "") != workspace_id
            or instance.status == "INVALID"
            or instance.archived_at
        ):
            return
        await plane_bot_client.bind_instance(
            db,
            user=user,
            workspace_id=workspace_id,
            payload=await bot_service.effective_bind_payload(db, instance=instance),
        )
        became_active = instance.status == "PENDING_BINDING" and instance.visibility != "workspace"
        if became_active:
            instance.status = "ACTIVE"
            instance.pending_binding_since = None
            instance.updated_at = utc_now_naive()
        instance.binding_error = ""
        if became_active:
            await bot_service.sync_instance_subscriptions(db, instance=instance)
        return
    if call.kind == "revoke_binding":
        user = await db.scalar(select(User).where(User.uid == str(payload.get("uid") or ""), User.is_deleted == 0))
        bind_payload = payload.get("bind_payload")
        if user is None or not workspace_id or not isinstance(bind_payload, dict):
            return
        instance = await BotRepository(db).get_instance(str(payload.get("instance_id") or ""))
        if (
            instance is not None
            and instance.archived_at is None
            and instance.status in {"ACTIVE", "PENDING_BINDING"}
            and str(instance.plane_workspace_id or "") == workspace_id
        ):
            return
        await plane_bot_client.bind_instance(
            db,
            user=user,
            workspace_id=workspace_id,
            payload=bind_payload,
        )
        return
    if call.kind == "settle":
        user = await db.scalar(select(User).where(User.uid == str(payload.get("uid") or ""), User.is_deleted == 0))
        if user is None or not workspace_id:
            return
        await plane_bot_client.settle_run(
            db,
            user=user,
            workspace_id=workspace_id,
            run_grant_id=str(payload.get("run_grant_id") or ""),
            status=str(payload.get("status") or "failed"),
            item_id=str(payload.get("item_id") or ""),
        )
        return
    if call.kind == "subscriptions":
        user = await db.scalar(select(User).where(User.uid == str(payload.get("uid") or ""), User.is_deleted == 0))
        if user is None or not workspace_id:
            return
        subscriptions = await bot_service.workspace_subscriptions(db, workspace_id=workspace_id)
        await plane_bot_client.sync_subscriptions(
            db,
            user=user,
            workspace_id=workspace_id,
            subscriptions=subscriptions,
        )
        return
    raise BotError("bot_invalid_request", f"未知的重试调用类型：{call.kind}")


async def _fail_call(db, call: BotOutboxCall, *, failure: Exception | None = None) -> None:
    """重试耗尽后的收敛：保留原状态并记录接入失败，避免把临时故障伪装成销绑。"""
    if call.kind == "start_run":
        code = str(getattr(failure, "code", "") or "bot_run_queue_failed")
        message = str(getattr(failure, "message", "") or "运行启动队列重试失败")
        await bot_service.fail_queued_run(
            db,
            item_id=str((call.payload or {}).get("item_id") or ""),
            error_code=code,
            error_message=message,
        )
        return
    if call.kind == bot_collaboration_service.EXECUTE_PROPOSAL_CALL_KIND:
        await bot_collaboration_service.fail_execution_attempt(db, call=call, failure=failure)
        return
    if call.kind not in {"bind", "revoke_binding"}:
        return
    instance = await BotRepository(db).get_instance(str((call.payload or {}).get("instance_id") or ""))
    if instance is None:
        return
    workspace_id = str((call.payload or {}).get("workspace_id") or "")
    if call.kind == "bind" and str(instance.plane_workspace_id or "") != workspace_id:
        return
    if instance.plane_workspace_id and str(instance.plane_workspace_id) != workspace_id:
        return
    instance.binding_error = (
        "plane_account_not_linked"
        if isinstance(failure, BotError) and failure.code == "plane_authorize_denied"
        else "binding_failed"
    )
    instance.updated_at = utc_now_naive()


async def process_outbox_calls(*, limit: int = 20) -> dict[str, int]:
    """处理到期的 Plane 调用与排队运行启动。"""
    summary = {"processed": 0, "succeeded": 0, "failed": 0}
    if not bots_enabled():
        return summary
    async with pg_manager.get_async_session_context() as db:
        due = await BotRepository(db).claim_due_calls(now=utc_now_naive(), limit=limit)
        call_ids = [str(call.id) for call in due]
    for call_id in call_ids:
        async with pg_manager.get_async_session_context() as db:
            call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == call_id).with_for_update())
            if call is None:
                continue
            summary["processed"] += 1
            try:
                await _execute_call(db, call)
                await BotRepository(db).delete_call(str(call.id))
                await db.commit()
                summary["succeeded"] += 1
            except Exception as exc:
                if call.kind == bot_collaboration_service.EXECUTE_PROPOSAL_CALL_KIND:
                    # 协作执行可能已提交重试状态；取消此时可删除 call，重新取锁避免覆盖已删除行。
                    call = await db.scalar(
                        select(BotOutboxCall)
                        .where(BotOutboxCall.id == call_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                    if call is None:
                        continue
                call.attempts = int(call.attempts) + 1
                error_code = str(getattr(exc, "code", "") or type(exc).__name__)[:255]
                call.last_error = error_code
                call.updated_at = utc_now_naive()
                # 只有临时容量不足可以无限等待；内部幂等冲突仍限制恢复次数。
                if call.kind == "start_run" and (
                    error_code in bot_service.PERSISTENT_QUEUE_CODES
                    or error_code in bot_collaboration_service.TRANSIENT_COLLABORATION_CODES
                ):
                    limit_attempts = None
                elif (
                    call.kind == bot_collaboration_service.EXECUTE_PROPOSAL_CALL_KIND
                    and error_code in bot_collaboration_service.TRANSIENT_COLLABORATION_CODES
                ):
                    limit_attempts = None
                elif call.kind in {"bind", "revoke_binding"}:
                    limit_attempts = BIND_MAX_ATTEMPTS
                else:
                    limit_attempts = OUTBOX_MAX_ATTEMPTS
                if limit_attempts is not None and call.attempts >= limit_attempts:
                    await _fail_call(db, call, failure=exc)
                    await BotRepository(db).delete_call(str(call.id))
                else:
                    call.next_attempt_at = utc_now_naive() + timedelta(seconds=OUTBOX_RETRY_SECONDS)
                await db.commit()
                summary["failed"] += 1
                plane_bot_client.log_call_failure(call.kind, exc)
    return summary


def _mark_event_retry(event: BotAutomationEvent, *, code: str, now: datetime) -> None:
    """把一次失败工作放入有界重试；耗尽后阻塞页检查点等待处理。"""
    event.last_error = str(code or "automation_event_failed")[:64]
    event.lease_expires_at = None
    event.updated_at = now
    if int(event.attempts) >= INCREMENTAL_MAX_ATTEMPTS:
        event.status = "FAILED"
    else:
        event.status = "RETRYABLE"
        event.next_attempt_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)


async def _remove_or_recover_running_event(
    db: AsyncSession,
    *,
    event: BotAutomationEvent,
    now: datetime,
) -> tuple[BotItem | None, str | None]:
    """租约过期后按事项/Run 事实恢复工作，不重复启动已有运行。"""
    item = await db.get(BotItem, str(event.item_id)) if event.item_id else None
    if item is None and event.request_id:
        item = await BotRepository(db).get_item_by_creation_request(str(event.request_id))
    if item is None:
        _mark_event_retry(event, code="event_claim_expired", now=now)
        await db.commit()
        return None, "retryable"
    event.item_id = str(item.id)
    if item.run_id:
        run = await AgentRunRepository(db).get_run(str(item.run_id))
        if run is not None:
            event.run_id = str(run.id)
            if run.status in ("completed", "failed", "cancelled"):
                await bot_automation_service.settle_automation_run(
                    db,
                    run_id=str(run.id),
                    item_id=str(item.id),
                    outcome=str(run.status),
                    now=now,
                )
                await db.commit()
                return item, None
    if item.status == "CLOSED":
        outcome = "completed" if item.closed_reason == "completed" else "failed"
        await bot_automation_service.settle_automation_run(
            db,
            run_id=event.run_id,
            item_id=str(item.id),
            outcome=outcome,
            now=now,
        )
        await db.commit()
        return item, None
    event.status = "RUNNING"
    event.lease_expires_at = now + timedelta(seconds=INCREMENTAL_LEASE_SECONDS)
    event.updated_at = now
    await db.commit()
    return item, None


async def _start_event_work(
    db: AsyncSession,
    *,
    event_id: str,
    now: datetime,
) -> tuple[BotItem | None, str | None]:
    """领取一个事件工作项并启动唯一运行；容量不足保留待补查工作。"""
    repository = BotAutomationRepository(db)
    event = await repository.get_event_by_id(str(event_id), lock=True)
    if event is None:
        return None, "missing"
    if event.status == "RUNNING":
        if event.lease_expires_at is not None and event.lease_expires_at <= now:
            return await _remove_or_recover_running_event(db, event=event, now=now)
        return None, "already_running"
    if event.status not in {"PENDING", "RETRYABLE"}:
        return None, str(event.status).lower()
    automation = await BotRepository(db).get_automation(str(event.automation_id))
    instance = await BotRepository(db).get_instance(str(event.instance_id))
    if automation is None or instance is None:
        event.status = "CANCELLED"
        event.last_error = "automation_missing"
        event.lease_expires_at = None
        await db.commit()
        return None, "automation_missing"
    reason = await _skip_reason(db, instance=instance, automation=automation, now=now)
    if reason is not None:
        event.last_error = str(reason)[:64]
        event.next_attempt_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        event.updated_at = now
        await db.commit()
        return None, reason
    snapshot = await db.get(BotEventSnapshot, str(event.snapshot_id))
    if snapshot is None:
        event.status = "FAILED"
        event.last_error = "event_snapshot_missing"
        event.lease_expires_at = None
        await db.commit()
        return None, "event_snapshot_missing"

    event.status = "RUNNING"
    event.attempts = int(event.attempts) + 1
    event.request_id = bot_automation_service.event_request_id(event)
    event.lease_expires_at = now + timedelta(seconds=INCREMENTAL_LEASE_SECONDS)
    event.item_id = None
    event.run_id = None
    event.updated_at = now
    await db.commit()
    try:
        item = await bot_service.start_unattended_run(
            db,
            instance=instance,
            automation=automation,
            request_id=event.request_id,
            dedup_key=str(snapshot.dedup_key),
            target={"type": str(snapshot.target_kind), "id": str(snapshot.target_id)},
            event_payload=dict(snapshot.payload or {}),
            event_snapshot=bot_automation_service.snapshot_context(snapshot),
            trigger_ref=str(snapshot.id),
        )
    except BotStartFailed as exc:
        current = await repository.get_event_by_id(str(event_id), lock=True)
        if current is not None:
            current.item_id = str(exc.item.id)
            _mark_event_retry(current, code=exc.code, now=now)
            await db.commit()
        return exc.item, exc.code
    except BotError as exc:
        await db.rollback()
        current = await repository.get_event_by_id(str(event_id), lock=True)
        if current is not None and current.status in {"PENDING", "RUNNING", "RETRYABLE"}:
            _mark_event_retry(current, code=exc.code, now=now)
            await db.commit()
        return None, exc.code
    except Exception:
        await db.rollback()
        current = await repository.get_event_by_id(str(event_id), lock=True)
        if current is not None and current.status in {"PENDING", "RUNNING", "RETRYABLE"}:
            _mark_event_retry(current, code="run_start_failed", now=now)
            await db.commit()
        logger.error("bot automation event start failed: event=%s", event_id, exc_info=True)
        return None, "run_start_failed"

    current = await repository.get_event_by_id(str(event_id), lock=True)
    if current is not None:
        current.item_id = str(item.id)
        current.run_id = item.run_id
        current.lease_expires_at = now + timedelta(seconds=INCREMENTAL_LEASE_SECONDS) if item.run_id is None else None
        current.updated_at = now
        if item.status == "CLOSED":
            outcome = "completed" if item.closed_reason == "completed" else "failed"
            await bot_automation_service.settle_automation_run(
                db,
                run_id=item.run_id,
                item_id=str(item.id),
                outcome=outcome,
                now=now,
            )
        else:
            current.status = "RUNNING"
        await db.commit()
    return item, None


async def claim_and_run_event_work(*, limit: int = 20) -> dict[str, int]:
    """推进事件工作；同一快照的并发领取只有一个能创建运行。"""
    summary = {"due": 0, "started": 0, "skipped": 0, "failed": 0}
    if not bots_enabled():
        return summary
    async with pg_manager.get_async_session_context() as db:
        due = await BotAutomationRepository(db).list_due_events(now=utc_now_naive(), limit=limit)
        event_ids = [str(event.id) for event in due]
    for event_id in event_ids:
        summary["due"] += 1
        async with pg_manager.get_async_session_context() as db:
            item, reason = await _start_event_work(db, event_id=event_id, now=utc_now_naive())
            if item is not None:
                event = await BotAutomationRepository(db).get_event_by_id(event_id)
                automation = (
                    await BotRepository(db).get_automation(str(event.automation_id), lock=True)
                    if event is not None
                    else None
                )
                if automation is not None:
                    automation.last_status = "queued" if item.status == "PLANNED" else "started"
                    automation.last_item_id = str(item.id)
                    automation.last_run_at = utc_now_naive()
                    await db.commit()
        if item is not None:
            summary["started"] += 1
        elif reason in {"run_start_failed", "event_snapshot_missing", "automation_missing"}:
            summary["failed"] += 1
        else:
            summary["skipped"] += 1
    return summary


async def poll_incremental_automations(*, limit: int = 100) -> dict[str, int]:
    """按检查点补查遗漏事件；无新增时只推进游标，不创建空运行。"""
    summary = {"polled": 0, "snapshots": 0, "noop": 0, "failed": 0, "pending": 0}
    if not bots_enabled():
        return summary
    now = utc_now_naive()
    async with pg_manager.get_async_session_context() as db:
        automation_ids = await BotAutomationRepository(db).list_pollable_automation_ids(
            now=now,
            limit=limit,
        )
    for automation_id in automation_ids:
        async with pg_manager.get_async_session_context() as db:
            result = await bot_automation_service.poll_incremental_automation(
                db,
                automation_id=automation_id,
                now=utc_now_naive(),
            )
            await db.commit()
        for key in summary:
            summary[key] += int(result.get(key) or 0)
    return summary


async def process_bot_trigger(db, *, trigger: dict[str, Any]) -> dict[str, Any]:
    """处理一次 Plane 业务事件：保存稳定快照、静态去重并按容量起跑。

    Args:
        db: 数据库会话。
        trigger: 已通过签名校验的触发体。

    Returns:
        接受结果与匹配、起跑、跳过计数。
    """
    workspace_id = str(trigger.get("plane_workspace_id") or "")
    event_key = str(trigger.get("event_key") or "")
    payload = trigger.get("payload") if isinstance(trigger.get("payload"), dict) else {}
    trigger_id = str(trigger.get("trigger_id") or "")
    matched = await bot_service.match_event_automations(
        db, workspace_id=workspace_id, event_key=event_key, payload=payload
    )
    started = skipped = 0
    now = utc_now_naive()
    for index, (instance, automation) in enumerate(matched):
        # 上一轮回滚或记账失败后对象已过期，隐式加载在异步上下文不可用；显式重新加载本轮对象，
        # 行已被并发删除的跳过而不中断整批触发。
        if not await _refresh_if_present(db, instance) or not await _refresh_if_present(db, automation):
            logger.info("bot trigger match vanished: index=%s", index)
            skipped += 1
            continue
        instance_id = str(instance.id)
        automation_id = str(automation.id)
        try:
            _snapshot, work, created = await bot_automation_service.record_trigger_event(
                db,
                automation=automation,
                trigger=trigger,
                now=now,
            )
        except BotError as exc:
            try:
                automation.last_status = exc.code
                automation.last_item_id = None
                automation.last_run_at = now
                await db.commit()
            except ObjectDeletedError as vanished:
                # 当前自动化的行已被并发删除：丢弃本次记账，回滚后重新加载未处理匹配，不中断整批触发。
                await db.rollback()
                skipped += 1
                logger.info(
                    "bot trigger automation vanished: instance=%s code=%s error=%s",
                    instance_id,
                    exc.code,
                    type(vanished).__name__,
                )
                continue
            skipped += 1
            logger.info("bot trigger snapshot denied: instance=%s code=%s", instance_id, exc.code)
            continue
        if not created:
            skipped += 1
            continue
        await db.commit()
        item, reason = await _start_event_work(db, event_id=str(work.id), now=now)
        if item is None:
            stored = await BotRepository(db).get_automation(automation_id, lock=True)
            if stored is not None:
                stored.last_status = "skipped" if reason in _DEFERRED_AUTOMATION_REASONS else str(reason or "skipped")
                stored.last_item_id = None
                stored.last_run_at = now
                await db.commit()
            skipped += 1
            continue
        stored = await BotRepository(db).get_automation(automation_id, lock=True)
        if stored is not None:
            stored.last_status = "queued" if item.status == "PLANNED" else "started"
            stored.last_item_id = str(item.id)
            stored.last_run_at = now
            await db.commit()
        started += 1
    await db.commit()
    return {
        "accepted": True,
        "trigger_id": trigger_id,
        "matched": len(matched),
        "started": started,
        "skipped": skipped,
    }


async def reconcile_bots() -> dict[str, Any]:
    """worker 周期性收敛：投影、决策过期、Plane 调用重试与到期自动化。"""
    summary: dict[str, Any] = {
        "projected": 0,
        "expired": 0,
        "outbox": {},
        "incremental": {},
        "events": {},
        "due": {},
    }
    if not bots_enabled():
        return summary
    try:
        summary["projected"] = await bot_run_service.reconcile_bot_runs()
        summary["expired"] = await run_decision_expiry()
        summary["outbox"] = await process_outbox_calls()
        summary["incremental"] = await poll_incremental_automations()
        summary["events"] = await claim_and_run_event_work()
        summary["due"] = await claim_and_run_due_automations()
        summary["maintenance"] = await claim_and_run_memory_maintenance()
    except Exception:
        logger.error("bot reconcile failed", exc_info=True)
    return summary
