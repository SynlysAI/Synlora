"""常驻 Bot 账本的 PostgreSQL 访问边界：实例、事项、事件、自动化、记忆与重试队列。"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, func, literal, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import (
    AGENT_RUN_TERMINAL_STATUSES,
    AgentRun,
    BotAutomation,
    BotDefinitionRevision,
    BotDispatchSample,
    BotExecutionAttempt,
    BotInstance,
    BotItem,
    BotItemEvent,
    BotMemory,
    BotMemoryRevision,
    BotOutboxCall,
    BotWorkspaceOperation,
)
from yuxi.utils.datetime_utils import utc_now_naive

MAX_PAGE_SIZE = 100


def encode_cursor(payload: dict[str, Any]) -> str:
    """把关键集游标编码为不透明字符串。"""
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None) -> dict[str, Any] | None:
    """解析关键集游标；非法游标返回 None，由调用方按缺省处理。"""
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, TypeError):
        return None
    return payload if isinstance(payload, dict) else None


class BotRepository:
    """账本表的读写；可见性与状态机判断属于 service。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    # ------------------------------------------------------------------ 实例
    async def get_instance(self, instance_id: str, *, lock: bool = False) -> BotInstance | None:
        stmt = select(BotInstance).where(BotInstance.id == str(instance_id))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def get_instance_by_scope(
        self, *, bot_slug: str, scope_key: str, plane_workspace_key: str
    ) -> BotInstance | None:
        return await self.db.scalar(
            select(BotInstance).where(
                BotInstance.bot_slug == bot_slug,
                BotInstance.scope_key == scope_key,
                BotInstance.plane_workspace_key == plane_workspace_key,
            )
        )

    async def get_instance_by_creation_request(self, request_id: str) -> BotInstance | None:
        return await self.db.scalar(select(BotInstance).where(BotInstance.creation_request_id == str(request_id)))

    async def has_instances_for_bot_slug(self, bot_slug: str) -> bool:
        """判断一个智能体 slug 是否仍被常驻实例引用。"""
        return (
            await self.db.scalar(select(BotInstance.id).where(BotInstance.bot_slug == str(bot_slug)).limit(1))
            is not None
        )

    async def list_archived_instances_for_scope(self, *, bot_slug: str, scope_key: str) -> list[BotInstance]:
        """列出同一作用域内已移除的实例，供再次启用时复用原历史。"""
        result = await self.db.execute(
            select(BotInstance)
            .where(
                BotInstance.bot_slug == bot_slug,
                BotInstance.scope_key == scope_key,
                BotInstance.archived_at.is_not(None),
            )
            .order_by(BotInstance.archived_at.desc(), BotInstance.id.desc())
        )
        return list(result.scalars().all())

    async def add_instance(self, instance: BotInstance) -> BotInstance:
        self.db.add(instance)
        await self.db.flush()
        return instance

    # ------------------------------------------------------------ 定义修订
    async def get_definition_revision(self, agent_slug: str, revision: str) -> BotDefinitionRevision | None:
        """按 Agent 与修订哈希读取一份定义快照。"""
        return await self.db.scalar(
            select(BotDefinitionRevision).where(
                BotDefinitionRevision.agent_slug == str(agent_slug),
                BotDefinitionRevision.revision == str(revision),
            )
        )

    async def list_definition_revisions(self, agent_slug: str, *, limit: int = 100) -> list[BotDefinitionRevision]:
        """按发布时间倒序列出 Agent 的已发布修订。"""
        rows = await self.db.execute(
            select(BotDefinitionRevision)
            .where(BotDefinitionRevision.agent_slug == str(agent_slug))
            .order_by(BotDefinitionRevision.published_at.desc(), BotDefinitionRevision.id.desc())
            .limit(limit)
        )
        return list(rows.scalars().all())

    async def add_definition_revision(self, row: BotDefinitionRevision) -> BotDefinitionRevision:
        """把一条修订快照加入当前事务并 flush。"""
        self.db.add(row)
        await self.db.flush()
        return row

    async def list_instances_by_ids(self, instance_ids: list[str]) -> list[BotInstance]:
        if not instance_ids:
            return []
        result = await self.db.execute(select(BotInstance).where(BotInstance.id.in_(instance_ids)))
        return list(result.scalars().all())

    async def list_instances_for_workspace(self, workspace_id: str) -> list[BotInstance]:
        result = await self.db.execute(
            select(BotInstance)
            .where(BotInstance.plane_workspace_id == str(workspace_id))
            .order_by(BotInstance.created_at.desc(), BotInstance.id.desc())
        )
        return list(result.scalars().all())

    async def list_owned_workspace_instances(self, *, owner_uid: str) -> list[BotInstance]:
        """列出本人启用的工作区实例，确保账号尚未回填链接时也能看到自己的配置。"""
        result = await self.db.execute(
            select(BotInstance).where(
                BotInstance.owner_uid == str(owner_uid),
                BotInstance.visibility == "workspace",
            )
        )
        return list(result.scalars().all())

    async def list_candidate_instances(
        self,
        *,
        uid: str,
        department_ids: list[int],
    ) -> list[BotInstance]:
        """按 Synlora 自身作用域列出候选实例：本人个人实例与本人所属团队实例。

        团队候选同时覆盖已生效的范围快照（``team_member_uids``）与存量部门、成员名单：
        读取只用本地快照，账号映射失效时快照成员仍要能看见实例。
        工作区实例绑定 Plane 工作区，可见性由 Plane ``authorize-ask`` 判定，不在这里放行。
        """
        conditions = [and_(BotInstance.owner_uid == uid, BotInstance.visibility == "personal")]
        team_conditions = [
            BotInstance.team_user_uids.op("@>")([uid]),
            BotInstance.team_member_uids.op("@>")([uid]),
        ]
        if department_ids:
            team_conditions.append(
                or_(*[BotInstance.team_department_ids.op("@>")([int(dept)]) for dept in department_ids])
            )
        conditions.append(and_(BotInstance.visibility == "team", or_(*team_conditions)))
        result = await self.db.execute(
            select(BotInstance).where(or_(*conditions)).order_by(BotInstance.created_at.desc())
        )
        return list(result.scalars().all())

    async def counts_for_instances(
        self,
        instance_ids: list[str],
        *,
        requester_uid: str | None = None,
    ) -> dict[str, dict[str, int]]:
        """按实例统计事项状态；指定用户时只把本人的待决策计入待你处理。"""
        counts = {
            instance_id: {"needs_you": 0, "in_progress": 0, "suggested": 0, "planned": 0}
            for instance_id in instance_ids
        }
        if not instance_ids:
            return counts
        conditions = [BotItem.instance_id.in_(instance_ids), BotItem.status != "CLOSED"]
        if requester_uid:
            decision_actor = func.coalesce(
                BotItem.decision["required_actor_uid"].as_string(),
                BotItem.requester["uid"].as_string(),
            )
            conditions.append(
                or_(
                    BotItem.status != "NEEDS_YOU",
                    decision_actor == str(requester_uid),
                )
            )
        result = await self.db.execute(
            select(BotItem.instance_id, BotItem.status, func.count(BotItem.id))
            .where(*conditions)
            .group_by(BotItem.instance_id, BotItem.status)
        )
        mapping = {
            "NEEDS_YOU": "needs_you",
            "IN_PROGRESS": "in_progress",
            "SUGGESTED": "suggested",
            "PLANNED": "planned",
        }
        for instance_id, status, total in result.all():
            key = mapping.get(str(status))
            if key:
                counts[str(instance_id)][key] = int(total)
        return counts

    # ------------------------------------------------------------------ 事项
    async def get_item(self, item_id: str, *, lock: bool = False) -> BotItem | None:
        stmt = select(BotItem).where(BotItem.id == str(item_id))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def get_item_by_creation_request(self, request_id: str) -> BotItem | None:
        return await self.db.scalar(select(BotItem).where(BotItem.creation_request_id == str(request_id)))

    async def add_item(self, item: BotItem) -> BotItem:
        self.db.add(item)
        await self.db.flush()
        return item

    async def list_items(
        self,
        *,
        instance_ids: list[str],
        status: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> list[BotItem]:
        if not instance_ids:
            return []
        stmt = select(BotItem).where(BotItem.instance_id.in_(instance_ids))
        if status:
            stmt = stmt.where(BotItem.status == status)
        payload = decode_cursor(cursor)
        if payload and payload.get("updated_at") and payload.get("id"):
            stmt = stmt.where(
                or_(
                    BotItem.updated_at < datetime.fromisoformat(str(payload["updated_at"])),
                    and_(
                        BotItem.updated_at == datetime.fromisoformat(str(payload["updated_at"])),
                        BotItem.id < str(payload["id"]),
                    ),
                )
            )
        stmt = stmt.order_by(BotItem.updated_at.desc(), BotItem.id.desc()).limit(min(max(1, limit), MAX_PAGE_SIZE))
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def list_overview_items(
        self,
        *,
        instance_ids: list[str],
        status: str,
        actor_uid: str,
        limit: int = 20,
        cursor: str | None = None,
    ) -> list[BotItem]:
        """读取当前用户负责的一页跨实例事项；多取一条用于判断下一页。"""
        if not instance_ids:
            return []
        stmt = select(BotItem).where(BotItem.instance_id.in_(instance_ids), BotItem.status == status)
        if status == "NEEDS_YOU":
            decision_actor = func.coalesce(
                BotItem.decision["required_actor_uid"].as_string(),
                BotItem.requester["uid"].as_string(),
            )
            stmt = stmt.where(decision_actor == str(actor_uid))
        else:
            stmt = stmt.join(AgentRun, AgentRun.id == BotItem.run_id).where(AgentRun.uid == str(actor_uid))
        payload = decode_cursor(cursor)
        if payload and payload.get("updated_at") and payload.get("id"):
            try:
                updated_at = datetime.fromisoformat(str(payload["updated_at"]))
            except ValueError:
                updated_at = None
            if updated_at is not None:
                stmt = stmt.where(
                    or_(
                        BotItem.updated_at < updated_at,
                        and_(
                            BotItem.updated_at == updated_at,
                            BotItem.id < str(payload["id"]),
                        ),
                    )
                )
        stmt = stmt.order_by(BotItem.updated_at.desc(), BotItem.id.desc()).limit(min(max(1, limit), MAX_PAGE_SIZE + 1))
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def list_chat_items(
        self,
        *,
        instance_id: str,
        requester_uid: str,
        limit: int = 50,
        completed_only: bool = False,
    ) -> list[BotItem]:
        """按时间正序读取某个提问者在实例主对话中的派发事项。"""
        stmt = select(BotItem).where(
            BotItem.instance_id == str(instance_id),
            BotItem.source == "DISPATCH",
            BotItem.requester["uid"].as_string() == str(requester_uid),
        )
        if completed_only:
            stmt = stmt.where(
                BotItem.status == "CLOSED",
                BotItem.closed_reason == "completed",
            )
        result = await self.db.execute(
            stmt.order_by(BotItem.created_at.desc(), BotItem.id.desc()).limit(min(max(1, limit), MAX_PAGE_SIZE))
        )
        return list(reversed(result.scalars().all()))

    async def find_recent_dedup_item(self, *, instance_id: str, dedup_key: str, since: datetime) -> BotItem | None:
        """同一实例内 24 小时去重窗口中是否已有同键事项。"""
        # 四处看看的去重键在完成时写入，用完成时间（updated_at）判断窗口；
        # 事件去重仍以事件发生时间（created_at）为准。
        window_column = BotItem.updated_at if dedup_key.startswith("lookaround:") else BotItem.created_at
        return await self.db.scalar(
            select(BotItem)
            .where(
                BotItem.instance_id == str(instance_id),
                BotItem.dedup_key == dedup_key,
                window_column >= since,
            )
            .order_by(window_column.desc())
            .limit(1)
        )

    async def lock_dedup_key(self, *, instance_id: str, dedup_key: str) -> None:
        """事务级锁住同一实例的去重键，避免并发事件同时通过存在性检查。"""
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"bot-dedup:{instance_id}:{dedup_key}"},
        )

    async def lock_user_runs(self, uid: str) -> None:
        """事务级串行化同一用户的 Bot 起跑，保证全局并发上限不会被并发请求绕过。"""
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"bot-user-runs:{uid}"},
        )

    async def lock_instance_runs(self, instance_id: str) -> None:
        """事务级串行化同一实例的并发检查与起跑，避免多个请求同时穿过额度。"""
        if self.db.bind is None or self.db.bind.dialect.name != "postgresql":
            return
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"bot-instance-runs:{instance_id}"},
        )

    async def count_active_runs(self, instance_id: str) -> int:
        """实例当前未终结的 Run 条数；等待中断已由 AgentRun 终结，不占容量。"""
        total = await self.db.scalar(
            select(func.count(BotItem.id))
            .join(AgentRun, AgentRun.id == BotItem.run_id)
            .where(
                BotItem.instance_id == str(instance_id),
                BotItem.run_id.is_not(None),
                AgentRun.status.notin_(AGENT_RUN_TERMINAL_STATUSES),
            )
        )
        return int(total or 0)

    async def count_active_runs_for_user(self, uid: str) -> int:
        """用户当前未终结的一等 Bot 运行条数，用于全局并发上限。"""
        total = await self.db.scalar(
            select(func.count(BotItem.id))
            .join(AgentRun, AgentRun.id == BotItem.run_id)
            .where(
                AgentRun.uid == str(uid),
                AgentRun.run_type == "bot",
                AgentRun.status.notin_(AGENT_RUN_TERMINAL_STATUSES),
            )
        )
        return int(total or 0)

    async def item_for_memory_revision(self, instance_id: str, revision: int) -> BotItem | None:
        """按 ``memory.updated`` 事件查找产生指定修订的事项，供审阅事件挂靠。"""
        events = await self.db.scalars(
            select(BotItemEvent)
            .where(BotItemEvent.instance_id == str(instance_id), BotItemEvent.type == "memory.updated")
            .order_by(BotItemEvent.seq.desc())
            .limit(500)
        )
        for event in events:
            payload = event.payload if isinstance(event.payload, dict) else {}
            try:
                matches = int(payload.get("revision") or 0) == int(revision)
            except (TypeError, ValueError):
                matches = False
            if matches:
                return await self.get_item(str(event.item_id))
        return None

    async def latest_memory_reviewed_revision(self, instance_id: str) -> int:
        """返回最近一次确认审阅的修订号；没有确认时返回 0。"""
        events = await self.db.scalars(
            select(BotItemEvent)
            .where(BotItemEvent.instance_id == str(instance_id), BotItemEvent.type == "memory.reviewed")
            .order_by(BotItemEvent.seq.desc())
            .limit(50)
        )
        for event in events:
            payload = event.payload if isinstance(event.payload, dict) else {}
            try:
                return int(payload.get("revision") or 0)
            except (TypeError, ValueError):
                continue
        return 0

    async def count_unattended_runs_since(self, instance_id: str, since: datetime) -> int:
        """实例自 ``since`` 起已发起的无值守运行条数（每日配额）。"""
        total = await self.db.scalar(
            select(func.count(BotItem.id)).where(
                BotItem.instance_id == str(instance_id),
                BotItem.source.in_(("SCHEDULE", "EVENT", "LOOK_AROUND", "MEMORY_UPKEEP")),
                BotItem.created_at >= since,
                BotItem.run_id.is_not(None),
            )
        )
        return int(total or 0)

    async def count_active_unattended_runs(self, instance_id: str) -> int:
        """实例当前未终结的无值守运行条数（到期时已有无值守在跑即跳过）。"""
        total = await self.db.scalar(
            select(func.count(BotItem.id))
            .join(AgentRun, AgentRun.id == BotItem.run_id)
            .where(
                BotItem.instance_id == str(instance_id),
                BotItem.run_id.is_not(None),
                BotItem.source.in_(("SCHEDULE", "EVENT", "LOOK_AROUND", "MEMORY_UPKEEP")),
                AgentRun.status.notin_(AGENT_RUN_TERMINAL_STATUSES),
            )
        )
        return int(total or 0)

    async def list_items_with_active_runs(self, *, limit: int = 100) -> list[BotItem]:
        """列出可能仍需按 Run 事实投影的事项，供崩溃恢复与兜底收敛使用。"""
        result = await self.db.execute(
            select(BotItem)
            .where(BotItem.run_id.is_not(None), BotItem.status.in_(("PLANNED", "IN_PROGRESS", "NEEDS_YOU")))
            .order_by(BotItem.updated_at.asc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_items_by_status(self, status: str, *, limit: int = 100) -> list[BotItem]:
        """按状态列出事项（跨实例），供决策过期等全局收敛使用。"""
        result = await self.db.execute(
            select(BotItem)
            .where(BotItem.status == status)
            .order_by(BotItem.updated_at.asc())
            .limit(min(max(1, limit), MAX_PAGE_SIZE))
        )
        return list(result.scalars().all())

    async def list_runs(
        self,
        *,
        instance_ids: list[str],
        status: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> list[BotItem]:
        """运行列表以事项携带任务引用，状态只按 AgentRun 过滤。"""
        if not instance_ids:
            return []
        stmt = (
            select(BotItem)
            .outerjoin(AgentRun, AgentRun.id == BotItem.run_id)
            .where(BotItem.instance_id.in_(instance_ids), BotItem.run_id.is_not(None))
        )
        if status:
            normalized = str(status).strip().lower()
            mapped = ("running", "cancel_requested") if normalized == "running" else (normalized,)
            # 只对没有任何 AgentRun 的改造前历史行保留旧投影过滤。
            stmt = stmt.where(
                or_(
                    AgentRun.status.in_(mapped),
                    and_(AgentRun.id.is_(None), BotItem.run_status.in_(mapped)),
                )
            )
        payload = decode_cursor(cursor)
        if payload and payload.get("created_at") and payload.get("id"):
            created_at = datetime.fromisoformat(str(payload["created_at"]))
            stmt = stmt.where(
                or_(
                    BotItem.created_at < created_at,
                    and_(BotItem.created_at == created_at, BotItem.id < str(payload["id"])),
                )
            )
        stmt = stmt.order_by(BotItem.created_at.desc(), BotItem.id.desc()).limit(min(max(1, limit), MAX_PAGE_SIZE))
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------ 事件
    async def get_event_by_source_key(self, source_key: str) -> BotItemEvent | None:
        """按幂等源键读取事项事件，供用户动作重放判断。"""
        return await self.db.scalar(select(BotItemEvent).where(BotItemEvent.source_key == str(source_key)))

    async def append_event(
        self,
        *,
        item_id: str,
        instance_id: str,
        event_type: str,
        payload: dict[str, Any],
        source_key: str | None = None,
    ) -> BotItemEvent | None:
        """追加一条事项事件；带幂等源键的重复投影返回 None。"""
        if source_key:
            existing = await self.db.scalar(select(BotItemEvent.seq).where(BotItemEvent.source_key == source_key))
            if existing is not None:
                return None
        event = BotItemEvent(
            item_id=str(item_id),
            instance_id=str(instance_id),
            type=event_type,
            payload=payload or {},
            source_key=source_key,
            created_at=utc_now_naive(),
        )
        try:
            async with self.db.begin_nested():
                self.db.add(event)
                await self.db.flush()
        except IntegrityError:
            # 并发投影撞上幂等源键唯一约束：按已存在处理，不改写既有事件。
            return None
        return event

    async def list_events_after(
        self,
        *,
        instance_ids: list[str],
        after_seq: int = 0,
        limit: int = 500,
    ) -> list[BotItemEvent]:
        if not instance_ids:
            return []
        result = await self.db.execute(
            select(BotItemEvent)
            .where(BotItemEvent.instance_id.in_(instance_ids), BotItemEvent.seq > int(after_seq))
            .order_by(BotItemEvent.seq.asc())
            .limit(min(max(1, limit), 500))
        )
        return list(result.scalars().all())

    async def list_item_events(
        self,
        item_id: str,
        *,
        after_seq: int = 0,
        limit: int = 200,
        tail: bool = False,
    ) -> list[BotItemEvent]:
        bounded_limit = min(max(1, limit), 500)
        statement = select(BotItemEvent).where(BotItemEvent.item_id == str(item_id), BotItemEvent.seq > int(after_seq))
        if tail and not after_seq:
            result = await self.db.execute(statement.order_by(BotItemEvent.seq.desc()).limit(bounded_limit))
            return list(reversed(result.scalars().all()))
        result = await self.db.execute(statement.order_by(BotItemEvent.seq.asc()).limit(bounded_limit))
        return list(result.scalars().all())

    # ------------------------------------------------------------------ 自动化
    async def get_automation(self, automation_id: str, *, lock: bool = False) -> BotAutomation | None:
        stmt = select(BotAutomation).where(BotAutomation.id == str(automation_id))
        if lock:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def get_automation_by_creation_request(self, request_id: str) -> BotAutomation | None:
        return await self.db.scalar(select(BotAutomation).where(BotAutomation.creation_request_id == str(request_id)))

    async def add_automation(self, automation: BotAutomation) -> BotAutomation:
        self.db.add(automation)
        await self.db.flush()
        return automation

    async def list_automations(self, instance_id: str) -> list[BotAutomation]:
        result = await self.db.execute(
            select(BotAutomation)
            .where(BotAutomation.instance_id == str(instance_id))
            .order_by(BotAutomation.created_at.asc(), BotAutomation.id.asc())
        )
        return list(result.scalars().all())

    async def list_business_automations(self, instance_id: str) -> list[BotAutomation]:
        """列出业务自动化；记忆维护计划不属于业务自动化。"""
        result = await self.db.execute(
            select(BotAutomation)
            .where(
                BotAutomation.instance_id == str(instance_id),
                BotAutomation.kind != "MEMORY_UPKEEP",
            )
            .order_by(BotAutomation.created_at.asc(), BotAutomation.id.asc())
        )
        return list(result.scalars().all())

    async def list_memory_maintenance_plans(self, instance_id: str) -> list[BotAutomation]:
        """列出实例的全部记忆维护计划（含已暂停的存量行）。"""
        result = await self.db.execute(
            select(BotAutomation)
            .where(
                BotAutomation.instance_id == str(instance_id),
                BotAutomation.kind == "MEMORY_UPKEEP",
            )
            .order_by(BotAutomation.created_at.asc(), BotAutomation.id.asc())
        )
        return list(result.scalars().all())

    async def advance_memory_maintenance_watermark(self, instance_id: str, *, checked_through: datetime) -> None:
        """把实例全部记忆维护计划的水位推进到本次检查位置。"""
        await self.db.execute(
            update(BotAutomation)
            .where(
                BotAutomation.instance_id == str(instance_id),
                BotAutomation.kind == "MEMORY_UPKEEP",
                or_(BotAutomation.last_run_at.is_(None), BotAutomation.last_run_at < checked_through),
            )
            .values(last_run_at=checked_through)
        )

    async def list_paused_memory_maintenance_plans(self) -> list[BotAutomation]:
        """列出实例开关仍开启但被暂停的记忆维护计划（含升级前的存量行）。"""
        result = await self.db.execute(
            select(BotAutomation)
            .join(BotInstance, BotInstance.id == BotAutomation.instance_id)
            .where(
                BotAutomation.kind == "MEMORY_UPKEEP",
                BotAutomation.enabled.is_(False),
                BotInstance.status == "ACTIVE",
                BotInstance.archived_at.is_(None),
                BotInstance.memory_enabled.is_(True),
                BotInstance.memory_upkeep_enabled.is_(True),
            )
            .order_by(BotAutomation.instance_id.asc(), BotAutomation.id.asc())
            .with_for_update(skip_locked=True, of=BotAutomation)
        )
        return list(result.scalars().all())

    async def list_event_automations(self, instance_ids: list[str]) -> list[BotAutomation]:
        """列出启用中的事件自动化，供触发匹配与订阅同步使用。"""
        if not instance_ids:
            return []
        result = await self.db.execute(
            select(BotAutomation)
            .where(
                BotAutomation.instance_id.in_(instance_ids),
                BotAutomation.kind == "EVENT",
                BotAutomation.enabled.is_(True),
            )
            .order_by(BotAutomation.instance_id.asc(), BotAutomation.id.asc())
        )
        return list(result.scalars().all())

    async def claim_due_automation(self, *, now: datetime) -> BotAutomation | None:
        """行锁领取一条到期自动化；``next_run_at`` 由 service 在同一事务内推进。"""
        return await self.db.scalar(
            select(BotAutomation)
            .join(BotInstance, BotInstance.id == BotAutomation.instance_id)
            .where(
                BotAutomation.enabled.is_(True),
                BotAutomation.kind != "MEMORY_UPKEEP",
                BotAutomation.next_run_at.is_not(None),
                BotAutomation.next_run_at <= now,
                BotInstance.status == "ACTIVE",
                BotInstance.archived_at.is_(None),
            )
            .order_by(BotAutomation.next_run_at.asc(), BotAutomation.id.asc())
            .with_for_update(skip_locked=True, of=BotAutomation)
            .limit(1)
        )

    async def claim_due_memory_maintenance(self, *, now: datetime) -> BotAutomation | None:
        """行锁领取一条到期的记忆维护计划；业务自动化不领取维护计划。"""
        return await self.db.scalar(
            select(BotAutomation)
            .join(BotInstance, BotInstance.id == BotAutomation.instance_id)
            .where(
                BotAutomation.enabled.is_(True),
                BotAutomation.kind == "MEMORY_UPKEEP",
                BotAutomation.next_run_at.is_not(None),
                BotAutomation.next_run_at <= now,
                BotInstance.status == "ACTIVE",
                BotInstance.archived_at.is_(None),
            )
            .order_by(BotAutomation.next_run_at.asc(), BotAutomation.id.asc())
            .with_for_update(skip_locked=True, of=BotAutomation)
            .limit(1)
        )

    async def delete_automation(self, automation: BotAutomation) -> None:
        await self.db.delete(automation)
        await self.db.flush()

    # ------------------------------------------------------------------ 记忆
    async def get_memory(self, instance_id: str, *, lock: bool = False) -> BotMemory | None:
        stmt = select(BotMemory).where(BotMemory.instance_id == str(instance_id))
        if lock:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def add_memory(self, memory: BotMemory) -> BotMemory:
        self.db.add(memory)
        await self.db.flush()
        return memory

    async def add_memory_revision(self, revision: BotMemoryRevision) -> BotMemoryRevision:
        self.db.add(revision)
        await self.db.flush()
        return revision

    async def list_memory_revisions(self, instance_id: str, *, limit: int = 50) -> list[BotMemoryRevision]:
        result = await self.db.execute(
            select(BotMemoryRevision)
            .where(BotMemoryRevision.instance_id == str(instance_id))
            .order_by(BotMemoryRevision.revision.desc())
            .limit(min(max(1, limit), MAX_PAGE_SIZE))
        )
        return list(result.scalars().all())

    async def get_memory_revision(self, instance_id: str, revision: int) -> BotMemoryRevision | None:
        return await self.db.scalar(
            select(BotMemoryRevision).where(
                BotMemoryRevision.instance_id == str(instance_id),
                BotMemoryRevision.revision == int(revision),
            )
        )

    async def get_memory_revision_by_request(self, instance_id: str, request_id: str) -> BotMemoryRevision | None:
        """按写入幂等键读取既有修订。"""
        if not request_id:
            return None
        return await self.db.scalar(
            select(BotMemoryRevision).where(
                BotMemoryRevision.instance_id == str(instance_id),
                BotMemoryRevision.request_id == str(request_id),
            )
        )

    async def list_owner_memory_revisions(
        self, instance_id: str, *, since: datetime, until: datetime, limit: int
    ) -> list[BotMemoryRevision]:
        """返回窗口内启用者写入的记忆修订（不含维护产出）；多取一条用于判断是否溢出。"""
        result = await self.db.scalars(
            select(BotMemoryRevision)
            .where(
                BotMemoryRevision.instance_id == str(instance_id),
                BotMemoryRevision.author_kind == "owner",
                BotMemoryRevision.created_at > since,
                BotMemoryRevision.created_at <= until,
            )
            .order_by(BotMemoryRevision.created_at.asc(), BotMemoryRevision.id.asc())
            .limit(limit + 1)
        )
        return list(result.all())

    async def list_memory_review_events(
        self, instance_id: str, *, since: datetime, until: datetime, limit: int
    ) -> list[BotItemEvent]:
        """返回窗口内的记忆审阅决定事件；多取一条用于判断是否溢出。"""
        result = await self.db.scalars(
            select(BotItemEvent)
            .where(
                BotItemEvent.instance_id == str(instance_id),
                BotItemEvent.type == "memory.reviewed",
                BotItemEvent.created_at > since,
                BotItemEvent.created_at <= until,
            )
            .order_by(BotItemEvent.created_at.asc(), BotItemEvent.seq.asc())
            .limit(limit + 1)
        )
        return list(result.all())

    async def list_dispatch_samples(
        self, instance_id: str, *, since: datetime, until: datetime, limit: int
    ) -> list[BotDispatchSample]:
        """返回窗口内的人工派发抽检样本；多取一条用于判断是否溢出。"""
        result = await self.db.scalars(
            select(BotDispatchSample)
            .where(
                BotDispatchSample.instance_id == str(instance_id),
                BotDispatchSample.created_at > since,
                BotDispatchSample.created_at <= until,
            )
            .order_by(BotDispatchSample.created_at.asc(), BotDispatchSample.id.asc())
            .limit(limit + 1)
        )
        return list(result.all())

    async def list_committed_execution_attempts(
        self, instance_id: str, *, since: datetime, until: datetime, limit: int
    ) -> list[BotExecutionAttempt]:
        """返回窗口内由用户接受的提案的成功执行结果；无人值守自动执行不算用户确认。多取一条用于判断是否溢出。"""
        result = await self.db.scalars(
            select(BotExecutionAttempt)
            .where(
                BotExecutionAttempt.instance_id == str(instance_id),
                BotExecutionAttempt.status == "COMMITTED",
                BotExecutionAttempt.accept_request_id.notlike("auto-accept:%"),
                BotExecutionAttempt.updated_at > since,
                BotExecutionAttempt.updated_at <= until,
            )
            .order_by(BotExecutionAttempt.updated_at.asc(), BotExecutionAttempt.id.asc())
            .limit(limit + 1)
        )
        return list(result.all())

    # ------------------------------------------------------------------ 重试队列
    async def enqueue_call(
        self,
        *,
        call_id: str,
        kind: str,
        payload: dict[str, Any],
        next_attempt_at: datetime,
    ) -> BotOutboxCall:
        """幂等登记一次对 Plane 的异步调用；已存在时只更新载荷与下次尝试时间。"""
        existing = await self.db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == call_id).with_for_update())
        if existing is None:
            existing = BotOutboxCall(
                id=call_id,
                kind=kind,
                payload=payload,
                attempts=0,
                next_attempt_at=next_attempt_at,
                last_error="",
            )
            self.db.add(existing)
        else:
            existing.kind = kind
            existing.payload = payload
            existing.attempts = 0
            existing.last_error = ""
            existing.next_attempt_at = next_attempt_at
        await self.db.flush()
        return existing

    async def claim_due_calls(self, *, now: datetime, limit: int = 20) -> list[BotOutboxCall]:
        result = await self.db.execute(
            select(BotOutboxCall)
            .where(BotOutboxCall.next_attempt_at <= now)
            .order_by(BotOutboxCall.next_attempt_at.asc())
            .with_for_update(skip_locked=True)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def delete_call(self, call_id: str) -> None:
        await self.db.execute(delete(BotOutboxCall).where(BotOutboxCall.id == str(call_id)))

    async def lock_call(self, call_id: str) -> BotOutboxCall | None:
        """按 call -> item 的固定锁序锁定外呼行，供取消与 worker 共用。"""
        return await self.db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == str(call_id)).with_for_update())

    async def get_start_run_call(self, item_id: str) -> BotOutboxCall | None:
        """读取事项尚未完成的运行启动外呼；不存在表示当前没有待启动队列项。"""
        return await self.db.scalar(
            select(BotOutboxCall).where(
                BotOutboxCall.id == f"runstart:{str(item_id)}",
                BotOutboxCall.kind == "start_run",
            )
        )

    async def list_queued_start_items(
        self,
        instance_id: str,
        *,
        limit: int = 100,
    ) -> list[tuple[BotItem, BotOutboxCall]]:
        """按入队顺序读取实例待启动事项及其持久外呼事实。"""
        bounded = min(max(1, int(limit)), MAX_PAGE_SIZE)
        statement = (
            select(BotItem, BotOutboxCall)
            .join(
                BotOutboxCall,
                and_(
                    BotOutboxCall.id == literal("runstart:").op("||")(BotItem.id),
                    BotOutboxCall.kind == "start_run",
                ),
            )
            .where(
                BotItem.instance_id == str(instance_id),
                BotItem.status == "PLANNED",
                BotItem.run_id.is_(None),
            )
            .order_by(BotItem.created_at.asc(), BotItem.id.asc())
            .limit(bounded)
        )
        result = await self.db.execute(statement)
        return [(item, call) for item, call in result.all()]

    # ------------------------------------------------------------------ 工作区操作
    async def get_workspace_operation(self, request_id: str, *, lock: bool = False) -> BotWorkspaceOperation | None:
        """按稳定操作编号读取跨服务操作账本。"""
        stmt = select(BotWorkspaceOperation).where(BotWorkspaceOperation.request_id == str(request_id))
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def add_workspace_operation(self, operation: BotWorkspaceOperation) -> BotWorkspaceOperation:
        """写入一条新的工作区 Bot 操作账本记录。"""
        self.db.add(operation)
        await self.db.flush()
        return operation

    async def list_workspace_operations(
        self,
        *,
        workspace_id: str,
        instance_ids: list[str] | None = None,
        incomplete_only: bool = False,
    ) -> list[BotWorkspaceOperation]:
        """列出工作区或指定实例的操作，可按未完成阶段过滤。"""
        stmt = select(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == str(workspace_id))
        if instance_ids is not None:
            if not instance_ids:
                return []
            stmt = stmt.where(BotWorkspaceOperation.instance_id.in_(instance_ids))
        if incomplete_only:
            stmt = stmt.where(BotWorkspaceOperation.phase.notin_(("completed", "conflict")))
        result = await self.db.execute(
            stmt.order_by(BotWorkspaceOperation.updated_at.desc(), BotWorkspaceOperation.request_id.desc())
        )
        return list(result.scalars().all())

    async def has_blocking_workspace_operation(self, instance_id: str) -> bool:
        """判断实例是否仍有尚未完成的下架阻断操作。"""
        return bool(
            await self.db.scalar(
                select(BotWorkspaceOperation.request_id)
                .where(
                    BotWorkspaceOperation.instance_id == str(instance_id),
                    BotWorkspaceOperation.action == "unpublish",
                    BotWorkspaceOperation.phase.notin_(("completed", "conflict")),
                )
                .limit(1)
            )
        )

    async def list_blocked_unpublish_instance_ids(self, *, workspace_id: str | None = None) -> set[str]:
        """列出正由上架命令阻断的实例，供列表、调度与订阅统一排除。"""
        stmt = select(BotWorkspaceOperation.instance_id).where(
            BotWorkspaceOperation.action == "unpublish",
            BotWorkspaceOperation.phase.notin_(("completed", "conflict")),
            BotWorkspaceOperation.instance_id.is_not(None),
        )
        if workspace_id:
            stmt = stmt.where(BotWorkspaceOperation.workspace_id == str(workspace_id))
        result = await self.db.execute(stmt)
        return {str(value) for value in result.scalars().all() if value}
