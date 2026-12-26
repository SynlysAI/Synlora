"""Plane 会话事件后台投影循环。

读端点的懒投影依赖客户端轮询；本循环兜底在 run 终态后主动补投影，避免
Redis run 事件流（TTL 2 小时）过期后 durable 事件缺失。无 plane 会话时
每轮仅一次空查询。
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from time import monotonic

from sqlalchemy import func, select
from yuxi.services.plane_session_compat_service import AUTOMATION_EXTERNAL_RUN_ID_PREFIX
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import AgentRun, PlaneCompatRun
from yuxi.utils.datetime_utils import utc_now_naive
from yuxi.utils.logging_config import logger

POLL_SECONDS = 5.0
# 自动化 run 队列深度与终态分布的日志周期；日志即现有告警渠道的数据源
METRICS_INTERVAL_SECONDS = 60.0
METRICS_WINDOW = timedelta(hours=24)
# run 终态后仍保留的补投影窗口
RECENT_WINDOW = timedelta(minutes=10)


async def _project_once() -> None:
    """把活跃或刚结束的 plane run 的新事件投影为 durable v1 事件。"""
    from yuxi.services.plane_session_compat_service import PlaneSessionCompatService

    async with pg_manager.get_async_session_context() as db:
        result = await db.execute(
            select(PlaneCompatRun.thread_id)
            .join(AgentRun, AgentRun.id == PlaneCompatRun.current_run_id)
            .where((AgentRun.finished_at.is_(None)) | (AgentRun.finished_at >= utc_now_naive() - RECENT_WINDOW))
            .limit(200)
        )
        thread_ids = sorted({row for row in result.scalars()})
        if not thread_ids:
            return
        service = PlaneSessionCompatService(db)
        for thread_id in thread_ids:
            try:
                await service.project_pending_events(thread_id)
                await service.deliver_pending_artifacts(thread_id)
            except Exception as exc:
                logger.warning(f"plane projection failed: thread={thread_id} type={type(exc).__name__}")


async def _log_automation_metrics_once() -> None:
    """按来源汇总 Plane 自动化 run 的当前队列深度与近 24 小时（按完成时间）终态分布。"""
    automation_runs = PlaneCompatRun.external_run_id.like(f"{AUTOMATION_EXTERNAL_RUN_ID_PREFIX}%")
    async with pg_manager.get_async_session_context() as db:
        active = await db.execute(
            select(AgentRun.status, func.count())
            .join(PlaneCompatRun, PlaneCompatRun.current_run_id == AgentRun.id)
            .where(automation_runs, AgentRun.status.in_(("pending", "running", "cancel_requested")))
            .group_by(AgentRun.status)
        )
        finished = await db.execute(
            select(AgentRun.status, func.count())
            .join(PlaneCompatRun, PlaneCompatRun.current_run_id == AgentRun.id)
            .where(
                automation_runs,
                AgentRun.finished_at >= utc_now_naive() - METRICS_WINDOW,
                AgentRun.status.in_(("completed", "failed", "cancelled", "interrupted")),
            )
            .group_by(AgentRun.status)
        )
    active_counts = dict(active.all())
    finished_counts = dict(finished.all())
    logger.info(
        "plane.automation.metrics pending={} running={} cancel_requested={} completed_24h={} failed_24h={}"
        " cancelled_24h={} interrupted_24h={}",
        active_counts.get("pending", 0),
        active_counts.get("running", 0),
        active_counts.get("cancel_requested", 0),
        finished_counts.get("completed", 0),
        finished_counts.get("failed", 0),
        finished_counts.get("cancelled", 0),
        finished_counts.get("interrupted", 0),
    )


async def plane_projection_loop() -> None:
    """常驻循环：周期性投影，单轮失败不中断。"""
    last_metrics_at = monotonic()
    while True:
        try:
            await _project_once()
        except Exception as exc:
            logger.warning(f"plane projection loop iteration failed: type={type(exc).__name__}")
        if monotonic() - last_metrics_at >= METRICS_INTERVAL_SECONDS:
            last_metrics_at = monotonic()
            try:
                await _log_automation_metrics_once()
            except Exception as exc:
                logger.warning(f"plane automation metrics failed: type={type(exc).__name__}")
            try:
                from yuxi.services.bot_observability_service import observe_once as observe_bot_metrics_once

                await observe_bot_metrics_once()
            except Exception as exc:
                logger.warning(f"bot observability failed: type={type(exc).__name__}")
        await asyncio.sleep(POLL_SECONDS)


async def start_plane_projection_loop(app) -> None:
    """启动后台投影任务（幂等）。"""
    if getattr(app.state, "plane_projection_task", None) is not None:
        return
    app.state.plane_projection_task = asyncio.create_task(plane_projection_loop())
    logger.info("plane session projection loop started")


async def stop_plane_projection_loop(app) -> None:
    """停止后台投影任务。"""
    task = getattr(app.state, "plane_projection_task", None)
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    app.state.plane_projection_task = None
    logger.info("plane session projection loop stopped")
