"""智能体市场：申请上架、审核、安装（复制到我名下）与市场列表。"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.buildin import get_agent_backend
from yuxi.repositories.agent_repository import (
    MARKET_PENDING,
    MARKET_PRIVATE,
    MARKET_PUBLISHED,
    MARKET_REJECTED,
    AgentRepository,
    agent_origin,
    is_builtin_agent,
    market_is_published,
    market_state,
    published_manifest,
    user_can_manage_agent,
)
from yuxi.services.operation_log_service import log_operation
from yuxi.storage.postgres.models_business import Agent, OperationLog, User
from yuxi.utils.datetime_utils import utc_now_naive


class MarketError(ValueError):
    """市场用例的失败；路由按 ``status`` 映射状态码。"""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


async def _visible_agent(db: AsyncSession, slug: str, user: User) -> Agent:
    """按 slug 取请求者可见的主智能体；子智能体与不可见记录都按不存在处理。"""
    item = await AgentRepository(db).get_visible_by_slug(slug=slug, user=user, kind="main")
    if item is None:
        raise MarketError("智能体不存在", 404)
    return item


async def _main_agent(db: AsyncSession, slug: str) -> Agent:
    """管理员审核用：按 slug 直接取主智能体，不按审核人的可见范围过滤。

    待审的智能体在通过前仍是申请者私有的，按可见性过滤会让审核人永远看不到它。调用方必须是
    管理员依赖（路由层 ``get_admin_user``）。
    """
    item = await AgentRepository(db).get_by_slug(slug)
    if item is None or item.is_subagent:
        raise MarketError("智能体不存在", 404)
    return item


def _patch_market(agent: Agent, **changes: Any) -> None:
    """在 ``config_json.market`` 上合并写入；只动 market 键，不碰 context 与 manifest。"""
    config = copy.deepcopy(agent.config_json or {})
    market = dict(config.get("market") or {})
    market.update(changes)
    config["market"] = market
    agent.config_json = config


async def submit_for_review(db: AsyncSession, *, slug: str, user: User, category: str | None = None) -> Agent:
    """把自己的智能体提交上架审核。

    Raises:
        MarketError: 不可见（404）、无权管理（403）、预置不可申请（422）、状态不允许（409）。
    """
    agent = await _visible_agent(db, slug, user)
    if not user_can_manage_agent(user, agent):
        raise MarketError("不能申请上架非自己创建的智能体", 403)
    if is_builtin_agent(agent) or agent.created_by is None:
        raise MarketError("预置智能体不能申请上架", 422)
    current = market_state(agent)["status"]
    if current in (MARKET_PENDING, MARKET_PUBLISHED):
        raise MarketError("智能体已在审核中或已上架", 409)
    _patch_market(agent, status=MARKET_PENDING, submitted_at=utc_now_naive().isoformat())
    agent.updated_by = str(user.uid)
    agent.updated_at = utc_now_naive()
    db.add(agent)
    await log_operation(db, user.id, "agent.market.submit", details=agent.slug)
    await db.commit()
    await db.refresh(agent)
    return agent


async def review(db: AsyncSession, *, slug: str, user: User, approve: bool, reason: str | None) -> Agent:
    """管理员审核：通过即上架（共享范围设为全局），拒绝退回并记录原因。"""
    agent = await _main_agent(db, slug)
    if market_state(agent)["status"] != MARKET_PENDING:
        raise MarketError("只能审核处于审核中的智能体", 409)
    now = utc_now_naive()
    if approve:
        _patch_market(agent, status=MARKET_PUBLISHED, reviewed_by=str(user.uid), reviewed_at=now.isoformat())
        agent.share_config = {
            "version": 2,
            "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
            "manage_scope": None,
        }
        operation = "agent.market.approve"
    else:
        reason_text = (reason or "").strip()
        if not reason_text:
            raise MarketError("拒绝时必须填写原因", 422)
        if len(reason_text) > 500:
            raise MarketError("原因不能超过 500 字", 422)
        _patch_market(
            agent,
            status=MARKET_REJECTED,
            reviewed_by=str(user.uid),
            reviewed_at=now.isoformat(),
            rejection_reason=reason_text,
        )
        operation = "agent.market.reject"
    agent.updated_by = str(user.uid)
    agent.updated_at = now
    db.add(agent)
    await log_operation(db, user.id, operation, details=agent.slug)
    await db.commit()
    await db.refresh(agent)
    return agent


async def install(db: AsyncSession, *, slug: str, user: User) -> Agent:
    """把已上架的智能体复制一份到请求者名下；副本不继承市场状态与定时入口。"""
    source = await _visible_agent(db, slug, user)
    if not market_is_published(source):
        raise MarketError("只能安装已上架的智能体", 404)
    config = copy.deepcopy(source.config_json or {})
    config.pop("market", None)
    # 副本记住来源（由 repo.create 的 installed_from 参数写入）：市场列表据此标「已安装」。
    manifest = config.get("manifest")
    if isinstance(manifest, dict):
        manifest = dict(manifest)
        # 副本不继承定时入口：schedule 与 task 一起剥掉，否则清单校验会按「有 task 无 schedule」拒绝。
        manifest.pop("schedule", None)
        manifest.pop("task", None)
        manifest["surfaces"] = [item for item in manifest.get("surfaces") or [] if item != "schedule"]
        if not manifest["surfaces"]:
            manifest["surfaces"] = ["chat"]
        if manifest.get("surfaces") == ["chat"] and not manifest.get("entry_hints"):
            # 只剩默认的对话入口、又没有入口提示：等同于没有显式清单，不写 manifest 键。
            config.pop("manifest", None)
        else:
            config["manifest"] = manifest
    # 副本的资源引用按安装者的可见范围解析，与管理 API 创建智能体走同一条校验。
    from yuxi.services.agent_config_service import prepare_agent_config_write

    config, config_resource_access = await prepare_agent_config_write(
        config,
        context_schema=get_agent_backend(source.backend_id).context_schema,
        db=db,
        user=user,
    )
    # 审计与业务同一事务：log_operation 只 flush，repo.create 的 commit 把两者一起提交。
    await log_operation(db, user.id, "agent.market.install", details=source.slug)
    repo = AgentRepository(db)
    copy_agent = await repo.create(
        name=source.name,
        slug=None,
        backend_id=source.backend_id,
        description=source.description,
        icon=source.icon,
        pics=list(source.pics or []),
        config_json=config,
        config_resource_access=config_resource_access,
        share_config={
            "version": 2,
            "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [str(user.uid)]},
            "manage_scope": None,
        },
        is_subagent=False,
        created_by=str(user.uid),
        creator=user,
        installed_from=source.slug,
    )
    return copy_agent


async def install_counts(db: AsyncSession, slugs: list[str]) -> dict[str, int]:
    """按源 slug 聚合安装次数；没有安装记录的 slug 不出现在结果里。"""
    if not slugs:
        return {}
    rows = await db.execute(
        select(OperationLog.details, func.count(OperationLog.id))
        .where(OperationLog.operation == "agent.market.install", OperationLog.details.in_(slugs))
        .group_by(OperationLog.details)
    )
    return {str(slug): int(count) for slug, count in rows.all()}


async def list_published(
    db: AsyncSession, *, user: User, category: str | None = None, query: str | None = None
) -> list[Agent]:
    """列出已上架且全局可见的主智能体，按请求者可见范围过滤。"""
    repo = AgentRepository(db)
    agents = await repo.list_visible(user=user)
    keyword = (query or "").strip().lower()
    result = []
    for agent in agents:
        if not market_is_published(agent):
            continue
        state = market_state(agent)
        if category and state["category"] != category:
            continue
        if keyword:
            haystack = f"{agent.name} {agent.description or ''} {state['category']}".lower()
            if keyword not in haystack:
                continue
        result.append(agent)
    return result


async def list_pending(db: AsyncSession, *, user: User) -> list[Agent]:
    """管理员看到的待审列表：状态为 pending 的全部主智能体，不按共享范围过滤。"""
    stmt = select(Agent).where(Agent.is_subagent.is_(False)).order_by(Agent.created_at.asc())
    agents = list((await db.execute(stmt)).scalars().all())
    return [agent for agent in agents if market_state(agent)["status"] == MARKET_PENDING]


async def installed_copies(db: AsyncSession, *, user: User, sources: list[str]) -> dict[str, str]:
    """当前用户已安装的副本：源 slug → 副本 slug。副本的 ``config_json.installed_from`` 记着来源。"""
    if not sources:
        return {}
    copies = list(
        (
            await db.execute(
                select(Agent)
                .where(Agent.created_by == str(user.uid), Agent.is_subagent.is_(False))
                .order_by(Agent.id.desc())
            )
        )
        .scalars()
        .all()
    )
    result: dict[str, str] = {}
    for installed_copy in copies:
        config = installed_copy.config_json if isinstance(installed_copy.config_json, dict) else {}
        source = config.get("installed_from")
        if source in sources and source not in result:
            result[source] = installed_copy.slug
    return result


def market_card(agent: Agent, *, summary: dict, installs: int, installed_slug: str | None = None) -> dict[str, Any]:
    """市场列表项：展示字段加能力摘要、分类、安装量与当前用户是否已安装。"""
    state = market_state(agent)
    return {
        "slug": agent.slug,
        "name": agent.name,
        "description": agent.description or "",
        "icon": agent.icon or "",
        "origin": agent_origin(agent),
        "category": state["category"],
        "installs": installs,
        "installed": installed_slug is not None,
        "installed_slug": installed_slug,
        "manifest": published_manifest(agent).model_dump(mode="json", by_alias=True, exclude_none=True),
        "capability_summary": summary,
        "updated_at": agent.updated_at.isoformat() if agent.updated_at else None,
    }


__all__ = [
    "MarketError",
    "install",
    "install_counts",
    "installed_copies",
    "list_pending",
    "list_published",
    "market_card",
    "review",
    "submit_for_review",
    "MARKET_PRIVATE",
    "MARKET_PENDING",
    "MARKET_PUBLISHED",
    "MARKET_REJECTED",
]
