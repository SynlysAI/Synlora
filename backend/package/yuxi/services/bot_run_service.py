"""Bot 一等运行：独立会话与 Workdir、授权装配、决策中断、终态投影与结算。

Bot 运行不经过 v1 会话创建接口：每次运行为一条事项创建独立 Conversation、Workdir 与
``run_type=bot`` 的 AgentRun，并把自己的运行元数据写进 ``origin_metadata.bot``。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.agents.buildin import get_agent_backend
from yuxi.repositories.agent_run_repository import AgentRunRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.repositories.conversation_repository import ConversationRepository
from yuxi.services import agent_run_service
from yuxi.services.bot_config import (
    DECISION_TTL_HOURS,
    ERROR_MESSAGE_LIMIT,
    EVIDENCE_REF_LIMIT,
    PROGRESS_TEXT_LIMIT,
    UNATTENDED_RUN_KINDS,
)
from yuxi.services.bot_errors import BotError
from yuxi.services.input_message_service import build_chat_input_message
from yuxi.services.plane_mcp_client import store_plane_mcp_token, store_plane_weekly_report_token
from yuxi.services.project_service import create_implicit_project
from yuxi.services.run_queue_service import list_run_stream_events, publish_cancel_signals
from yuxi.services.workdir_service import resolve_conversation_workdir_binding
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import Agent, AgentRun, BotInstance, BotItem, Message, User
from yuxi.utils.datetime_utils import coerce_any_to_utc_datetime, format_utc_datetime, utc_now_naive
from yuxi.utils.logging_config import logger
from yuxi.workspace.paths import ensure_bound_user_workdir

BOT_RUN_SOURCE = "bot"
BOT_RUN_CHANNEL = "bot"
BOT_SURFACE = "bot"
RESULT_ENVELOPE_SCHEMA = "plane-agent-result.v1"
DECISION_STREAM_GRACE_SECONDS = 60


def _bot_service():
    """延迟导入事项状态机，避免与 bot_service 形成模块级循环。"""
    from yuxi.services import bot_service

    return bot_service


def bot_origin_metadata(
    *,
    instance: BotInstance,
    item: BotItem,
    kind: str,
    parent_run_id: str | None,
    grant: dict[str, Any] | None,
) -> dict[str, Any]:
    """构造 Bot 运行的不可变来源元数据（不含任何令牌）。"""
    bot_meta: dict[str, Any] = {
        "instance_id": str(instance.id),
        "item_id": str(item.id),
        "kind": kind,
        "bot_slug": instance.bot_slug,
    }
    if parent_run_id:
        bot_meta["parent_run_id"] = str(parent_run_id)
    if grant:
        bot_meta["grant"] = {
            "run_grant_id": str(grant.get("run_grant_id") or ""),
            "expires_at": str(grant.get("expires_at") or ""),
        }
        bot_meta["plane_workspace_id"] = str(instance.plane_workspace_id or "")
    return {"bot": bot_meta}


def bot_plane_runtime(*, instance: BotInstance, grant: dict[str, Any] | None) -> dict[str, Any] | None:
    """构造 worker 装配用的 Plane 运行时块（令牌只在 Redis，不落库）。"""
    if not grant:
        return None
    runtime: dict[str, Any] = {"surface": BOT_SURFACE}
    research_context = grant.get("research_context")
    if isinstance(research_context, dict):
        runtime["research_context"] = research_context
    plane_mcp = grant.get("plane_mcp")
    if isinstance(plane_mcp, dict):
        runtime["plane_mcp"] = plane_mcp
    weekly_report = grant.get("weekly_report")
    if weekly_report is not None:
        if not isinstance(weekly_report, dict):
            raise BotError("plane_mcp_error", "周报授权格式无效")
        runtime["weekly_report"] = {
            key: weekly_report.get(key)
            for key in ("url", "grant_id", "allowed_actions", "allowed_tools", "expires_at")
            if key in weekly_report
        }
    return runtime


def _weekly_report_grant_expiry(run: AgentRun) -> datetime | None:
    """读取周报 grant 的实际到期时间，用于收敛决策窗口。"""
    try:
        plane = (getattr(run, "origin_metadata", None) or {}).get("plane") or {}
        return coerce_any_to_utc_datetime((plane.get("weekly_report") or {}).get("expires_at"))
    except (AttributeError, TypeError, ValueError):
        return None


async def start_bot_run(
    db: AsyncSession,
    *,
    instance: BotInstance,
    item: BotItem,
    agent: Agent,
    run_uid: str,
    kind: str,
    prompt: str,
    request_id: str,
    grant: dict[str, Any] | None = None,
    parent_run_id: str | None = None,
    approval_mode: str | None = None,
) -> tuple[AgentRun, bool]:
    """为一条事项创建独立会话与 ``run_type=bot`` 运行（不提交、不入队）。

    Args:
        db: 调用方事务的数据库会话。
        instance: 所属实例。
        item: 已创建的事项。
        agent: Bot 对应的主智能体记录。
        run_uid: 运行身份（派发为提问者，无值守为启用者）。
        kind: 运行种类（dispatch/automation/event/look_around/memory_upkeep）。
        prompt: 本次运行的输入正文。
        request_id: 幂等键。
        grant: Plane 授权结果；纯 Synlora 实例为空。
        parent_run_id: 主会话派发时的父运行。
        approval_mode: 会话驱动的审批模式覆盖；无值守运行固定完全信任。

    Returns:
        ``(run, 是否本次新建)``；调用方提交后负责入队。

    Raises:
        BotError: 运行身份不存在或会话创建失败。
    """
    user = await db.scalar(select(User).where(User.uid == str(run_uid), User.is_deleted == 0))
    if user is None:
        raise BotError("bot_instance_invalid", "运行身份不存在或已停用")
    weekly_report = (grant or {}).get("weekly_report")
    if weekly_report is not None and not isinstance(weekly_report, dict):
        raise BotError("plane_mcp_error", "周报授权格式无效")
    if isinstance(weekly_report, dict) and kind in UNATTENDED_RUN_KINDS:
        raise BotError("bot_unattended_not_approved", "周报 Bot 只支持人工派发")
    weekly_token = str(weekly_report.get("token") or "") if isinstance(weekly_report, dict) else ""
    if isinstance(weekly_report, dict) and not weekly_token:
        raise BotError("plane_mcp_error", "周报 MCP 凭证缺失")
    thread_id = str(uuid.uuid4())
    project = await create_implicit_project(uid=str(user.uid), db=db, idempotency_key=f"bot:{item.id}")
    conversation = await ConversationRepository(db).add_conversation(
        uid=str(user.uid),
        agent_id=agent.slug,
        title=(item.title or "Bot 运行")[:255],
        thread_id=thread_id,
        metadata={
            "source": BOT_RUN_SOURCE,
            "channel": BOT_RUN_CHANNEL,
            "surface": BOT_SURFACE,
            "bot_instance_id": str(instance.id),
            "bot_item_id": str(item.id),
            "bot_kind": kind,
        },
        project_id=project.id,
    )
    binding = await resolve_conversation_workdir_binding(
        conversation=conversation,
        uid=str(user.uid),
        db=db,
        project=project,
    )
    if binding.materialize_managed:
        # Bot 运行有独立 Workdir：入队前必须存在，否则 worker 的作用域校验会失败。
        ensure_bound_user_workdir(binding.uid, binding.workdir_path)
    backend = get_agent_backend(agent.backend_id)
    # 无值守运行固定完全信任（只读装配下没有可审批的写工具）。
    requested_mode = "always_trust" if kind in UNATTENDED_RUN_KINDS else approval_mode
    if weekly_report is not None:
        requested_mode = "default"
    model_spec, tool_approval_mode = await agent_run_service.resolve_agent_run_config(
        None,
        requested_mode,
        agent,
        backend,
        db,
        str(user.uid),
    )
    base_message = build_chat_input_message(prompt)
    input_message = base_message.with_metadata(
        {
            "request_id": request_id,
            "source": BOT_RUN_SOURCE,
            "channel": BOT_RUN_CHANNEL,
            "raw_message": base_message.raw_message(),
            "bot_instance_id": str(instance.id),
            "bot_item_id": str(item.id),
        }
    )
    persisted_message = await agent_run_service.create_agent_run_input_message(
        db=db,
        conversation_id=conversation.id,
        request_id=request_id,
        input_message=input_message,
    )
    origin_metadata = bot_origin_metadata(
        instance=instance,
        item=item,
        kind=kind,
        parent_run_id=parent_run_id,
        grant=grant,
    )
    plane_runtime = bot_plane_runtime(instance=instance, grant=grant)
    if plane_runtime:
        origin_metadata["plane"] = plane_runtime
    run, created = await agent_run_service.persist_agent_run_record(
        agent_slug=agent.slug,
        conversation_thread_id=thread_id,
        runtime_scope_id=thread_id,
        current_uid=str(user.uid),
        db=db,
        request_id=request_id,
        conversation_id=conversation.id,
        run_type="bot",
        input_payload={
            "model_spec": model_spec,
            "tool_approval_mode": tool_approval_mode,
            "runtime": {"bot_kind": kind, "bot_item_id": str(item.id)},
        },
        persisted_input_message=persisted_message,
        source=BOT_RUN_SOURCE,
        channel=BOT_RUN_CHANNEL,
        external_id=str(item.id),
        origin_metadata=origin_metadata,
    )
    if created and grant:
        mcp_token = str(grant.get("mcp_token") or "")
        if mcp_token:
            await store_plane_mcp_token(thread_id, mcp_token)
        if weekly_token:
            await store_plane_weekly_report_token(thread_id, weekly_token)
    return run, created


async def resume_bot_run(
    db: AsyncSession,
    *,
    item: BotItem,
    run_uid: str,
    resume: Any,
    request_id: str,
) -> AgentRun:
    """按现有 resume 链路恢复被决策中断的运行；对外事项不变。"""
    if not item.run_id or not item.thread_id:
        raise BotError("bot_run_not_found", "该事项没有可恢复的运行")
    view = await agent_run_service.create_resume_run_view(
        agent_slug=await _agent_slug_for_thread(db, item.thread_id),
        thread_id=item.thread_id,
        meta={"request_id": request_id},
        current_uid=str(run_uid),
        db=db,
        resume=resume,
        created_by_run_id=item.run_id,
        source=BOT_RUN_SOURCE,
        channel=BOT_RUN_CHANNEL,
        external_id=str(item.id),
    )
    run = await AgentRunRepository(db).get_run(str(view["run_id"]))
    if run is None:
        raise BotError("bot_run_not_found", "恢复运行创建失败")
    return run


async def _agent_slug_for_thread(db: AsyncSession, thread_id: str) -> str:
    conversation = await ConversationRepository(db).get_conversation_by_thread_id(thread_id)
    if conversation is None:
        raise BotError("bot_run_not_found", "运行所属会话不存在")
    return str(conversation.agent_id)


async def cancel_bot_run(db: AsyncSession, *, item: BotItem, run_uid: str) -> bool:
    """取消事项当前的运行并登记授权结算；等待决策的运行直接收敛为已取消。

    Returns:
        是否发出了取消动作。
    """
    if not item.run_id:
        return False
    repo = AgentRunRepository(db)
    run = await repo.lock_run_for_user(item.run_id, str(run_uid))
    if run is None:
        return False
    if run.status in ("completed", "failed", "cancelled"):
        return False
    if run.status == "interrupted":
        _run, changed, descendants = await repo.cancel_interrupted_run(run_id=run.id, uid=str(run_uid))
        if changed:
            await enqueue_settle(db, item=item, run=_run, status="cancelled")
        await db.commit()
        if changed and descendants:
            await publish_cancel_signals([child_id for child_id, _thread_id in descendants])
        return changed
    run = await agent_run_service.request_cancel_agent_run(
        run_id=run.id,
        current_uid=str(run_uid),
        db=db,
        cascade_children=True,
    )
    if run.status in ("cancel_requested", "cancelled"):
        await enqueue_settle(db, item=item, run=run, status="cancelled")
        await db.commit()
    return True


def build_decision_from_interrupt(
    chunk: dict[str, Any],
    *,
    run_id: str,
    required_actor_uid: str,
    expires_at: datetime | None = None,
) -> dict[str, Any] | None:
    """把运行中断块转换为绑定发起人的协议决策对象。"""
    now = utc_now_naive()
    default_expiry = now + timedelta(hours=DECISION_TTL_HOURS)
    status = str(chunk.get("status") or "")
    approval = chunk.get("approval") if isinstance(chunk.get("approval"), dict) else {}
    requests = approval.get("action_requests") or []
    if status == "human_approval_required" and requests:
        normalized_requests = []
        for request in requests:
            if not isinstance(request, dict):
                continue
            args = request.get("args") if isinstance(request.get("args"), dict) else request.get("arguments") or {}
            try:
                args_text = json.dumps(args, ensure_ascii=False)
            except (TypeError, ValueError):
                args_text = ""
            normalized_requests.append(
                {
                    "name": str(request.get("name") or request.get("tool") or "tool"),
                    "args": args_text,
                    "resource": str(request.get("resource") or ""),
                }
            )
        if not normalized_requests:
            return None
        if any(request["name"] == "execute_weekly_report_operation" for request in normalized_requests):
            default_expiry = now + timedelta(hours=1)
        action_count = len(normalized_requests)
        first = normalized_requests[0]
        if action_count == 1:
            tool_name = first["name"]
            args_preview = first["args"][:600]
        else:
            tool_name = f"{first['name']} ×{action_count}"[:120]
            args_preview = "\n".join(
                f"[{index}/{action_count}] {item['name']}: {item['args']}"
                for index, item in enumerate(normalized_requests, start=1)
            )[:1000]
        return {
            "kind": "approval",
            "run_id": run_id,
            "required_actor_uid": required_actor_uid,
            "created_at": format_utc_datetime(now),
            "expires_at": format_utc_datetime(
                min(default_expiry, expires_at.replace(tzinfo=None)) if expires_at is not None else default_expiry
            ),
            "tool": {"name": tool_name, "args_preview": args_preview, "resource": first["resource"][:500]},
            "action_request_count": action_count,
        }
    questions = chunk.get("questions")
    if status == "ask_user_question_required" and isinstance(questions, list) and questions:
        normalized = []
        for index, question in enumerate(questions[:8]):
            if not isinstance(question, dict):
                continue
            options = []
            for option in question.get("options") or []:
                if isinstance(option, dict):
                    label = str(option.get("label") or option.get("value") or "").strip()
                    key = str(option.get("value") or option.get("key") or label).strip()
                else:
                    label = str(option).strip()
                    key = label
                if label:
                    options.append({"key": key[:32], "label": label[:200]})
                if len(options) >= 8:
                    break
            normalized.append(
                {
                    "question_id": str(question.get("question_id") or f"q-{index + 1}")[:64],
                    "question": str(question.get("question") or "")[:500],
                    "options": options[:20],
                    "multi_select": bool(question.get("multi_select", False)),
                    "allow_other": bool(question.get("allow_other", True)),
                }
            )
        if normalized:
            return {
                "kind": "question",
                "run_id": run_id,
                "required_actor_uid": required_actor_uid,
                "created_at": format_utc_datetime(now),
                "expires_at": format_utc_datetime(
                    min(default_expiry, expires_at.replace(tzinfo=None)) if expires_at is not None else default_expiry
                ),
                "questions": normalized,
            }
    return None


def extract_result_envelope(text: str) -> dict[str, Any] | None:
    """从最终回复中取出 ``plane-agent-result.v1`` 信封；不是信封时返回 None。"""
    if not text:
        return None
    candidate = text.strip()
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(candidate[start : end + 1])
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("schema") != RESULT_ENVELOPE_SCHEMA:
        return None
    return payload


def strip_optional_body(envelope: dict[str, Any] | None, *, source: str) -> dict[str, Any] | None:
    """非人工派发运行剥离 findings 附带的可选正文。

    定时与无值守运行的结果由 Plane 的严格读取方消费，findings 伴随 report 会被判非法并丢掉结果
    摘要与通知；正文只是可选能力，剥离后事项仍按声明分支收敛。声明为 report 的分支不含
    findings，不受影响。

    Args:
        envelope: 模型输出的结果信封；没有信封时为 None。
        source: 事项来源，人工派发为 ``DISPATCH``。

    Returns:
        需要剥离时返回不含 ``report`` 的新信封，否则原样返回。
    """
    if not isinstance(envelope, dict) or source == "DISPATCH":
        return envelope
    if "findings" not in envelope or "report" not in envelope:
        return envelope
    return {key: value for key, value in envelope.items() if key != "report"}


def valid_weekly_report_envelope(envelope: dict[str, Any] | None, *, item: BotItem) -> bool:
    """校验专用周报 Bot 的最终信封，避免缺报告仍收敛为完成。"""
    if not isinstance(envelope, dict):
        return False
    report = envelope.get("report")
    return (
        set(envelope) == {"schema", "task", "run_id", "summary", "report"}
        and envelope.get("task") == "research.weekly_report"
        and envelope.get("run_id") == f"bot:{item.id}"
        and isinstance(envelope.get("summary"), str)
        and bool(envelope["summary"].strip())
        and isinstance(report, dict)
        and set(report) == {"markdown"}
        and isinstance(report.get("markdown"), str)
        and bool(report["markdown"].strip())
    )


def envelope_evidence_refs(envelope: dict[str, Any]) -> list[str]:
    """归一信封里的证据引用：只保留字符串、截断并去重。"""
    refs: list[str] = []
    for finding in envelope.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        for ref in finding.get("evidence_refs") or []:
            if isinstance(ref, str) and ref.strip():
                value = ref.strip()[:EVIDENCE_REF_LIMIT]
                if value not in refs:
                    refs.append(value)
    return refs[:50]


async def _load_output_text(db: AsyncSession, run: AgentRun) -> str:
    if not run.output_message_id:
        return ""
    message = await db.scalar(select(Message).where(Message.id == run.output_message_id))
    return str(message.content or "") if message is not None else ""


async def project_bot_run(db: AsyncSession, *, item: BotItem) -> None:
    """按运行事实幂等投影事项：决策中断、终态结果与关闭。

    投影只依据运行行与输出消息，不依赖短期事件流；重复调用不产生重复事件。
    """
    if not item.run_id or item.status == "CLOSED":
        return
    instance = await BotRepository(db).get_instance(str(item.instance_id))
    run = await AgentRunRepository(db).get_run(item.run_id)
    if run is None:
        return
    service = _bot_service()
    item.run_status = run.status
    if run.status == "interrupted":
        if item.status == "NEEDS_YOU":
            return
        decision = await _decision_from_stream(
            run_id=str(run.id),
            run_uid=str(run.uid),
            expires_at=_weekly_report_grant_expiry(run),
        )
        if decision is None:
            # worker 先提交 interrupted，再写入中断事件流；轮询投影可能落在两步之间。
            # 给事件落盘留出短暂窗口，避免把仍可恢复的决策误判为不可恢复。
            settled_at = run.finished_at or run.updated_at
            if (
                settled_at is not None
                and (utc_now_naive() - settled_at).total_seconds() < DECISION_STREAM_GRACE_SECONDS
            ):
                return
            # 中断负载已不可恢复：不留悬挂事项，按稳定错误码收敛。
            await service.fail_item(
                db,
                item=item,
                run=run,
                error_code="bot_decision_unavailable",
                error_message="运行等待决策，但决策内容已不可恢复",
                source_key=f"run:{run.id}:interrupt",
            )
            await db.commit()
            return
        await service.mark_item_needs_you(
            db,
            item=item,
            decision=decision,
            source_key=f"run:{run.id}:interrupt",
        )
        await db.commit()
        return
    if run.status in ("completed", "failed", "cancelled"):
        if run.status == "completed":
            text = await _load_output_text(db, run)
            envelope = extract_result_envelope(text)
            trimmed = strip_optional_body(envelope, source=str(item.source or ""))
            if trimmed is not envelope:
                logger.warning("bot optional body dropped: item=%s source=%s", item.id, item.source)
            envelope = trimmed
            roles = (instance.manifest_snapshot or {}).get("capabilities", {}).get("roles") or []
            if "research.weekly_report" in roles:
                if not valid_weekly_report_envelope(envelope, item=item):
                    await service.fail_item(
                        db,
                        item=item,
                        run=run,
                        error_code="bot_result_invalid",
                        error_message="周报结果信封无效",
                        source_key=f"run:{run.id}:result",
                    )
                    await enqueue_settle(db, item=item, run=run, status="failed")
                    await db.commit()
                    return
            await service.complete_item(
                db,
                item=item,
                run=run,
                envelope=envelope,
                summary=str((envelope or {}).get("summary") or text.strip()[:2000]),
                source_key=f"run:{run.id}:terminal",
            )
        elif run.status == "failed":
            await service.fail_item(
                db,
                item=item,
                run=run,
                error_code=str(run.error_type or "run_failed"),
                error_message=str(run.error_message or "运行失败")[:ERROR_MESSAGE_LIMIT],
                source_key=f"run:{run.id}:terminal",
            )
        else:
            await service.cancel_item(db, item=item, run=run, source_key=f"run:{run.id}:terminal")
        await enqueue_settle(db, item=item, run=run, status=run.status)
        await db.commit()


async def project_progress(db: AsyncSession, *, item: BotItem) -> None:
    """把运行事件流里的工具调用投影为 ``item.progress``（有界、幂等）。"""
    if not item.run_id or item.status != "IN_PROGRESS":
        return
    from yuxi.services.run_queue_service import get_async_redis_client

    redis = await get_async_redis_client()
    cursor_key = f"bot:proj:{item.run_id}"
    raw_cursor = await redis.get(cursor_key)
    cursor = raw_cursor.decode() if isinstance(raw_cursor, bytes) else str(raw_cursor or "0-0")
    envelopes = await list_run_stream_events(item.run_id, after_seq=cursor, limit=200)
    if not envelopes:
        return
    service = _bot_service()
    for row in envelopes:
        event_type = row.get("event_type")
        inner = (row.get("payload") or {}).get("payload") or {}
        if event_type == "messages":
            chunks = inner.get("items") or ([inner["chunk"]] if inner.get("chunk") else [])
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
                tool_name = str(stream_event.get("name") or "tool")[:PROGRESS_TEXT_LIMIT]
                await service.append_item_event(
                    db,
                    item=item,
                    event_type="item.progress",
                    payload={
                        "run_id": item.run_id,
                        "phase": "tool",
                        "text": f"调用工具 {tool_name}"[:PROGRESS_TEXT_LIMIT],
                    },
                    source_key=f"run:{item.run_id}:tool:{stream_event.get('tool_call_id') or row.get('seq')}",
                )
        await redis.set(cursor_key, row["seq"], ex=7 * 24 * 3600)
    await db.commit()


async def _decision_from_stream(
    *, run_id: str, run_uid: str, expires_at: datetime | None = None
) -> dict[str, Any] | None:
    """从运行事件流里恢复中断负载（钩子失败或投影延迟时的兜底）。"""
    try:
        envelopes = await list_run_stream_events(run_id, after_seq="0-0", limit=200)
    except Exception:
        return None
    for row in reversed(envelopes):
        if row.get("event_type") != "interrupt":
            continue
        inner = (row.get("payload") or {}).get("payload") or {}
        chunk = inner.get("chunk") if isinstance(inner.get("chunk"), dict) else {}
        decision = build_decision_from_interrupt(
            chunk,
            run_id=run_id,
            required_actor_uid=run_uid,
            expires_at=expires_at,
        )
        if decision is not None:
            return decision
    return None


async def enqueue_settle(db: AsyncSession, *, item: BotItem, run: AgentRun, status: str) -> None:
    """终态时把 grant 结算放进重试队列；纯 Synlora 运行没有 grant。"""
    bot_meta = (run.origin_metadata or {}).get("bot") or {}
    grant = bot_meta.get("grant") or {}
    run_grant_id = str(grant.get("run_grant_id") or "")
    workspace_id = str(bot_meta.get("plane_workspace_id") or "")
    if not run_grant_id or not workspace_id:
        return
    repo = BotRepository(db)
    await repo.enqueue_call(
        call_id=f"settle:{run_grant_id}",
        kind="settle",
        payload={
            "uid": str(run.uid),
            "workspace_id": workspace_id,
            "run_grant_id": run_grant_id,
            "status": {"completed": "completed", "failed": "failed", "cancelled": "cancelled"}.get(status, "failed"),
            "item_id": str(item.id),
        },
        next_attempt_at=utc_now_naive(),
    )


async def notify_bot_run_interrupt(*, run_id: str, chunk: dict[str, Any]) -> None:
    """worker 中断钩子：把决策写进事项并置为待你处理（尽力而为）。"""
    try:
        async with pg_manager.get_async_session_context() as db:
            item = await db.scalar(select(BotItem).where(BotItem.run_id == str(run_id)))
            if item is None or item.status == "CLOSED":
                return
            run = await AgentRunRepository(db).get_run(str(run_id))
            if run is None:
                return
            decision = build_decision_from_interrupt(
                chunk,
                run_id=str(run_id),
                required_actor_uid=str(run.uid),
                expires_at=_weekly_report_grant_expiry(run),
            )
            service = _bot_service()
            await service.mark_item_needs_you(
                db,
                item=item,
                decision=decision,
                source_key=f"run:{run_id}:interrupt",
            )
            await db.commit()
    except Exception:
        logger.warning("bot interrupt hook failed: run=%s", run_id, exc_info=True)


async def _project_progress_best_effort(db: AsyncSession, *, item: BotItem) -> None:
    """工具进度是辅助信息，Redis 或事件投影失败时不能阻断终态收敛。"""
    try:
        await project_progress(db, item=item)
    except Exception:
        logger.warning("bot progress projection failed: item=%s", item.id, exc_info=True)


async def notify_bot_run_terminal(*, run_id: str) -> None:
    """worker 终态钩子：投影结果、关闭事项并排队结算（尽力而为）。"""
    try:
        async with pg_manager.get_async_session_context() as db:
            item = await db.scalar(select(BotItem).where(BotItem.run_id == str(run_id)))
            if item is None:
                return
            await _project_progress_best_effort(db, item=item)
            await project_bot_run(db, item=item)
    except Exception:
        logger.warning("bot terminal hook failed: run=%s", run_id, exc_info=True)


async def reconcile_bot_runs(*, limit: int = 100) -> int:
    """兜底投影：worker 崩溃或钩子失败后按运行事实收敛事项。"""
    processed = 0
    try:
        async with pg_manager.get_async_session_context() as db:
            items = await BotRepository(db).list_items_with_active_runs(limit=limit)
            for item in items:
                try:
                    await _project_progress_best_effort(db, item=item)
                    await project_bot_run(db, item=item)
                    processed += 1
                except Exception:
                    logger.warning("bot run reconcile failed: item=%s", item.id, exc_info=True)
    except Exception:
        logger.warning("bot run reconcile failed", exc_info=True)
    return processed
