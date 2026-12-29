"""工作区市场接口（``/api/market``）。

路由只负责认证、参数转发与序列化；发布、不同范围和不可变修订由
``yuxi.services.market_service`` 拥有，持久化查询由 market repository 拥有。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.services import market_service
from yuxi.storage.postgres.models_business import User

from server.utils.auth_middleware import get_db, get_required_user

market_router = APIRouter(prefix="/market", tags=["market"])


@market_router.get("/listings")
async def list_market_listings(
    asset_type: str = "",
    q: str = "",
    mine: bool = False,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """列出当前用户可发现的市场作品或自己的分享。"""
    return await market_service.list_listings(
        db,
        user=user,
        asset_type=asset_type.strip(),
        search=q.strip()[:120],
        mine=mine,
    )


@market_router.get("/shareable")
async def list_market_shareable_sources(
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """列出当前用户可以直接分享的来源作品。"""
    return await market_service.list_shareable_sources(db, user=user)


@market_router.get("/share-options")
async def list_market_share_options(
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """列出当前用户分享时可选择的部门与成员。"""
    return await market_service.list_share_options(db, user=user)


@market_router.get("/listings/{listing_id}")
async def get_market_listing(
    listing_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """读取市场作品详情。"""
    return await market_service.get_listing(db, user=user, listing_id=listing_id)


@market_router.post("/listings")
async def publish_market_listing(
    payload: dict[str, Any] = Body(...),
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """分享来源作品，或为已有分享更新元数据与定义版本。"""
    return await market_service.publish_listing(db, user=user, payload=payload)


@market_router.post("/listings/{listing_id}/unpublish")
async def unpublish_market_listing(
    listing_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """取消自己的分享，停止新发现与新使用。"""
    return await market_service.unpublish_listing(db, user=user, listing_id=listing_id)


@market_router.post("/listings/{listing_id}/use")
async def use_market_listing(
    listing_id: str,
    user: User = Depends(get_required_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """从当前分享版本创建独立副本或常驻 Bot 实例。"""
    return await market_service.use_listing(db, user=user, listing_id=listing_id)
