"""旧计划导入与回滚的持久化查询。"""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import (
    BotPlanImport,
    BotPlanImportRequest,
)


class BotImportRepository:
    """封装旧计划导入请求与稳定映射。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def lock_request(self, request_id: str) -> None:
        """事务级串行化同一导入请求，避免并发重放生成不同结果。"""
        await self._lock(f"bot-plan-import-request:{request_id}")

    async def lock_plan(self, plan_id: str) -> None:
        """事务级串行化同一旧计划，保证实例与自动化只创建一次。"""
        await self._lock(f"bot-plan-import-plan:{plan_id}")

    async def _lock(self, lock_key: str) -> None:
        """只在 PostgreSQL 上取得事务级 advisory lock。"""
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": lock_key},
        )

    async def get_request(self, request_id: str) -> BotPlanImportRequest | None:
        """按调用方幂等键读取已完成的导入或回滚结果。"""
        return await self.db.scalar(
            select(BotPlanImportRequest).where(BotPlanImportRequest.request_id == str(request_id))
        )

    async def add_request(
        self,
        *,
        request_id: str,
        operation: str,
        request_hash: str,
        result: dict,
    ) -> BotPlanImportRequest:
        """记录一次已完成的导入或回滚结果，供相同请求重放。"""
        record = BotPlanImportRequest(
            request_id=str(request_id),
            operation=operation,
            request_hash=request_hash,
            result=result,
        )
        self.db.add(record)
        await self.db.flush()
        return record

    async def get_import_by_plan(self, plan_id: str) -> BotPlanImport | None:
        """按旧计划稳定标识读取迁移映射。"""
        return await self.db.scalar(select(BotPlanImport).where(BotPlanImport.plan_id == str(plan_id)))

    async def get_import_by_key(self, idempotency_key: str) -> BotPlanImport | None:
        """按幂等键读取迁移映射。"""
        return await self.db.scalar(select(BotPlanImport).where(BotPlanImport.idempotency_key == str(idempotency_key)))

    async def add_import(self, record: BotPlanImport) -> BotPlanImport:
        """写入旧计划到实例、自动化的稳定映射。"""
        self.db.add(record)
        await self.db.flush()
        return record
