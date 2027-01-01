"""Bot 一等运行：独立会话与 Workdir、授权装配、决策中断、终态投影与结算。

Bot 运行不经过 v1 会话创建接口：每次运行为一条事项创建独立 Conversation、Workdir 与
``run_type=bot`` 的 AgentRun，并把自己的运行元数据写进 ``origin_metadata.bot``。
"""

from __future__ import annotations

import json
import math
import re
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
    SUMMARY_LIMIT,
    UNATTENDED_RUN_KINDS,
)
from yuxi.services.bot_errors import BotError
from yuxi.services.input_message_service import build_chat_input_message
from yuxi.services.plane_mcp_client import (
    PLANE_WEEKLY_REPORT_APPROVAL_TOOL_NAMES,
    store_plane_mcp_token,
    store_plane_weekly_report_token,
)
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
_FINDINGS_LIMIT = 20
_FINDING_TITLE_LIMIT = 200
_FINDING_DESCRIPTION_LIMIT = 2000
_FINDING_SUBJECT_LIMIT = 160
_FINDING_CATEGORY_LIMIT = 64
_FINDING_REFS_LIMIT = 20
_RESULT_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
# 旧人设没写死数字口径，真实模型会用 high/medium/low；这里按固定语义归一再交给 Plane。
_CONFIDENCE_WORDS = {"high": 0.9, "medium": 0.6, "low": 0.3}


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
        runtime["plane_mcp"] = {
            key: plane_mcp.get(key)
            for key in ("connection_id", "allowed_tools")
            if key in plane_mcp
        }
    weekly_report = grant.get("weekly_report")
    if weekly_report is not None:
        if not isinstance(weekly_report, dict):
            raise BotError("plane_mcp_error", "周报授权格式无效")
        runtime["weekly_report"] = {
            key: weekly_report.get(key)
            for key in ("grant_id", "allowed_actions", "allowed_tools", "expires_at")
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
    run_id: str | None = None,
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
        run_id: 可选的预分配运行 ID；协作运行在创建前准备契约时使用。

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
        run_id=run_id,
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
    decision_id: str | None = None,
) -> tuple[AgentRun, bool]:
    """在调用方事务内恢复被决策中断的运行，返回运行与是否需要在提交后入队。"""
    if not item.run_id or not item.thread_id:
        raise BotError("bot_run_not_found", "该事项没有可恢复的运行")
    existing = await AgentRunRepository(db).get_run_by_request_id(request_id)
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
        defer_enqueue=True,
    )
    run = await AgentRunRepository(db).get_run(str(view["run_id"]))
    if run is None:
        raise BotError("bot_run_not_found", "恢复运行创建失败")
    from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
    from yuxi.services import bot_continuity_service

    continuity_repository = BotContinuityRepository(db)
    parent_link = await continuity_repository.get_run_link(str(item.run_id))
    if parent_link is not None:
        thread = await continuity_repository.get_thread(str(parent_link.thread_id))
        if thread is not None:
            await bot_continuity_service.link_run(
                db,
                run_id=str(run.id),
                thread=thread,
                trigger_source="USER_DECISION",
                turn_id=str(parent_link.turn_id) if parent_link.turn_id else None,
                task_id=str(item.id),
                trigger_ref=decision_id or request_id,
            )
    return run, existing is None or existing.status == "pending"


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
    from yuxi.services import bot_collaboration_service

    await bot_collaboration_service.cancel_pending_proposals(db, run_id=str(item.run_id), item_id=str(item.id))
    from yuxi.services import bot_continuity_service

    await bot_continuity_service.expire_pending_decisions(
        db,
        run_id=str(item.run_id),
        terminal_status="CANCELLED",
    )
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
            name = str(request.get("name") or request.get("tool") or "tool")
            resource = str(request.get("resource") or "")
            if not resource and name == "request_weekly_report_change":
                resource = _weekly_change_approval_summary(args)
            normalized_requests.append(
                {
                    "name": name,
                    "args": args_text,
                    "resource": resource,
                }
            )
        if not normalized_requests:
            return None
        if any(request["name"] in PLANE_WEEKLY_REPORT_APPROVAL_TOOL_NAMES for request in normalized_requests):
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


