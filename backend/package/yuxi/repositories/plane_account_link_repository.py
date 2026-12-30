"""Plane 账户绑定数据访问层。"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import PlaneAccountLink, User


class PlaneAccountLinkRepository:
    """封装 Plane 账户绑定的查询与写入。"""

    def __init__(self, db_session: AsyncSession):
        self.db_session = db_session

    async def list_for_plane_user(self, plane_user_id: str) -> list[PlaneAccountLink]:
        """列出同一 Plane 用户的全量绑定记录（repair 与自服务可并存）。"""
        result = await self.db_session.execute(
            select(PlaneAccountLink)
            .where(PlaneAccountLink.plane_user_id == plane_user_id)
            .order_by(PlaneAccountLink.id.asc())
        )
        return list(result.scalars().all())

    async def list_for_synlora_user(self, synlora_user_id: int) -> list[PlaneAccountLink]:
        """列出同一本方用户的绑定记录。"""
        result = await self.db_session.execute(
            select(PlaneAccountLink)
            .where(PlaneAccountLink.synlora_user_id == synlora_user_id)
            .order_by(PlaneAccountLink.id.asc())
        )
        return list(result.scalars().all())

    async def get_by_account_link_id(self, account_link_id: str) -> PlaneAccountLink | None:
        """按 Plane 侧生成的绑定 ID 精确读取。"""
        result = await self.db_session.execute(
            select(PlaneAccountLink).where(PlaneAccountLink.account_link_id == account_link_id)
        )
        return result.scalar_one_or_none()

    async def map_plane_users_to_synlora_uids(
        self, plane_user_ids: list[str], *, plane_workspace_id: str
    ) -> dict[str, list[str]]:
        """按 Plane 用户标识读取该工作区内已关联的活跃 Synlora uid。

        Args:
            plane_user_ids: Plane 用户标识列表。
            plane_workspace_id: 限定的工作区；跨工作区绑定不参与解析。

        Returns:
            Plane 用户标识到升序去重 Synlora uid 列表的映射；未关联的用户不出现在结果里。
        """
        if not plane_user_ids or not plane_workspace_id:
            return {}
        result = await self.db_session.execute(
            select(PlaneAccountLink.plane_user_id, User.uid)
            .join(User, PlaneAccountLink.synlora_user_id == User.id)
            .where(
                PlaneAccountLink.plane_user_id.in_([str(item) for item in plane_user_ids]),
                PlaneAccountLink.plane_workspace_id == str(plane_workspace_id),
                User.is_deleted == 0,
            )
            .distinct()
        )
        mapping: dict[str, set[str]] = {}
        for plane_user_id, uid in result.all():
            mapping.setdefault(str(plane_user_id), set()).add(str(uid))
        return {key: sorted(value) for key, value in mapping.items()}

    async def list_plane_user_ids_for_synlora_uids(
        self, synlora_uids: list[str], *, plane_workspace_id: str
    ) -> list[str]:
        """按 Synlora uid 读取该工作区内已关联的 Plane 用户标识。

        Args:
            synlora_uids: Synlora 用户标识列表。
            plane_workspace_id: 限定的工作区；跨工作区绑定不参与解析。

        Returns:
            升序去重的 Plane 用户标识列表。
        """
        if not synlora_uids or not plane_workspace_id:
            return []
        result = await self.db_session.execute(
            select(PlaneAccountLink.plane_user_id)
            .join(User, PlaneAccountLink.synlora_user_id == User.id)
            .where(
                User.uid.in_([str(item) for item in synlora_uids]),
                PlaneAccountLink.plane_workspace_id == str(plane_workspace_id),
                User.is_deleted == 0,
            )
            .distinct()
        )
        return sorted({str(item) for item in result.scalars().all()})

    async def list_synlora_uids_for_workspace(self, plane_workspace_id: str) -> list[str]:
        """读取该 Plane 工作区内全部已关联的活跃 Synlora uid。

        Args:
            plane_workspace_id: 目标工作区。

        Returns:
            升序去重的 Synlora uid 列表。
        """
        if not plane_workspace_id:
            return []
        result = await self.db_session.execute(
            select(User.uid)
            .join(PlaneAccountLink, PlaneAccountLink.synlora_user_id == User.id)
            .where(
                PlaneAccountLink.plane_workspace_id == str(plane_workspace_id),
                User.is_deleted == 0,
            )
            .distinct()
        )
        return sorted({str(uid) for uid in result.scalars().all()})

    async def list_for_binding(self, *, plane_workspace_id: str, plane_user_id: str) -> list[PlaneAccountLink]:
        """按 (工作区, Plane 用户) 读取全部绑定记录。"""
        result = await self.db_session.execute(
            select(PlaneAccountLink)
            .where(
                PlaneAccountLink.plane_workspace_id == plane_workspace_id,
                PlaneAccountLink.plane_user_id == plane_user_id,
            )
            .order_by(PlaneAccountLink.id.asc())
        )
        return list(result.scalars().all())

    async def create(self, values: dict[str, Any]) -> PlaneAccountLink:
        """新建绑定记录。"""
        link = PlaneAccountLink(**values)
        self.db_session.add(link)
        await self.db_session.flush()
        return link

    async def update(self, link: PlaneAccountLink, values: dict[str, Any]) -> PlaneAccountLink:
        """更新既有绑定记录的指定字段。"""
        for key, value in values.items():
            setattr(link, key, value)
        await self.db_session.flush()
        return link
