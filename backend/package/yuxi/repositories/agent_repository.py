from __future__ import annotations

import copy
import re
import uuid
from collections.abc import Collection
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from yuxi.agents.bot_manifest import (
    BUILTIN_ROLE_PREFIXES,
    BotDeclaration,
    BotDeclarationError,
    derive_v1_manifest,
    parse_bot_declaration,
    publish_declaration,
)
from yuxi.agents.context import BaseContext, validate_resource_selection
from yuxi.agents.manifest import AgentManifest, AgentManifestError, parse_agent_manifest, validate_headless_agent
from yuxi.agents.presets import AgentPreset, get_agent_preset
from yuxi.agents.presets.default_chatbot import PRESET as DEFAULT_AGENT
from yuxi.permissions import ResourcePermission, normalize_permission_config, resolve_agent_permission
from yuxi.storage.postgres.models_business import Agent, User
from yuxi.utils.datetime_utils import utc_now_naive
from yuxi.utils.logging_config import logger

DEFAULT_AGENT_SLUG = DEFAULT_AGENT.slug
DEFAULT_AGENT_NAME = DEFAULT_AGENT.name
DEFAULT_AGENT_BACKEND_ID = DEFAULT_AGENT.backend_id
DEFAULT_AGENT_DESCRIPTION = DEFAULT_AGENT.description
SUB_AGENT_BACKEND_ID = "SubAgentBackend"
DEFAULT_SHARE_CONFIG = {
    "version": 2,
    "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
    "manage_scope": None,
}

ADMIN_ROLES = {"admin", "superadmin"}

# 智能体市场状态随 config_json.market 持久化；只有 approve 能进入 published。
MARKET_STATUSES = ("private", "pending", "published", "rejected")
MARKET_CATEGORIES = ("research", "writing", "data", "experiment", "general")
MARKET_PRIVATE = "private"
MARKET_PENDING = "pending"
MARKET_PUBLISHED = "published"
MARKET_REJECTED = "rejected"
MARKET_CATEGORY_LABELS = {
    "research": "研究",
    "writing": "写作",
    "data": "数据",
    "experiment": "实验",
    "general": "通用",
}
READONLY_BASE_TOOLS = ("ls", "read_file", "glob", "grep")
SENSITIVE_BASE_TOOLS = ("write_file", "edit_file", "execute")


def is_builtin_agent(agent: Agent) -> bool:
    return agent.slug == DEFAULT_AGENT_SLUG


def resolve_agent_is_subagent(backend_id: str, is_subagent: bool | None = None) -> bool:
    expected = backend_id == SUB_AGENT_BACKEND_ID
    if is_subagent is not None and bool(is_subagent) != expected:
        raise ValueError("SubAgentBackend 与 is_subagent 必须保持一致")
    return expected


def get_allowed_agent_access_levels(user: User) -> list[str]:
    if user.role in ADMIN_ROLES:
        return ["global", "department", "user"]
    return ["user"]


def normalize_agent_share_config(
    share_config: dict | None,
    *,
    allowed_access_levels: Collection[str] | None = None,
) -> dict:
    return normalize_permission_config(
        share_config or DEFAULT_SHARE_CONFIG,
        allowed_access_levels=allowed_access_levels,
        unauthorized_access_level_message="当前用户无权使用该智能体共享范围",
        strict=True,
    )


def user_can_access_agent(user: User, agent: Agent) -> bool:
    return resolve_agent_permission(user, agent) != ResourcePermission.NONE


def user_can_manage_agent(user: User, agent: Agent) -> bool:
    if is_builtin_agent(agent):
        return user.role in ADMIN_ROLES
    return resolve_agent_permission(user, agent) == ResourcePermission.MANAGE


def trusted_preset_manifest(agent: Agent) -> AgentManifest | None:
    """返回由启动流程登记、且仍使用预置后端的代码清单。"""
    preset = get_agent_preset(agent.slug)
    # 自建 Agent 的 created_by 由认证入口填写；启动登记不冒用既有创建者。
    if preset is None or agent.created_by is not None or agent.backend_id != preset.backend_id or agent.is_subagent:
        return None
    return preset.manifest


def trusted_preset_bot(agent: Agent) -> BotDeclaration | None:
    """返回由代码拥有、且记录仍未被改配的预置 Bot 声明。"""
    preset = get_agent_preset(agent.slug)
    if (
        preset is None
        or preset.bot is None
        or agent.created_by is not None
        or agent.backend_id != preset.backend_id
        or agent.is_subagent
    ):
        return None
    return preset.bot


