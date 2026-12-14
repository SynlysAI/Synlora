"""Project 持久化 Repository。"""

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.repositories.conversation_repository import INVOCATION_CONVERSATION_SOURCES
from yuxi.storage.postgres.models_business import Agent, Conversation, Project
from yuxi.utils.datetime_utils import format_utc_datetime


def _visible_history_conversation_conditions(uid: str) -> tuple:
    """历史对话的可见口径：本人、active、非 invocation 来源。"""
    return (
        Conversation.uid == str(uid),
        Conversation.status == "active",
        (
            Conversation.extra_metadata.is_(None)
            | Conversation.extra_metadata["source"].as_string().is_(None)
            | Conversation.extra_metadata["source"].as_string().notin_(INVOCATION_CONVERSATION_SOURCES)
        ),
    )


def _empty_workdir_summary() -> dict:
    """尚无可见对话的 Workdir 摘要。"""
    return {
        "project_name": None,
        "title": None,
        "agent_name": None,
        "thread_id": None,
        "conversation_count": 0,
        "conversation_updated_at": None,
    }


class ProjectRepository:
    """读写当前用户的 Project 业务事实。"""

    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def add(self, project: Project) -> Project:
        """新增 Project 并 flush。"""
        self.db.add(project)
        await self.db.flush()
        return project

    async def get_for_user(self, project_id: str, uid: str) -> Project | None:
        """按用户读取 Project。"""
        return await self.db.scalar(select(Project).where(Project.id == project_id, Project.uid == str(uid)))

    async def lock_active_for_user(self, project_id: str, uid: str) -> Project | None:
        """锁定当前用户的 active Project。"""
        return await self.db.scalar(
            select(Project)
            .where(
                Project.id == project_id,
                Project.uid == str(uid),
                Project.status == "active",
            )
            .with_for_update()
        )

    async def lock_active_selectable_for_user(self, project_id: str, uid: str) -> Project | None:
        """锁定当前用户可管理的 active selectable Project。"""
        return await self.db.scalar(
            select(Project)
            .where(
                Project.id == project_id,
                Project.uid == str(uid),
                Project.selection_status == "selectable",
                Project.status == "active",
            )
            .with_for_update()
        )

    async def get_by_idempotency_key(self, idempotency_key: str, uid: str) -> Project | None:
        """按用户和幂等键读取 Project。"""
        return await self.db.scalar(
            select(Project).where(Project.uid == str(uid), Project.idempotency_key == idempotency_key)
        )

    async def list_selectable_for_user(self, uid: str) -> list[Project]:
        """列出用户可选择的 Project。"""
        result = await self.db.execute(
            select(Project)
            .where(
                Project.uid == str(uid),
                Project.selection_status == "selectable",
                Project.status == "active",
            )
            .order_by(Project.updated_at.desc(), Project.id.desc())
        )
        return list(result.scalars().all())

    async def list_active_workdir_paths_for_user(self, uid: str) -> list[str]:
        """列出用户全部 active Project（含每会话 implicit 项目）的去重 Workdir 路径。"""
        result = await self.db.execute(
            select(Project.workdir_path).where(Project.uid == str(uid), Project.status == "active").distinct()
        )
        return list(result.scalars().all())

    async def list_workdir_summaries_for_user(self, uid: str) -> dict[str, dict]:
        """按 Workdir 路径汇总 active Project 及其最近一条可见对话，供个人空间展示标题。

        可见对话与 `list_history_candidates` 同口径（本人、active、非 invocation 来源）；
        同一 Workdir 被多个 Project 共享时合并对话数并取跨 Project 的最近对话。
        """
        projects = list(
            (await self.db.execute(select(Project).where(Project.uid == str(uid), Project.status == "active")))
            .scalars()
            .all()
        )
        if not projects:
            return {}
        visible_conversation_ids = select(Conversation.id).where(
            *_visible_history_conversation_conditions(uid),
            Conversation.project_id.in_([project.id for project in projects]),
        )
        counts = dict(
            (
                await self.db.execute(
                    select(Conversation.project_id, func.count())
                    .where(Conversation.id.in_(visible_conversation_ids))
                    .group_by(Conversation.project_id)
                )
            ).all()
        )
        # PostgreSQL DISTINCT ON：每个 Project 取更新时间最新的一条可见对话。
        latest_rows = (
            await self.db.execute(
                select(
                    Conversation.project_id,
                    Conversation.thread_id,
                    Conversation.title,
                    func.coalesce(Agent.name, Conversation.agent_id).label("agent_name"),
                    Conversation.updated_at,
                )
                .outerjoin(Agent, Agent.slug == Conversation.agent_id)
                .where(Conversation.id.in_(visible_conversation_ids))
                .distinct(Conversation.project_id)
                .order_by(Conversation.project_id, Conversation.updated_at.desc(), Conversation.id.desc())
            )
        ).all()
        latest_by_project = {row.project_id: row for row in latest_rows}

        summaries: dict[str, dict] = {}
        latest_updated_at: dict[str, datetime] = {}
        for project in projects:
            summary = summaries.setdefault(project.workdir_path, _empty_workdir_summary())
            summary["project_name"] = summary["project_name"] or project.name
            summary["conversation_count"] += counts.get(project.id, 0)
            latest = latest_by_project.get(project.id)
            if latest is None:
                continue
            if (
                project.workdir_path not in latest_updated_at
                or latest.updated_at > latest_updated_at[project.workdir_path]
            ):
                latest_updated_at[project.workdir_path] = latest.updated_at
                summary.update(
                    title=latest.title,
                    agent_name=latest.agent_name,
                    thread_id=latest.thread_id,
                    conversation_updated_at=format_utc_datetime(latest.updated_at),
                )
        return summaries

    async def list_history_candidates(self, uid: str) -> list[tuple[Conversation, str]]:
        """列出可解析实际 Workdir 的普通历史对话。"""
        result = await self.db.execute(
            select(Conversation, Project.workdir_path)
            .join(Project, (Project.uid == Conversation.uid) & (Project.id == Conversation.project_id))
            .where(*_visible_history_conversation_conditions(uid), Project.status == "active")
            .order_by(Conversation.updated_at.desc(), Conversation.id.desc())
        )
        return list(result.all())

    async def soft_delete_with_conversations(self, project: Project, *, deleted_at: datetime) -> int:
        """在调用方事务内软删除 Project 及其全部 Conversation。"""
        result = await self.db.execute(
            update(Conversation)
            .where(Conversation.uid == project.uid, Conversation.project_id == project.id)
            .values(status="deleted", updated_at=deleted_at)
        )
        project.status = "deleted"
        project.deleted_at = deleted_at
        project.updated_at = deleted_at
        await self.db.flush()
        return int(result.rowcount or 0)
