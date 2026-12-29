"""市场作品与不可变修订的 PostgreSQL 访问。"""

from __future__ import annotations

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import MarketListing, MarketRevision


class MarketRepository:
    """封装市场条目的读取与追加写入。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_listing(self, listing_id: str, *, for_update: bool = False) -> MarketListing | None:
        """按标识读取作品；发布并发路径可显式取得行锁。"""
        statement = select(MarketListing).where(MarketListing.id == str(listing_id))
        if for_update:
            statement = statement.with_for_update()
        return await self.db.scalar(statement)

    async def get_by_source(
        self,
        source_slug: str,
        asset_type: str,
        *,
        for_update: bool = False,
    ) -> MarketListing | None:
        """按来源智能体与作品类型读取唯一作品；同步竞争路径可取得行锁。"""
        statement = select(MarketListing).where(
            MarketListing.source_slug == str(source_slug),
            MarketListing.asset_type == str(asset_type),
        )
        if for_update:
            statement = statement.with_for_update()
        return await self.db.scalar(statement)

    async def has_active_official_source(self, source_slug: str, asset_type: str = "bot") -> bool:
        """判断来源是否仍被有效官方作品直接引用。"""
        listing_id = await self.db.scalar(
            select(MarketListing.id)
            .where(
                MarketListing.source_slug == str(source_slug),
                MarketListing.asset_type == str(asset_type),
                MarketListing.status == "active",
                MarketListing.official.is_(True),
            )
            .limit(1)
        )
        return listing_id is not None

    async def list_active(
        self,
        *,
        user_uid: str,
        department_id: int | None,
        asset_type: str = "",
        search: str = "",
        limit: int = 100,
    ) -> list[MarketListing]:
        """按当前用户命中范围读取仍然分享的作品；服务层仍会复核授权。"""
        scope = MarketListing.read_scope
        visibility = [
            func.jsonb_extract_path_text(scope, "access_level") == "global",
            and_(
                func.jsonb_extract_path_text(scope, "access_level") == "user",
                scope["user_uids"].op("@>")(func.jsonb_build_array(str(user_uid))),
            ),
        ]
        if department_id is not None:
            visibility.append(
                and_(
                    func.jsonb_extract_path_text(scope, "access_level") == "department",
                    scope["department_ids"].op("@>")(func.jsonb_build_array(int(department_id))),
                )
            )
        statement = select(MarketListing).where(
            MarketListing.status == "active",
            or_(*visibility),
        )
        if asset_type:
            statement = statement.where(MarketListing.asset_type == asset_type)
        keyword = search.strip()
        if keyword:
            pattern = f"%{keyword}%"
            statement = statement.where(
                or_(MarketListing.title.ilike(pattern), MarketListing.description.ilike(pattern))
            )
        statement = statement.order_by(MarketListing.updated_at.desc(), MarketListing.id.desc()).limit(limit)
        return list((await self.db.scalars(statement)).all())

    async def list_by_author(
        self,
        author_uid: str,
        *,
        asset_type: str = "",
        search: str = "",
        limit: int = 100,
    ) -> list[MarketListing]:
        """列出某位用户分享过的作品，包括已经取消分享的条目。"""
        statement = (
            select(MarketListing)
            .where(
                MarketListing.author_uid == str(author_uid),
                MarketListing.official.is_(False),
            )
            .order_by(MarketListing.updated_at.desc(), MarketListing.id.desc())
            .limit(limit)
        )
        if asset_type:
            statement = statement.where(MarketListing.asset_type == asset_type)
        keyword = search.strip()
        if keyword:
            pattern = f"%{keyword}%"
            statement = statement.where(
                or_(MarketListing.title.ilike(pattern), MarketListing.description.ilike(pattern))
            )
        return list((await self.db.scalars(statement)).all())

    async def list_active_official(self) -> list[MarketListing]:
        """列出仍处于分享状态的官方作品，供目录同步收敛失效来源。"""
        statement = select(MarketListing).where(
            MarketListing.official.is_(True),
            MarketListing.status == "active",
        )
        return list((await self.db.scalars(statement)).all())

    async def get_revision(self, listing_id: str, version: int) -> MarketRevision | None:
        """读取作品的一份不可变修订。"""
        return await self.db.scalar(
            select(MarketRevision).where(
                MarketRevision.listing_id == str(listing_id),
                MarketRevision.version == int(version),
            )
        )

    async def add_listing(self, listing: MarketListing) -> MarketListing:
        """添加作品条目。"""
        self.db.add(listing)
        await self.db.flush()
        return listing

    async def add_revision(self, revision: MarketRevision) -> MarketRevision:
        """追加一份不可变修订。"""
        self.db.add(revision)
        await self.db.flush()
        return revision