def declared_bot(agent: Agent) -> BotDeclaration | None:
    """返回当前记录声明的 Bot：预置取代码，自建取 ``config_json.bot``。

    Args:
        agent: 目录中的一条智能体记录。

    Returns:
        已解析的声明；没有声明、子智能体或声明不合法时为 None。
    """
    from yuxi.services.bot_config import bots_enabled

    if not bots_enabled():
        # 总开关关闭：不下发 bot，也不由 bot 派生 v1 清单，旧行为保持不变。
        return None
    preset_bot = trusted_preset_bot(agent)
    if preset_bot is not None:
        return preset_bot
    if agent.is_subagent:
        return None
    raw = (agent.config_json or {}).get("bot")
    if raw is None:
        return None
    try:
        return parse_bot_declaration(raw)
    except BotDeclarationError:
        _warn_once(agent.slug, f"已忽略无法解析的 Bot 声明：{agent.slug}")
        return None


def bot_headless_compliant(agent: Agent) -> bool:
    """当前配置是否满足无人值守约束（主智能体后端与零自带能力）。"""
    try:
        validate_headless_agent(backend_id=agent.backend_id, context=(agent.config_json or {}).get("context") or {})
    except AgentManifestError:
        return False
    return True


def published_bot(agent: Agent) -> tuple[dict[str, Any] | None, str | None]:
    """目录发布的 Bot 声明与 ``automation_state``。

    Args:
        agent: 目录中的一条智能体记录。

    Returns:
        ``(声明, automation_state)``；不作为 Bot 发布时为 ``(None, None)``。
    """
    declaration = declared_bot(agent)
    if declaration is None:
        return None, None
    is_preset = trusted_preset_bot(agent) is not None
    published, state = publish_declaration(
        declaration,
        is_preset=is_preset,
        compliant=bot_headless_compliant(agent),
    )
    if not published.get("surfaces"):
        return None, None
    return published, state


def validate_bot_unattended(agent: Agent) -> None:
    """Bot 无值守运行前复查：声明仍提供自动化入口、已获批准且配置满足无人值守约束。

    Raises:
        BotDeclarationError: 声明缺失、入口已撤、尚未批准或配置不再合规。
    """
    declaration = declared_bot(agent)
    if declaration is None or "automation" not in declaration.surfaces:
        raise BotDeclarationError("该智能体当前不提供无值守入口")
    if not (trusted_preset_bot(agent) is not None or declaration.unattended_approved):
        raise BotDeclarationError("自建 Bot 的无值守运行尚未获平台管理员批准")
    validate_headless_agent(backend_id=agent.backend_id, context=(agent.config_json or {}).get("context") or {})


def validate_unattended_agent(agent: Agent) -> None:
    """发布了后台任务的智能体在每次提交和执行前仍须满足无人值守约束。

    Raises:
        AgentManifestError: 当前配置让智能体不能再无人值守（带了工具、技能、子智能体等）。
    """
    # 看原始声明而不是对外目录：目录会把不合规的定时入口藏起来，藏起来不等于可以运行。
    slug = getattr(agent, "slug", None)
    backend_id = getattr(agent, "backend_id", None)
    config = getattr(agent, "config_json", None) or {}
    if not isinstance(config, dict):
        return
    preset = trusted_preset_manifest(agent) if slug else None
    declared = preset
    if declared is None:
        raw = config.get("manifest")
        if raw is None:
            return
        try:
            declared = parse_agent_manifest(raw)
        except AgentManifestError:
            return
    if declared.schedule is None or "schedule" not in declared.surfaces:
        return
    # 自建定时清单只在平台管理员批准后才生效；预置由代码保证。
    if preset is None and not declared.schedule.approved:
        return
    validate_headless_agent(backend_id=backend_id, context=config.get("context") or {})


def agent_origin(agent: Agent) -> Literal["preset", "custom"]:
    """返回目录条目的来源：启动登记且未被改配的预置记录是 preset，其余记录是 custom。

    Args:
        agent: 目录中的一条智能体记录。

    Returns:
        ``preset`` 或 ``custom``。判定与预置任务角色的来源一致：slug 是已登记的预置、创建者为空、
        后端与预置相同；同名自建记录和换过后端的记录都算自建。
    """
    preset = get_agent_preset(agent.slug)
    if preset is not None and agent.created_by is None and agent.backend_id == preset.backend_id:
        return "preset"
    return "custom"


def market_state(agent: Agent) -> dict:
    """读取智能体的市场状态；缺省或不可解析时视为未上架。

    Args:
        agent: 目录中的一条智能体记录。

    Returns:
        只含 ``status`` 与 ``category`` 两个经过校验的键。
    """
    config = (getattr(agent, "config_json", None) or {}).get("market")
    if not isinstance(config, dict):
        return {"status": MARKET_PRIVATE, "category": "general"}
    status = config.get("status") if config.get("status") in MARKET_STATUSES else MARKET_PRIVATE
    category = config.get("category") if config.get("category") in MARKET_CATEGORIES else "general"
    return {"status": status, "category": category}