def _weekly_change_approval_summary(args: dict[str, Any]) -> str:
    """把周报变更工具参数压缩成审批卡可直接阅读的摘要。"""
    kind = str(args.get("kind") or "").upper()
    items = args.get("items") if isinstance(args.get("items"), list) else []
    changes = []
    for item in items[:10]:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source_period_key") or item.get("report_id") or "").strip()
        target = str(item.get("target_period_key") or "").strip()
        if source and target:
            changes.append(f"{source} → {target}")
        elif source:
            changes.append(source)
    label = "周期纠正" if kind == "PERIOD_MAPPING" else "申请作废"
    summary = f"{label}：{'、'.join(changes)}" if changes else f"{label}：{kind or '周报变更'}"
    reason = str(args.get("reason") or "").strip()
    if reason:
        summary += f"；原因：{reason}"
    return summary[:500]


def extract_result_envelope(text: str) -> dict[str, Any] | None:
    """从最终回复中取出 ``plane-agent-result.v1`` 信封；容忍字符串内的未转义控制字符。"""
    if not text:
        return None
    candidate = text.strip()
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start < 0 or end <= start:
        return None
    raw = candidate[start : end + 1]
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        try:
            payload = json.loads(raw, strict=False)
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


def normalize_findings_envelope(
    envelope: dict[str, Any] | None,
    *,
    expected_run_id: str | None = None,
    allowed_tasks: set[str] | None = None,
) -> dict[str, Any] | None:
    """校验并规范化 ``plane-agent-result.v1`` 的 findings 信封；不符合读取方契约时返回 None。

    Plane 的事项流读取方会严格校验 ``findings``；这里把旧人设造成的口径漂移（文字置信度、
    对象引用、超长字段、未知字段）归一成可读入的形状。没有证据的 finding 会被丢弃；原始
    findings 非空而全部被丢弃时返回 None，让运行按 ``bot_result_invalid`` 显式失败。

    Args:
        envelope: 模型输出的结果信封；不是对象时为 None。
        expected_run_id: 提供时要求信封的 ``run_id`` 与当前事项一致。
        allowed_tasks: 提供时要求信封的 ``task`` 属于实例声明角色。

    Returns:
        归一后的信封；不符合契约时返回 None。
    """
    if not isinstance(envelope, dict) or envelope.get("schema") != RESULT_ENVELOPE_SCHEMA:
        return None
    if "data" in envelope:
        return None
    summary = envelope.get("summary")
    task = envelope.get("task")
    run_id = envelope.get("run_id")
    if not isinstance(summary, str):
        return None
    # Plane 的 bot_items 读取方按信封自身比对 task，不校验点分格式；无角色的自建 Bot 用 slug 作任务键。
    if not isinstance(task, str) or not task.strip() or len(task) > 64:
        return None
    if not isinstance(run_id, str) or _RESULT_RUN_ID_PATTERN.match(run_id) is None:
        return None
    if expected_run_id is not None and run_id != expected_run_id:
        return None
    if allowed_tasks and task not in allowed_tasks:
        return None
    raw_findings = envelope.get("findings")
    if not isinstance(raw_findings, list):
        return None
    findings = [finding for item in raw_findings[:_FINDINGS_LIMIT] if (finding := _normalize_finding(item))]
    if raw_findings and not findings:
        return None
    normalized: dict[str, Any] = {
        "schema": RESULT_ENVELOPE_SCHEMA,
        "task": task,
        "run_id": run_id,
        "summary": summary[:SUMMARY_LIMIT],
        "findings": findings,
    }
    report = envelope.get("report")
    if isinstance(report, dict) and isinstance(report.get("markdown"), str):
        normalized["report"] = {"markdown": report["markdown"][:200_000]}
    return normalized


