"""常驻 Bot 指标、抽检样本与告警状态的持久化查询。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import (
    AgentRun,
    BotAlertState,
    BotDispatchSample,
    BotInstance,
    BotItem,
    BotItemEvent,
)

FINISHED_RUN_STATUSES = ("completed", "failed", "cancelled", "interrupted")
DECISION_EVENT_TYPES = ("item.needs_you", "item.answered")


class BotObservationRepository:
    """提供观测口径的原始聚合查询；正文与提示词不进入查询结果。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def item_status_counts(self) -> dict[str, int]:
        """返回当前全部事项的状态分布。"""
        rows = await self.db.execute(select(BotItem.status, func.count(BotItem.id)).group_by(BotItem.status))
        return {str(status): int(count) for status, count in rows.all()}

    async def terminal_run_counts(self, *, since: datetime) -> dict[str, int]:
        """返回窗口内 Bot 运行的终态分布。"""
        rows = await self.db.execute(
            select(AgentRun.status, func.count(AgentRun.id))
            .join(BotItem, BotItem.run_id == AgentRun.id)
            .where(
                AgentRun.run_type == "bot",
                AgentRun.finished_at.is_not(None),
                AgentRun.finished_at >= since,
                AgentRun.status.in_(FINISHED_RUN_STATUSES),
            )
            .group_by(AgentRun.status)
        )
        return {str(status): int(count) for status, count in rows.all()}

    async def decision_events(
        self,
        *,
        since: datetime,
        until: datetime,
    ) -> list[tuple[str, str, datetime]]:
        """返回回答落在窗口内的决策事件，并补上窗口前创建的问题。"""
        answered_items = select(BotItemEvent.item_id).where(
            BotItemEvent.type == "item.answered",
            BotItemEvent.created_at >= since,
            BotItemEvent.created_at <= until,
        )
        rows = await self.db.execute(
            select(BotItemEvent.item_id, BotItemEvent.type, BotItemEvent.created_at)
            .where(
                BotItemEvent.item_id.in_(answered_items),
                BotItemEvent.type.in_(DECISION_EVENT_TYPES),
                BotItemEvent.created_at <= until,
            )
            .order_by(BotItemEvent.item_id.asc(), BotItemEvent.created_at.asc(), BotItemEvent.seq.asc())
        )
        return [(str(item_id), str(event_type), created_at) for item_id, event_type, created_at in rows.all()]

    async def model_usage_rows(self, *, since: datetime) -> list[tuple[str, str, int, int, int]]:
        """按实例与来源聚合窗口内模型用量。"""
        total = func.coalesce(AgentRun.token_usage["total"]["total_tokens"].as_integer(), 0)
        input_tokens = func.coalesce(AgentRun.token_usage["total"]["input_tokens"].as_integer(), 0)
        output_tokens = func.coalesce(AgentRun.token_usage["total"]["output_tokens"].as_integer(), 0)
        rows = await self.db.execute(
            select(
                BotItem.instance_id,
                BotItem.source,
                func.coalesce(func.sum(input_tokens), 0),
                func.coalesce(func.sum(output_tokens), 0),
                func.coalesce(func.sum(total), 0),
            )
            .join(AgentRun, AgentRun.id == BotItem.run_id)
            .where(AgentRun.run_type == "bot", AgentRun.finished_at >= since)
            .group_by(BotItem.instance_id, BotItem.source)
            .order_by(BotItem.instance_id.asc(), BotItem.source.asc())
        )
        return [
            (str(instance_id), str(source), int(input_count), int(output_count), int(total_count))
            for instance_id, source, input_count, output_count, total_count in rows.all()
        ]

    async def pending_bindings(self) -> list[tuple[str, datetime]]:
        """返回当前仍处于 PENDING_BINDING 的实例与最近进入该状态的时间。"""
        pending_since = func.coalesce(BotInstance.pending_binding_since, BotInstance.updated_at)
        rows = await self.db.execute(
            select(BotInstance.id, pending_since.label("pending_since"))
            .where(BotInstance.status == "PENDING_BINDING")
            .order_by(pending_since.asc())
        )
        return [(str(instance_id), pending_since_value) for instance_id, pending_since_value in rows.all()]

    async def dispatch_sample_counts(self, *, since: datetime) -> dict[str, int]:
        """返回窗口内人工派发抽检标签分布。"""
        rows = await self.db.execute(
            select(BotDispatchSample.label, func.count(BotDispatchSample.id))
            .where(BotDispatchSample.created_at >= since)
            .group_by(BotDispatchSample.label)
        )
        return {str(label): int(count) for label, count in rows.all()}

    async def get_sample_by_request(self, request_id: str) -> BotDispatchSample | None:
        """按请求幂等键读取人工抽检样本。"""
        return await self.db.scalar(select(BotDispatchSample).where(BotDispatchSample.request_id == str(request_id)))

    async def add_sample(self, sample: BotDispatchSample) -> BotDispatchSample:
        """写入一条人工抽检样本。"""
        self.db.add(sample)
        await self.db.flush()
        return sample

    async def get_alert_state_for_update(self, code: str) -> BotAlertState | None:
        """锁定并读取告警当前状态，供触发与恢复切换。"""
        return await self.db.scalar(select(BotAlertState).where(BotAlertState.code == str(code)).with_for_update())

    async def lock_alert(self, code: str) -> None:
        """事务级串行化同一告警，避免首行并发创建冲突。"""
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"bot-alert:{code}"},
        )

    async def add_alert_state(self, state: BotAlertState) -> BotAlertState:
        """创建告警状态行。"""
        self.db.add(state)
        await self.db.flush()
        return state