def market_is_published(agent: Agent) -> bool:
    """上架必须同时满足市场状态为 published 且共享范围为全局。"""
    if market_state(agent)["status"] != MARKET_PUBLISHED:
        return False
    share = normalize_permission_config(getattr(agent, "share_config", None))
    return (share.get("read_scope") or {}).get("access_level") == "global"


# config_json 顶层允许的键：Context 配置、清单、市场状态、安装来源。其余顶层键一律拒绝，
# 否则 ``installed_from`` 这类内部标记可以被普通用户通过 PUT 伪造。
CONFIG_JSON_TOP_LEVEL_KEYS = frozenset({"context", "manifest", "bot", "market", "installed_from"})


def _reject_unknown_top_level_keys(config: dict, *, existing: dict | None) -> None:
    """只放行已知的顶层键；``installed_from`` 只能由安装写入，普通保存不能改。"""
    unknown = set(config) - CONFIG_JSON_TOP_LEVEL_KEYS
    if unknown:
        raise ValueError(f"智能体配置不允许顶层键: {', '.join(sorted(unknown))}")
    if "installed_from" in config:
        previous = (existing or {}).get("installed_from") if isinstance(existing, dict) else None
        if config["installed_from"] != previous:
            raise ValueError("installed_from 只能由安装写入")


def _save_market(
    config: dict,
    *,
    existing: dict | None,
    actor_role: str | None,
    share_config: dict | None = None,
) -> None:
    """在持久化前收口 ``config_json.market``：状态只能由审核接口推进，键不能被删，上架后共享范围不能收回。

    Args:
        config: 合并后的 ``config_json``，就地修改。
        existing: 修改前的 ``config_json``；新建时为 None。
        actor_role: 保存者角色；管理员可以改状态（审核接口之外的兜底）。
        share_config: 本次请求同时提交的共享范围；用于校验上架与共享范围的一致性。
    """
    patch = config.get("market")
    previous = (existing or {}).get("market") if isinstance(existing, dict) else None
    previous = previous if isinstance(previous, dict) else {}
    if patch is None:
        # 不许通过删键绕过状态机：已有的市场状态原样保留，没有就什么都不写。
        if previous:
            config["market"] = previous
        else:
            config.pop("market", None)
        return
    if not isinstance(patch, dict):
        raise ValueError("market 必须是对象")
    allowed_status = previous.get("status") if previous.get("status") in MARKET_STATUSES else MARKET_PRIVATE
    status = patch.get("status", allowed_status)
    if actor_role not in ADMIN_ROLES and status != allowed_status:
        raise ValueError("普通用户不能直接修改上架状态，请使用申请上架")
    if status not in MARKET_STATUSES:
        raise ValueError("未知的上架状态")
    category = patch.get("category", previous.get("category", "general"))
    if category not in MARKET_CATEGORIES:
        raise ValueError("未知的分类")
    saved = {key: value for key, value in previous.items() if key in ("submitted_at", "reviewed_by", "reviewed_at")}
    if "rejection_reason" in previous and status == MARKET_REJECTED:
        saved["rejection_reason"] = previous["rejection_reason"]
    saved.update({"status": status, "category": category})
    config["market"] = saved
    # 已上架的智能体必须保持全局可见：owner 把共享范围收回会让市场条目凭空消失。
    if status == MARKET_PUBLISHED and share_config is not None:
        scope = normalize_permission_config(share_config).get("read_scope") or {}
        if scope.get("access_level") != "global":
            raise ValueError("已上架的智能体必须保持全局共享；下架请让管理员退回")


def _shipped_manifest(slug: str) -> AgentManifest | None:
    preset = get_agent_preset(slug)
    return preset.manifest if preset is not None else None


def _slugify(value: str | None) -> str:
    base = re.sub(r"[^a-zA-Z0-9_-]+", "-", (value or "").strip().lower()).strip("-")
    return base[:56] or f"agent-{uuid.uuid4().hex[:12]}"


