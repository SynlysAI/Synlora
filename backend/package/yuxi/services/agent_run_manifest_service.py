"""AgentRun 运行清单与执行指纹。

在 worker 取得执行所有权后准备唯一的执行 Context，从其实际配置
生成只含稳定标识与非敏感摘要的 manifest，
并以规范化 JSON 的 SHA-256 作为指纹。manifest 由 AgentRun 行拥有，
write-once 固化后不得改写；历史 Run 保持 NULL 表示 unknown。
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, fields
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.backends.paths import runtime_workdir_path
from yuxi.agents.buildin import get_agent_backend
from yuxi.agents.context import BaseContext, prepare_agent_runtime_context
from yuxi.repositories.agent_repository import (
    AgentRepository,
    published_manifest,
    validate_bot_unattended,
    validate_unattended_agent,
)
from yuxi.services.bot_config import UNATTENDED_RUN_KINDS
from yuxi.services.plane_context_service import (
    ResearchContextMetadata,
    is_schedule_surface,
    system_automation_context,
    validate_system_agent,
)
from yuxi.services.skills.personal import PERSONAL_SKILL_SOURCE_TYPE
from yuxi.services.workdir_service import AuthorizedWorkdir
from yuxi.storage.postgres.models_business import AgentRun, User

MANIFEST_SCHEMA_VERSION = 2
# 直接进入 manifest 的关键 limit 字段；未列出的 context 字段只以 config_digest 形式存在。
MANIFEST_LIMIT_FIELDS = (
    "max_execution_steps",
    "model_retry_times",
    "summary_threshold",
    "summary_keep_messages",
    "summary_tool_result_token_limit",
    "tool_token_limit",
)


@dataclass(frozen=True)
class PreparedRunExecution:
    """返回同一次准备产生的执行 Context 与持久化清单。"""

    manifest: dict
    context: BaseContext
    backend_id: str


def canonical_json(payload: Any) -> str:
    """键排序 + 紧凑分隔符的确定性序列化，保证字段顺序不影响指纹。"""
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str)


def compute_manifest_fingerprint(manifest: dict) -> str:
    """计算运行清单的 SHA-256 指纹。"""
    return hashlib.sha256(canonical_json(manifest).encode("utf-8")).hexdigest()


def compute_config_digest(normalized_context: dict) -> str:
    """对完整规范化 context 计算 SHA-256 摘要；prompt 等内容只以摘要形式进入 manifest。"""
    return hashlib.sha256(canonical_json(normalized_context or {}).encode("utf-8")).hexdigest()


def _resource_keys(value: Any) -> list[str]:
    """提取资源字段中的字符串键；非列表或非字符串项忽略，避免不可序列化值进入 manifest。"""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def build_manifest_payload(
    *,
    run_type: str,
    agent_slug: str,
    backend_id: str | None,
    model_spec: str | None,
    tool_approval_mode: str | None,
    normalized_context: dict,
    skill_entries: list[dict],
    code_revision: str | None,
    limits: dict,
) -> dict:
    """从已解析的执行资产组装 manifest；直接字段仅限稳定标识、摘要与关键 limit。

    limits 由调用方传入实际生效值（含 schema 默认值），不在此处解析。
    """
    return {
        "manifest_version": MANIFEST_SCHEMA_VERSION,
        "run_type": run_type,
        "agent": {
            "slug": agent_slug,
            "backend_id": backend_id,
        },
        "model": {
            "spec": model_spec if isinstance(model_spec, str) and model_spec else None,
        },
        "tool_approval_mode": tool_approval_mode,
        "resources": {
            "tools": _resource_keys(normalized_context.get("tools")),
            "mcps": _resource_keys(normalized_context.get("mcps")),
            "skills": skill_entries,
        },
        "limits": limits,
        "config_digest": compute_config_digest(normalized_context),
        "code_revision": code_revision or "unresolved",
    }


def build_skill_manifest_entries(config: dict, skill_scope: dict) -> list[dict]:
    """只从首次授权解析结果投影 Skill 身份与实际预加载内容摘要。"""
    slugs = list(dict.fromkeys([*_resource_keys(config.get("skills")), *skill_scope["preloaded_skills"]]))
    entries = []
    for slug in slugs:
        metadata = skill_scope["skill_metadata"][slug]
        personal = metadata["source_scope"] == PERSONAL_SKILL_SOURCE_TYPE
        entry = {
            "slug": slug,
            "version": None if personal else metadata["version"],
            "content_hash": None if personal else metadata["content_hash"],
        }
        if slug in skill_scope["preloaded_skill_contents"]:
            content = skill_scope["preloaded_skill_contents"][slug]
            entry["preload_content_hash"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        entries.append(entry)
    return entries


def resolve_code_revision() -> str | None:
    """读取部署环境提供的代码 revision；缺失时由 build_manifest_payload 显式记为 unresolved。"""
    revision = os.getenv("YUXI_CODE_REVISION", "").strip()
    return revision or None


async def prepare_run_execution(
    *,
    run: AgentRun,
    user: User,
    db: AsyncSession,
    workdir_binding: AuthorizedWorkdir,
    worker_id: str,
) -> PreparedRunExecution:
    """准备唯一执行 Context，并从实际配置派生持久化摘要。"""
    agent_item = await AgentRepository(db).get_visible_by_slug(
        slug=run.agent_slug,
        user=user,
        kind="subagent" if run.run_type == "subagent" else "main",
    )
    if agent_item is None:
        raise ValueError("智能体不存在或无权限访问")
    plane_runtime = (getattr(run, "origin_metadata", None) or {}).get("plane") or None
    bot_runtime = (getattr(run, "origin_metadata", None) or {}).get("bot") or None
    if bot_runtime and str(bot_runtime.get("kind") or "") in UNATTENDED_RUN_KINDS:
        # 入队后配置可能变化：无值守运行执行前再查一次声明与无人值守约束。
        validate_bot_unattended(agent_item)
    if (system_context := system_automation_context(plane_runtime)) is not None:
        # 入队后配置仍可能变化，以真正执行的记录为准。
        validate_system_agent(ResearchContextMetadata.model_validate(system_context), uid=user.uid, agent=agent_item)
    else:
        # 自建定时任务走用户身份：执行前同样复查无人值守约束，入队后改配的运行不执行。
        validate_unattended_agent(agent_item)
        if is_schedule_surface(plane_runtime) and "schedule" not in published_manifest(agent_item).surfaces:
            # 定时会话的智能体在入队后被改配成只剩 chat 入口：这次运行不再以定时装配执行。
            raise ValueError("该智能体当前不提供定时入口")
    backend = get_agent_backend(agent_item.backend_id)

    context = backend.context_schema()
    configured = (agent_item.config_json or {}).get("context") or {}
    if system_context is not None:
        # 清单的无人值守约束把省略能力解释为空，不能继承 ChatbotContext 的交互式默认值。
        configured = {
            **configured,
            **{name: [] for name in type(context).get_resource_fields()},
        }
    configurable_fields = {item.name for item in fields(context) if item.metadata.get("configurable", True)}
    context.update_config(configured)
    payload = run.input_payload
    context.update(
        {
            "thread_id": run.conversation_thread_id,
            "uid": str(user.uid),
            "run_id": run.id,
            "request_id": run.request_id,
            "worker_id": worker_id,
            "runtime_scope_id": run.runtime_scope_id or run.conversation_thread_id,
            "workdir_relative_path": workdir_binding.workdir_path,
            "workdir_path": runtime_workdir_path(workdir_binding.workdir_path),
        }
    )
    if payload.get("model_spec"):
        context.model = payload["model_spec"]
    if payload.get("tool_approval_mode"):
        context.tool_approval_mode = payload["tool_approval_mode"]
    # Plane 兼容层运行时数据（research/page 上下文与 MCP 描述）：
    # 非 schema 可配置字段，仅本次执行可见，不进入 manifest
    if plane_runtime:
        context.plane_runtime = plane_runtime
    if bot_runtime:
        # Bot 运行元数据（实例、事项、种类）：装配与提示词按它分流，不进入 manifest。
        context.bot_runtime = bot_runtime
        collaboration_meta = bot_runtime.get("collaboration") if isinstance(bot_runtime, dict) else None
        if isinstance(collaboration_meta, dict) and collaboration_meta.get("required"):
            from yuxi.services import bot_run_contract_service

            collaboration_context = await bot_run_contract_service.load_contract_runtime_context(
                db,
                run_id=str(run.id),
            )
            if collaboration_context is None:
                raise ValueError("协作运行缺少运行契约修订")
            bot_run_contract_service.validate_contract_runtime_context(collaboration_context)
            context.bot_collaboration = collaboration_context
    elif run.run_type not in {"subagent", "bot"}:
        from yuxi.services.plane_data_reference_service import resolve_plane_reference_access

        # 原生对话的科研空间引用工具：开关与 Plane 绑定在每次运行时重新判定。
        context.plane_reference_tools = await resolve_plane_reference_access(db, user)
    if run.run_type == "subagent":
        parent_thread_id = str((payload.get("runtime") or {}).get("parent_thread_id") or "").strip()
        if not parent_thread_id:
            raise ValueError("子智能体运行缺少必需的 parent_thread_id")
        context.update({"parent_thread_id": parent_thread_id, "is_subagent_runtime": True})
    context = await prepare_agent_runtime_context(context)
    if not getattr(context, "_runtime_prepared", False):
        raise ValueError("执行用户不存在，无法准备 Context")

    # 身份、租约与路径不属于可配置字段；完整 prompt 仅通过摘要进入 manifest。
    effective_config = {name: getattr(context, name) for name in configurable_fields}
    manifest = build_manifest_payload(
        run_type=run.run_type,
        agent_slug=run.agent_slug,
        backend_id=agent_item.backend_id,
        model_spec=context.model,
        tool_approval_mode=context.tool_approval_mode,
        normalized_context=effective_config,
        limits={name: getattr(context, name, None) for name in MANIFEST_LIMIT_FIELDS},
        skill_entries=build_skill_manifest_entries(effective_config, context._skill_runtime_snapshot),
        code_revision=resolve_code_revision(),
    )
    return PreparedRunExecution(manifest=manifest, context=context, backend_id=agent_item.backend_id)
