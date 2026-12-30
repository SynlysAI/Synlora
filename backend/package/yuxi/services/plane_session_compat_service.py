"""Plane v1 Sessions 兼容层：会话映射、run 提交、审批桥与 durable 事件投影。

对外契约对齐老平台：v1 session = yuxi Conversation(thread_id)；v1 run id 是
兼容层生成的稳定 id（= 提交 request_id），审批 resume 后内部 AgentRun 更新而
对外 id 不变；事件按 Synlora v1 字典投影到 plane_session_events（session 级
单调 seq，token 级增量不落库）。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.agent_repository import AgentRepository, published_manifest
from yuxi.repositories.agent_run_repository import AgentRunRepository
from yuxi.repositories.conversation_repository import (
    INVOCATION_CONVERSATION_SOURCES,
    ConversationRepository,
)
from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository
from yuxi.repositories.plane_session_compat_repository import (
    PlaneCompatRunRepository,
    PlaneSessionEventRepository,
)
from yuxi.services.agent_request_service import AgentRequestInput, RunOrigin, submit_agent_request
from yuxi.services.agent_run_service import create_resume_run_view, request_cancel_agent_run
from yuxi.services.conversation_service import create_thread_view, ensure_conversation_writable
from yuxi.services.input_message_service import build_chat_input_message
from yuxi.services.plane_artifact_delivery import (
    HTTP_PUT_MIN_BYTES,
    ArtifactDeliveryError,
    content_type_for,
    kind_for,
    parse_mcp_json,
    poll_write_result,
    sha256_file,
    staged_artifact,
    upload_via_chunks,
    upload_via_http,
)
from yuxi.services.plane_auth_service import SYSTEM_PLANE_IDENTITY_PREFIX, plane_config
from yuxi.services.plane_context_service import (
    DATA_PROPOSAL_TOOL,
    PlaneMcpRuntime,
    ResearchContextError,
    ResearchContextMetadata,
    validate_plane_mcp_scope,
    validate_plane_metadata_scope,
    validate_research_context,
    validate_system_runtime,
    validate_weekly_report_scope,
)
from yuxi.services.plane_data_backflow_service import (
    DATA_TOOL_NAMES,
    create_data_product,
    extract_data_citations,
    record_data_citations,
)
from yuxi.services.plane_mcp_client import (
    WEEKLY_REPORT_BOT_TOOL_NAMES,
    PlaneUnifiedMcpClient,
    load_plane_mcp_token,
    store_plane_mcp_token,
    store_plane_weekly_report_token,
)
from yuxi.services.plane_proposal_service import (
    OPERATION_EVENT,
    parse_research_operation,
    research_operation_payload,
)
from yuxi.services.run_queue_service import append_run_stream_event, list_run_stream_events, publish_cancel_signals
from yuxi.storage.postgres.models_business import (
    AgentRun,
    Conversation,
    Message,
    PlaneArtifactDelivery,
    Project,
    User,
)
from yuxi.storage.postgres.models_business import PlaneCompatRun as PlaneCompatRunModel
from yuxi.storage.redis import get_async_redis_client
from yuxi.utils.datetime_utils import utc_now_naive
from yuxi.utils.logging_config import logger

PLANE_SESSION_SOURCE = "plane"
DEFAULT_PLANE_AGENT_SLUG = "default-chatbot"
# Plane 会话入口：Dock 对话 / Dock 定时计划的一次运行。定时运行无人值守，装配时只给 Plane 注入的只读工具。
SURFACE_CHAT = "chat"
SURFACE_SCHEDULE = "schedule"
V1_TERMINAL_TURN_EVENTS = ("turn/end", "turn/aborted")
ARGS_PREVIEW_LIMIT = 600
# Plane 科研自动化 run 的对账键前缀；来源筛拣与观测按此识别
AUTOMATION_EXTERNAL_RUN_ID_PREFIX = "automation:"
# 工具消息的终态；running/interrupted/abandoned 行的内容不是可展示的结果
TOOL_RESULT_STATUSES = ("completed", "failed")


def _approval_mode_to_yuxi(mode: str) -> str:
    """v1 审批模式映射为 yuxi 工具审批模式。"""
    return "always_trust" if mode == "always_allow" else "default"


def _yuxi_status_to_v1(status: str) -> str:
    """内部 run 状态映射为 v1 会话语义状态。"""
    return {
        "pending": "running",
        "running": "running",
        "cancel_requested": "running",
        "completed": "completed",
        "failed": "failed",
        "cancelled": "aborted",
        "interrupted": "running",
    }.get(status, status)


def run_origin(external_run_id: str | None) -> str:
    """按 Plane 对账键前缀区分自动化 run 与交互式 Plane run。"""
    if str(external_run_id or "").startswith(AUTOMATION_EXTERNAL_RUN_ID_PREFIX):
        return "automation"
    return PLANE_SESSION_SOURCE


def _log_run_event(
    event: str,
    *,
    v1_run_id: str,
    external_run_id: str | None,
    run: AgentRun | None,
    agent_slug: str | None = None,
    model_spec: str | None = None,
    status: str | None = None,
) -> None:
    """以固定字段记录 v1 run 的提交与终态，供按来源筛拣与统计自动化流量。"""
    manifest = (run.manifest or {}) if run is not None else {}
    duration_ms = None
    if run is not None and run.created_at and run.finished_at and run.finished_at >= run.created_at:
        duration_ms = int((run.finished_at - run.created_at).total_seconds() * 1000)
    logger.info(
        "plane.run.{} run_id={} external_run_id={} origin={} agent={} model={} status={} duration_ms={}",
        event,
        v1_run_id,
        external_run_id,
        run_origin(external_run_id),
        agent_slug or (run.agent_slug if run is not None else None),
        model_spec or ((manifest.get("model") or {}).get("spec") if manifest else None),
        status,
        duration_ms,
    )


def _tool_result_payload(message: Message, v1_run_id: str) -> dict[str, Any]:
    """把工具消息投影为 v1 tool/result 负载，失败结果带 ok=false 与 error。

    失败有两种来源：ToolMessage 自身的失败态，以及 Plane MCP 工具把异常
    转成的 ``{"ok": false, "error": ...}`` 结果（见 plane_mcp_client）。
    """
    metadata = message.extra_metadata or {}
    error = None
    if message.execution_status == "failed":
        error = str(metadata.get("error_message") or message.content or "工具执行失败")
    elif isinstance(message.content, str) and message.content.lstrip().startswith("{"):
        try:
            envelope = json.loads(message.content)
        except ValueError:
            envelope = None
        if isinstance(envelope, dict) and envelope.get("ok") is False:
            error = str(envelope.get("error") or "工具执行失败")

    payload: dict[str, Any] = {
        "name": metadata.get("tool_name") or "tool",
        "tool_call_id": metadata.get("tool_call_id"),
        "ok": error is None,
        "content": message.content,
        "run_id": v1_run_id,
    }
    if error:
        payload["error"] = error
    return payload


def _normalize_weekly_report(weekly_report: dict | None, token: str) -> dict | None:
    """校验 Plane 交互式周报运行块；令牌只进入 Redis，不进入运行元数据。"""
    if weekly_report is None:
        if token:
            raise HTTPException(422, "周报令牌缺少运行元数据")
        return None
    if not isinstance(weekly_report, dict):
        raise HTTPException(422, "weekly_report 必须是对象")
    url = str(weekly_report.get("url") or "").strip()
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(422, "周报 MCP 地址无效")
    allowed_tools = weekly_report.get("allowed_tools")
    if (
        not isinstance(allowed_tools, list)
        or not allowed_tools
        or any(not isinstance(name, str) for name in allowed_tools)
        or len(set(allowed_tools)) != len(allowed_tools)
        or not set(allowed_tools) <= set(WEEKLY_REPORT_BOT_TOOL_NAMES)
    ):
        raise HTTPException(422, "周报 MCP 工具授权无效")
    allowed_actions = weekly_report.get("allowed_actions") or []
    if not isinstance(allowed_actions, list) or any(
        not isinstance(action, str) or not action or len(action) > 64 for action in allowed_actions
    ):
        raise HTTPException(422, "周报动作授权无效")
    if (
        not token
        or token != token.strip()
        or not token.isascii()
        or any(ord(character) < 33 or ord(character) > 126 for character in token)
        or not token.startswith("pwr_")
        or not 40 <= len(token) <= 128
    ):
        raise HTTPException(401, "缺少有效的周报 MCP 令牌")
    return {
        "url": url[:1024],
        "grant_id": str(weekly_report.get("grant_id") or "")[:64],
        "allowed_actions": [str(action) for action in allowed_actions][:32],
        "allowed_tools": [str(name) for name in allowed_tools],
        "expires_at": str(weekly_report.get("expires_at") or "")[:64] or None,
    }


_WORKFLOW_KEYS = ("workflow_key", "workflow_version", "input_version", "output_contract_version")


def _normalize_workflow(workflow: dict | None) -> dict | None:
    """校验版本化工作流/输出契约元数据，限制字段与长度。"""
    if workflow is None:
        return None
    if not isinstance(workflow, dict):
        raise HTTPException(422, "workflow 必须是对象")
    normalized: dict[str, str] = {}
    for key in _WORKFLOW_KEYS:
        value = workflow.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > 128:
            raise HTTPException(422, f"workflow.{key} 无效")
        cleaned = value.strip()
        if cleaned:
            normalized[key] = cleaned
    if not normalized.get("workflow_key") or not normalized.get("workflow_version"):
        raise HTTPException(422, "workflow 缺少 workflow_key 或 workflow_version")
    return normalized


class PlaneSessionCompatService:
    """v1 Sessions 兼容用例（会话、run、审批、事件）。"""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.runs = PlaneCompatRunRepository(db)
        self.events = PlaneSessionEventRepository(db)

    # ------------------------------------------------------------------
    # 会话
    # ------------------------------------------------------------------

    async def create_session(self, *, user, body: dict[str, Any]) -> dict:
        """创建 v1 会话：落 yuxi Conversation，plane 专属字段进 metadata。

        每个 Plane 会话（Route）独享一个 implicit Project 与 Workdir：历史文件、
        摘要与工具结果只留在产生它们的会话目录，Workspace 只负责持久化，
        不作为新 Run 的默认上下文。
        """
        request_id = str(uuid.uuid4())
        if not body.get("approval_mode"):
            body = {
                **body,
                "approval_mode": getattr(plane_config, "plane_default_approval_mode", "always_allow"),
            }
        metadata = {
            "source": PLANE_SESSION_SOURCE,
            "plane": {
                key: value
                for key, value in body.items()
                if key
                in (
                    "approval_mode",
                    "enabled_plugins",
                    "enabled_mcp",
                    "research_context",
                    "plane_mcp",
                    "plane_meta",
                    "model_provider_id",
                    "surface",
                )
            },
        }
        surface = str(body.get("surface") or SURFACE_CHAT)
        if surface not in (SURFACE_CHAT, SURFACE_SCHEDULE):
            raise HTTPException(422, "surface 必须为 chat 或 schedule")
        metadata["plane"]["surface"] = surface
        metadata["plane"]["workspace_tree_enabled"] = bool(getattr(plane_config, "plane_workspace_tree_enabled", False))
        # Plane 创建会话不带助手标识：请求体 → 部署配置 → 默认智能助手
        agent_slug = body.get("assistant_id") or plane_config.plane_agent_slug or DEFAULT_PLANE_AGENT_SLUG
        if surface == SURFACE_SCHEDULE:
            await self._require_schedule_agent(db=self.db, user=user, agent_slug=agent_slug)
        result = await create_thread_view(
            agent_slug=agent_slug,
            request_id=request_id,
            title=(body.get("title") or "").strip() or None,
            metadata=metadata,
            # 不传 project_id 时由原生链路创建 implicit Project，会话之间不共享 Workdir
            project_id=body.get("project_id") or None,
            db=self.db,
            current_uid=user.uid,
        )
        conversation = await ConversationRepository(self.db).get_conversation_by_thread_id(result["id"])
        return self._session_doc(conversation)

    @staticmethod
    async def _require_schedule_agent(*, db: AsyncSession, user, agent_slug: str) -> None:
        """定时会话只能绑定当前发布了 ``schedule`` 入口的智能体。

        入口由 Plane 在创建会话时声明，不能只信这个声明：没有 ``schedule`` 入口的智能体
        收到定时会话时，会以 Dock 对话的装配运行、带上本地工具。这里在创建会话时就读一次
        目录，不一致直接拒绝。

        Raises:
            HTTPException: 智能体不存在（404）或当前没有发布 ``schedule`` 入口（403）。
        """
        agent = await AgentRepository(db).get_visible_by_slug(slug=agent_slug, user=user) if agent_slug else None
        if agent is None:
            raise HTTPException(404, "智能体不存在")
        published = published_manifest(agent)
        if "schedule" not in published.surfaces:
            raise HTTPException(403, "该智能体当前不提供定时入口")

    async def get_own_session(self, thread_id: str, user) -> Conversation:
        """读取归属会话；别名身份只读，写操作由调用方拒绝。"""
        conversation = await ConversationRepository(self.db).get_conversation_by_thread_id(thread_id)
        if conversation is None or conversation.status == "deleted":
            raise HTTPException(404, "会话不存在")
        if conversation.uid == user.uid:
            return conversation
        if conversation.uid.startswith(f"plane:{SYSTEM_PLANE_IDENTITY_PREFIX}"):
            raise HTTPException(404, "会话不存在")
        if user.id in await self._alias_user_ids(user):
            raise HTTPException(409, "历史 Plane 会话为只读记录，请发起新会话")
        raise HTTPException(404, "会话不存在")

    async def _alias_user_ids(self, user) -> list[int]:
        """当前用户经绑定连通的别名账户 id 集合（含自身）。"""
        if user.uid.startswith(f"plane:{SYSTEM_PLANE_IDENTITY_PREFIX}"):
            return [user.id]
        links = await PlaneAccountLinkRepository(self.db).list_for_synlora_user(user.id)
        alias_ids = [user.id]
        for link in links:
            plane_uid = f"plane:{link.plane_user_id}"
            result = await self.db.execute(select(User.id).where(User.uid == plane_uid, User.is_deleted == 0))
            row = result.scalar_one_or_none()
            if row is not None:
                alias_ids.append(row)
        return alias_ids

    async def list_sessions(self, user) -> list[dict]:
        """列出本人及别名身份的 v1 会话（updated_at 倒序）。"""
        repo = ConversationRepository(self.db)
        docs: list[Conversation] = []
        seen: set[str] = set()
        for user_id in await self._alias_user_ids(user):
            result = await self.db.execute(select(User.uid).where(User.id == user_id))
            uid = result.scalar_one_or_none()
            if uid is None:
                continue
            for conversation in await repo.list_conversations(
                uid=uid,
                status="active",
                limit=500,
                exclude_sources=INVOCATION_CONVERSATION_SOURCES,
            ):
                if conversation.thread_id not in seen:
                    seen.add(conversation.thread_id)
                    docs.append(conversation)
        docs.sort(key=lambda item: item.updated_at or utc_now_naive(), reverse=True)
        return [self._session_doc(item) for item in docs]

    def _session_doc(self, conversation: Conversation) -> dict:
        """会话投影为 v1 形状（`_id`/`id` 双键兼容 Plane 读取）。"""
        plane_meta = dict(((conversation.extra_metadata or {}).get("plane")) or {})
        return {
            "_id": conversation.thread_id,
            "id": conversation.thread_id,
            "user_id": conversation.uid,
            "assistant_id": conversation.agent_id,
            "title": conversation.title,
            "archived": conversation.status == "archived",
            "message_count": conversation.message_count if hasattr(conversation, "message_count") else None,
            "model_provider_id": plane_meta.get("model_provider_id"),
            "project_id": conversation.project_id,
            "approval_mode": plane_meta.get("approval_mode") or "ask_for_dangerous",
            "enabled_plugins": plane_meta.get("enabled_plugins"),
            "enabled_mcp": plane_meta.get("enabled_mcp"),
            "research_context": plane_meta.get("research_context"),
            "plane_mcp": plane_meta.get("plane_mcp"),
            "plane_meta": plane_meta.get("plane_meta"),
            "surface": plane_meta.get("surface") or SURFACE_CHAT,
            "origin": PLANE_SESSION_SOURCE
            if (conversation.extra_metadata or {}).get("source") == PLANE_SESSION_SOURCE
            else "SYNLORA",
            "updated_at": (conversation.updated_at or conversation.created_at).isoformat()
            if conversation.updated_at or conversation.created_at
            else None,
        }

    async def patch_session(self, thread_id: str, user, body: dict[str, Any]) -> dict:
        """更新 v1 会话（标题/归档/审批模式）。"""
        conversation = await self.get_own_session(thread_id, user)
        repo = ConversationRepository(self.db)
        updates: dict[str, Any] = {}
        plane = dict((conversation.extra_metadata or {}).get("plane") or {})
        if body.get("title") is not None:
            updates["title"] = str(body["title"]).strip()
        if body.get("archived") is not None:
            updates["status"] = "archived" if body["archived"] else "active"
        if body.get("approval_mode") is not None:
            ensure_conversation_writable(conversation)
            mode = body["approval_mode"]
            if mode not in ("always_allow", "ask_for_dangerous"):
                raise HTTPException(422, "approval_mode 非法")
            plane["approval_mode"] = mode
            updates["metadata"] = {**(conversation.extra_metadata or {}), "plane": plane}
        if updates:
            await repo.update_conversation(thread_id, **updates)
        conversation = await repo.get_conversation_by_thread_id(thread_id)
        return self._session_doc(conversation)

    async def delete_session(self, thread_id: str, user) -> dict:
        """软删会话（best-effort，与老平台一致返回 ok）。"""
        await self.get_own_session(thread_id, user)
        await ConversationRepository(self.db).delete_conversation(thread_id, soft_delete=True)
        await self.db.commit()
        return {"ok": True}

    # ------------------------------------------------------------------
    # run 提交与审批桥
    # ------------------------------------------------------------------

    async def submit_run(
        self,
        *,
        thread_id: str,
        user,
        text: str,
        external_run_id: str = "",
        page_context: dict | None = None,
        context_token: str = "",
        mcp_token: str = "",
        research_context: ResearchContextMetadata | None = None,
        plane_mcp: PlaneMcpRuntime | None = None,
        weekly_report: dict | None = None,
        weekly_report_token: str = "",
        workflow: dict | None = None,
        plane_meta: dict | None = None,
        plane_user: dict | None = None,
    ) -> dict:
        """提交 v1 run：上下文校验、幂等映射、FIFO 提交与 user/message 事件。"""
        conversation = await self.get_own_session(thread_id, user)
        ensure_conversation_writable(conversation)
        plane_meta_store = dict((conversation.extra_metadata or {}).get("plane") or {})
        stored_context = plane_meta_store.get("research_context")
        bound_context = ResearchContextMetadata.model_validate(stored_context) if stored_context else None
        effective_context = research_context or bound_context
        if (bound_context and bound_context.is_system_automation) or (
            effective_context and effective_context.is_system_automation
        ):
            if not bound_context or bound_context.normalized_projection() != effective_context.normalized_projection():
                raise HTTPException(403, "科研系统会话不能变更授权目标")
            if not external_run_id.startswith(AUTOMATION_EXTERNAL_RUN_ID_PREFIX):
                raise HTTPException(422, "科研系统运行缺少自动化标识")
        effective_mcp = None
        if plane_meta is not None and effective_context is None:
            raise HTTPException(403, "Plane 元数据需要有效的科研上下文")
        if effective_context is not None:
            try:
                await validate_research_context(token=context_token, expected=effective_context)
            except ResearchContextError as exc:
                raise HTTPException(exc.status_code, exc.message)
            effective_mcp = plane_mcp or (
                PlaneMcpRuntime.model_validate(plane_meta_store["plane_mcp"])
                if plane_meta_store.get("plane_mcp")
                else None
            )
            await validate_system_runtime(
                effective_context,
                db=self.db,
                user=user,
                agent_slug=conversation.agent_id,
                context_token=context_token,
                mcp_token=mcp_token,
                plane_mcp=effective_mcp,
            )
            if effective_mcp is not None:
                if not effective_context.is_system_automation:
                    try:
                        validate_plane_mcp_scope(effective_mcp, effective_context)
                    except ResearchContextError as exc:
                        raise HTTPException(exc.status_code, exc.message) from exc
                    if not mcp_token:
                        raise HTTPException(401, "缺少 Plane MCP 令牌")
                await store_plane_mcp_token(thread_id, mcp_token)
            if plane_meta is not None:
                try:
                    validate_plane_metadata_scope(plane_meta, effective_context)
                except ResearchContextError as exc:
                    raise HTTPException(exc.status_code, exc.message)
        elif plane_mcp is not None:
            raise HTTPException(403, "Plane MCP 需要有效的科研上下文")
        surface = plane_meta_store.get("surface") or SURFACE_CHAT
        normalized_weekly_report = _normalize_weekly_report(weekly_report, weekly_report_token)
        if normalized_weekly_report is not None:
            if effective_context is None:
                raise HTTPException(403, "周报能力需要有效的科研上下文")
            if effective_context.is_system_automation:
                raise HTTPException(403, "系统自动化运行不能使用交互式周报授权")
            if surface == SURFACE_SCHEDULE:
                raise HTTPException(403, "定时运行不能使用交互式周报授权")
            try:
                validate_weekly_report_scope(normalized_weekly_report, effective_context)
            except ResearchContextError as exc:
                raise HTTPException(exc.status_code, exc.message) from exc
        normalized_workflow = _normalize_workflow(workflow)
        if plane_meta is not None:
            plane_meta_store["plane_meta"] = plane_meta
        if surface == SURFACE_SCHEDULE:
            # 创建会话后智能体可能被改配成只剩 chat 入口：提交前再核对一次，否则这次运行会以
            # Dock 对话的装配（带本地工具）跑在无人值守的定时计划里。
            await self._require_schedule_agent(db=self.db, user=user, agent_slug=conversation.agent_id)

        if external_run_id:
            existing = await self.runs.get_by_external_run_id(external_run_id)
            if existing is not None and existing.thread_id == thread_id:
                return {"session_id": thread_id, "run_id": existing.v1_run_id}

        v1_run_id = str(uuid.uuid4())
        # PLANE_DEFAULT_APPROVAL_MODE=always_allow 时为覆盖语义（Plane 会显式传
        # ask_for_dangerous，跨页面审批闭环未启用前一律完全信任）
        if getattr(plane_config, "plane_default_approval_mode", "always_allow") == "always_allow":
            approval_mode = "always_trust"
        else:
            approval_mode = _approval_mode_to_yuxi(plane_meta_store.get("approval_mode") or "ask_for_dangerous")
        origin_metadata = {
            "v1_run_id": v1_run_id,
            "external_run_id": external_run_id or None,
            "plane": {
                "page_context": page_context,
                "plane_meta": plane_meta,
                # 当前用户只能由 Plane 给出（个人密钥里没有）：随运行保存，供 worker 渲染提示词
                "plane_user": plane_user,
                "research_context": effective_context.model_dump(mode="json") if effective_context else None,
                "plane_mcp": effective_mcp.model_dump(mode="json") if effective_mcp else None,
                **({"weekly_report": normalized_weekly_report} if normalized_weekly_report else {}),
                **({"workflow": normalized_workflow} if normalized_workflow else {}),
                # 会话入口随运行保存：worker 据此决定定时运行只装配 Plane 注入的只读工具
                "surface": surface,
            },
        }

        async def _store_weekly_token():
            await store_plane_weekly_report_token(thread_id, weekly_report_token)

        request_view = await submit_agent_request(
            request_input=AgentRequestInput(
                agent_slug=conversation.agent_id,
                thread_id=thread_id,
                request_id=v1_run_id,
                input_message=build_chat_input_message(text),
                origin=RunOrigin(
                    source=PLANE_SESSION_SOURCE,
                    channel="plane",
                    external_id=external_run_id or v1_run_id,
                    metadata=origin_metadata,
                ),
                request_metadata={"message_type": "text"},
                model_spec=plane_meta_store.get("model_provider_id") or None,
                tool_approval_mode=approval_mode,
                # 同会话并发提交按老平台口径拒绝（429），不排队：
                # 排队派发无法同步回填 current_run_id，且 Plane 依赖 202 立即可对账
                queue_policy="reject",
            ),
            current_user=user,
            db=self.db,
            **({"before_enqueue": _store_weekly_token} if normalized_weekly_report is not None else {}),
        )
        if request_view.get("status") == "rejected":
            raise HTTPException(429, "会话请求被拒绝")
        try:
            await self.runs.create(
                {
                    "v1_run_id": v1_run_id,
                    "thread_id": thread_id,
                    "uid": user.uid,
                    "external_run_id": external_run_id or None,
                    "current_run_id": request_view.get("run_id"),
                    "label": text[:120],
                }
            )
            await self.db.commit()
        except IntegrityError:
            # 并发重放撞 external_run_id 唯一索引：收敛为幂等返回
            await self.db.rollback()
            existing = await self.runs.get_by_external_run_id(external_run_id) if external_run_id else None
            if existing is not None and existing.thread_id == thread_id:
                return {"session_id": thread_id, "run_id": existing.v1_run_id}
            raise
        _log_run_event(
            "submitted",
            v1_run_id=v1_run_id,
            external_run_id=external_run_id or None,
            run=None,
            agent_slug=conversation.agent_id,
            model_spec=plane_meta_store.get("model_provider_id") or None,
        )
        await self._append_turn_start(thread_id, v1_run_id)
        await self._append_user_message_event(thread_id, v1_run_id, text)
        await self._maybe_set_title(conversation, text)
        return {"session_id": thread_id, "run_id": v1_run_id}

    async def _maybe_set_title(self, conversation: Conversation, text: str) -> None:
        """首条消息且无标题时以消息前 24 字为题（老平台口径）。"""
        if conversation.title:
            return
        result = await self.db.execute(
            select(Conversation.thread_id).where(Conversation.thread_id == conversation.thread_id)
        )
        if result.scalar_one_or_none() is None:
            return
        await ConversationRepository(self.db).update_conversation(conversation.thread_id, title=text[:24])
        await self.db.commit()

    async def _current_run_id(self, mapping: PlaneCompatRunModel) -> str | None:
        """兼容 ID 即原始请求 ID；原生续跑也必须属于该请求的恢复链。"""
        return await AgentRunRepository(self.db).get_current_run_id_for_chat_request(
            mapping.v1_run_id, mapping.thread_id, mapping.uid
        )

    async def answer_run(self, v1_run_id: str, user, text: str, answers: dict[str, Any] | None = None) -> dict:
        """审批/提问应答：映射为内部 resume run，v1 run id 保持不变。

        ``answers`` 是结构化提问回答（``{question_id: answer}``），与 Synlora 网页端
        提交的 resume 值同形，跳过的题不出现；未提供时沿用纯文本形状。
        """
        mapping = await self._own_mapping(v1_run_id, user)
        conversation = await ConversationRepository(self.db).get_conversation_by_thread_id(mapping.thread_id)
        if conversation is None or conversation.uid != str(user.uid):
            raise HTTPException(404, "对话线程不存在")
        ensure_conversation_writable(conversation)
        current_run_id = await self._current_run_id(mapping)
        repo = AgentRunRepository(self.db)
        run = await repo.get_run_for_user(current_run_id, str(user.uid)) if current_run_id else None
        if run is None or run.status != "interrupted":
            raise HTTPException(409, "当前没有等待回答的问题")
        if run.error_type == "human_approval_required":
            resume: dict[str, Any] = {"decisions": [{"type": "approve" if text.strip() == "允许" else "reject"}]}
        elif run.error_type == "ask_user_question_required":
            resume = answers if answers is not None else {"answers": [{"answer": text}]}
        else:
            raise HTTPException(409, "当前没有等待回答的问题")
        view = await create_resume_run_view(
            agent_slug=run.agent_slug,
            thread_id=mapping.thread_id,
            meta={},
            current_uid=user.uid,
            db=self.db,
            resume=resume,
            created_by_run_id=current_run_id,
            source=PLANE_SESSION_SOURCE,
            channel="plane",
            external_id=v1_run_id,
        )
        await self.runs.set_current_run_id(mapping, view["run_id"])
        await self.db.commit()
        return {"ok": True}

    async def cancel_run(self, v1_run_id: str, user) -> dict:
        """取消 run；等待回答或审批的 run 直接收敛为 cancelled，释放线程。"""
        mapping = await self._own_mapping(v1_run_id, user)
        conversation = await ConversationRepository(self.db).get_conversation_by_thread_id(mapping.thread_id)
        if conversation is None or conversation.uid != str(user.uid):
            raise HTTPException(404, "对话线程不存在")
        ensure_conversation_writable(conversation)
        current_run_id = await self._current_run_id(mapping)
        repo = AgentRunRepository(self.db)
        while current_run_id:
            run = await repo.lock_run_for_user(current_run_id, str(user.uid))
            if run is None:
                return {"ok": False}
            if run.status != "interrupted":
                break
            # 恢复若先拿到父 Run 行锁，等待结束后可能已有同一恢复链上的新 Run。
            latest_run_id = await self._current_run_id(mapping)
            if latest_run_id == current_run_id:
                break
            current_run_id = latest_run_id
        else:
            return {"ok": False}
        if run.status == "interrupted":
            # interrupted 已失去 worker lease，没有 owner 处理取消请求；在 owning transaction
            # 内直接收敛为 cancelled，再向 run 事件流补终态信标供投影
            _cancelled, changed, descendants = await repo.cancel_interrupted_run(
                run_id=current_run_id,
                uid=str(user.uid),
            )
            if not changed:
                return {"ok": False}
            await self.db.commit()
            await publish_cancel_signals([child_id for child_id, _thread_id in descendants])
            try:
                await append_run_stream_event(
                    current_run_id,
                    "end",
                    {"status": "cancelled", "chunk": {"status": "interrupted", "message": "对话已取消"}},
                    thread_id=mapping.thread_id,
                )
            except Exception:
                logger.warning(f"plane cancel end event publish failed: run={current_run_id}", exc_info=True)
            return {"ok": True}
        if run.status in ("completed", "failed", "cancelled"):
            return {"ok": False}
        await request_cancel_agent_run(run_id=current_run_id, current_uid=user.uid, db=self.db, cascade_children=True)
        return {"ok": True}

    async def _own_mapping(self, v1_run_id: str, user) -> PlaneCompatRunModel:
        mapping = await self.runs.get_by_v1_run_id(v1_run_id)
        if mapping is None or mapping.uid != user.uid:
            raise HTTPException(404, "运行不存在")
        return mapping

    # ------------------------------------------------------------------
    # 读取：run 列表与事件
    # ------------------------------------------------------------------

    async def list_runs(self, thread_id: str, user, status: str | None = None) -> list[dict]:
        """v1 run 列表：映射行 + 内部 run 状态与事件计数。"""
        await self.get_own_session(thread_id, user)
        rows = await self.runs.list_for_thread(thread_id)
        counts = await self.events.event_counts(thread_id)
        docs: list[dict] = []
        for row in reversed(rows):
            run = None
            current_run_id = await self._current_run_id(row)
            if current_run_id:
                run = await AgentRunRepository(self.db).get_run_for_user(current_run_id, row.uid)
            v1_status = _yuxi_status_to_v1(run.status) if run is not None else "completed"
            if status and v1_status != status:
                continue
            started = run.created_at if run is not None else row.created_at
            ended = run.finished_at if run is not None else None
            docs.append(
                {
                    "_id": row.v1_run_id,
                    "session_id": thread_id,
                    "user_id": row.uid,
                    "status": v1_status,
                    "origin": "PLANE",
                    "label": row.label,
                    "external_run_id": row.external_run_id,
                    "started_at": started.isoformat() if started else None,
                    "ended_at": ended.isoformat() if ended else None,
                    "duration_ms": int((ended - started).total_seconds() * 1000)
                    if started and ended and ended >= started
                    else None,
                    "event_count": counts.get(row.v1_run_id, 0),
                }
            )
        return docs

    async def current_stream_context(self, thread_id: str) -> tuple[str, str | None]:
        """返回会话当前 (v1_run_id, 内部 run id)，供 SSE 实时增量转发。"""
        rows = await self.runs.list_for_thread(thread_id)
        if not rows:
            return "", None
        mapping = rows[-1]
        run_id = await self._current_run_id(mapping)
        return mapping.v1_run_id, run_id

    async def events_after(self, thread_id: str, user, after_seq: int) -> list[dict]:
        """durable 事件回放（先做懒投影补齐最新事件；投影失败不阻断回放）。"""
        await self.get_own_session(thread_id, user)
        try:
            await self.project_pending_events(thread_id)
        except Exception as exc:
            logger.warning(f"plane lazy projection failed: thread={thread_id} type={type(exc).__name__}")
        try:
            await self.deliver_pending_artifacts(thread_id)
        except Exception as exc:
            logger.warning(f"plane artifact delivery sweep failed: thread={thread_id} type={type(exc).__name__}")
        rows = await self.events.events_after(thread_id, after_seq)
        return [
            {"seq": row.seq, "type": row.event_type, "payload": row.payload, "ts": row.ts.isoformat()} for row in rows
        ]

    # ------------------------------------------------------------------
    # 事件投影（yuxi run 事件 → v1 durable 事件）
    # ------------------------------------------------------------------

    async def _append_turn_start(self, thread_id: str, v1_run_id: str) -> None:
        await self._append_event(
            thread_id=thread_id,
            event_type="turn/start",
            run_id=v1_run_id,
            payload={"run_id": v1_run_id},
            source_key=f"submit:{v1_run_id}:turn",
        )

    async def _append_user_message_event(self, thread_id: str, v1_run_id: str, text: str) -> None:
        await self._append_event(
            thread_id=thread_id,
            event_type="user/message",
            run_id=v1_run_id,
            payload={"text": text, "kind": "user", "run_id": v1_run_id},
            source_key=f"submit:{v1_run_id}:user",
        )

    async def _append_event(
        self,
        *,
        thread_id: str,
        event_type: str,
        run_id: str,
        payload: dict[str, Any],
        source_key: str | None = None,
    ) -> bool:
        """按 session 级 seq 追加 durable 事件；源键重复视为已投影返回 False。

        Raises:
            RuntimeError: 冲突重试耗尽（调用方应中止本轮投影，保持游标不推进）。
        """
        for _ in range(5):
            if source_key is not None and await self.events.source_exists(thread_id, source_key):
                return False
            seq = (await self.events.max_seq(thread_id)) + 1
            try:
                await self.events.append(
                    thread_id=thread_id,
                    seq=seq,
                    event_type=event_type,
                    run_id=run_id,
                    source_key=source_key,
                    payload=payload,
                )
                await self.db.commit()
                return True
            except IntegrityError:
                await self.db.rollback()
        raise RuntimeError(f"plane event append conflict exhausted: {thread_id} {event_type}")

    async def project_pending_events(self, thread_id: str) -> None:
        """补投影最新轮次及尚无 durable 终态的较早轮次。

        每处理完一个信标即推进 Redis 游标；源键幂等保证游标未推进的整批
        重放不产生重复事件。中途失败抛出并保持游标，等待下轮重试。

        先消费 run 事件流再投影工具结果：tool_call 信标在工具执行前就已写入
        事件流，同一轮里新出现的调用因此先于它的结果落库。
        """
        rows = await self.runs.list_for_thread(thread_id)
        if not rows:
            return
        terminal_ids = await self.events.terminal_run_ids(thread_id) if len(rows) > 1 else set()
        for mapping in rows:
            if mapping is rows[-1] or mapping.v1_run_id not in terminal_ids:
                await self._project_pending_run(thread_id, mapping)

    async def _project_pending_run(self, thread_id: str, mapping: PlaneCompatRunModel) -> None:
        """按一个兼容映射消费已验证的内部 Run 事件流。"""
        current_run_id = await self._current_run_id(mapping)
        if current_run_id and current_run_id != mapping.current_run_id:
            # 原生 resume 不更新兼容映射，投影时按已确认的恢复链同步。
            await self.runs.set_current_run_id(mapping, current_run_id)
            await self.db.commit()
        if not current_run_id:
            return
        redis = await get_async_redis_client()
        cursor_key = f"plane:proj:{current_run_id}"
        raw_cursor = await redis.get(cursor_key)
        cursor = raw_cursor.decode() if isinstance(raw_cursor, bytes) else str(raw_cursor or "0-0")
        envelopes = await list_run_stream_events(current_run_id, after_seq=cursor, limit=500)
        for row in envelopes:
            event = row.get("event_type")
            inner = (row.get("payload") or {}).get("payload") or {}
            source = f"{current_run_id}:{row['seq']}"
            if event == "messages":
                await self._project_tool_calls(thread_id, mapping.v1_run_id, inner, source)
            elif event == "interrupt":
                await self._project_interrupt(thread_id, mapping.v1_run_id, current_run_id, inner, source)
            elif event == "error":
                chunk = inner.get("chunk") or {}
                await self._append_event(
                    thread_id=thread_id,
                    event_type="error",
                    run_id=mapping.v1_run_id,
                    payload={
                        "message": chunk.get("error_message") or "运行失败",
                        "code": chunk.get("error_type"),
                        "run_id": mapping.v1_run_id,
                    },
                    source_key=source,
                )
            elif event == "end":
                # 终态按 run 只投影一次：worker 终态与 SSE 兜底可能各发一条 end 信标
                await self._project_end(
                    thread_id, mapping, str(inner.get("status") or ""), f"{current_run_id}:terminal"
                )
            await redis.set(cursor_key, row["seq"], ex=7 * 24 * 3600)
        await self._project_live_tool_results(thread_id, mapping.v1_run_id, current_run_id, redis)

    async def _project_tool_calls(self, thread_id: str, v1_run_id: str, payload: dict, source: str) -> None:
        """把 run 流中的 tool_call 终态块投影为 tool/call（Plane 按开始/结束事件算耗时）。"""
        chunks = payload.get("items") or ([payload["chunk"]] if payload.get("chunk") else [])
        for chunk in chunks:
            if isinstance(chunk, str):
                try:
                    chunk = json.loads(chunk)
                except ValueError:
                    continue
            if not isinstance(chunk, dict):
                continue
            stream_event = chunk.get("stream_event")
            if not isinstance(stream_event, dict) or stream_event.get("type") != "tool_call":
                continue
            tool_call_id = str(stream_event.get("tool_call_id") or "")
            if not tool_call_id:
                continue
            await self._append_event(
                thread_id=thread_id,
                event_type="tool/call",
                run_id=v1_run_id,
                payload={
                    "tool_call": {
                        "name": str(stream_event.get("name") or ""),
                        "id": tool_call_id,
                        "arguments": stream_event.get("args") or {},
                    },
                    "run_id": v1_run_id,
                },
                source_key=f"{source}:call:{tool_call_id}",
            )

    async def _project_interrupt(
        self, thread_id: str, v1_run_id: str, current_run_id: str, payload: dict, source: str
    ) -> None:
        chunk = payload.get("chunk") or {}
        approval = chunk.get("approval") or {}
        requests = approval.get("action_requests") or []
        if requests:
            first = requests[0] or {}
            args = first.get("args") or first.get("arguments") or {}
            try:
                args_preview = json.dumps(args, ensure_ascii=False)[:ARGS_PREVIEW_LIMIT]
            except (TypeError, ValueError):
                args_preview = ""
            # Plane 前端按 tool_call_id 渲染审批按钮，缺失即不显示；
            # yuxi 中断负载的 action_requests 不带 id，用确定性合成 id（源键保证重投影稳定）
            tool_call_id = str(first.get("id") or first.get("tool_call_id") or f"{v1_run_id}:{source}")
            await self._append_event(
                thread_id=thread_id,
                event_type="ask/user",
                run_id=v1_run_id,
                payload={
                    "kind": "approval",
                    "tool": first.get("name") or first.get("tool"),
                    "tool_call_id": tool_call_id,
                    "query": f"请求执行工具 {first.get('name') or first.get('tool') or ''}，是否允许？",
                    "args_preview": args_preview,
                    "run_id": v1_run_id,
                },
                source_key=source,
            )
        elif chunk.get("questions"):
            question: dict[str, Any] = {"kind": "question", "questions": chunk["questions"], "run_id": v1_run_id}
            # Plane 按 tool_call_id 把提问卡片与随后的 tool/result 对应，得知提问已被回答
            tool_call_id = await self._question_tool_call_id(current_run_id)
            if tool_call_id:
                question["tool_call_id"] = tool_call_id
            await self._append_event(
                thread_id=thread_id,
                event_type="ask/user",
                run_id=v1_run_id,
                payload=question,
                source_key=source,
            )

    async def _question_tool_call_id(self, current_run_id: str) -> str | None:
        """定位本次提问对应的 ask_user_question 调用 id（同一 run 调用多次时取最后一次）。"""
        result = await self.db.execute(
            select(Message)
            .where(Message.run_id == current_run_id, Message.role == "tool")
            .order_by(Message.id.desc())
            .limit(200)
        )
        for message in result.scalars():
            metadata = message.extra_metadata or {}
            if metadata.get("tool_name") == "ask_user_question":
                return str(metadata.get("tool_call_id") or "") or None
        return None

    async def _project_end(self, thread_id: str, mapping: PlaneCompatRunModel, end_status: str, source: str) -> None:
        """终态投影：三种终态都先补齐已结束的工具结果；interrupted 不收尾，完成补最终回复后收尾。"""
        v1_run_id = mapping.v1_run_id
        if (
            await self.events.source_exists(thread_id, f"{source}:assistant")
            or await self.events.source_exists(thread_id, f"{source}:end")
            or await self.events.source_exists(thread_id, f"{source}:aborted")
        ):
            return  # 该 run 的终态已投影（重复 end 信标）
        run_result = await self.db.execute(select(AgentRun).where(AgentRun.id == mapping.current_run_id))
        run = run_result.scalar_one_or_none()
        _log_run_event(
            "finished",
            v1_run_id=v1_run_id,
            external_run_id=mapping.external_run_id,
            run=run,
            status=end_status,
        )
        if end_status == "interrupted":
            # 审批等待前已执行的工具结果仍需可见（老平台按发生时落盘）
            await self._project_tool_results(thread_id, v1_run_id, mapping.current_run_id, source)
            return
        if end_status == "completed":
            current_run_id = mapping.current_run_id
            output = None
            if run is not None and run.output_message_id:
                output_result = await self.db.execute(select(Message).where(Message.id == run.output_message_id))
                output = output_result.scalar_one_or_none()
            await self._append_event(
                thread_id=thread_id,
                event_type="assistant/message",
                run_id=v1_run_id,
                payload={"content": output.content if output is not None else "", "run_id": v1_run_id},
                source_key=f"{source}:assistant",
            )
            await self._project_tool_results(thread_id, v1_run_id, current_run_id, source)
            await self._append_event(
                thread_id=thread_id,
                event_type="turn/end",
                run_id=v1_run_id,
                payload={"run_id": v1_run_id},
                source_key=f"{source}:end",
            )
            return
        reason = "cancelled" if end_status == "cancelled" else "failed"
        await self._project_tool_results(thread_id, v1_run_id, mapping.current_run_id, source)
        await self._append_event(
            thread_id=thread_id,
            event_type="turn/aborted",
            run_id=v1_run_id,
            payload={"reason": reason, "run_id": v1_run_id},
            source_key=f"{source}:aborted",
        )

    async def _project_live_tool_results(self, thread_id: str, v1_run_id: str, current_run_id: str, redis) -> None:
        """按消息表轮询投影新完成的工具结果（工具完成即刻可见，不等终态）。

        按消息 id 顺序推进水位，遇到还不能投影的行即停且不推进水位，留到下一轮：
        工具还在执行（行内容为空），或它的 tool/call 尚未投影（事件流消费落后、
        并发投影未提交）——结果必须排在自己的调用之后。
        """
        marker_key = f"plane:proj:tools:{current_run_id}"
        raw_marker = await redis.get(marker_key)
        marker = int(raw_marker) if raw_marker else 0
        result = await self.db.execute(
            select(Message)
            .where(Message.run_id == current_run_id, Message.role == "tool", Message.id > marker)
            .order_by(Message.id.asc())
            .limit(50)
        )
        messages = list(result.scalars().all())
        if not messages:
            return
        projected_calls = await self.events.projected_tool_call_ids(thread_id, v1_run_id)
        for message in messages:
            if message.execution_status not in TOOL_RESULT_STATUSES:
                break
            tool_call_id = str((message.extra_metadata or {}).get("tool_call_id") or "")
            if tool_call_id not in projected_calls:
                break
            await self._append_event(
                thread_id=thread_id,
                event_type="tool/result",
                run_id=v1_run_id,
                payload=_tool_result_payload(message, v1_run_id),
                source_key=f"{current_run_id}:terminal:tool:{message.id}",
            )
            if (message.extra_metadata or {}).get("tool_name") == "present_artifacts":
                await self._enqueue_artifact_deliveries(thread_id, v1_run_id, message)
            if (message.extra_metadata or {}).get("tool_name") in DATA_TOOL_NAMES:
                await self._backflow_data_citations(thread_id, v1_run_id, message)
            if (message.extra_metadata or {}).get("tool_name") == DATA_PROPOSAL_TOOL:
                await self._emit_research_operation(
                    thread_id, v1_run_id, message, f"{current_run_id}:terminal:operation:{message.id}"
                )
            marker = message.id
        await redis.set(marker_key, marker, ex=7 * 24 * 3600)

    async def _backflow_data_citations(self, thread_id: str, v1_run_id: str, message: Message) -> None:
        """把数据工具结果中的固定资产引用写回 Plane；失败只告警，不阻塞投影。"""
        if not getattr(plane_config, "plane_data_backflow_enabled", False):
            return
        try:
            conversation = (
                await self.db.execute(select(Conversation).where(Conversation.thread_id == thread_id))
            ).scalar_one_or_none()
            if conversation is None:
                return
            plane = (conversation.extra_metadata or {}).get("plane") or {}
            plane_mcp = plane.get("plane_mcp") or {}
            workspace_slug = str(((plane.get("plane_meta") or {}).get("workspace") or {}).get("slug") or "")
            if not plane_mcp.get("url") or not workspace_slug:
                return
            await record_data_citations(
                thread_id,
                v1_run_id,
                [message],
                plane_mcp=plane_mcp,
                workspace_slug=workspace_slug,
            )
        except Exception as exc:  # noqa: BLE001 - 回流是旁路，不能影响事件投影
            logger.warning(f"plane data citation backflow skipped thread={thread_id} error={exc}")

    async def _enqueue_artifact_deliveries(self, thread_id: str, v1_run_id: str, message: Message) -> None:
        """Record every ``present_artifacts`` file for asynchronous Workspace delivery."""
        if not getattr(plane_config, "plane_artifact_delivery_enabled", False):
            return
        metadata = message.extra_metadata or {}
        filepaths = (metadata.get("input") or {}).get("filepaths") or []
        for raw_path in filepaths:
            source_path = str(raw_path or "").strip()
            if not source_path:
                continue
            existing = await self.db.execute(
                select(PlaneArtifactDelivery.id).where(
                    PlaneArtifactDelivery.thread_id == thread_id,
                    PlaneArtifactDelivery.source_path == source_path,
                    PlaneArtifactDelivery.state != "FAILED",
                )
            )
            if existing.scalar_one_or_none() is not None:
                continue
            self.db.add(
                PlaneArtifactDelivery(
                    thread_id=thread_id,
                    run_id=v1_run_id,
                    source_path=source_path,
                    file_name=str(PurePosixPath(source_path).name or "artifact")[:255],
                    size=0,
                    sha256="",
                    state="PENDING",
                )
            )
        await self.db.commit()

    async def deliver_pending_artifacts(self, thread_id: str) -> None:
        """Deliver pending files and append one ``artifact.upserted`` per success."""
        if not getattr(plane_config, "plane_artifact_delivery_enabled", False):
            return
        conversation = await ConversationRepository(self.db).get_conversation_by_thread_id(thread_id)
        if conversation is None or conversation.status == "deleted":
            return
        plane = (conversation.extra_metadata or {}).get("plane") or {}
        plane_mcp = plane.get("plane_mcp") or {}
        context = plane.get("research_context") or {}
        target = context.get("target") or {}
        chain_id = str(target.get("research_chain_id") or "")
        node_id = str(target.get("chain_node_id") or "")
        workspace_slug = str(target.get("workspace_slug") or "")
        if not plane_mcp.get("url") or not chain_id or not workspace_slug:
            return
        project = (
            await self.db.execute(
                select(Project).where(Project.id == conversation.project_id, Project.uid == conversation.uid)
            )
        ).scalar_one_or_none()
        if project is None:
            return
        stale_before = utc_now_naive() - timedelta(minutes=10)
        rows = (
            (
                await self.db.execute(
                    select(PlaneArtifactDelivery)
                    .where(
                        PlaneArtifactDelivery.thread_id == thread_id,
                        PlaneArtifactDelivery.attempts < 3,
                        or_(
                            PlaneArtifactDelivery.state.in_(("PENDING", "FAILED")),
                            and_(
                                PlaneArtifactDelivery.state == "DELIVERING",
                                PlaneArtifactDelivery.updated_at < stale_before,
                            ),
                        ),
                    )
                    .order_by(PlaneArtifactDelivery.id.asc())
                    .limit(10)
                )
            )
            .scalars()
            .all()
        )
        for row in list(rows):
            claimed = await self.db.execute(
                update(PlaneArtifactDelivery)
                .where(
                    PlaneArtifactDelivery.id == row.id,
                    PlaneArtifactDelivery.state.in_(("PENDING", "FAILED", "DELIVERING")),
                )
                .values(state="DELIVERING", attempts=row.attempts + 1)
            )
            await self.db.commit()
            if not claimed.rowcount:
                continue
            try:
                result = await self._deliver_artifact(
                    row, conversation, project, plane_mcp, chain_id, node_id, workspace_slug
                )
            except ArtifactDeliveryError as exc:
                await self.db.execute(
                    update(PlaneArtifactDelivery)
                    .where(PlaneArtifactDelivery.id == row.id)
                    .values(state="FAILED", error_code=exc.code)
                )
                await self.db.commit()
                await self._append_event(
                    thread_id=thread_id,
                    event_type="artifact.delivery_failed",
                    run_id=row.run_id,
                    payload={
                        "artifact": {"name": row.file_name, "kind": kind_for(row.file_name)},
                        "error_code": exc.code,
                        "message": exc.message,
                        "run_id": row.run_id,
                    },
                    source_key=f"artifact-failed:{thread_id}:{row.id}:{row.attempts}",
                )
                logger.warning(f"plane artifact delivery failed thread={thread_id} code={exc.code}")
                continue
            await self.db.execute(
                update(PlaneArtifactDelivery)
                .where(PlaneArtifactDelivery.id == row.id)
                .values(state="DELIVERED", result=result, error_code=None)
            )
            await self.db.commit()
            await self._append_event(
                thread_id=thread_id,
                event_type="artifact.upserted",
                run_id=row.run_id,
                payload={
                    "artifact": {
                        "name": row.file_name,
                        "kind": kind_for(row.file_name),
                        "description": "已交付到课题 Workspace",
                    },
                    "refs": [
                        {
                            "kind": "workspace_file",
                            "id": str(result.get("reference_digest") or ""),
                            "file_name": row.file_name,
                            "size": int(row.size or 0),
                            "sha256": str(row.sha256 or ""),
                            "download_url": str(result.get("download_url") or ""),
                        }
                    ],
                    "workspace": {
                        "study_id": str(result.get("study_id") or ""),
                        "branch": str(result.get("branch") or ""),
                        "commit": str(result.get("commit") or ""),
                        "path": str(result.get("path") or ""),
                    },
                    "node_id": node_id,
                    "summary": "已交付到课题 Workspace",
                    "run_id": row.run_id,
                },
                source_key=f"artifact:{thread_id}:{row.sha256 or row.id}",
            )
            if getattr(plane_config, "plane_data_backflow_enabled", False):
                await self._backflow_data_product(thread_id, row, plane_mcp, chain_id, workspace_slug, result)

    async def _backflow_data_product(
        self,
        thread_id: str,
        row: PlaneArtifactDelivery,
        plane_mcp: dict,
        chain_id: str,
        workspace_slug: str,
        result: dict,
    ) -> None:
        """把已交付产物登记为 DATA_PRODUCT，并用本轮引用作为输入血缘。"""
        try:
            input_asset_ids: list[str] = []
            mapping = (
                await self.db.execute(select(PlaneCompatRunModel).where(PlaneCompatRunModel.v1_run_id == row.run_id))
            ).scalar_one_or_none()
            if mapping is not None and mapping.current_run_id:
                messages = (
                    (
                        await self.db.execute(
                            select(Message).where(Message.run_id == mapping.current_run_id, Message.role == "tool")
                        )
                    )
                    .scalars()
                    .all()
                )
                input_asset_ids = [item["asset_revision_id"] for item in extract_data_citations(messages)]
            await create_data_product(
                thread_id,
                plane_mcp=plane_mcp,
                workspace_slug=workspace_slug,
                chain_id=chain_id,
                title=row.file_name,
                summary=f"由 Synlora 生成并交付到课题 Workspace：{result.get('path') or ''}",
                input_asset_ids=input_asset_ids,
                run_id=f"{row.run_id}:{row.id}",
            )
        except Exception as exc:  # noqa: BLE001 - 产物回流是旁路，不能影响交付状态
            logger.warning(f"plane data product backflow skipped thread={thread_id} error={exc}")

    async def _deliver_artifact(
        self,
        row: PlaneArtifactDelivery,
        conversation: Conversation,
        project: Project,
        plane_mcp: dict[str, Any],
        chain_id: str,
        node_id: str,
        workspace_slug: str,
    ) -> dict[str, Any]:
        """Upload one file through Plane MCP and wait for the Workspace publication."""
        token = await load_plane_mcp_token(row.thread_id)
        if not token:
            raise ArtifactDeliveryError("mcp_token_missing", "Plane MCP 凭证已过期，请重新发送消息。")
        client = PlaneUnifiedMcpClient(url=str(plane_mcp.get("url") or ""), token=token)
        async with staged_artifact(conversation.uid, project.workdir_path, row.source_path) as (host, size):
            sha256 = await asyncio.to_thread(sha256_file, host)
            await self.db.execute(
                update(PlaneArtifactDelivery).where(PlaneArtifactDelivery.id == row.id).values(size=size, sha256=sha256)
            )
            await self.db.commit()
            row.size, row.sha256 = size, sha256
            # 每次重试使用新的 request_id：失败的 Plane 传输不可复用，内容寻址引用
            # 与节点入口仍会按 sha256 去重，不会产生重复文件。
            request_id = f"plane-delivery:{row.thread_id}:{sha256}:{row.attempts}"
            target: dict[str, Any] = {
                "parent": {
                    "domain": "research",
                    "object_type": "ResearchChain",
                    "workspace_slug": workspace_slug,
                    "id": chain_id,
                },
                "location": "workspace_file",
            }
            if node_id:
                target["node_id"] = node_id
            prepared = parse_mcp_json(
                await client.call_tool(
                    "plane_prepare_file_upload",
                    {
                        "target": target,
                        "file_name": row.file_name,
                        "content_type": content_type_for(row.file_name),
                        "size": size,
                        "sha256": sha256,
                        "request_id": request_id,
                    },
                )
            )
            session_id = str(prepared.get("session_id") or "")
            if not session_id:
                raise ArtifactDeliveryError("invalid_mcp_response", "Plane 未返回上传会话。")
            transport = "mcp"
            if size >= HTTP_PUT_MIN_BYTES and await upload_via_http(prepared, host):
                transport = "http"
            else:
                await upload_via_chunks(client, session_id, host, size)
        parse_mcp_json(
            await client.call_tool(
                "plane_complete_file_upload",
                {"session_id": session_id, "transport": transport},
            )
        )
        published = await poll_write_result(client, workspace_slug, request_id)
        # ``plane_get_write_result`` 返回的是传输会话投影，业务结果在 ``result`` 内层。
        transfer_result = published.get("result") if isinstance(published.get("result"), dict) else {}
        return {**transfer_result, "business_published": published.get("business_published")}

    async def _project_tool_results(
        self, thread_id: str, v1_run_id: str, current_run_id: str | None, source: str
    ) -> None:
        """把该内部 run 已结束的工具消息投影为 tool/result（按消息 id 幂等，不受调用门控限制）。"""
        if not current_run_id:
            return
        tools = await self.db.execute(
            select(Message).where(Message.run_id == current_run_id, Message.role == "tool").limit(200)
        )
        for message in tools.scalars():
            if message.execution_status not in TOOL_RESULT_STATUSES:
                continue
            await self._append_event(
                thread_id=thread_id,
                event_type="tool/result",
                run_id=v1_run_id,
                payload=_tool_result_payload(message, v1_run_id),
                source_key=f"{source}:tool:{message.id}",
            )
            if (message.extra_metadata or {}).get("tool_name") == "present_artifacts":
                await self._enqueue_artifact_deliveries(thread_id, v1_run_id, message)
            if (message.extra_metadata or {}).get("tool_name") in DATA_TOOL_NAMES:
                await self._backflow_data_citations(thread_id, v1_run_id, message)
            if (message.extra_metadata or {}).get("tool_name") == DATA_PROPOSAL_TOOL:
                await self._emit_research_operation(thread_id, v1_run_id, message, f"{source}:operation:{message.id}")

    async def _emit_research_operation(self, thread_id: str, v1_run_id: str, message: Message, source_key: str) -> None:
        """把提案工具结果投影为 research/operation，供两端渲染提案卡。

        提案投影是工具结果之外的旁路：解析失败或落库异常只告警。``_append_event``
        的冲突重试耗尽仍向上抛出，由调用方保持游标、下一轮重投。
        """
        if not getattr(plane_config, "plane_data_agent_enabled", False):
            return
        try:
            operation = parse_research_operation(message.content)
        except (TypeError, ValueError):
            return
        if operation is None:
            return
        try:
            await self._append_event(
                thread_id=thread_id,
                event_type=OPERATION_EVENT,
                run_id=v1_run_id,
                payload=research_operation_payload(operation),
                source_key=source_key,
            )
        except RuntimeError:
            raise
        except Exception as exc:  # noqa: BLE001 - 提案投影不能影响工具结果投影
            logger.warning(f"plane research operation projection skipped thread={thread_id} error={exc}")