class AgentRepository:
    def __init__(self, db_session: AsyncSession):
        self.db = db_session

    async def ensure_default_agent(self, *, created_by: str | None = None) -> Agent:
        agent = await self.get_by_slug(DEFAULT_AGENT_SLUG)
        if agent:
            needs_update = False
            if agent.share_config != DEFAULT_SHARE_CONFIG:
                agent.share_config = DEFAULT_SHARE_CONFIG.copy()
                needs_update = True
            if not agent.description:
                agent.description = DEFAULT_AGENT_DESCRIPTION
                needs_update = True
            if getattr(agent, "is_subagent", False):
                agent.is_subagent = False
                needs_update = True
            if not agent.is_default:
                return await self.set_default(agent=agent, updated_by=created_by)
            if needs_update:
                agent.updated_by = created_by
                agent.updated_at = utc_now_naive()
                await self.db.commit()
                await self.db.refresh(agent)
            return agent

        agent = Agent(
            slug=DEFAULT_AGENT_SLUG,
            backend_id=DEFAULT_AGENT_BACKEND_ID,
            name=DEFAULT_AGENT_NAME,
            description=DEFAULT_AGENT_DESCRIPTION,
            icon=None,
            pics=[],
            config_json={"context": copy.deepcopy(DEFAULT_AGENT.context)},
            share_config=DEFAULT_SHARE_CONFIG.copy(),
            is_default=True,
            is_subagent=False,
            created_by=created_by,
            updated_by=created_by,
            created_at=utc_now_naive(),
            updated_at=utc_now_naive(),
        )
        self.db.add(agent)
        await self.db.commit()
        await self.db.refresh(agent)
        return agent

    async def ensure_preset(self, preset: AgentPreset, *, created_by: str | None = None) -> Agent:
        """首次落库预置角色，并为已有子智能体补齐缺失的默认能力。"""
        if preset.slug == DEFAULT_AGENT_SLUG:
            return await self.ensure_default_agent(created_by=created_by)
        agent = await self.get_by_slug(preset.slug)
        if agent:
            if preset.backend_id != SUB_AGENT_BACKEND_ID:
                return await self._upgrade_shipped_prompt(agent, preset, created_by=created_by)
            config = agent.config_json or {}
            context = config.get("context") or {}
            missing = {
                key: copy.deepcopy(preset.context[key])
                for key in ("tools", "skills")
                if key in preset.context and key not in context
            }
            if missing:
                agent.config_json = {**config, "context": {**context, **missing}}
                await self.db.commit()
                await self.db.refresh(agent)
            return agent

        agent = Agent(
            slug=preset.slug,
            backend_id=preset.backend_id,
            name=preset.name,
            description=preset.description,
            icon=None,
            pics=[],
            config_json={"context": copy.deepcopy(preset.context)},
            share_config=DEFAULT_SHARE_CONFIG.copy(),
            is_default=False,
            is_subagent=resolve_agent_is_subagent(preset.backend_id),
            created_by=created_by,
            updated_by=created_by,
            created_at=utc_now_naive(),
            updated_at=utc_now_naive(),
        )
        self.db.add(agent)
        await self.db.commit()
        await self.db.refresh(agent)
        return agent

    async def _upgrade_shipped_prompt(self, agent: Agent, preset: AgentPreset, *, created_by: str | None) -> Agent:
        """把仍使用已发布旧版人设的预置升级到当前版本；后台改过的提示词保持不动。"""
        current = (preset.context or {}).get("system_prompt")
        if not current or not preset.superseded_system_prompts:
            return agent
        config = agent.config_json or {}
        context = config.get("context") or {}
        if context.get("system_prompt") not in preset.superseded_system_prompts:
            return agent
        agent.config_json = {**config, "context": {**context, "system_prompt": current}}
        agent.updated_by = created_by
        agent.updated_at = utc_now_naive()
        await self.db.commit()
        await self.db.refresh(agent)
        return agent

    async def list_visible(self, *, user: User, include_subagent_definitions: bool = False) -> list[Agent]:
        """列出用户可见的主智能体，只有显式请求时才包含子智能体定义。"""
        stmt = select(Agent)
        if not include_subagent_definitions:
            stmt = stmt.where(Agent.is_subagent.is_(False))
        result = await self.db.execute(stmt.order_by(Agent.is_default.desc(), Agent.id.asc()))
        agents = list(result.scalars().all())
        if user.role == "superadmin":
            return agents
        return [agent for agent in agents if user_can_access_agent(user, agent)]

    async def list_visible_subagents(self, *, user: User) -> list[Agent]:
        result = await self.db.execute(
            select(Agent).where(Agent.is_subagent.is_(True)).order_by(Agent.name.asc(), Agent.id.asc())
        )
        agents = list(result.scalars().all())
        if user.role == "superadmin":
            return agents
        return [agent for agent in agents if user_can_access_agent(user, agent)]

    async def get_by_slug(self, slug: str) -> Agent | None:
        result = await self.db.execute(select(Agent).where(Agent.slug == slug))
        return result.scalar_one_or_none()

    async def list_by_slugs(self, slugs: list[str]) -> list[Agent]:
        result = await self.db.execute(select(Agent).where(Agent.slug.in_(slugs)))
        return list(result.scalars().all())

    async def get_visible_by_slug(
        self, *, slug: str, user: User, kind: Literal["main", "subagent", "any"] = "main"
    ) -> Agent | None:
        """按 slug 读取用户可见智能体，并按入口语义过滤主/子智能体。"""
        agent = await self.get_by_slug(slug)
        if not agent:
            return None
        if not user_can_access_agent(user, agent):
            return None
        if kind == "any":
            return agent
        if kind == "main":
            return None if agent.is_subagent else agent
        if kind == "subagent":
            return agent if agent.is_subagent else None
        raise ValueError(f"未知智能体入口类型: {kind}")

    async def get_default(self) -> Agent | None:
        result = await self.db.execute(select(Agent).where(Agent.is_default.is_(True)))
        return result.scalar_one_or_none()

    async def set_default(self, *, agent: Agent, updated_by: str | None = None) -> Agent:
        if agent.is_subagent:
            raise ValueError("子智能体不能设为默认智能体")
        if not is_builtin_agent(agent):
            raise ValueError("默认智能体已固定为内置智能助手")
        share_config = agent.share_config or DEFAULT_SHARE_CONFIG.copy()
        read_scope = share_config.get("read_scope") or {}
        if read_scope.get("access_level") != "global":
            raise ValueError("内置智能体必须全局共享")

        now = utc_now_naive()
        await self.db.execute(update(Agent).where(Agent.is_default.is_(True)).values(is_default=False, updated_at=now))
        agent.is_default = True
        agent.updated_by = updated_by
        agent.updated_at = now
        await self.db.commit()
        await self.db.refresh(agent)
        return agent

    async def _slug_exists(self, slug: str) -> bool:
        result = await self.db.execute(select(Agent.id).where(Agent.slug == slug))
        return result.scalar_one_or_none() is not None

    async def _unique_slug(self, desired: str | None, name: str) -> str:
        base = _slugify(desired or name)
        candidate = base
        idx = 2
        # 预置 slug 由代码保留：启动登记按 slug 复用已有记录，不能落到自建记录上。
        while get_agent_preset(candidate) is not None or await self._slug_exists(candidate):
            suffix = f"-{idx}"
            candidate = f"{base[: 80 - len(suffix)]}{suffix}"
            idx += 1
        return candidate

    async def create(
        self,
        *,
        name: str,
        backend_id: str,
        slug: str | None = None,
        description: str | None = None,
        icon: str | None = None,
        pics: list[str] | None = None,
        config_json: dict | None = None,
        config_resource_access: dict[str, Collection[str]] | None = None,
        share_config: dict | None = None,
        is_default: bool = False,
        is_subagent: bool | None = None,
        created_by: str | None = None,
        creator: User | None = None,
        installed_from: str | None = None,
        commit: bool = True,
    ) -> Agent:
        resolved_is_subagent = resolve_agent_is_subagent(backend_id, is_subagent)
        if resolved_is_subagent and is_default:
            raise ValueError("子智能体不能设为默认智能体")
        owner_uid = str(created_by or "")
        default_share_config = {
            "version": 2,
            "read_scope": {
                "access_level": "user",
                "department_ids": [],
                "user_uids": [owner_uid],
            },
            "manage_scope": None,
        }
        allowed_access_levels = get_allowed_agent_access_levels(creator) if creator else None
        normalized_share_config = normalize_agent_share_config(
            share_config or default_share_config,
            allowed_access_levels=allowed_access_levels,
        )
        if is_default and (normalized_share_config.get("read_scope") or {}).get("access_level") != "global":
            raise ValueError("默认智能体必须全局共享")

        from yuxi.agents.buildin import get_agent_backend

        agent_slug = await self._unique_slug(slug, name)
        patch = config_json or {}
        config = merge_agent_config_json(
            {"context": {}},
            patch,
            resource_access=config_resource_access or {},
            context_schema=get_agent_backend(backend_id).context_schema,
        )
        if "manifest" in patch:
            _save_custom_manifest(
                config,
                slug=agent_slug,
                is_subagent=resolved_is_subagent,
                actor_role=getattr(creator, "role", None),
                backend_id=backend_id,
            )
        if "bot" in patch:
            _save_bot_declaration(
                config,
                slug=agent_slug,
                is_subagent=resolved_is_subagent,
                actor_role=getattr(creator, "role", None),
                backend_id=backend_id,
                existing=None,
            )
        _reject_unknown_top_level_keys(config, existing=None)
        _save_market(
            config, existing=None, actor_role=getattr(creator, "role", None), share_config=normalized_share_config
        )
        if installed_from:
            # 只有安装路径能写入来源；普通创建请求里带了会被上面的白名单拒绝。
            config["installed_from"] = installed_from
        agent = Agent(
            slug=agent_slug,
            backend_id=backend_id,
            name=name.strip() or "未命名智能体",
            description=description,
            icon=icon,
            pics=pics or [],
            config_json=config,
            share_config=normalized_share_config,
            is_default=False,
            is_subagent=resolved_is_subagent,
            created_by=created_by,
            updated_by=created_by,
            created_at=utc_now_naive(),
            updated_at=utc_now_naive(),
        )
        self.db.add(agent)
        if not commit:
            await self.db.flush()
            return agent
        await self.db.commit()
        await self.db.refresh(agent)
        if is_default:
            return await self.set_default(agent=agent, updated_by=created_by)
        return agent

    async def update(
        self,
        agent: Agent,
        *,
        name: str | None = None,
        description: str | None = None,
        icon: str | None = None,
        pics: list[str] | None = None,
        config_json: dict | None = None,
        config_resource_access: dict[str, Collection[str]] | None = None,
        share_config: dict | None = None,
        is_subagent: bool | None = None,
        updated_by: str | None = None,
        updater: User | None = None,
        commit: bool = True,
    ) -> Agent:
        if is_subagent is not None:
            agent.is_subagent = resolve_agent_is_subagent(agent.backend_id, is_subagent)
        if name is not None:
            agent.name = name.strip() or "未命名智能体"
        if description is not None:
            agent.description = description
        if icon is not None:
            agent.icon = icon
        if pics is not None:
            agent.pics = pics
        if config_json is not None:
            from yuxi.agents.buildin import get_agent_backend

            result = await self.db.execute(select(Agent.config_json).where(Agent.id == agent.id).with_for_update())
            row = result.one_or_none()
            if row is None:
                raise ValueError("智能体不存在")
            config = merge_agent_config_json(
                row[0],
                config_json,
                resource_access=config_resource_access or {},
                context_schema=get_agent_backend(agent.backend_id).context_schema,
            )
            if "manifest" in config_json:
                _save_custom_manifest(
                    config,
                    slug=agent.slug,
                    is_subagent=agent.is_subagent,
                    actor_role=getattr(updater, "role", None),
                    backend_id=agent.backend_id,
                )
            if "bot" in config_json:
                _save_bot_declaration(
                    config,
                    slug=agent.slug,
                    is_subagent=agent.is_subagent,
                    actor_role=getattr(updater, "role", None),
                    backend_id=agent.backend_id,
                    existing=row[0],
                )
            _reject_unknown_top_level_keys(config, existing=row[0])
            _save_market(config, existing=row[0], actor_role=getattr(updater, "role", None), share_config=share_config)
            preset_manifest = trusted_preset_manifest(agent)
            if preset_manifest and "schedule" in preset_manifest.surfaces and "context" in config_json:
                validate_headless_agent(backend_id=agent.backend_id, context=config["context"])
            agent.config_json = config
        if share_config is not None:
            if is_builtin_agent(agent):
                agent.share_config = DEFAULT_SHARE_CONFIG.copy()
            else:
                allowed_access_levels = get_allowed_agent_access_levels(updater) if updater else None
                agent.share_config = normalize_agent_share_config(
                    share_config,
                    allowed_access_levels=allowed_access_levels,
                )

        agent.updated_by = updated_by
        agent.updated_at = utc_now_naive()
        if commit:
            await self.db.commit()
            await self.db.refresh(agent)
        else:
            await self.db.flush()
        return agent

    async def delete(self, *, agent: Agent) -> None:
        await self.db.delete(agent)
        await self.db.commit()

    async def serialize(
        self,
        agent: Agent,
        *,
        user: User,
        include_configurable_items: bool = False,
        backend_info_cache: dict[tuple[str, bool, str], dict] | None = None,
    ) -> dict[str, Any]:
        data = agent.to_dict()
        manifest = _public_manifest(agent)
        data["manifest"] = manifest.model_dump(mode="json", by_alias=True, exclude_none=True)
        bot, automation_state = published_bot(agent)
        if bot is not None:
            data["bot"] = bot
            data["automation_state"] = automation_state
        raw_bot = (agent.config_json or {}).get("bot")
        data["config_json"] = {
            key: value for key, value in data["config_json"].items() if key not in {"manifest", "bot"}
        }
        data["bot_editable"] = (
            not agent.is_subagent
            and agent_origin(agent) == "custom"
            and _shipped_manifest(agent.slug) is None
            and user_can_manage_agent(user, agent)
        )
        if data["bot_editable"] and isinstance(raw_bot, dict):
            # 原始声明（含批准标记）只给管理者；目录里的 bot 是发布后的形态。
            data["bot_declaration"] = raw_bot
        # 预置（含没有清单的预置）的入口由代码拥有；只有自建主智能体的清单对管理者可编辑。
        data["manifest_editable"] = (
            not agent.is_subagent
            and agent_origin(agent) == "custom"
            and _shipped_manifest(agent.slug) is None
            and user_can_manage_agent(user, agent)
        )
        data["share_config"] = normalize_permission_config(
            agent.share_config,
        )
        permission = resolve_agent_permission(user, agent)
        is_builtin = is_builtin_agent(agent)
        data["can_manage"] = user_can_manage_agent(user, agent)
        data["effective_permission"] = permission.value
        data["is_builtin"] = is_builtin
        data["permission_locked"] = is_builtin
        data["origin"] = agent_origin(agent)
        data["market"] = market_state(agent)
        from yuxi.services.agent_capability_service import build_capability_summary

        data["capability_summary"] = await build_capability_summary(self.db, agent, user=user)

        from yuxi.agents.buildin import get_agent_backend

        backend = get_agent_backend(agent.backend_id)
        cache_key = (agent.backend_id, include_configurable_items, user.role)
        backend_info = backend_info_cache.get(cache_key) if backend_info_cache is not None else None
        if backend_info is None:
            backend_info = await backend.get_info(
                include_configurable_items=include_configurable_items,
                user_role=user.role,
                db=self.db if include_configurable_items else None,
                user=user if include_configurable_items else None,
            )
            if backend_info_cache is not None:
                backend_info_cache[cache_key] = backend_info
        data["capabilities"] = backend_info.get("capabilities", [])
        data["metadata"] = backend_info.get("metadata", {})
        if include_configurable_items:
            data["configurable_items"] = backend_info.get("configurable_items", {})
        return data


