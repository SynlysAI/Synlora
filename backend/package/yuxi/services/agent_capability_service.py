"""智能体能力摘要：按已保存的配置派生一份可发布的描述，不授予权限。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.buildin import get_agent_backend
from yuxi.agents.toolkits.service import get_tool_metadata
from yuxi.repositories.agent_repository import READONLY_BASE_TOOLS, SENSITIVE_BASE_TOOLS
from yuxi.storage.postgres.models_business import Agent

_BASE_TOOL_LABELS = {
    "ls": "列目录",
    "read_file": "读文件",
    "glob": "搜索文件",
    "grep": "搜索内容",
    "write_file": "写文件",
    "edit_file": "改文件",
    "execute": "执行命令",
    "present_artifacts": "交付文件",
    "ask_user_question": "向用户提问",
}
# Plane 注入的只读工具由运行时按前缀识别（见 plane_mcp_client.PLANE_READ_ONLY_PREFIXES），不写进
# context.tools。课题巡检这类预置的 tools 为空，所以「没有配置任何本地工具与技能」就是最只读的形态。


def _selection(value: Any) -> list[str] | str | None:
    """把资源选择归一成 ``"all"``、字符串列表或 ``None``。"""
    if value == "all":
        return "all"
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    return None


def _base_tools(agent: Agent, context: dict) -> list[dict[str, str]]:
    """主智能体恒有的基础工具：只读四项；审批放开或 Plane 绑定时含写工具；子智能体不含写工具。"""
    if agent.is_subagent:
        names = list(READONLY_BASE_TOOLS)
    else:
        approval = str(context.get("tool_approval_mode") or "default")
        names = list(READONLY_BASE_TOOLS)
        if approval == "always_trust":
            names.extend(SENSITIVE_BASE_TOOLS)
    return [{"slug": name, "name": _BASE_TOOL_LABELS.get(name, name)} for name in names]


def capability_summary_from_config(
    agent: Agent,
    *,
    context: dict,
    defaults: Any,
    tool_options: list[dict],
    skill_options: list[dict],
    subagents: list[Agent],
    knowledge_count: int,
) -> dict[str, Any]:
    """由已保存的配置与当前用户可见的资源选项拼出摘要。

    Args:
        agent: 被序列化的智能体记录。
        context: 已保存的 ``config_json.context``。
        defaults: 智能体后端 Context 的默认实例，缺省字段按它展开。
        tool_options: 当前用户可见的内置工具元数据。
        skill_options: 当前用户可用的共享与个人 Skill。
        subagents: ``subagents`` 选择解析后仍可见的子智能体记录。
        knowledge_count: 解析后可见的知识库数量。

    Returns:
        ``tools / skills / subagents / knowledges / base_tools / readonly`` 六个键。
    """
    context = context if isinstance(context, dict) else {}
    by_slug = {item.get("slug"): item for item in tool_options}
    tools_value = _selection(context.get("tools", getattr(defaults, "tools", "all")))
    if tools_value == "all":
        tools = [
            {"slug": item["slug"], "name": str(item.get("name") or item["slug"]), "tags": list(item.get("tags") or [])}
            for item in tool_options
        ]
    elif tools_value:
        tools = [
            {
                "slug": slug,
                "name": str(by_slug.get(slug, {}).get("name") or slug),
                "tags": list(by_slug.get(slug, {}).get("tags") or []),
            }
            for slug in tools_value
        ]
    else:
        tools = []
    # 只读 = 主智能体且没有配置任何本地工具：运行时它只会拿到 Plane 注入的只读工具。
    skills_value = _selection(context.get("skills", getattr(defaults, "skills", "all")))
    if skills_value == "all":
        skills = [{"slug": item["slug"], "name": str(item.get("name") or item["slug"])} for item in skill_options]
    elif skills_value:
        by_skill = {item.get("slug"): item for item in skill_options}
        skills = [{"slug": slug, "name": str(by_skill.get(slug, {}).get("name") or slug)} for slug in skills_value]
    else:
        skills = []
    readonly = not agent.is_subagent and not tools and not skills
    return {
        "tools": tools,
        "skills": skills,
        "readonly": readonly,
        "subagents": [
            {"slug": item.slug, "name": item.name, "description": item.description or "", "icon": item.icon or ""}
            for item in subagents
        ],
        "knowledges": knowledge_count,
        "base_tools": _base_tools(agent, context),
    }


async def build_capability_summary(db: AsyncSession, agent: Agent, *, user: Any) -> dict[str, Any]:
    """读取目录时按请求者可见范围解析智能体的工具、技能、子智能体与知识库。

    摘要描述的是「按保存配置、对当前请求者可见」的能力；运行时还会合并 Skill 依赖工具和 Plane
    注入工具，所以它不承诺与实际装配完全一致。摘要不授予权限。

    Args:
        db: 当前请求的数据库会话。
        agent: 被序列化的智能体记录。
        user: 发起请求的用户；技能与知识库按其可见范围过滤，与运行时口径一致。

    Returns:
        与 :func:`capability_summary_from_config` 相同的结构；读取失败时各项为空，不阻断目录。
    """
    context = (agent.config_json or {}).get("context") if isinstance(agent.config_json, dict) else {}
    context = context if isinstance(context, dict) else {}
    tool_options = [
        {"slug": item.get("slug"), "name": item.get("name"), "tags": item.get("tags") or []}
        for item in get_tool_metadata(category="buildin")
        if item.get("slug")
    ]
    defaults = get_agent_backend(agent.backend_id).context_schema()
    skill_value = _selection(context.get("skills", defaults.skills))
    skill_options: list[dict] = []
    if skill_value:
        from yuxi.services.skills.catalog import list_accessible_skills

        accessible = await list_accessible_skills(db, user)
        skill_options = [{"slug": item.slug, "name": item.name} for item in accessible]
    subagent_value = _selection(context.get("subagents", getattr(defaults, "subagents", [])))
    subagents: list[Agent] = []
    if subagent_value and not agent.is_subagent:
        # 与运行时同一口径：只列请求者可见的子智能体，否则会把别人私有的子智能体名称与描述泄漏出去。
        from yuxi.repositories.agent_repository import AgentRepository

        visible = await AgentRepository(db).list_visible_subagents(user=user)
        by_slug = {item.slug: item for item in visible}
        selected = set(subagent_value) if subagent_value != "all" else None
        subagents = [item for slug, item in by_slug.items() if selected is None or slug in selected]
        order = {slug: index for index, slug in enumerate(subagent_value if subagent_value != "all" else [])}
        subagents.sort(key=lambda item: order.get(item.slug, len(order)))
    knowledge_value = _selection(context.get("knowledges", defaults.knowledges))
    knowledge_count = 0
    if knowledge_value:
        from yuxi.knowledge.runtime import knowledge_base

        databases = await knowledge_base.get_databases_by_user(user)
        if knowledge_value == "all":
            knowledge_count = len(databases)
        else:
            allowed = set(knowledge_value)
            knowledge_count = sum(1 for item in databases if str(item.kb_id) in allowed)
    return capability_summary_from_config(
        agent,
        context=context,
        defaults=defaults,
        tool_options=tool_options,
        skill_options=skill_options,
        subagents=subagents,
        knowledge_count=knowledge_count,
    )
