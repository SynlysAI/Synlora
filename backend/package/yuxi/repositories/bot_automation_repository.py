"""Bot 自动化事件快照、工作项与检查点的 PostgreSQL 访问边界。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import (
    BotAutomation,
    BotAutomationCheckpoint,
    BotAutomationEvent,
    BotEventSnapshot,
    BotInstance,
)


class BotAutomationRepository:
    """事件增量来源的幂等查询、锁定与页状态读取。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_snapshot(
        self,
        *,
        instance_id: str,
        dedup_key: str,
        lock: bool = False,
    ) -> BotEventSnapshot | None:
        statement = select(BotEventSnapshot).where(
            BotEventSnapshot.instance_id == str(instance_id),
            BotEventSnapshot.dedup_key == str(dedup_key),
        )
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def add_snapshot(self, snapshot: BotEventSnapshot) -> BotEventSnapshot:
        self.db.add(snapshot)
        await self.db.flush()
        return snapshot

    async def get_checkpoint(
        self,
        automation_id: str,
        *,
        lock: bool = False,
    ) -> BotAutomationCheckpoint | None:
        statement = select(BotAutomationCheckpoint).where(BotAutomationCheckpoint.automation_id == str(automation_id))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def add_checkpoint(self, checkpoint: BotAutomationCheckpoint) -> BotAutomationCheckpoint:
        self.db.add(checkpoint)
        await self.db.flush()
        return checkpoint

    async def list_pollable_automation_ids(self, *, now: datetime, limit: int = 100) -> list[str]:
        """列出到期或尚未初始化检查点的启用事件自动化。"""
        result = await self.db.execute(
            select(BotAutomation.id)
            .join(BotInstance, BotInstance.id == BotAutomation.instance_id)
            .outerjoin(
                BotAutomationCheckpoint,
                BotAutomationCheckpoint.automation_id == BotAutomation.id,
            )
            .where(
                BotAutomation.kind == "EVENT",
                BotAutomation.enabled.is_(True),
                BotInstance.status == "ACTIVE",
                BotInstance.archived_at.is_(None),
                or_(
                    BotAutomationCheckpoint.next_poll_at.is_(None),
                    BotAutomationCheckpoint.next_poll_at <= now,
                ),
            )
            .order_by(BotAutomation.updated_at.asc(), BotAutomation.id.asc())
            .limit(min(max(1, limit), 500))
        )
        return [str(value) for value in result.scalars().all()]

    async def get_event(
        self,
        *,
        automation_id: str,
        snapshot_id: str,
        generation: int,
        lock: bool = False,
    ) -> BotAutomationEvent | None:
        statement = select(BotAutomationEvent).where(
            BotAutomationEvent.automation_id == str(automation_id),
            BotAutomationEvent.snapshot_id == str(snapshot_id),
            BotAutomationEvent.generation == int(generation),
        )
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def get_event_by_id(self, event_id: str, *, lock: bool = False) -> BotAutomationEvent | None:
        statement = select(BotAutomationEvent).where(BotAutomationEvent.id == str(event_id))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def add_event(self, event: BotAutomationEvent) -> BotAutomationEvent:
        self.db.add(event)
        await self.db.flush()
        return event

    async def list_due_events(
        self,
        *,
        now: datetime,
        limit: int = 20,
        lock: bool = False,
    ) -> list[BotAutomationEvent]:
        """领取可启动或租约已过期的自动化事件工作项。"""
        statement = (
            select(BotAutomationEvent)
            .join(BotAutomation, BotAutomation.id == BotAutomationEvent.automation_id)
            .join(BotInstance, BotInstance.id == BotAutomationEvent.instance_id)
            .where(
                BotAutomation.enabled.is_(True),
                BotInstance.status == "ACTIVE",
                BotInstance.archived_at.is_(None),
                or_(
                    and_(
                        BotAutomationEvent.status.in_(("PENDING", "RETRYABLE")),
                        BotAutomationEvent.next_attempt_at <= now,
                    ),
                    and_(
                        BotAutomationEvent.status == "RUNNING",
                        BotAutomationEvent.lease_expires_at.is_not(None),
                        BotAutomationEvent.lease_expires_at <= now,
                    ),
                ),
            )
            .order_by(BotAutomationEvent.next_attempt_at.asc(), BotAutomationEvent.created_at.asc())
            .limit(min(max(1, limit), 200))
        )
        if lock:
            statement = statement.with_for_update(skip_locked=True, of=BotAutomationEvent)
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def list_scan_events(
        self,
        *,
        automation_id: str,
        generation: int,
        scan_id: str,
    ) -> list[BotAutomationEvent]:
        """按页内顺序读取当前扫描批次，供检查点局部推进。"""
        result = await self.db.execute(
            select(BotAutomationEvent)
            .where(
                BotAutomationEvent.automation_id == str(automation_id),
                BotAutomationEvent.generation == int(generation),
                BotAutomationEvent.scan_id == str(scan_id),
            )
            .order_by(BotAutomationEvent.scan_sequence.asc())
        )
        return list(result.scalars().all())

    async def list_unresolved_events(self, *, automation_id: str, generation: int) -> list[BotAutomationEvent]:
        result = await self.db.execute(
            select(BotAutomationEvent)
            .where(
                BotAutomationEvent.automation_id == str(automation_id),
                BotAutomationEvent.generation == int(generation),
                BotAutomationEvent.status.in_(("PENDING", "RUNNING", "RETRYABLE", "FAILED")),
            )
            .order_by(BotAutomationEvent.created_at.asc(), BotAutomationEvent.id.asc())
        )
        return list(result.scalars().all())

    async def list_events_for_run_or_item(
        self,
        *,
        run_id: str | None,
        item_id: str | None,
        lock: bool = False,
    ) -> list[BotAutomationEvent]:
        conditions = []
        if run_id:
            conditions.append(BotAutomationEvent.run_id == str(run_id))
        if item_id:
            conditions.append(BotAutomationEvent.item_id == str(item_id))
        if not conditions:
            return []
        statement = select(BotAutomationEvent).where(or_(*conditions))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def cancel_unresolved_before_generation(self, *, automation_id: str, generation: int) -> None:
        """配置范围改变时取消旧代尚未收敛的工作，旧快照仍保留审计。"""
        await self.db.execute(
            update(BotAutomationEvent)
            .where(
                BotAutomationEvent.automation_id == str(automation_id),
                BotAutomationEvent.generation < int(generation),
                BotAutomationEvent.status.in_(("PENDING", "RUNNING", "RETRYABLE")),
            )
            .values(
                status="CANCELLED",
                lease_expires_at=None,
                last_error="configuration_changed",
            )
        )