def _parse_custom_manifest(raw: dict, *, actor_role: str | None, backend_id: str, context: dict) -> AgentManifest:
    """自建清单：对话入口对管理者开放；后台任务只对平台管理员开放，且必须满足无人值守约束。"""
    manifest = parse_agent_manifest(raw)
    if manifest.task is not None and any(role.startswith(BUILTIN_ROLE_PREFIXES) for role in manifest.task.roles):
        raise AgentManifestError("自建智能体不能占用内置自动化角色")
    if "schedule" in manifest.surfaces:
        if actor_role != "superadmin":
            raise AgentManifestError("只有平台管理员可以发布自建后台任务")
        # 保存时就拒绝不能无人值守的配置：提交和执行前还会再查一次。
        validate_headless_agent(backend_id=backend_id, context=context)
        manifest = manifest.model_copy(update={"schedule": manifest.schedule.model_copy(update={"approved": True})})
    return manifest


def _save_custom_manifest(
    config: dict, *, slug: str, is_subagent: bool, actor_role: str | None, backend_id: str
) -> None:
    """在持久化前拒绝保留角色、子智能体入口和越权的后台任务。"""
    if _shipped_manifest(slug) is not None or is_subagent:
        raise AgentManifestError("预置清单和子智能体入口不可修改")
    if config["manifest"] is None:
        config.pop("manifest")
        return
    manifest = _parse_custom_manifest(
        config["manifest"], actor_role=actor_role, backend_id=backend_id, context=config.get("context") or {}
    )
    persisted = manifest.model_dump(mode="json", by_alias=True, exclude_none=True)
    # ``approved`` 对外不序列化（Field(exclude=True)），但必须随记录持久化。
    if manifest.schedule is not None and manifest.schedule.approved:
        persisted.setdefault("schedule", {})["approved"] = True
    config["manifest"] = persisted


