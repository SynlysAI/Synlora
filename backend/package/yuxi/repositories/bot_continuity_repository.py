"""持续协作事实层的 PostgreSQL 访问边界。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import (
    AgentRun,
    BotActivity,
    BotDecision,
    BotFinding,
    BotItem,
    BotRunLink,
    BotTaskBrief,
    BotThread,
    BotTurn,
    Message,
)


class BotContinuityRepository:
    """Thread、Turn、简报、Run 关联、发现、决定与活动的持久化查询。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_thread(self, thread_id: str, *, lock: bool = False) -> BotThread | None:
        statement = select(BotThread).where(BotThread.id == str(thread_id))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def get_thread_by_creation_request(
        self,
        *,
        instance_id: str,
        owner_uid: str,
        request_id: str,
    ) -> BotThread | None:
        return await self.db.scalar(
            select(BotThread).where(
                BotThread.instance_id == str(instance_id),
                BotThread.owner_uid == str(owner_uid),
                BotThread.creation_request_id == str(request_id),
            )
        )

    async def list_threads(self, *, instance_id: str, owner_uid: str, limit: int = 50) -> list[BotThread]:
        result = await self.db.execute(
            select(BotThread)
            .where(
                BotThread.instance_id == str(instance_id),
                BotThread.owner_uid == str(owner_uid),
            )
            .order_by(BotThread.updated_at.desc(), BotThread.id.desc())
            .limit(min(max(1, limit), 100))
        )
        return list(result.scalars().all())

    async def add_thread(self, thread: BotThread) -> BotThread:
        self.db.add(thread)
        await self.db.flush()
        return thread

    async def get_turn(self, turn_id: str) -> BotTurn | None:
        return await self.db.scalar(select(BotTurn).where(BotTurn.id == str(turn_id)))

    async def get_turn_by_request(self, *, thread_id: str, request_id: str) -> BotTurn | None:
        return await self.db.scalar(
            select(BotTurn).where(
                BotTurn.thread_id == str(thread_id),
                BotTurn.request_id == str(request_id),
            )
        )

    async def list_turns_desc(self, thread_id: str, *, limit: int = 20) -> list[BotTurn]:
        result = await self.db.execute(
            select(BotTurn)
            .where(BotTurn.thread_id == str(thread_id))
            .order_by(BotTurn.sequence.desc())
            .limit(min(max(1, limit), 100))
        )
        return list(result.scalars().all())

    async def next_turn_sequence(self, thread_id: str) -> int:
        latest = await self.db.scalar(
            select(BotTurn.sequence)
            .where(BotTurn.thread_id == str(thread_id))
            .order_by(BotTurn.sequence.desc())
            .limit(1)
        )
        return int(latest or 0) + 1

    async def add_turn(self, turn: BotTurn) -> BotTurn:
        self.db.add(turn)
        await self.db.flush()
        return turn

    async def get_brief(self, turn_id: str) -> BotTaskBrief | None:
        return await self.db.scalar(select(BotTaskBrief).where(BotTaskBrief.turn_id == str(turn_id)))

    async def add_brief(self, brief: BotTaskBrief) -> BotTaskBrief:
        self.db.add(brief)
        await self.db.flush()
        return brief

    async def get_run_link(self, run_id: str, *, lock: bool = False) -> BotRunLink | None:
        statement = select(BotRunLink).where(BotRunLink.run_id == str(run_id))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def add_run_link(self, link: BotRunLink) -> BotRunLink:
        self.db.add(link)
        await self.db.flush()
        return link

    async def list_run_links(self, thread_id: str, *, limit: int = 100) -> list[tuple[BotRunLink, dict[str, Any]]]:
        """按创建顺序读取 Thread 的运行关联，并投影真实 AgentRun 状态。"""
        result = await self.db.execute(
            select(
                BotRunLink,
                AgentRun.status,
                AgentRun.uid,
                AgentRun.request_id,
                AgentRun.started_at,
                AgentRun.finished_at,
                AgentRun.error_type,
                AgentRun.bot_interaction_kind,
                AgentRun.bot_interaction_revision,
                AgentRun.bot_interaction_expires_at,
                AgentRun.bot_interaction_idempotency_key,
                AgentRun.created_by_run_id,
            )
            .outerjoin(AgentRun, AgentRun.id == BotRunLink.run_id)
            .where(BotRunLink.thread_id == str(thread_id))
            .order_by(BotRunLink.created_at.asc(), BotRunLink.run_id.asc())
            .limit(min(max(1, limit), 500))
        )
        rows = []
        for (
            link,
            status,
            uid,
            request_id,
            started_at,
            finished_at,
            error_type,
            interaction_kind,
            interaction_revision,
            interaction_expires_at,
            interaction_idempotency_key,
            created_by_run_id,
        ) in result.all():
            rows.append(
                (
                    link,
                    {
                        "status": status,
                        "uid": uid,
                        "request_id": request_id,
                        "started_at": started_at,
                        "finished_at": finished_at,
                        "error_type": error_type,
                        "interaction_kind": interaction_kind,
                        "interaction_revision": interaction_revision,
                        "interaction_expires_at": interaction_expires_at,
                        "interaction_idempotency_key": interaction_idempotency_key,
                        "created_by_run_id": created_by_run_id,
                    },
                )
            )
        return rows

    async def get_run_snapshot(self, run_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        statement = select(
            AgentRun.id,
            AgentRun.uid,
            AgentRun.status,
            AgentRun.output_message_id,
            AgentRun.created_at,
            AgentRun.updated_at,
        ).where(AgentRun.id == str(run_id))
        if lock:
            statement = statement.with_for_update()
        row = (await self.db.execute(statement)).first()
        if row is None:
            return None
        return {
            "run_id": row.id,
            "uid": row.uid,
            "status": row.status,
            "output_message_id": row.output_message_id,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }

    async def get_turn_result_text(self, turn_id: str) -> str | None:
        """只从该 Turn 关联 Run 的权威输出消息读取结果，不回落到相邻 Run。"""
        result = await self.db.execute(
            select(AgentRun.id, AgentRun.output_message_id, Message.content)
            .join(BotRunLink, BotRunLink.run_id == AgentRun.id)
            .outerjoin(Message, Message.id == AgentRun.output_message_id)
            .where(
                BotRunLink.turn_id == str(turn_id),
                AgentRun.status == "completed",
            )
            .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
            .limit(1)
        )
        row = result.first()
        if row is None:
            return None
        if row.content is not None:
            return str(row.content)
        if not row.output_message_id:
            fallback = await self.db.scalar(
                select(Message.content)
                .where(
                    Message.run_id == row.id,
                    Message.role == "assistant",
                    Message.message_type == "text",
                )
                .order_by(Message.id.desc())
                .limit(1)
            )
            return str(fallback) if fallback else None
        return None

    async def get_finding_by_key(self, *, instance_id: str, idempotency_key: str) -> BotFinding | None:
        return await self.db.scalar(
            select(BotFinding).where(
                BotFinding.instance_id == str(instance_id),
                BotFinding.idempotency_key == str(idempotency_key),
            )
        )

    async def add_finding(self, finding: BotFinding) -> BotFinding:
        self.db.add(finding)
        await self.db.flush()
        return finding

    async def list_findings(self, thread_id: str, *, limit: int = 100) -> list[BotFinding]:
        result = await self.db.execute(
            select(BotFinding)
            .where(BotFinding.thread_id == str(thread_id))
            .order_by(BotFinding.created_at.asc(), BotFinding.id.asc())
            .limit(min(max(1, limit), 500))
        )
        return list(result.scalars().all())

    async def get_decision(
        self,
        decision_id: str,
        *,
        lock: bool = False,
    ) -> BotDecision | None:
        statement = select(BotDecision).where(BotDecision.id == str(decision_id))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def get_decision_by_request(self, *, instance_id: str, request_id: str) -> BotDecision | None:
        return await self.db.scalar(
            select(BotDecision).where(
                BotDecision.instance_id == str(instance_id),
                BotDecision.request_id == str(request_id),
            )
        )

    async def get_decision_by_resolution_request(
        self,
        *,
        instance_id: str,
        request_id: str,
    ) -> BotDecision | None:
        return await self.db.scalar(
            select(BotDecision).where(
                BotDecision.instance_id == str(instance_id),
                BotDecision.resolution_request_id == str(request_id),
            )
        )

    async def lock_resolution_request(self, *, instance_id: str, request_id: str) -> None:
        """在 PostgreSQL 上串行化同一提交幂等键跨决定的竞争。"""
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"bot-decision-resolve:{instance_id}:{request_id}"},
        )

    async def get_decision_by_subject(
        self,
        *,
        instance_id: str | None = None,
        subject_kind: str,
        subject_id: str,
        interaction_kind: str | None = None,
        pending_only: bool = False,
        lock: bool = False,
    ) -> BotDecision | None:
        statement = select(BotDecision).where(
            BotDecision.subject_kind == str(subject_kind),
            BotDecision.subject_id == str(subject_id),
        )
        if instance_id:
            statement = statement.where(BotDecision.instance_id == str(instance_id))
        if interaction_kind:
            statement = statement.where(BotDecision.interaction_kind == str(interaction_kind))
        if pending_only:
            statement = statement.where(BotDecision.status == "PENDING")
        statement = statement.order_by(BotDecision.created_at.desc(), BotDecision.id.desc()).limit(1)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(statement)

    async def list_decisions_by_thread(self, thread_id: str, *, limit: int = 100) -> list[BotDecision]:
        result = await self.db.execute(
            select(BotDecision)
            .where(BotDecision.thread_id == str(thread_id))
            .order_by(BotDecision.created_at.asc(), BotDecision.id.asc())
            .limit(min(max(1, limit), 500))
        )
        return list(result.scalars().all())

    async def list_decisions_by_run(self, run_id: str, *, limit: int = 100) -> list[BotDecision]:
        result = await self.db.execute(
            select(BotDecision)
            .where(BotDecision.run_id == str(run_id))
            .order_by(BotDecision.created_at.asc(), BotDecision.id.asc())
            .limit(min(max(1, limit), 500))
        )
        return list(result.scalars().all())

    async def add_decision(self, decision: BotDecision) -> BotDecision:
        self.db.add(decision)
        await self.db.flush()
        return decision

    async def get_activity_by_dedup(self, *, instance_id: str, dedup_key: str) -> BotActivity | None:
        return await self.db.scalar(
            select(BotActivity).where(
                BotActivity.instance_id == str(instance_id),
                BotActivity.dedup_key == str(dedup_key),
            )
        )

    async def add_activity(self, activity: BotActivity) -> BotActivity:
        try:
            async with self.db.begin_nested():
                self.db.add(activity)
                await self.db.flush()
        except IntegrityError:
            existing = await self.get_activity_by_dedup(
                instance_id=str(activity.instance_id),
                dedup_key=str(activity.dedup_key),
            )
            if existing is None:
                raise
            return existing
        return activity

    async def list_activities(
        self,
        thread_id: str,
        *,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[BotActivity]:
        result = await self.db.execute(
            select(BotActivity)
            .where(
                BotActivity.thread_id == str(thread_id),
                BotActivity.seq > int(after_seq),
            )
            .order_by(BotActivity.seq.asc())
            .limit(min(max(1, limit), 500))
        )
        return list(result.scalars().all())

    async def list_thread_tasks(self, thread_id: str) -> list[BotItem]:
        result = await self.db.execute(
            select(BotItem)
            .where(BotItem.bot_thread_id == str(thread_id))
            .order_by(BotItem.created_at.asc(), BotItem.id.asc())
        )
        return list(result.scalars().all())