def _normalize_result_confidence(value: Any) -> float | None:
    """把置信度归一为 0~1 的数字；接受数字、数字字符串与 high/medium/low。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().lower()
        if text in _CONFIDENCE_WORDS:
            return _CONFIDENCE_WORDS[text]
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return min(1.0, max(0.0, number))


def _normalize_evidence_ref(value: Any) -> str:
    """把一条证据引用归一为字符串；对象引用降为 ``<object_type>:<id>`` 并截断到上限。"""
    if isinstance(value, str):
        ref = value.strip()
    elif isinstance(value, dict):
        object_type = str(value.get("object_type") or "").strip()
        object_id = str(value.get("id") or "").strip()
        ref = f"{object_type}:{object_id}" if object_type and object_id else ""
    else:
        ref = ""
    return ref[:EVIDENCE_REF_LIMIT]


def _normalize_finding(raw: Any) -> dict[str, Any] | None:
    """规范化一条 finding：缺标题或没有可用证据时返回 None，其余字段按 schema 截断。"""
    if not isinstance(raw, dict):
        return None
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    refs: list[str] = []
    raw_refs = raw.get("evidence_refs")
    if isinstance(raw_refs, list):
        for item in raw_refs:
            ref = _normalize_evidence_ref(item)
            if ref and ref not in refs:
                refs.append(ref)
            if len(refs) >= _FINDING_REFS_LIMIT:
                break
    if not refs:
        return None
    confidence = _normalize_result_confidence(raw.get("confidence"))
    finding: dict[str, Any] = {
        "title": title.strip()[:_FINDING_TITLE_LIMIT],
        "evidence_refs": refs,
        # 缺置信度或无法解析时按中等（0.5）处理，避免整封结果被 Plane 拒绝。
        "confidence": 0.5 if confidence is None else confidence,
    }
    description = raw.get("description")
    if isinstance(description, str) and description.strip():
        finding["description"] = description.strip()[:_FINDING_DESCRIPTION_LIMIT]
    subject = _normalize_evidence_ref(raw.get("subject_ref"))
    if subject:
        finding["subject_ref"] = subject[:_FINDING_SUBJECT_LIMIT]
    category = raw.get("category")
    if isinstance(category, str) and category.strip():
        finding["category"] = category.strip()[:_FINDING_CATEGORY_LIMIT]
    return finding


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
        await _record_interrupt_owner(db, run=run, decision=decision)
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
            if item.source == "MEMORY_UPKEEP":
                # 维护产出是完整记忆正文：不按结果信封解析，也不受事项摘要长度限制；事项摘要仍由 complete_item 截断。
                await service.complete_item(
                    db,
                    item=item,
                    run=run,
                    envelope=None,
                    summary=text.strip(),
                    source_key=f"run:{run.id}:terminal",
                )
                await enqueue_settle(db, item=item, run=run, status=run.status)
                await db.commit()
                return
            envelope = extract_result_envelope(text)
            trimmed = strip_optional_body(envelope, source=str(item.source or ""))
            if trimmed is not envelope:
                logger.warning("bot optional body dropped: item=%s source=%s", item.id, item.source)
            envelope = trimmed
            capabilities = (instance.manifest_snapshot or {}).get("capabilities") or {}
            roles = capabilities.get("roles") or []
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
            elif capabilities.get("result_kind") == "findings" and item.source != "MEMORY_UPKEEP":
                allowed_tasks = {str(role) for role in roles if isinstance(role, str)} or {str(instance.bot_slug or "")}
                normalized = normalize_findings_envelope(
                    envelope,
                    expected_run_id=f"bot:{item.id}",
                    allowed_tasks=allowed_tasks,
                )
                if normalized is None:
                    await service.fail_item(
                        db,
                        item=item,
                        run=run,
                        error_code="bot_result_invalid",
                        error_message="结果信封无效：findings 不符合 plane-agent-result.v1",
                        source_key=f"run:{run.id}:result",
                    )
                    await enqueue_settle(db, item=item, run=run, status="failed")
                    await db.commit()
                    return
                if normalized != envelope:
                    logger.info(
                        "bot findings envelope normalized: item=%s raw_findings=%s kept_findings=%s",
                        item.id,
                        len(envelope.get("findings") or []),
                        len(normalized.get("findings") or []),
                    )
                envelope = normalized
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
            await _record_interrupt_owner(db, run=run, decision=decision)
            item.run_status = str(run.status)
            await service.mark_item_needs_you(
                db,
                item=item,
                decision=decision,
                source_key=f"run:{run_id}:interrupt",
            )
            await db.commit()
    except Exception:
        logger.warning("bot interrupt hook failed: run=%s", run_id, exc_info=True)


async def _record_interrupt_owner(
    db: AsyncSession,
    *,
    run: AgentRun,
    decision: dict[str, Any] | None,
) -> None:
    """按唯一 Owner 落盘等待：工具确认归 AgentRun，问题归业务决定。"""
    if not isinstance(decision, dict):
        return
    from yuxi.services import bot_continuity_service

    kind = str(decision.get("kind") or "")
    if kind == "approval":
        await bot_continuity_service.ensure_tool_confirmation(
            db,
            run=run,
            decision_payload=decision,
        )
    elif kind == "question":
        await bot_continuity_service.ensure_question_decision(
            db,
            run_id=str(run.id),
            decision_payload=decision,
        )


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