def _save_bot_declaration(
    config: dict,
    *,
    slug: str,
    is_subagent: bool,
    actor_role: str | None,
    backend_id: str,
    existing: dict | None,
) -> None:
    """在持久化前收口 ``config_json.bot``。

    预置与子智能体的声明由代码拥有；自建声明不得占用内置角色，``unattended_approved``
    只能由平台管理员变更，声明自动化入口时保存即核对无人值守约束。

    Raises:
        BotDeclarationError: 声明不合法或越权。
    """
    if get_agent_preset(slug) is not None or is_subagent:
        raise BotDeclarationError("预置与子智能体的 Bot 声明不可修改")
    if config.get("bot") is None:
        config.pop("bot", None)
        return
    declaration = parse_bot_declaration(config["bot"])
    capabilities = declaration.capabilities
    if capabilities is not None and any(role.startswith(BUILTIN_ROLE_PREFIXES) for role in capabilities.roles):
        raise BotDeclarationError("自建智能体不能占用内置自动化角色")
    previous = (existing or {}).get("bot") if isinstance(existing, dict) else None
    previous_approved = bool(previous.get("unattended_approved")) if isinstance(previous, dict) else False
    if declaration.unattended_approved != previous_approved and actor_role != "superadmin":
        raise BotDeclarationError("只有平台管理员可以变更无值守批准标记")
    if "automation" in declaration.surfaces:
        validate_headless_agent(backend_id=backend_id, context=config.get("context") or {})
    config["bot"] = declaration.persisted()


