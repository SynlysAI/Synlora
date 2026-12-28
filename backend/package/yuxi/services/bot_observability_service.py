"""常驻 Bot 指标聚合、人工抽检与阈值告警。"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_observation_repository import BotObservationRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_service
from yuxi.services.bot_config import (
    DISPATCH_SAMPLE_LABELS,
    DISPATCH_SAMPLE_REASONS,
    ITEM_STATUSES,
    UNATTENDED_ITEM_SOURCES,
    observation_window_hours,
    pending_binding_alert_seconds,
)
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotAlertState, BotDispatchSample, User
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive
from yuxi.utils.logging_config import logger

PENDING_BINDING_ALERT = "bot_instance_pending_binding"


def _percentile(values: list[float], percentile: float) -> float | None:
    """按最近秩计算百分位，避免为少量样本引入统计依赖。"""
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(percentile * len(ordered)) - 1))
    return round(ordered[index], 3)


def _decision_response_metrics(rows: list[tuple[str, str, datetime]]) -> dict[str, Any]:
    """配对同一事项的 needs_you 与 answered 事件，计算响应时长。"""
    opened: dict[str, datetime] = {}
    durations: list[float] = []
    for item_id, event_type, created_at in rows:
        if event_type == "item.needs_you":
            opened[item_id] = created_at
        elif event_type == "item.answered" and item_id in opened:
            seconds = (created_at - opened.pop(item_id)).total_seconds()
            if seconds >= 0:
                durations.append(seconds)
    return {
        "count": len(durations),
        "average_seconds": round(sum(durations) / len(durations), 3) if durations else None,
        "p95_seconds": _percentile(durations, 0.95),
    }


def evaluate_pending_binding_alert(
    metrics: dict[str, Any],
    *,
    threshold_seconds: int,
) -> dict[str, Any]:
    """按配置阈值计算长期 PENDING_BINDING 告警；恢复时自然收敛为 OK。"""
    pending = metrics.get("pending_binding") or {}
    oldest = pending.get("oldest_age_seconds")
    firing = bool(pending.get("count") and oldest is not None and oldest >= threshold_seconds)
    return {
        "code": PENDING_BINDING_ALERT,
        "status": "FIRING" if firing else "OK",
        "observed_value": {
            "count": int(pending.get("count") or 0),
            "oldest_age_seconds": int(oldest or 0),
            "instance_ids": list(pending.get("instance_ids") or []),
        },
        "threshold": {"seconds": int(threshold_seconds)},
    }


async def collect_metrics(
    db: AsyncSession,
    *,
    now: datetime | None = None,
    window_hours: int | None = None,
    pending_threshold_seconds: int | None = None,
) -> dict[str, Any]:
    """读取并计算当前可重复观测指标，不读取消息或记忆正文。"""
    moment = now or utc_now_naive()
    hours = int(window_hours or observation_window_hours())
    threshold = int(pending_threshold_seconds or pending_binding_alert_seconds())
    since = moment - timedelta(hours=hours)
    repository = BotObservationRepository(db)

    status_counts = {status: 0 for status in ITEM_STATUSES}
    status_counts.update(await repository.item_status_counts())
    terminal_counts = {
        "completed": 0,
        "failed": 0,
        "cancelled": 0,
        "interrupted": 0,
    }
    terminal_counts.update(await repository.terminal_run_counts(since=since))
    attempt_total = terminal_counts["completed"] + terminal_counts["failed"]
    decision_rows = await repository.decision_events(since=since, until=moment)

    usage = []
    usage_rows = await repository.model_usage_rows(since=since)
    for instance_id, source, input_tokens, output_tokens, total_tokens in usage_rows:
        usage.append(
            {
                "instance_id": instance_id,
                "source": source,
                "unattended": source in UNATTENDED_ITEM_SOURCES,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
            }
        )

    pending_rows = await repository.pending_bindings()
    ages = [
        (instance_id, max(0, int((moment - created_at).total_seconds()))) for instance_id, created_at in pending_rows
    ]
    pending_binding = {
        "count": len(ages),
        "oldest_age_seconds": max((age for _instance_id, age in ages), default=None),
        "instance_ids": [instance_id for instance_id, _age in ages[:20]],
    }

    sample_counts = {label: 0 for label in DISPATCH_SAMPLE_LABELS}
    sample_counts.update(await repository.dispatch_sample_counts(since=since))
    sample_total = sum(sample_counts.values())
    metrics = {
        "item_status": status_counts,
        "run_terminal": terminal_counts,
        "run_failure_rate": round(terminal_counts["failed"] / attempt_total, 6) if attempt_total else 0.0,
        "decision_response": _decision_response_metrics(decision_rows),
        "model_usage": usage,
        "pending_binding": pending_binding,
        "dispatch_accuracy": {
            "samples": sample_total,
            "accurate": sample_counts.get("accurate", 0),
            "inaccurate": sample_counts.get("inaccurate", 0),
            "accuracy_rate": (round(sample_counts.get("accurate", 0) / sample_total, 6) if sample_total else None),
        },
    }
    return {
        "schema_version": "synlora-bot-observability.v1",
        "observed_at": format_utc_datetime(moment),
        "window_hours": hours,
        "metrics": metrics,
        "alerts": [evaluate_pending_binding_alert(metrics, threshold_seconds=threshold)],
    }


async def record_dispatch_sample(
    db: AsyncSession,
    *,
    user: User,
    item_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """记录人工派发准确率抽检；幂等键冲突返回稳定错误。"""
    bot_service.require_enabled()
    request_id = str(payload.get("request_id") or "").strip()
    if not 8 <= len(request_id) <= 64:
        raise BotError("bot_invalid_request", "request_id 必须是 8 到 64 个字符")
    label = str(payload.get("label") or "")
    reason_code = str(payload.get("reason_code") or "")
    if label not in DISPATCH_SAMPLE_LABELS:
        raise BotError("bot_invalid_request", "label 只能是 accurate 或 inaccurate")
    if reason_code not in DISPATCH_SAMPLE_REASONS:
        raise BotError("bot_invalid_request", "reason_code 不合法")
    if label == "accurate" and reason_code in {"wrong_bot", "wrong_scope", "unclear_intent"}:
        raise BotError("bot_invalid_request", "准确样本不能使用错误原因")
    if label == "inaccurate" and reason_code == "correct_bot":
        raise BotError("bot_invalid_request", "错误样本不能使用 correct_bot")

    item = await BotRepository(db).get_item(str(item_id))
    if item is None:
        raise BotError("bot_item_not_found", "事项不存在")
    instance = await BotRepository(db).get_instance(str(item.instance_id))
    if instance is None:
        raise BotError("bot_item_not_found", "事项不存在")
    if not bot_service.can_manage_instance(instance, user):
        raise BotError("bot_forbidden", "只有启用者或对应工作区管理员可以抽检派发")

    repository = BotObservationRepository(db)
    existing = await repository.get_sample_by_request(request_id)
    if existing is not None:
        same_payload = (
            existing.item_id == str(item.id)
            and existing.label == label
            and existing.reason_code == reason_code
            and existing.reviewer_uid == str(user.uid)
        )
        if not same_payload:
            raise BotError("bot_request_conflict", "request_id 已被不同载荷复用")
        return _serialize_sample(existing)

    now = utc_now_naive()
    sample = BotDispatchSample(
        id=str(uuid.uuid4()),
        item_id=str(item.id),
        instance_id=str(item.instance_id),
        reviewer_uid=str(user.uid),
        label=label,
        reason_code=reason_code,
        request_id=request_id,
        created_at=now,
    )
    await repository.add_sample(sample)
    await db.commit()
    return _serialize_sample(sample)


def _serialize_sample(sample: BotDispatchSample) -> dict[str, Any]:
    """输出抽检结果，只包含标识、标签与时间。"""
    return {
        "sample_id": str(sample.id),
        "item_id": str(sample.item_id),
        "instance_id": str(sample.instance_id),
        "label": sample.label,
        "reason_code": sample.reason_code,
        "created_at": format_utc_datetime(sample.created_at),
    }


async def observe_once(*, now: datetime | None = None) -> dict[str, Any]:
    """后台周期观测：记录聚合值，仅在告警触发或恢复时切换状态并写安全日志。"""
    from yuxi.storage.postgres.manager import pg_manager

    moment = now or utc_now_naive()
    async with pg_manager.get_async_session_context() as db:
        report = await collect_metrics(db, now=moment)
        alert = report["alerts"][0]
        repository = BotObservationRepository(db)
        await repository.lock_alert(PENDING_BINDING_ALERT)
        state = await repository.get_alert_state_for_update(PENDING_BINDING_ALERT)
        previous = state.status if state is not None else "OK"
        target = alert["status"]
        if state is None:
            state = BotAlertState(
                code=PENDING_BINDING_ALERT,
                status=target,
                observed_value=alert["observed_value"],
                threshold=alert["threshold"],
                firing_since=moment if target == "FIRING" else None,
                resolved_at=None,
                observed_at=moment,
                changed_at=moment,
            )
            await repository.add_alert_state(state)
        else:
            state.status = target
            state.observed_value = alert["observed_value"]
            state.threshold = alert["threshold"]
            state.observed_at = moment
            if target != previous:
                state.changed_at = moment
                if target == "FIRING":
                    state.firing_since = moment
                    state.resolved_at = None
                else:
                    state.firing_since = None
                    state.resolved_at = moment
        await db.commit()

        observed = alert["observed_value"]
        threshold = alert["threshold"]["seconds"]
        if target == "FIRING" and previous != "FIRING":
            logger.warning(
                f"bot.alert.triggered code={PENDING_BINDING_ALERT} "
                f"count={observed['count']} oldest_seconds={observed['oldest_age_seconds']} "
                f"threshold_seconds={threshold} "
                f"instance_ids={','.join(observed['instance_ids'][:20])}"
            )
        elif target == "OK" and previous == "FIRING":
            logger.info(
                f"bot.alert.recovered code={PENDING_BINDING_ALERT} "
                f"count={observed['count']} threshold_seconds={threshold}"
            )
        else:
            logger.info(
                f"bot.observability code={PENDING_BINDING_ALERT} status={target} "
                f"count={observed['count']} oldest_seconds={observed['oldest_age_seconds']} "
                f"threshold_seconds={threshold}"
            )
    return report
