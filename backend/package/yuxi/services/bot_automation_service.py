"""自动化事件快照、稳定去重、检查点、补查与交付预绑定。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_automation_repository import BotAutomationRepository
from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_collaboration_client, bot_continuity_service
from yuxi.services.bot_collaboration_contract import DeliveryRef, ScopeResolution, TaskBrief, collaboration_digest
from yuxi.services.bot_config import (
    INCREMENTAL_EVENT_LIMIT,
    INCREMENTAL_MAX_ATTEMPTS,
    INCREMENTAL_POLL_SECONDS,
    INCREMENTAL_RETRY_SECONDS,
    TRIGGER_TARGET_TYPES,
)
from yuxi.services.bot_errors import BotError
from yuxi.services.bot_run_contract_service import collaboration_requires_plane_contract
from yuxi.storage.postgres.models_business import (
    BotAutomation,
    BotAutomationCheckpoint,
    BotAutomationEvent,
    BotEventSnapshot,
    BotInstance,
    User,
)
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive


def _require_text(value: Any, field: str, limit: int) -> str:
    """校验事件标识与引用文本，不把空值写入快照。"""
    text = str(value or "").strip()
    if not text or len(text) > limit:
        raise BotError("bot_invalid_request", f"{field} 为空或超过 {limit} 字")
    return text


def _parse_aware_datetime(value: Any, field: str) -> datetime:
    """解析事件时间并转换为无时区 UTC；旧推送的无时区值沿用 UTC 语义。"""
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        except ValueError as exc:
            raise BotError("bot_invalid_request", f"{field} 格式不合法") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed
    return parsed.astimezone(UTC).replace(tzinfo=None)


def subscription_digest(events: list[dict[str, Any]] | None) -> str:
    """计算自动化事件订阅的稳定摘要，用于配置变化后的检查点换代。"""
    return collaboration_digest(events or [])


def _incremental_subscriptions(events: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """规范化自动化订阅并保留同一事件键下的多条析取条件。"""
    if not events:
        return []
    subscriptions = [
        {
            "event_key": str(entry.get("event_key") or "").strip(),
            "filters": dict(entry.get("filters") or {}),
        }
        for entry in events
        if isinstance(entry, dict) and str(entry.get("event_key") or "").strip()
    ]
    return sorted(subscriptions, key=lambda item: item["event_key"])


def event_request_id(event: BotAutomationEvent) -> str:
    """为一次事件处理尝试生成稳定且不冲突的运行请求键。"""
    raw = f"{event.id}:{int(event.attempts)}"
    return "botinc-" + collaboration_digest({"event": raw})[:47]


def snapshot_context(snapshot: BotEventSnapshot) -> dict[str, Any]:
    """构造交给运行任务信封的纯数据事件快照，不携带内部状态。"""
    return {
        "trigger_id": str(snapshot.trigger_id),
        "event_key": str(snapshot.event_key),
        "dedup_key": str(snapshot.dedup_key),
        "target": {"type": str(snapshot.target_kind), "id": str(snapshot.target_id)},
        "actor_user_id": snapshot.actor_ref,
        "occurred_at": format_utc_datetime(snapshot.occurred_at),
        "payload": dict(snapshot.payload or {}),
    }


def validate_automation_preset(
    *,
    instance: BotInstance,
    title: str,
    collaboration: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """校验自动运行的交付预绑定，生成规范任务简报。"""
    if collaboration is None:
        return None, []
    if not isinstance(collaboration, dict):
        raise BotError("bot_collaboration_invalid_request", "collaboration 必须是对象")
    if "unattended" in collaboration and collaboration.get("unattended") is not True:
        raise BotError("bot_collaboration_invalid_request", "自动化运行必须标记为 unattended")
    from yuxi.services.bot_run_contract_service import normalize_collaboration_request

    normalized = normalize_collaboration_request({**collaboration, "unattended": True})
    intent = str(normalized.get("intent") or title or "自动运行").strip()
    normalized["intent"] = intent
    if normalized.get("scope", {}).get("object_ids") or normalized.get("scope", {}).get("limit") is not None:
        raise BotError(
            "bot_collaboration_invalid_request",
            "自动化任务简报只持久化可重建的 relation_modes；对象范围由事件或运行时解析",
        )
    if normalized.get("delivery") is None:
        raise BotError(
            "bot_collaboration_invalid_request",
            "自动运行必须预先绑定 delivery",
        )
    brief = bot_continuity_service.build_turn_brief(
        intent=intent,
        instance=instance,
        collaboration=normalized,
    )
    return brief.model_dump(mode="json", by_alias=True), list(normalized.get("declared_capabilities") or [])


def default_automation_brief(
    *,
    instance: BotInstance,
    title: str,
    thread_id: str,
) -> TaskBrief:
    """为没有显式业务交付的新自动化绑定其专属 Thread 产物位置。"""
    return TaskBrief(
        intent=str(title or "自动运行").strip()[:4000],
        scope=ScopeResolution(provider="plane" if instance.plane_workspace_id else "synlora"),
        delivery=DeliveryRef(
            provider="synlora",
            kind="THREAD_ARTIFACT",
            object_id=str(thread_id),
            version="1",
        ),
    )


async def prepare_automation_preset(
    db: AsyncSession,
    *,
    instance: BotInstance,
    automation_id: str,
    title: str,
    collaboration: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]], str | None]:
    """校验交付预绑定，并创建自动化的独立持续协作 Thread。"""
    brief, capabilities = validate_automation_preset(
        instance=instance,
        title=title,
        collaboration=collaboration,
    )
    if brief is None:
        return None, capabilities, None
    thread = await bot_continuity_service.create_thread(
        db,
        instance=instance,
        owner_uid=str(instance.owner_uid),
        request_id=f"automation:{automation_id}",
        title=str(title or brief.get("intent") or "自动运行")[:255],
    )
    return brief, capabilities, str(thread.id)


async def ensure_automation_thread(
    db: AsyncSession,
    *,
    automation: BotAutomation,
    instance: BotInstance,
    persist: bool = True,
) -> str:
    """返回自动化预绑定 Thread；旧自动化首次新运行时在这里补建。"""
    if automation.bot_thread_id:
        thread = await BotContinuityRepository(db).get_thread(str(automation.bot_thread_id))
        if thread is not None and thread.status == "ACTIVE":
            return str(thread.id)
    thread = await bot_continuity_service.create_thread(
        db,
        instance=instance,
        owner_uid=str(instance.owner_uid),
        request_id=f"automation:{automation.id}",
        title=f"{instance.display_name} · {automation.kind}"[:255],
    )
    if persist:
        automation.bot_thread_id = str(thread.id)
    return str(thread.id)


def automation_collaboration_request(
    automation: BotAutomation,
) -> dict[str, Any] | None:
    """把已持久化的自动交付预绑定转换为运行契约请求，不在此处猜测目标。"""
    if not automation.task_brief:
        return None
    try:
        brief = TaskBrief.model_validate(automation.task_brief)
    except Exception as exc:
        raise BotError("bot_collaboration_invalid_request", "自动化任务简报不合法") from exc
    if brief.delivery is None:
        raise BotError("bot_collaboration_invalid_request", "自动化任务缺少预绑定交付")
    return {
        "intent": brief.intent,
        "scope": {
            "relation_modes": list(brief.scope.relation_modes),
        },
        "target": brief.target.model_dump() if brief.target else None,
        "delivery": brief.delivery.model_dump(),
        "declared_capabilities": list(automation.declared_capabilities or []),
        "unattended": True,
    }


def automation_requires_contract(automation: BotAutomation) -> bool:
    """只有 Plane 范围、目标、能力或非原生交付才进入 Plane 运行契约。"""
    if not automation.task_brief:
        return False
    try:
        brief = TaskBrief.model_validate(automation.task_brief)
    except Exception as exc:
        raise BotError("bot_collaboration_invalid_request", "自动化任务简报不合法") from exc
    return collaboration_requires_plane_contract(
        {
            "scope": brief.scope.model_dump(),
            "target": brief.target.model_dump() if brief.target else None,
            "delivery": brief.delivery.model_dump() if brief.delivery else None,
            "declared_capabilities": list(automation.declared_capabilities or []),
        }
    )


async def ensure_checkpoint(
    db: AsyncSession,
    *,
    automation: BotAutomation,
    now: datetime,
) -> BotAutomationCheckpoint:
    """读取自动化检查点；订阅变化时换代并取消旧代未收敛工作。"""
    repository = BotAutomationRepository(db)
    checkpoint = await repository.get_checkpoint(str(automation.id), lock=True)
    digest = subscription_digest(list(automation.events or []))
    if checkpoint is None:
        checkpoint = BotAutomationCheckpoint(
            automation_id=str(automation.id),
            generation=1,
            subscription_digest=digest,
            initialized=False,
            next_poll_at=now,
            created_at=now,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                await repository.add_checkpoint(checkpoint)
        except IntegrityError:
            checkpoint = await repository.get_checkpoint(str(automation.id), lock=True)
            if checkpoint is None:
                raise BotError("bot_checkpoint_conflict", "自动化检查点创建发生并发冲突")
        return checkpoint
    if str(checkpoint.subscription_digest) != digest:
        checkpoint.generation = int(checkpoint.generation) + 1
        checkpoint.subscription_digest = digest
        checkpoint.initialized = False
        checkpoint.cursor = None
        checkpoint.scan_cursor = None
        checkpoint.scan_id = None
        checkpoint.last_success_at = None
        checkpoint.last_error = ""
        checkpoint.next_poll_at = now
        checkpoint.updated_at = now
        await repository.cancel_unresolved_before_generation(
            automation_id=str(automation.id),
            generation=int(checkpoint.generation),
        )
    elif checkpoint.next_poll_at is None:
        checkpoint.next_poll_at = now
    return checkpoint


def _event_core(value: dict[str, Any]) -> dict[str, Any]:
    """规范化推送与拉取共用的事件字段，并生成稳定内容摘要。"""
    target = value.get("target")
    if not isinstance(target, dict):
        raise BotError("bot_invalid_request", "事件缺少目标")
    target_kind = _require_text(target.get("type"), "target.type", 32)
    if target_kind not in TRIGGER_TARGET_TYPES:
        raise BotError("bot_invalid_request", f"未知目标类型：{target_kind}")
    target_id = _require_text(target.get("id"), "target.id", 128)
    occurred_at = _parse_aware_datetime(value.get("occurred_at"), "occurred_at")
    payload = bot_continuity_service.sanitize_generic_payload(
        value.get("payload") if isinstance(value.get("payload"), dict) else {}
    )
    actor = value.get("actor_ref") if "actor_ref" in value else value.get("actor_user_id")
    actor_ref = str(actor).strip() if actor else None
    if actor_ref is not None and len(actor_ref) > 128:
        raise BotError("bot_invalid_request", "事件 actor 不得超过 128 个字符")
    core = {
        "trigger_id": _require_text(value.get("trigger_id"), "trigger_id", 128),
        "event_key": _require_text(value.get("event_key"), "event_key", 64),
        "dedup_key": _require_text(value.get("dedup_key"), "dedup_key", 190),
        "target": {"type": target_kind, "id": target_id},
        "actor_user_id": actor_ref,
        "occurred_at": format_utc_datetime(occurred_at),
        "payload": payload,
    }
    return {
        **core,
        "occurred_at_value": occurred_at,
        "content_digest": collaboration_digest(core),
    }


async def _get_or_create_snapshot(
    db: AsyncSession,
    *,
    instance_id: str,
    event: dict[str, Any],
    cursor: str | None,
) -> tuple[BotEventSnapshot, bool]:
    """按实例与稳定去重键保存不可变事件快照，冲突时失败关闭。"""
    repository = BotAutomationRepository(db)
    existing = await repository.get_snapshot(
        instance_id=str(instance_id),
        dedup_key=str(event["dedup_key"]),
    )
    if existing is not None:
        if str(existing.content_digest) != str(event["content_digest"]):
            raise BotError("bot_event_snapshot_conflict", "相同去重键对应了不同事件快照")
        return existing, False
    now = utc_now_naive()
    snapshot = BotEventSnapshot(
        id=str(uuid.uuid4()),
        instance_id=str(instance_id),
        dedup_key=str(event["dedup_key"]),
        event_key=str(event["event_key"]),
        trigger_id=str(event["trigger_id"]),
        target_kind=str(event["target"]["type"]),
        target_id=str(event["target"]["id"]),
        actor_ref=event.get("actor_user_id"),
        occurred_at=event["occurred_at_value"],
        payload=dict(event["payload"]),
        source_cursor=cursor,
        content_digest=str(event["content_digest"]),
        created_at=now,
    )
    try:
        async with db.begin_nested():
            await repository.add_snapshot(snapshot)
    except IntegrityError:
        existing = await repository.get_snapshot(
            instance_id=str(instance_id),
            dedup_key=str(event["dedup_key"]),
        )
        if existing is None:
            raise
        if str(existing.content_digest) != str(event["content_digest"]):
            raise BotError("bot_event_snapshot_conflict", "相同去重键对应了不同事件快照")
        return existing, False
    return snapshot, True


async def _ensure_event_work(
    db: AsyncSession,
    *,
    automation: BotAutomation,
    checkpoint: BotAutomationCheckpoint,
    snapshot: BotEventSnapshot,
    cursor: str | None,
    now: datetime,
) -> tuple[BotAutomationEvent, bool]:
    """确保当前订阅代只存在一份事件处理记录。"""
    repository = BotAutomationRepository(db)
    existing = await repository.get_event(
        automation_id=str(automation.id),
        snapshot_id=str(snapshot.id),
        generation=int(checkpoint.generation),
    )
    if existing is not None:
        if cursor and not existing.cursor:
            existing.cursor = cursor
        return existing, False
    item = BotAutomationEvent(
        id=str(uuid.uuid4()),
        automation_id=str(automation.id),
        instance_id=str(automation.instance_id),
        snapshot_id=str(snapshot.id),
        generation=int(checkpoint.generation),
        status="PENDING",
        cursor=cursor,
        attempts=0,
        next_attempt_at=now,
        last_error="",
        created_at=now,
        updated_at=now,
    )
    try:
        async with db.begin_nested():
            await repository.add_event(item)
    except IntegrityError:
        existing = await repository.get_event(
            automation_id=str(automation.id),
            snapshot_id=str(snapshot.id),
            generation=int(checkpoint.generation),
        )
        if existing is None:
            raise
        return existing, False
    return item, True


async def record_trigger_event(
    db: AsyncSession,
    *,
    automation: BotAutomation,
    trigger: dict[str, Any],
    now: datetime,
) -> tuple[BotEventSnapshot, BotAutomationEvent, bool]:
    """把推送事件收敛为快照与当前自动化工作项，重复投递只返回原记录。"""
    checkpoint = await ensure_checkpoint(db, automation=automation, now=now)
    event = _event_core(trigger)
    cursor = trigger.get("source_cursor") or trigger.get("cursor")
    if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 2048):
        raise BotError("bot_invalid_request", "事件游标不合法")
    snapshot, _snapshot_created = await _get_or_create_snapshot(
        db,
        instance_id=str(automation.instance_id),
        event=event,
        cursor=cursor,
    )
    work, work_created = await _ensure_event_work(
        db,
        automation=automation,
        checkpoint=checkpoint,
        snapshot=snapshot,
        cursor=cursor,
        now=now,
    )
    return snapshot, work, work_created


async def poll_incremental_automation(
    db: AsyncSession,
    *,
    automation_id: str,
    now: datetime,
) -> dict[str, Any]:
    """按已提交检查点补查 Plane 事件；没有变化只推进游标，不创建运行或事项。"""
    automation = await BotRepository(db).get_automation(str(automation_id), lock=True)
    if automation is None or automation.kind != "EVENT" or not automation.enabled:
        return {"polled": 0, "snapshots": 0}
    instance = await BotRepository(db).get_instance(str(automation.instance_id))
    if instance is None or instance.status != "ACTIVE" or instance.archived_at is not None:
        return {"polled": 0, "snapshots": 0}
    checkpoint = await ensure_checkpoint(db, automation=automation, now=now)
    repository = BotAutomationRepository(db)
    if checkpoint.scan_id:
        await advance_checkpoint_for_page(
            db,
            automation_id=str(automation.id),
            generation=int(checkpoint.generation),
            now=now,
        )
    if checkpoint.scan_cursor:
        return {"polled": 0, "snapshots": 0, "pending": True}
    if await repository.list_unresolved_events(
        automation_id=str(automation.id),
        generation=int(checkpoint.generation),
    ):
        return {"polled": 0, "snapshots": 0, "pending": True}
    if not instance.plane_workspace_id:
        checkpoint.last_error = "plane_binding_required"
        checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        return {"polled": 1, "snapshots": 0, "failed": 1}
    owner = await db.scalar(select(User).where(User.uid == str(instance.owner_uid), User.is_deleted == 0))
    if owner is None:
        checkpoint.last_error = "run_identity_unavailable"
        checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        return {"polled": 1, "snapshots": 0, "failed": 1}
    try:
        initialize = not bool(checkpoint.initialized)
        request_payload = {
            "instance_id": str(instance.id),
            "subscriptions": _incremental_subscriptions(automation.events),
            "cursor": None if initialize else checkpoint.cursor,
            "limit": INCREMENTAL_EVENT_LIMIT,
        }
        if initialize:
            request_payload["initialize"] = True
        response = await bot_collaboration_client.resolve_incremental(
            db,
            user=owner,
            workspace_id=str(instance.plane_workspace_id),
            payload=request_payload,
        )
    except BotError as exc:
        checkpoint.last_error = str(exc.code)[:64]
        checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        if exc.code == "bot_collaboration_invalid_cursor":
            checkpoint.initialized = False
            checkpoint.cursor = None
            checkpoint.scan_cursor = None
            checkpoint.scan_id = None
        return {"polled": 1, "snapshots": 0, "failed": 1, "error": str(exc.code)}
    events = list(response.get("events") or [])
    if not checkpoint.initialized and events:
        checkpoint.last_error = "initial_watermark_returned_events"
        checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        return {"polled": 1, "snapshots": 0, "failed": 1}
    if not events:
        next_cursor = response.get("next_cursor")
        if next_cursor is not None:
            checkpoint.cursor = str(next_cursor)
        checkpoint.scan_cursor = None
        checkpoint.scan_id = None
        checkpoint.initialized = True
        checkpoint.last_success_at = now
        checkpoint.last_error = ""
        checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_POLL_SECONDS)
        checkpoint.updated_at = now
        return {"polled": 1, "snapshots": 0, "noop": True}

    scan_id = str(uuid.uuid4())
    allowed_event_keys = {
        str(entry.get("event_key") or "") for entry in automation.events or [] if isinstance(entry, dict)
    }
    try:
        async with db.begin_nested():
            for sequence, raw_event in enumerate(events, start=1):
                if str(raw_event.get("event_key") or "") not in allowed_event_keys:
                    raise BotError("bot_collaboration_unavailable", "增量事件不属于自动化订阅")
                event = _event_core(raw_event)
                cursor = str(raw_event["cursor"])
                snapshot, _snapshot_created = await _get_or_create_snapshot(
                    db,
                    instance_id=str(automation.instance_id),
                    event=event,
                    cursor=cursor,
                )
                work, _work_created = await _ensure_event_work(
                    db,
                    automation=automation,
                    checkpoint=checkpoint,
                    snapshot=snapshot,
                    cursor=cursor,
                    now=now,
                )
                work.scan_id = scan_id
                work.scan_sequence = sequence
                work.cursor = cursor
                work.updated_at = now
    except BotError as exc:
        checkpoint.last_error = str(exc.code)[:64]
        checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        return {"polled": 1, "snapshots": 0, "failed": 1, "error": str(exc.code)}
    checkpoint.scan_id = scan_id
    checkpoint.scan_cursor = str(response.get("next_cursor") or events[-1]["cursor"])
    checkpoint.initialized = True
    checkpoint.last_error = ""
    checkpoint.next_poll_at = now + timedelta(seconds=INCREMENTAL_POLL_SECONDS)
    checkpoint.updated_at = now
    await advance_checkpoint_for_page(
        db,
        automation_id=str(automation.id),
        generation=int(checkpoint.generation),
        now=now,
    )
    return {"polled": 1, "snapshots": len(events), "pending": bool(checkpoint.scan_cursor)}


async def advance_checkpoint_for_page(
    db: AsyncSession,
    *,
    automation_id: str,
    generation: int,
    now: datetime,
) -> None:
    """只沿连续成功前缀推进检查点；失败或部分成功保留剩余页游标。"""
    repository = BotAutomationRepository(db)
    checkpoint = await repository.get_checkpoint(str(automation_id), lock=True)
    if checkpoint is None or int(checkpoint.generation) != int(generation) or not checkpoint.scan_id:
        return
    events = await repository.list_scan_events(
        automation_id=str(automation_id),
        generation=int(generation),
        scan_id=str(checkpoint.scan_id),
    )
    prefix: list[BotAutomationEvent] = []
    for event in events:
        if event.status != "SUCCEEDED":
            break
        prefix.append(event)
    if prefix and prefix[-1].cursor:
        checkpoint.cursor = str(prefix[-1].cursor)
    if len(prefix) == len(events):
        if checkpoint.scan_cursor is not None:
            checkpoint.cursor = str(checkpoint.scan_cursor)
        checkpoint.scan_cursor = None
        checkpoint.scan_id = None
        checkpoint.last_success_at = now
        checkpoint.last_error = ""
        if len(events) >= INCREMENTAL_EVENT_LIMIT:
            checkpoint.next_poll_at = now
    else:
        blocked = events[len(prefix)]
        checkpoint.last_error = str(blocked.last_error or blocked.status.lower())[:64]
    checkpoint.updated_at = now


async def settle_automation_run(
    db: AsyncSession,
    *,
    run_id: str | None,
    item_id: str | None,
    outcome: str,
    now: datetime,
) -> int:
    """按 Run 终态更新事件工作项；成功前缀可推进，失败保留重试或阻塞。"""
    repository = BotAutomationRepository(db)
    events = await repository.list_events_for_run_or_item(
        run_id=run_id,
        item_id=item_id,
        lock=True,
    )
    affected: dict[str, int] = {}
    for event in events:
        if event.status not in {"PENDING", "RUNNING", "RETRYABLE"}:
            continue
        if run_id:
            event.run_id = str(run_id)
        if item_id:
            event.item_id = str(item_id)
        event.lease_expires_at = None
        event.updated_at = now
        if outcome == "completed":
            event.status = "SUCCEEDED"
            event.last_error = ""
        elif outcome == "cancelled":
            event.status = "FAILED"
            event.last_error = "run_cancelled"
        else:
            event.last_error = "run_failed"
            if int(event.attempts) >= INCREMENTAL_MAX_ATTEMPTS:
                event.status = "FAILED"
            else:
                event.status = "RETRYABLE"
                event.next_attempt_at = now + timedelta(seconds=INCREMENTAL_RETRY_SECONDS)
        affected[str(event.automation_id)] = int(event.generation)
    for automation_id, generation in affected.items():
        checkpoint = await repository.get_checkpoint(automation_id, lock=True)
        if checkpoint is not None and run_id:
            checkpoint.last_run_id = str(run_id)
            checkpoint.updated_at = now
        await advance_checkpoint_for_page(
            db,
            automation_id=automation_id,
            generation=generation,
            now=now,
        )
    return len(events)


async def bind_item_run(
    db: AsyncSession,
    *,
    item_id: str,
    run_id: str,
    now: datetime,
) -> None:
    """把刚创建的 Run 绑定到同一事项的自动化事件，排队恢复也走这里。"""
    events = await BotAutomationRepository(db).list_events_for_run_or_item(
        run_id=None,
        item_id=str(item_id),
        lock=True,
    )
    for event in events:
        event.run_id = str(run_id)
        if event.status in {"PENDING", "RETRYABLE"}:
            event.status = "RUNNING"
        event.lease_expires_at = None
        event.updated_at = now