def _public_manifest(agent: Agent) -> AgentManifest:
    """给兼容客户端提供缺省对话声明，只公开当前有效的显式清单。"""
    declaration = declared_bot(agent)
    if declaration is not None:
        # bot 优先：v1 字段由 bot 派生，冲突时不各自解释。
        # 与 v1 清单一致的保守规则：声明自动化却不满足无人值守约束时整条不发布；
        # 自建未批准时只发布对话入口。
        if "automation" in declaration.surfaces and not bot_headless_compliant(agent):
            _warn_once(agent.slug, f"已隐藏不符合无人值守约束的 Bot 声明：{agent.slug}")
            return AgentManifest(schema="synlora-agent-manifest.v1", surfaces=[])
        approved = trusted_preset_bot(agent) is not None or declaration.unattended_approved
        if "automation" in declaration.surfaces and not approved:
            _warn_once(agent.slug, f"已忽略未经平台管理员批准的 Bot 自动化入口：{agent.slug}")
        try:
            return parse_agent_manifest(derive_v1_manifest(declaration, automation_allowed=approved))
        except AgentManifestError:
            _warn_once(agent.slug, f"已忽略无法派生 v1 清单的 Bot 声明：{agent.slug}")
            return AgentManifest(schema="synlora-agent-manifest.v1", surfaces=[])
    explicit = _shipped_manifest(agent.slug)
    if agent.is_subagent or (explicit is not None and trusted_preset_manifest(agent) is None):
        return AgentManifest(schema="synlora-agent-manifest.v1", surfaces=[])
    if explicit is not None:
        try:
            if "schedule" in explicit.surfaces:
                validate_headless_agent(
                    backend_id=agent.backend_id, context=(agent.config_json or {}).get("context", {})
                )
        except AgentManifestError:
            _warn_once(agent.slug, f"已隐藏不符合无人值守约束的预置清单：{agent.slug}")
            return AgentManifest(schema="synlora-agent-manifest.v1", surfaces=[])
        return explicit
    raw = (agent.config_json or {}).get("manifest")
    if raw is not None:
        try:
            manifest = parse_agent_manifest(raw)
        except AgentManifestError:
            _warn_once(agent.slug, f"已忽略无法解析的自建清单：{agent.slug}")
            return AgentManifest(schema="synlora-agent-manifest.v1")
        if "schedule" in manifest.surfaces:
            # 只有平台管理员批准过的自建定时清单才发布；存量未批准声明按对话入口处理。
            if manifest.schedule is None or not manifest.schedule.approved:
                _warn_once(agent.slug, f"已忽略未经平台管理员批准的自建定时清单：{agent.slug}")
                return AgentManifest(schema="synlora-agent-manifest.v1", surfaces=["chat"])
            # 发布后仍要满足无人值守约束；不满足时按对话入口发布，不提供定时入口。
            try:
                validate_headless_agent(
                    backend_id=agent.backend_id, context=(agent.config_json or {}).get("context", {})
                )
            except AgentManifestError:
                _warn_once(agent.slug, f"已隐藏不符合无人值守约束的自建定时清单：{agent.slug}")
                return AgentManifest(schema="synlora-agent-manifest.v1", surfaces=["chat"])
        return manifest
    return AgentManifest(schema="synlora-agent-manifest.v1")


