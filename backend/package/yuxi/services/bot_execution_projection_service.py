"""常驻 Bot 待启动队列与 Worker/Run 技术详情的只读投影。"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.agent_run_repository import AgentRunRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_service
from yuxi.storage.postgres.models_business import AgentRun, AgentRunAttempt, BotOutboxCall, User
from yuxi.utils.datetime_utils import format_utc_datetime

EXECUTION_DETAIL_SCHEMA_VERSION = "synlora-bot-execution-detail.v1"
EXECUTION_QUEUE_SCHEMA_VERSION = "synlora-bot-execution-queue.v1"
MAX_EXECUTION_ITEMS = 100
MAX_RUN_ATTEMPTS = 100
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SAFE_WORKER = re.compile(r"^[A-Za-z0-9._-]{1,96}$")
_TRIGGER_LABELS = {
    "DISPATCH": "用户派发",
    "SCHEDULE": "定时",
    "EVENT": "事件",
    "LOOK_AROUND": "四处看看",
    "MEMORY_UPKEEP": "夜间记忆整理",
}
_RUN_STATUS_LABELS = {
    "pending": "等待执行",
    "running": "执行中",
    "cancel_requested": "正在取消",
    "interrupted": "等待你的选择",
    "completed": "已完成",
    "failed": "未能完成",
    "cancelled": "已取消",
}
_ATTEMPT_OUTCOMES = frozenset(
    {
        "completed",
        "failed",
        "cancelled",
        "interrupted",
        "retry_released",
        "lease_expired",
    }
)
_ATTEMPT_OUTCOME_LABELS = {
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
    "interrupted": "等待你的选择",
    "retry_released": "已释放并等待重试",
    "lease_expired": "租约已过期",
    "open": "执行中",
    "unknown": "状态未知",
}
_QUEUE_REASONS = {
    "bot_grant_in_flight": ("waiting_capacity", "等待执行容量，系统会自动继续"),
    "bot_run_busy": ("waiting_capacity", "等待执行容量，系统会自动继续"),
    "bot_collaboration_delivery_busy": ("waiting_capacity", "等待执行容量，系统会自动继续"),
    "bot_request_conflict": ("waiting_retry", "运行准备冲突，系统会自动重试"),
    "bot_collaboration_request_conflict": ("waiting_retry", "运行准备冲突，系统会自动重试"),
    "bot_collaboration_delivery_unavailable": ("service_unavailable", "Plane 服务暂时不可用，系统会自动重试"),
    "bot_collaboration_catalog_unavailable": ("service_unavailable", "Plane 服务暂时不可用，系统会自动重试"),
    "bot_collaboration_unavailable": ("service_unavailable", "Plane 服务暂时不可用，系统会自动重试"),
    "plane_unavailable": ("service_unavailable", "Plane 服务暂时不可用，系统会自动重试"),
}


async def list_execution_queue(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    limit: int = MAX_EXECUTION_ITEMS,
) -> dict[str, Any]:
    """读取调用者可见实例的待启动队列，不返回排队载荷或意图。"""
    bot_service.require_enabled()
    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    rows = await BotRepository(db).list_queued_start_items(
        str(instance.id),
        limit=min(max(1, int(limit)), MAX_EXECUTION_ITEMS),
    )
    return {
        "schema_version": EXECUTION_QUEUE_SCHEMA_VERSION,
        "instance_id": str(instance.id),
        "items": [_queue_view(item, call) for item, call in rows],
    }


async def get_execution_detail(
    db: AsyncSession,
    *,
    user: User,
    item_id: str,
) -> dict[str, Any]:
    """读取事项的队列、Run 与不可变 Worker attempt 技术事实。"""
    bot_service.require_enabled()
    item = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
    queue = None
    if not item.run_id:
        call = await BotRepository(db).get_start_run_call(str(item.id))
        if call is not None:
            queue = _queue_view(item, call)
    run = None
    attempts: list[dict[str, Any]] = []
    truncated = False
    if item.run_id:
        run_row = await AgentRunRepository(db).get_run(str(item.run_id))
        if run_row is not None:
            run = _run_view(run_row)
            attempt_rows, truncated = await AgentRunRepository(db).list_recent_run_attempts(
                str(run_row.id),
                limit=MAX_RUN_ATTEMPTS,
            )
            attempts = [_attempt_view(row) for row in attempt_rows]
    return {
        "schema_version": EXECUTION_DETAIL_SCHEMA_VERSION,
        "item_id": str(item.id),
        "run_id": str(item.run_id or ""),
        "queue": queue,
        "run": run,
        "attempts": attempts,
        "attempts_truncated": truncated,
    }


def _queue_view(item: Any, call: BotOutboxCall) -> dict[str, Any]:
    """把外呼行转换为等待原因与重试事实，不输出 payload。"""
    raw_error = str(call.last_error or "")
    last_error_code = raw_error if _SAFE_CODE.match(raw_error) else ""
    if not raw_error:
        reason_code, reason = ("waiting_capacity", "等待执行容量，系统会自动继续")
    else:
        reason_code, reason = _QUEUE_REASONS.get(
            last_error_code,
            ("waiting_retry", "运行启动暂时未完成，系统会自动重试"),
        )
    requester = item.requester if isinstance(item.requester, dict) else {}
    requester_kind = str(requester.get("kind") or "")
    requester_label = str(requester.get("label") or "成员")[:120]
    source = str(item.source or "")
    return {
        "item_id": str(item.id),
        "trigger": {
            "code": source.lower(),
            "label": _TRIGGER_LABELS.get(source, "Bot 运行"),
        },
        "requester": {
            "kind": requester_kind if requester_kind in {"user", "automation", "event", "bot"} else "",
            "label": requester_label,
        },
        "queued_at": format_utc_datetime(call.created_at or item.created_at),
        "attempts": int(call.attempts or 0),
        "next_attempt_at": format_utc_datetime(call.next_attempt_at),
        "updated_at": format_utc_datetime(call.updated_at),
        "state": "waiting",
        "state_label": "等待执行",
        "reason_code": reason_code,
        "reason": reason,
        "last_error_code": last_error_code,
    }


def _run_view(run: AgentRun) -> dict[str, Any]:
    """投影 Run 的稳定状态与时间事实，不返回错误正文或运行时载荷。"""
    status = str(run.status or "pending")
    error_code = str(run.error_type or "")
    return {
        "run_id": str(run.id),
        "status_code": status if _SAFE_CODE.match(status) else "unknown",
        "status_label": _RUN_STATUS_LABELS.get(status, "状态未知"),
        "created_at": format_utc_datetime(run.created_at),
        "started_at": format_utc_datetime(run.started_at),
        "prepared_at": format_utc_datetime(run.prepared_at),
        "first_model_request_at": format_utc_datetime(run.first_model_request_at),
        "first_output_at": format_utc_datetime(run.first_output_at),
        "finished_at": format_utc_datetime(run.finished_at),
        "error_code": error_code if _SAFE_CODE.match(error_code) else "",
    }


def _attempt_view(attempt: AgentRunAttempt) -> dict[str, Any]:
    """投影不可变 attempt 的时间和结果分类，不返回 error_message。"""
    outcome = str(attempt.outcome or "")
    normalized_outcome = (
        outcome if outcome in _ATTEMPT_OUTCOMES else ("open" if attempt.finished_at is None else "unknown")
    )
    error_code = str(attempt.error_type or "")
    return {
        "attempt_no": int(attempt.attempt_no or 0),
        "worker": _worker_label(str(attempt.worker_id or "")),
        "started_at": format_utc_datetime(attempt.started_at),
        "heartbeat_at": format_utc_datetime(attempt.heartbeat_at),
        "lease_expires_at": format_utc_datetime(attempt.lease_expires_at),
        "finished_at": format_utc_datetime(attempt.finished_at),
        "outcome": normalized_outcome,
        "outcome_label": _ATTEMPT_OUTCOME_LABELS[normalized_outcome],
        "error_code": error_code if _SAFE_CODE.match(error_code) else "",
    }


def _worker_label(owner: str) -> str:
    """只保留 Worker 稳定身份前缀，去掉每次 attempt 的随机 token。"""
    identity = owner.split(":", 1)[0]
    return identity if _SAFE_WORKER.match(identity) else "worker"


__all__ = ["get_execution_detail", "list_execution_queue"]
