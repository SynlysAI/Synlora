"""模型供应商配置数据访问层。"""

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.storage.postgres.models_business import ModelProvider


@dataclass(frozen=True)
class ModelProviderActor:
    """模型供应商访问者身份；is_admin 仅放大到全局模型与自己的私有模型。"""

    uid: str
    is_admin: bool


async def list_model_providers(db: AsyncSession) -> list[ModelProvider]:
    """获取全部模型供应商配置。"""
    result = await db.execute(
        select(ModelProvider).order_by(ModelProvider.is_enabled.desc(), ModelProvider.provider_id.asc())
    )
    return list(result.scalars().all())


async def list_accessible_model_providers(db: AsyncSession, *, actor: ModelProviderActor) -> list[ModelProvider]:
    """按访问者身份列出可见供应商：管理员见全局与自己的私有，普通用户仅见自己的私有。"""
    stmt = select(ModelProvider)
    if actor.is_admin:
        stmt = stmt.where(or_(ModelProvider.owner_uid.is_(None), ModelProvider.owner_uid == actor.uid))
    else:
        stmt = stmt.where(ModelProvider.owner_uid == actor.uid)
    stmt = stmt.order_by(ModelProvider.is_enabled.desc(), ModelProvider.provider_id.asc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def get_model_provider(db: AsyncSession, provider_id: str) -> ModelProvider | None:
    """按 provider_id 获取模型供应商配置。"""
    result = await db.execute(select(ModelProvider).where(ModelProvider.provider_id == provider_id))
    return result.scalar_one_or_none()


async def get_accessible_model_provider(
    db: AsyncSession,
    provider_id: str,
    *,
    actor: ModelProviderActor,
) -> ModelProvider | None:
    """按访问者身份读取单个供应商；不可见时返回 None。"""
    stmt = select(ModelProvider).where(ModelProvider.provider_id == provider_id)
    if actor.is_admin:
        stmt = stmt.where(or_(ModelProvider.owner_uid.is_(None), ModelProvider.owner_uid == actor.uid))
    else:
        stmt = stmt.where(ModelProvider.owner_uid == actor.uid)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_visible_model_provider_names(
    db: AsyncSession,
    *,
    actor: ModelProviderActor,
) -> dict[str, str]:
    """返回当前用户可见的供应商名称映射：全局供应商与自己的私有供应商。"""
    stmt = select(ModelProvider.provider_id, ModelProvider.display_name).where(
        or_(ModelProvider.owner_uid.is_(None), ModelProvider.owner_uid == actor.uid)
    )
    result = await db.execute(stmt)
    return {row.provider_id: row.display_name or row.provider_id for row in result.all()}


async def create_model_provider(db: AsyncSession, data: dict) -> ModelProvider:
    """创建模型供应商配置。"""
    provider = ModelProvider(**data)
    db.add(provider)
    await db.flush()
    await db.refresh(provider)
    return provider


async def update_model_provider(db: AsyncSession, provider: ModelProvider, data: dict) -> ModelProvider:
    """更新模型供应商配置。"""
    for key, value in data.items():
        if key != "provider_id":
            setattr(provider, key, value)
    await db.flush()
    await db.refresh(provider)
    return provider


async def delete_model_provider(db: AsyncSession, provider: ModelProvider) -> None:
    """删除模型供应商配置。"""
    await db.delete(provider)
    await db.flush()