def published_manifest(agent: Agent) -> AgentManifest:
    """返回智能体当前对外发布的清单；定时会话等调用方据此核对入口是否仍有效。"""
    return _public_manifest(agent)


_warned: set[tuple[str, str]] = set()


def _warn_once(slug: str, message: str) -> None:
    """同一记录的同一告警只记一次；目录每次读取都会序列化全部可见智能体。"""
    if (slug, message) not in _warned:
        _warned.add((slug, message))
        logger.warning(message)


def merge_agent_config_json(
    existing: dict | None,
    patch: dict,
    *,
    resource_access: dict[str, Collection[str]],
    context_schema: type[BaseContext] = BaseContext,
) -> dict:
    """合并 Agent 配置补丁，并在资源字段上保留旧的不可见引用。"""
    if not isinstance(patch, dict):
        raise ValueError("智能体配置必须是对象")

    current = copy.deepcopy(existing) if isinstance(existing, dict) else {}
    patch_copy = copy.deepcopy(patch)
    merged = {**current, **patch_copy}
    if "context" not in patch:
        return merged

    patch_context = patch_copy["context"]
    if not isinstance(patch_context, dict):
        raise ValueError("智能体 context 配置必须是对象")

    current_context = current.get("context")
    if not isinstance(current_context, dict):
        current_context = {}
    merged_context = {**current_context, **patch_context}

    for field_name in context_schema.get_resource_fields().keys() & patch_context.keys():
        requested = validate_resource_selection(field_name, patch_context[field_name])
        if requested == "all" or not requested:
            merged_context[field_name] = requested
            continue

        if field_name not in resource_access:
            raise ValueError(f"智能体资源字段 {field_name} 未经过权限校验")
        accessible = {str(item) for item in resource_access[field_name]}
        previous = current_context.get(field_name, [])
        if previous == "all":
            previous = []
        previous = validate_resource_selection(field_name, previous)
        previous_set = set(previous)
        unauthorized_new = [item for item in requested if item not in accessible and item not in previous_set]
        if unauthorized_new:
            raise ValueError(f"无权新增智能体资源 {field_name}: {', '.join(unauthorized_new)}")

        requested_set = set(requested)
        kept_existing = [item for item in previous if item not in accessible or item in requested_set]
        new_visible = [item for item in requested if item in accessible and item not in previous_set]
        merged_context[field_name] = [*kept_existing, *new_visible]

    merged["context"] = merged_context
    return merged
