"""协作 Bot 运行契约、提案引用与执行尝试的 PostgreSQL 访问边界。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.storage.postgres.models_business import (
    BotCollaborationProposal,
    BotExecutionAttempt,
    BotRunContractRevision,
)


class BotCollaborationRepository:
    """协作运行新增事实的读写；状态机与授权判断属于 service。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def add_contract_revision(self, row: BotRunContractRevision) -> BotRunContractRevision:
        """加入一条不可变契约修订并 flush。"""
        self.db.add(row)
        await self.db.flush()
        return row

    async def get_contract_revision(self, run_id: str, revision: int) -> BotRunContractRevision | None:
        """按运行与修订号读取一条契约。"""
        return await self.db.scalar(
            select(BotRunContractRevision).where(
                BotRunContractRevision.run_id == str(run_id),
                BotRunContractRevision.revision == int(revision),
            )
        )

    async def get_latest_contract_revision(self, run_id: str, *, lock: bool = False) -> BotRunContractRevision | None:
        """读取运行的最新契约修订。"""
        stmt = (
            select(BotRunContractRevision)
            .where(BotRunContractRevision.run_id == str(run_id))
            .order_by(BotRunContractRevision.revision.desc())
            .limit(1)
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def list_contract_revisions(self, run_id: str, *, limit: int = 100) -> list[BotRunContractRevision]:
        """按修订号倒序列出运行契约。"""
        result = await self.db.execute(
            select(BotRunContractRevision)
            .where(BotRunContractRevision.run_id == str(run_id))
            .order_by(BotRunContractRevision.revision.desc())
            .limit(min(max(1, limit), 100))
        )
        return list(result.scalars().all())

    async def get_proposal(self, proposal_row_id: str, *, lock: bool = False) -> BotCollaborationProposal | None:
        """按本地引用 ID 读取提案。"""
        stmt = select(BotCollaborationProposal).where(BotCollaborationProposal.id == str(proposal_row_id))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def get_proposal_by_plane_id(
        self,
        workspace_id: str,
        proposal_id: str,
        *,
        lock: bool = False,
    ) -> BotCollaborationProposal | None:
        """按 Plane 提案 ID 读取当前工作区的引用。"""
        stmt = select(BotCollaborationProposal).where(
            BotCollaborationProposal.workspace_id == str(workspace_id),
            BotCollaborationProposal.proposal_id == str(proposal_id),
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def get_proposal_by_plane_id_global(self, proposal_id: str) -> BotCollaborationProposal | None:
        """按 Plane 提案 UUID 定位引用；同一 UUID 不应跨工作区重复。"""
        return await self.db.scalar(
            select(BotCollaborationProposal).where(BotCollaborationProposal.proposal_id == str(proposal_id))
        )

    async def list_proposals(
        self,
        *,
        run_id: str | None = None,
        item_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
    ) -> list[BotCollaborationProposal]:
        """按运行或事项列出提案引用。"""
        stmt = select(BotCollaborationProposal)
        if run_id is not None:
            stmt = stmt.where(BotCollaborationProposal.run_id == str(run_id))
        if item_id is not None:
            stmt = stmt.where(BotCollaborationProposal.item_id == str(item_id))
        if statuses:
            stmt = stmt.where(BotCollaborationProposal.status.in_(statuses))
        result = await self.db.execute(
            stmt.order_by(BotCollaborationProposal.created_at.asc(), BotCollaborationProposal.id.asc())
        )
        return list(result.scalars().all())

    async def list_proposals_by_instance(
        self,
        instance_id: str,
        *,
        limit: int = 100,
    ) -> list[BotCollaborationProposal]:
        """按实例列出最近提案，供通用工作台按事项投影。"""
        result = await self.db.execute(
            select(BotCollaborationProposal)
            .where(BotCollaborationProposal.instance_id == str(instance_id))
            .order_by(BotCollaborationProposal.created_at.desc(), BotCollaborationProposal.id.desc())
            .limit(min(max(1, limit), 100))
        )
        return list(result.scalars().all())

    async def add_proposal(self, row: BotCollaborationProposal) -> BotCollaborationProposal:
        """加入一条提案引用并 flush。"""
        self.db.add(row)
        await self.db.flush()
        return row

    async def get_attempt(self, attempt_id: str, *, lock: bool = False) -> BotExecutionAttempt | None:
        """按尝试 ID 读取执行尝试。"""
        stmt = select(BotExecutionAttempt).where(BotExecutionAttempt.id == str(attempt_id))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def get_attempt_by_proposal(
        self,
        workspace_id: str,
        proposal_id: str,
        *,
        lock: bool = False,
    ) -> BotExecutionAttempt | None:
        """按 Plane 提案读取唯一执行尝试。"""
        stmt = select(BotExecutionAttempt).where(
            BotExecutionAttempt.workspace_id == str(workspace_id),
            BotExecutionAttempt.proposal_id == str(proposal_id),
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def list_attempts(
        self,
        *,
        run_id: str | None = None,
        proposal_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
    ) -> list[BotExecutionAttempt]:
        """按运行或提案列出执行尝试。"""
        stmt = select(BotExecutionAttempt)
        if run_id is not None:
            stmt = stmt.where(BotExecutionAttempt.run_id == str(run_id))
        if proposal_id is not None:
            stmt = stmt.where(BotExecutionAttempt.proposal_id == str(proposal_id))
        if statuses:
            stmt = stmt.where(BotExecutionAttempt.status.in_(statuses))
        result = await self.db.execute(
            stmt.order_by(BotExecutionAttempt.created_at.asc(), BotExecutionAttempt.id.asc())
        )
        return list(result.scalars().all())

    async def add_attempt(self, row: BotExecutionAttempt) -> BotExecutionAttempt:
        """加入一条执行尝试并 flush。"""
        self.db.add(row)
        await self.db.flush()
        return row

    async def list_due_attempts(
        self,
        *,
        now: datetime,
        run_id: str | None = None,
        limit: int = 20,
    ) -> list[BotExecutionAttempt]:
        """列出到期待恢复的执行尝试；实际领取由调用方行锁保证。"""
        stmt = select(BotExecutionAttempt).where(
            BotExecutionAttempt.status.in_(("QUEUED", "RUNNING")),
            BotExecutionAttempt.next_attempt_at <= now,
        )
        if run_id is not None:
            stmt = stmt.where(BotExecutionAttempt.run_id == str(run_id))
        result = await self.db.execute(
            stmt.order_by(BotExecutionAttempt.next_attempt_at.asc(), BotExecutionAttempt.id.asc()).limit(
                min(max(1, limit), 100)
            )
        )
        return list(result.scalars().all())
