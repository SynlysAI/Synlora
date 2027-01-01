"""持续协作事实层：Thread、Turn、简报、活动、发现与业务决定。"""

from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
from yuxi.services.bot_collaboration_contract import (
    DeliveryRef,
    FindingRef,
    InteractionRef,
    ResourceRef,
    ScopeResolution,
    TaskBrief,
    ThreadRef,
    TurnRef,
    collaboration_digest,
)
from yuxi.services.bot_config import DECISION_TTL_HOURS
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    BOT_BACKGROUND_TRIGGER_SOURCES,
    BOT_DECISION_KINDS,
    BOT_RUN_TRIGGER_SOURCES,
    AgentRun,
    BotActivity,
    BotDecision,
    BotFinding,
    BotInstance,
    BotItem,
    BotRunLink,
    BotTaskBrief,
    BotThread,
    BotTurn,
    User,
)
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive

THREAD_HISTORY_TEXT_LIMIT = 1200
DECISION_PAYLOAD_LIMIT_BYTES = 64 * 1024
DECISION_PAYLOAD_DEPTH_LIMIT = 8
_FORBIDDEN_DECISION_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "mcp_token",
        "service_token",
        "secret",
        "password",
        "authorization",
        "cookie",
        "api_key",
        "host_path",
        "host-path",
        "workdir_path",
        "host_workdir_path",
    }
)
_HOST_PATH_PATTERN = re.compile(r"^(?:/|[A-Za-z]:[\\/]|\\\\|~[^/\s]*[\\/])")
_HOST_PATH_TEXT_PATTERN = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]*://|"
    r"(?:^|[\s\"'(=:,])(?:~[^/\s]*[\\/]|/[^\s]*|[A-Za-z]:[\\/]|\\\\)|"
    r"/(?:root|tmp|etc|home|users|workspace|mnt|var|private|opt|usr)(?:/|$)|"
    r"(?<![A-Za-z0-9_./\\-])/[A-Za-z0-9._-]+(?:/[^\s]*)?|"
    r"(?<![A-Za-z0-9_./\\-])(?:[A-Za-z]:[\\/]|\\\\)[^\s]*)"
)


def _require_text(value: Any, field: str, limit: int) -> str:
    """校验稳定标识或引用文本。"""
    text = str(value or "").strip()
    if not text or len(text) > limit:
        raise BotError("bot_invalid_request", f"{field} 为空或超过 {limit} 字")
    return text


def _expected_revision(value: Any) -> int:
    """校验提交携带的预期修订号。"""
    if isinstance(value, bool):
        raise BotError("bot_invalid_request", "expected_revision 必须是正整数")
    try:
        revision = int(value)
    except (TypeError, ValueError) as exc:
        raise BotError("bot_invalid_request", "expected_revision 必须是正整数") from exc
    if revision < 1:
        raise BotError("bot_invalid_request", "expected_revision 必须是正整数")
    return revision


def _parse_deadline(value: Any, *, field: str = "expires_at") -> datetime:
    """解析必须带时区的期限并转为无时区 UTC。"""
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        except ValueError as exc:
            raise BotError("bot_invalid_request", f"{field} 格式不合法") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BotError("bot_invalid_request", f"{field} 必须包含时区")
    return parsed.astimezone(UTC).replace(tzinfo=None)


def _validate_reference_text(value: Any, field: str) -> str:
    """拒绝把绝对宿主路径或带协议的 URL 写入通用引用。"""
    text = _require_text(value, field, 255 if field != "object_id" else 8192)
    if "://" in text or _HOST_PATH_PATTERN.match(text):
        raise BotError("bot_invalid_request", f"{field} 不能包含宿主路径或对象 URL")
    return text


def _parse_resource_ref(value: Any, *, field: str) -> ResourceRef | None:
    """按共享 ResourceRef 校验显式对象引用。"""
    if value is None:
        return None
    if isinstance(value, ResourceRef):
        ref = value
    else:
        if not isinstance(value, dict) or set(value) - {"provider", "kind", "object_id", "version"}:
            raise BotError("bot_invalid_request", f"{field} 必须是规范 ResourceRef")
        try:
            ref = ResourceRef.model_validate(value)
        except Exception as exc:
            raise BotError("bot_invalid_request", f"{field} 不合法") from exc
    _validate_reference_text(ref.provider, f"{field}.provider")
    _validate_reference_text(ref.kind, f"{field}.kind")
    _validate_reference_text(ref.object_id, f"{field}.object_id")
    _validate_reference_text(ref.version, f"{field}.version")
    return ref


def _parse_delivery_ref(value: Any) -> DeliveryRef | None:
    """按共享 DeliveryRef 校验显式交付引用。"""
    if value is None:
        return None
    if isinstance(value, DeliveryRef):
        ref = value
    else:
        if not isinstance(value, dict) or set(value) - {"provider", "kind", "object_id", "version"}:
            raise BotError("bot_invalid_request", "delivery 必须是规范 DeliveryRef")
        try:
            ref = DeliveryRef.model_validate(value)
        except Exception as exc:
            raise BotError("bot_invalid_request", "delivery 不合法") from exc
    _validate_reference_text(ref.provider, "delivery.provider")
    _validate_reference_text(ref.kind, "delivery.kind")
    _validate_reference_text(ref.object_id, "delivery.object_id")
    _validate_reference_text(ref.version, "delivery.version")
    return ref


def sanitize_generic_payload(value: Any, *, depth: int = 0) -> Any:
    """限制业务等待描述的大小与键名，阻止凭据和宿主路径进入通用对象。"""
    if depth > DECISION_PAYLOAD_DEPTH_LIMIT:
        raise BotError("bot_invalid_request", "决定载荷层级过深")
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise BotError("bot_invalid_request", "决定载荷包含非有限数字")
        return value
    if isinstance(value, str):
        if len(value) > 8192:
            raise BotError("bot_invalid_request", "决定载荷文本过长")
        if _HOST_PATH_TEXT_PATTERN.search(value):
            raise BotError("bot_invalid_request", "决定载荷不能包含宿主路径或内部文件 URL")
        return value
    if isinstance(value, list):
        if len(value) > 200:
            raise BotError("bot_invalid_request", "决定载荷数组过长")
        return [sanitize_generic_payload(item, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        if len(value) > 100:
            raise BotError("bot_invalid_request", "决定载荷字段过多")
        normalized: dict[str, Any] = {}
        for raw_key, item in value.items():
            key = str(raw_key)
            if key.strip().lower() in _FORBIDDEN_DECISION_KEYS:
                raise BotError("bot_invalid_request", "决定载荷不能包含凭据或宿主路径字段")
            normalized[key] = sanitize_generic_payload(item, depth=depth + 1)
        encoded = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(encoded.encode("utf-8")) > DECISION_PAYLOAD_LIMIT_BYTES:
            raise BotError("bot_invalid_request", "决定载荷过大")
        return normalized
    raise BotError("bot_invalid_request", "决定载荷必须是 JSON 值")


def _normalize_related_refs(value: Any) -> list[dict[str, str]]:
    """只保留活动中的稳定对象引用，拒绝携带业务正文。"""
    if value in (None, []):
        return []
    if not isinstance(value, (list, tuple)):
        raise BotError("bot_invalid_request", "活动引用必须是数组")
    refs: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"kind", "id"}:
            raise BotError("bot_invalid_request", "活动引用只能包含 kind 与 id")
        ref = {
            "kind": _require_text(item.get("kind"), "ref.kind", 32).upper(),
            "id": _require_text(item.get("id"), "ref.id", 128),
        }
        key = (ref["kind"], ref["id"])
        if key not in seen:
            seen.add(key)
            refs.append(ref)
    return refs


def build_turn_brief(
    *,
    intent: str,
    instance: BotInstance,
    collaboration: dict[str, Any] | None = None,
) -> TaskBrief:
    """从用户输入与显式协作字段构造规范任务简报，不猜测对象或交付。"""
    intent_text = _require_text(intent, "intent", 4000)
    payload = collaboration if isinstance(collaboration, dict) else {}
    scope_request = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    modes = tuple(
        dict.fromkeys(
            str(mode).strip()
            for mode in scope_request.get("relation_modes") or []
            if isinstance(mode, str) and mode.strip()
        )
    )
    provider = "plane" if str(instance.plane_workspace_id or "") else "synlora"
    try:
        return TaskBrief(
            intent=intent_text,
            scope=ScopeResolution(provider=provider, relation_modes=modes),
            target=_parse_resource_ref(payload.get("target"), field="target"),
            delivery=_parse_delivery_ref(payload.get("delivery")),
        )
    except BotError:
        raise
    except Exception as exc:
        raise BotError("bot_invalid_request", "任务简报不合法") from exc


def serialize_thread_ref(thread: BotThread) -> dict[str, Any]:
    """返回共享协议 ThreadRef 投影。"""
    return ThreadRef(thread_id=str(thread.id)).model_dump(mode="json", by_alias=True)


def serialize_turn_ref(turn: BotTurn, brief: BotTaskBrief | None) -> dict[str, Any] | None:
    """返回共享协议 TurnRef 投影；缺少规范简报时显式为空。"""
    if brief is None:
        return None
    try:
        brief_model = TaskBrief.model_validate(brief.payload or {})
    except Exception:
        return None
    return TurnRef(
        thread_id=str(turn.thread_id),
        turn_id=str(turn.id),
        brief=brief_model,
    ).model_dump(mode="json", by_alias=True)


def serialize_decision(
    decision: BotDecision,
    *,
    viewer_uid: str | None = None,
    run_status: str | None = None,
) -> dict[str, Any]:
    """把业务决定投影为唯一交互引用与可操作状态。"""
    interaction = InteractionRef(
        kind=decision.interaction_kind,
        owner_type="BOT_ITEM_DECISION",
        owner_id=str(decision.id),
        revision=int(decision.revision),
    ).model_dump(mode="json", by_alias=True)
    effective_status = decision.status
    if decision.status == "PENDING":
        if decision.expires_at <= utc_now_naive():
            effective_status = "EXPIRED"
        elif decision.run_id and (
            run_status is None
            or run_status in {"cancelled", "failed"}
            or (
                decision.interaction_kind in {"QUESTION", "TARGET", "DELIVERY", "REVIEWER"}
                and run_status != "interrupted"
            )
        ):
            effective_status = "CANCELLED"
    can_act = bool(effective_status == "PENDING" and viewer_uid and str(viewer_uid) == str(decision.required_actor_uid))
    return {
        "decision_id": str(decision.id),
        "thread_id": str(decision.thread_id),
        "run_id": decision.run_id,
        "turn_id": decision.turn_id,
        "kind": decision.interaction_kind,
        "subject_kind": decision.subject_kind,
        "subject_id": decision.subject_id,
        "status": effective_status,
        "revision": int(decision.revision),
        "interaction_ref": interaction,
        "idempotency_key": str(decision.request_id),
        "resolution_idempotency_key": decision.resolution_request_id,
        "expires_at": format_utc_datetime(decision.expires_at),
        "payload": decision.payload if can_act else {"kind": decision.interaction_kind},
        "can_act": can_act,
        "resolution": decision.resolution if can_act else None,
        "resolved_at": format_utc_datetime(decision.resolved_at),
        "created_at": format_utc_datetime(decision.created_at),
    }


def serialize_finding(finding: BotFinding) -> dict[str, Any]:
    """投影不可变发现；仅当主体是规范资源引用时返回共享 FindingRef。"""
    finding_ref = None
    if isinstance(finding.subject, dict):
        try:
            finding_ref = FindingRef(
                finding_id=str(finding.id),
                subject=ResourceRef.model_validate(finding.subject),
                evidence_refs=tuple(str(item) for item in finding.evidence_refs or []),
            ).model_dump(mode="json", by_alias=True)
        except Exception:
            finding_ref = None
    return {
        "finding_id": str(finding.id),
        "thread_id": finding.thread_id,
        "run_id": finding.run_id,
        "title": finding.title,
        "description": finding.description,
        "category": finding.category,
        "confidence": finding.confidence,
        "subject": finding.subject,
        "subject_ref": finding.subject_ref,
        "evidence_refs": list(finding.evidence_refs or []),
        "finding_ref": finding_ref,
        "created_at": format_utc_datetime(finding.created_at),
    }


def serialize_tool_confirmation_ref(run: AgentRun) -> dict[str, Any] | None:
    """从 AgentRun 自己的交互字段返回共享 InteractionRef。"""
    if run.bot_interaction_kind != "TOOL_CONFIRMATION" or not run.bot_interaction_revision:
        return None
    return InteractionRef(
        kind="TOOL_CONFIRMATION",
        owner_type="AGENT_RUN",
        owner_id=str(run.id),
        revision=int(run.bot_interaction_revision),
    ).model_dump(mode="json", by_alias=True)


async def create_thread(
    db: AsyncSession,
    *,
    instance: BotInstance,
    owner_uid: str,
    request_id: str,
    title: str = "",
    plane_workspace_id: str | None = None,
) -> BotThread:
    """幂等创建持续协作 Thread；执行会话仍由各 Run 自己创建。"""
    owner = _require_text(owner_uid, "owner_uid", 64)
    request = _require_text(request_id, "request_id", 190)
    repository = BotContinuityRepository(db)
    existing = await repository.get_thread_by_creation_request(
        instance_id=str(instance.id),
        owner_uid=owner,
        request_id=request,
    )
    if existing is not None:
        return existing
    now = utc_now_naive()
    thread = BotThread(
        id=str(uuid.uuid4()),
        instance_id=str(instance.id),
        owner_uid=owner,
        plane_workspace_id=str(
            plane_workspace_id if plane_workspace_id is not None else instance.plane_workspace_id or ""
        ),
        title=str(title or "").strip()[:255],
        status="ACTIVE",
        creation_request_id=request,
        created_at=now,
        updated_at=now,
    )
    try:
        async with db.begin_nested():
            await repository.add_thread(thread)
    except IntegrityError:
        existing = await repository.get_thread_by_creation_request(
            instance_id=str(instance.id),
            owner_uid=owner,
            request_id=request,
        )
        if existing is None:
            raise BotError("bot_thread_conflict", "Thread 创建发生并发冲突")
        return existing
    return thread


async def get_or_create_main_thread(
    db: AsyncSession,
    *,
    instance: BotInstance,
    user_uid: str,
) -> BotThread:
    """取得用户在该实例上的稳定主对话 Thread。"""
    title = str(getattr(instance, "display_name", "") or instance.bot_slug or "Bot 对话")[:255]
    return await create_thread(
        db,
        instance=instance,
        owner_uid=str(user_uid),
        request_id=f"main:{instance.id}:{user_uid}",
        title=title,
    )


async def create_thread_for_user(
    db: AsyncSession,
    *,
    instance: BotInstance,
    owner_uid: str,
    request_id: str,
    title: str = "",
) -> BotThread:
    """在调用方完成实例权限校验后幂等创建并提交 Thread。"""
    thread = await create_thread(
        db,
        instance=instance,
        owner_uid=str(owner_uid),
        request_id=request_id,
        title=title,
    )
    await db.commit()
    return thread


def _turn_request_matches(
    turn: BotTurn,
    brief: BotTaskBrief | None,
    *,
    actor_uid: str,
    channel: str,
    brief_digest: str,
) -> bool:
    """判断幂等命中的 Turn 是否属于同一用户、通道与任务简报。"""
    return bool(
        str(turn.actor_uid) == actor_uid
        and str(turn.channel) == channel
        and brief is not None
        and str(brief.digest) == brief_digest
    )


async def append_user_turn(
    db: AsyncSession,
    *,
    thread: BotThread,
    actor_uid: str,
    request_id: str,
    intent: str,
    collaboration: dict[str, Any] | None = None,
    channel: str = "web",
    brief: TaskBrief | None = None,
) -> tuple[BotTurn, BotTaskBrief]:
    """在 Thread 中追加一条真实用户 Turn 与唯一任务简报。"""
    repository = BotContinuityRepository(db)
    locked = await repository.get_thread(str(thread.id), lock=True)
    if locked is None or locked.status != "ACTIVE":
        raise BotError("bot_thread_not_found", "Thread 不存在或已归档")
    actor = _require_text(actor_uid, "actor_uid", 64)
    request = _require_text(request_id, "request_id", 190)
    channel_value = _require_text(channel, "channel", 32).lower()
    instance = await db.get(BotInstance, str(locked.instance_id))
    if instance is None:
        raise BotError("bot_instance_not_found", "Thread 所属 Bot 不存在")
    brief_model = brief or build_turn_brief(intent=intent, instance=instance, collaboration=collaboration)
    if not isinstance(brief_model, TaskBrief):
        brief_model = TaskBrief.model_validate(brief_model)
    brief_payload = brief_model.model_dump(mode="json", by_alias=True)
    brief_digest = brief_model.digest()
    existing = await repository.get_turn_by_request(thread_id=str(locked.id), request_id=request)
    if existing is not None:
        existing_brief = await repository.get_brief(str(existing.id))
        if not _turn_request_matches(
            existing,
            existing_brief,
            actor_uid=actor,
            channel=channel_value,
            brief_digest=brief_digest,
        ):
            raise BotError("bot_request_conflict", "request_id 已被不同 Turn 载荷复用")
        return existing, existing_brief
    sequence = await repository.next_turn_sequence(str(locked.id))
    now = utc_now_naive()
    turn = BotTurn(
        id=str(uuid.uuid4()),
        thread_id=str(locked.id),
        sequence=sequence,
        actor_uid=actor,
        channel=channel_value,
        request_id=request,
        created_at=now,
    )
    brief_row = BotTaskBrief(
        turn_id=str(turn.id),
        schema_id="synlora-bot-collaboration.v1",
        payload=brief_payload,
        digest=brief_digest,
        created_at=now,
    )
    try:
        async with db.begin_nested():
            await repository.add_turn(turn)
            await repository.add_brief(brief_row)
    except IntegrityError as exc:
        existing = await repository.get_turn_by_request(thread_id=str(locked.id), request_id=request)
        if existing is not None:
            existing_brief = await repository.get_brief(str(existing.id))
            if _turn_request_matches(
                existing,
                existing_brief,
                actor_uid=actor,
                channel=channel_value,
                brief_digest=brief_digest,
            ):
                return existing, existing_brief
        raise BotError("bot_request_conflict", "Turn 创建发生并发冲突") from exc
    locked.updated_at = now
    return turn, brief_row


def _run_link_matches(
    existing: BotRunLink,
    *,
    thread_id: str,
    trigger_source: str,
    trigger_ref: str | None,
    turn_id: str | None,
    task_id: str | None,
) -> bool:
    """判断既有 Run 关联是否与本次显式关联完整一致。"""
    return not (
        str(existing.thread_id) != str(thread_id)
        or str(existing.trigger_source) != trigger_source
        or (trigger_ref and str(existing.trigger_ref or "") != str(trigger_ref))
        or (turn_id and str(existing.turn_id or "") != str(turn_id))
        or (task_id and str(existing.task_id or "") != str(task_id))
    )


async def link_run(
    db: AsyncSession,
    *,
    run_id: str,
    thread: BotThread,
    trigger_source: str,
    turn_id: str | None = None,
    task_id: str | None = None,
    trigger_ref: str | None = None,
) -> BotRunLink:
    """把 Run 显式关联到 Thread、触发来源、可选 Turn 与业务任务。"""
    run_key = _require_text(run_id, "run_id", 64)
    source = _require_text(trigger_source, "trigger_source", 32).upper()
    if source not in BOT_RUN_TRIGGER_SOURCES:
        raise BotError("bot_invalid_request", "未知 Run 触发来源")
    if source in BOT_BACKGROUND_TRIGGER_SOURCES and turn_id:
        raise BotError("bot_invalid_request", "后台结果不能关联用户 Turn")
    if source == "USER_TURN" and not turn_id:
        raise BotError("bot_invalid_request", "用户 Turn 触发的 Run 必须关联 Turn")
    repository = BotContinuityRepository(db)
    snapshot = await repository.get_run_snapshot(run_key)
    if snapshot is None:
        raise BotError("bot_run_not_found", "Run 不存在")
    if str(snapshot["uid"]) != str(thread.owner_uid):
        raise BotError("bot_invalid_request", "Run 身份与 Thread 所有者不一致")
    existing = await repository.get_run_link(run_key)
    if existing is not None:
        if not _run_link_matches(
            existing,
            thread_id=str(thread.id),
            trigger_source=source,
            trigger_ref=trigger_ref,
            turn_id=turn_id,
            task_id=task_id,
        ):
            raise BotError("bot_run_link_conflict", "Run 已关联到其他持续协作事实")
        return existing
    if turn_id:
        turn = await repository.get_turn(str(turn_id))
        if turn is None or str(turn.thread_id) != str(thread.id):
            raise BotError("bot_invalid_request", "Turn 不属于目标 Thread")
        if source == "USER_TURN" and str(turn.actor_uid) != str(snapshot["uid"]):
            raise BotError("bot_invalid_request", "用户 Turn 与 Run 身份不一致")
    task = None
    if task_id:
        task = await db.get(BotItem, str(task_id))
        if task is None or str(task.instance_id) != str(thread.instance_id):
            raise BotError("bot_invalid_request", "业务任务不属于该 Thread 的 Bot")
        if task.bot_thread_id and str(task.bot_thread_id) != str(thread.id):
            raise BotError("bot_invalid_request", "业务任务已关联其他 Thread")
        task.bot_thread_id = str(thread.id)
    link = BotRunLink(
        run_id=run_key,
        thread_id=str(thread.id),
        turn_id=str(turn_id) if turn_id else None,
        task_id=str(task_id) if task_id else None,
        trigger_source=source,
        trigger_ref=_require_text(trigger_ref, "trigger_ref", 190) if trigger_ref else None,
        created_at=utc_now_naive(),
    )
    try:
        async with db.begin_nested():
            await repository.add_run_link(link)
    except IntegrityError as exc:
        existing = await repository.get_run_link(run_key)
        if existing is not None and _run_link_matches(
            existing,
            thread_id=str(thread.id),
            trigger_source=source,
            trigger_ref=trigger_ref,
            turn_id=turn_id,
            task_id=task_id,
        ):
            return existing
        raise BotError("bot_run_link_conflict", "Run 关联发生并发冲突") from exc
    related = [{"kind": "THREAD", "id": str(thread.id)}]
    if turn_id:
        related.append({"kind": "TURN", "id": str(turn_id)})
    if task_id:
        related.append({"kind": "TASK", "id": str(task_id)})
    await record_activity(
        db,
        instance_id=str(thread.instance_id),
        thread_id=str(thread.id),
        run_id=run_key,
        turn_id=str(turn_id) if turn_id else None,
        task_id=str(task_id) if task_id else None,
        activity_type="run.linked",
        ref_kind="RUN",
        ref_id=run_key,
        related_refs=related,
        dedup_key=f"run:{run_key}:linked",
    )
    return link


async def record_activity(
    db: AsyncSession,
    *,
    instance_id: str,
    thread_id: str,
    activity_type: str,
    ref_kind: str,
    ref_id: str,
    dedup_key: str,
    run_id: str | None = None,
    turn_id: str | None = None,
    task_id: str | None = None,
    related_refs: list[dict[str, str]] | None = None,
) -> BotActivity:
    """幂等追加只含稳定引用的活动，不保存可提交业务副本。"""
    repository = BotContinuityRepository(db)
    normalized_dedup = _require_text(dedup_key, "dedup_key", 190)
    existing = await repository.get_activity_by_dedup(instance_id=str(instance_id), dedup_key=normalized_dedup)
    if existing is not None:
        return existing
    activity = BotActivity(
        instance_id=str(instance_id),
        thread_id=str(_require_text(thread_id, "thread_id", 64)),
        run_id=str(run_id) if run_id else None,
        turn_id=str(turn_id) if turn_id else None,
        task_id=str(task_id) if task_id else None,
        activity_type=_require_text(activity_type, "activity_type", 48).lower(),
        ref_kind=_require_text(ref_kind, "ref_kind", 32).upper(),
        ref_id=_require_text(ref_id, "ref_id", 128),
        related_refs=_normalize_related_refs(related_refs),
        dedup_key=normalized_dedup,
        created_at=utc_now_naive(),
    )
    saved = await repository.add_activity(activity)
    thread = await repository.get_thread(str(thread_id), lock=True)
    if thread is not None:
        thread.updated_at = utc_now_naive()
    return saved


async def record_finding(
    db: AsyncSession,
    *,
    instance_id: str,
    idempotency_key: str,
    evidence_refs: list[str],
    title: str,
    description: str = "",
    category: str = "",
    confidence: float | None = None,
    subject: ResourceRef | dict[str, Any] | None = None,
    subject_ref: str | None = None,
    thread_id: str | None = None,
    run_id: str | None = None,
) -> BotFinding:
    """创建带证据的不可变发现，重复结果键返回原记录。"""
    repository = BotContinuityRepository(db)
    key = _require_text(idempotency_key, "idempotency_key", 190)
    existing = await repository.get_finding_by_key(instance_id=str(instance_id), idempotency_key=key)
    if existing is not None:
        return existing
    normalized_refs: list[str] = []
    for raw in evidence_refs or []:
        ref = str(raw or "").strip()[:500]
        if ref and ref not in normalized_refs:
            normalized_refs.append(ref)
        if len(normalized_refs) >= 50:
            break
    if not normalized_refs:
        raise BotError("bot_finding_evidence_required", "发现至少需要一项证据引用")
    subject_model = _parse_resource_ref(subject, field="subject")
    subject_text = str(subject_ref or "").strip()[:255] or None
    if subject_text and (
        "://" in subject_text or _HOST_PATH_PATTERN.match(subject_text) or _HOST_PATH_TEXT_PATTERN.search(subject_text)
    ):
        raise BotError("bot_invalid_request", "发现主体不能包含对象 URL 或宿主路径")
    finding_thread_id = str(thread_id) if thread_id else None
    if not finding_thread_id and run_id:
        link = await repository.get_run_link(str(run_id))
        finding_thread_id = str(link.thread_id) if link is not None else None
    normalized_confidence = None
    if confidence is not None:
        try:
            normalized_confidence = float(confidence)
        except (TypeError, ValueError) as exc:
            raise BotError("bot_invalid_request", "发现置信度不合法") from exc
        if not math.isfinite(normalized_confidence) or not 0 <= normalized_confidence <= 1:
            raise BotError("bot_invalid_request", "发现置信度必须在 0 到 1 之间")
    finding = BotFinding(
        id=str(uuid.uuid4()),
        instance_id=str(instance_id),
        thread_id=finding_thread_id,
        run_id=str(run_id) if run_id else None,
        idempotency_key=key,
        subject=subject_model.model_dump(mode="json") if subject_model else None,
        subject_ref=subject_text,
        evidence_refs=normalized_refs,
        title=str(title or "").strip()[:255],
        description=str(description or "").strip()[:4000],
        category=str(category or "").strip()[:64],
        confidence=normalized_confidence,
        created_at=utc_now_naive(),
    )
    try:
        async with db.begin_nested():
            await repository.add_finding(finding)
    except IntegrityError:
        existing = await repository.get_finding_by_key(instance_id=str(instance_id), idempotency_key=key)
        if existing is None:
            raise BotError("bot_finding_conflict", "发现写入发生并发冲突")
        return existing
    if finding_thread_id:
        related = [{"kind": "RUN", "id": str(run_id)}] if run_id else []
        await record_activity(
            db,
            instance_id=str(instance_id),
            thread_id=finding_thread_id,
            run_id=str(run_id) if run_id else None,
            activity_type="finding.created",
            ref_kind="FINDING",
            ref_id=str(finding.id),
            related_refs=related,
            dedup_key=f"finding:{finding.id}:created",
        )
    return finding


def _build_decision_model(
    *,
    instance_id: str,
    thread_id: str,
    run_id: str | None,
    turn_id: str | None,
    interaction_kind: str,
    subject_kind: str,
    subject_id: str,
    payload: dict[str, Any],
    expires_at: datetime,
    request_id: str,
    required_actor_uid: str,
    revision: int,
    now: datetime,
) -> BotDecision:
    """构造已校验的业务决定行。"""
    return BotDecision(
        id=str(uuid.uuid4()),
        instance_id=str(instance_id),
        thread_id=str(thread_id),
        run_id=str(run_id) if run_id else None,
        turn_id=str(turn_id) if turn_id else None,
        interaction_kind=str(interaction_kind),
        subject_kind=str(subject_kind).upper(),
        subject_id=str(subject_id),
        status="PENDING",
        revision=int(revision),
        required_actor_uid=str(required_actor_uid),
        request_id=request_id,
        payload=payload,
        expires_at=expires_at,
        created_at=now,
        updated_at=now,
    )


def _decision_request_matches(
    existing: BotDecision,
    *,
    thread_id: str,
    interaction_kind: str,
    subject_kind: str,
    subject_id: str,
    run_id: str | None,
    turn_id: str | None,
    required_actor_uid: str,
    payload: dict[str, Any],
    expires_at: datetime,
    revision: int,
) -> bool:
    """判断幂等命中的业务决定是否仍指向同一 Owner 与载荷。"""
    return not (
        str(existing.thread_id) != str(thread_id)
        or existing.interaction_kind != interaction_kind
        or str(existing.subject_kind) != str(subject_kind).upper()
        or str(existing.subject_id) != str(subject_id)
        or str(existing.run_id or "") != str(run_id or "")
        or str(existing.turn_id or "") != str(turn_id or "")
        or str(existing.required_actor_uid) != required_actor_uid
        or existing.payload != payload
        or existing.expires_at != expires_at
        or int(existing.revision) != int(revision)
    )


async def create_business_decision(
    db: AsyncSession,
    *,
    instance_id: str,
    thread_id: str,
    interaction_kind: str,
    subject_kind: str,
    subject_id: str,
    payload: dict[str, Any],
    expires_at: datetime | str,
    request_id: str,
    required_actor_uid: str,
    run_id: str | None = None,
    turn_id: str | None = None,
    revision: int = 1,
) -> BotDecision:
    """幂等创建唯一业务决定；工具确认不能进入此 Owner。"""
    kind = str(interaction_kind or "").upper()
    if kind not in BOT_DECISION_KINDS:
        raise BotError("bot_invalid_request", "工具确认继续归 AgentRun interrupt，不能创建业务决定")
    if not isinstance(payload, dict):
        raise BotError("bot_invalid_request", "决定载荷必须是对象")
    safe = sanitize_generic_payload(payload)
    deadline = _parse_deadline(expires_at)
    normalized_revision = max(1, int(revision))
    now = utc_now_naive()
    request = _require_text(request_id, "request_id", 190)
    repository = BotContinuityRepository(db)
    thread = await repository.get_thread(str(thread_id))
    if thread is None or str(thread.instance_id) != str(instance_id):
        raise BotError("bot_thread_not_found", "决定所属 Thread 不存在")
    if turn_id:
        turn = await repository.get_turn(str(turn_id))
        if turn is None or str(turn.thread_id) != str(thread.id):
            raise BotError("bot_invalid_request", "决定的 Turn 不属于目标 Thread")
    if run_id:
        snapshot = await repository.get_run_snapshot(str(run_id))
        if snapshot is None:
            raise BotError("bot_run_not_found", "决定关联的 Run 不存在")
        link = await repository.get_run_link(str(run_id))
        if link is not None and str(link.thread_id) != str(thread.id):
            raise BotError("bot_invalid_request", "决定关联的 Run 属于其他 Thread")
    existing = await repository.get_decision_by_request(instance_id=str(instance_id), request_id=request)
    if existing is not None:
        actor = _require_text(required_actor_uid, "required_actor_uid", 64)
        if not _decision_request_matches(
            existing,
            thread_id=thread_id,
            interaction_kind=kind,
            subject_kind=subject_kind,
            subject_id=subject_id,
            run_id=run_id,
            turn_id=turn_id,
            required_actor_uid=actor,
            payload=safe,
            expires_at=deadline,
            revision=normalized_revision,
        ):
            raise BotError("bot_request_conflict", "request_id 已被不同决定载荷复用")
        return existing
    if deadline <= now:
        raise BotError("bot_decision_expired", "决定已过期")
    pending = await repository.get_decision_by_subject(
        instance_id=str(instance_id),
        subject_kind=str(subject_kind).upper(),
        subject_id=str(subject_id),
        interaction_kind=kind,
        pending_only=True,
    )
    if pending is not None:
        raise BotError("bot_decision_already_pending", "该等待对象已有唯一待处理决定")
    decision = _build_decision_model(
        instance_id=instance_id,
        thread_id=thread_id,
        run_id=run_id,
        turn_id=turn_id,
        interaction_kind=kind,
        subject_kind=subject_kind,
        subject_id=subject_id,
        payload=safe,
        expires_at=deadline,
        request_id=request,
        required_actor_uid=_require_text(required_actor_uid, "required_actor_uid", 64),
        revision=normalized_revision,
        now=now,
    )
    try:
        async with db.begin_nested():
            await repository.add_decision(decision)
    except IntegrityError as exc:
        existing = await repository.get_decision_by_request(instance_id=str(instance_id), request_id=request)
        if existing is not None:
            actor = _require_text(required_actor_uid, "required_actor_uid", 64)
            if _decision_request_matches(
                existing,
                thread_id=thread_id,
                interaction_kind=kind,
                subject_kind=subject_kind,
                subject_id=subject_id,
                run_id=run_id,
                turn_id=turn_id,
                required_actor_uid=actor,
                payload=safe,
                expires_at=deadline,
                revision=normalized_revision,
            ):
                return existing
            raise BotError("bot_request_conflict", "request_id 已被不同决定载荷复用") from exc
        pending = await repository.get_decision_by_subject(
            instance_id=str(instance_id),
            subject_kind=str(subject_kind).upper(),
            subject_id=str(subject_id),
            interaction_kind=kind,
            pending_only=True,
        )
        if pending is not None:
            raise BotError("bot_decision_already_pending", "该等待对象已有唯一待处理决定") from exc
        raise BotError("bot_decision_conflict", "决定创建发生并发冲突") from exc
    related = [{"kind": "RUN", "id": str(run_id)}] if run_id else []
    await record_activity(
        db,
        instance_id=str(instance_id),
        thread_id=str(thread_id),
        run_id=str(run_id) if run_id else None,
        turn_id=str(turn_id) if turn_id else None,
        activity_type="decision.requested",
        ref_kind="DECISION",
        ref_id=str(decision.id),
        related_refs=related,
        dedup_key=f"decision:{decision.id}:requested",
    )
    return decision


async def ensure_question_decision(
    db: AsyncSession,
    *,
    run_id: str,
    decision_payload: dict[str, Any],
) -> BotDecision | None:
    """把 Run 的问题中断落入业务决定 Owner；历史无 Run 关联时保持兼容空关系。"""
    repository = BotContinuityRepository(db)
    link = await repository.get_run_link(str(run_id))
    if link is None:
        return None
    thread = await repository.get_thread(str(link.thread_id))
    if thread is None:
        return None
    if str(decision_payload.get("kind") or "") != "question":
        return None
    snapshot = await repository.get_run_snapshot(str(run_id))
    actor_uid = str(decision_payload.get("required_actor_uid") or "")
    if not actor_uid:
        actor_uid = str(snapshot["uid"]) if snapshot else ""
    expires_raw = decision_payload.get("expires_at")
    if expires_raw:
        expires_at = _parse_deadline(expires_raw)
    else:
        base_time = (snapshot or {}).get("updated_at") or (snapshot or {}).get("created_at") or utc_now_naive()
        expires_at = base_time + timedelta(hours=DECISION_TTL_HOURS)
    if expires_at <= utc_now_naive():
        return None
    payload = {key: value for key, value in decision_payload.items() if key != "can_answer"}
    request_key = "question-decision:"
    request_key += hashlib.sha256(
        json.dumps(
            {"run_id": str(run_id), "payload": payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()[:48]
    return await create_business_decision(
        db,
        instance_id=str(thread.instance_id),
        thread_id=str(thread.id),
        run_id=str(run_id),
        turn_id=str(link.turn_id) if link.turn_id else None,
        interaction_kind="QUESTION",
        subject_kind="RUN_INTERRUPT",
        subject_id=str(run_id),
        payload=payload,
        expires_at=expires_at.replace(tzinfo=UTC),
        request_id=request_key,
        required_actor_uid=actor_uid,
    )


async def ensure_proposal_decision(
    db: AsyncSession,
    *,
    instance_id: str,
    thread_id: str,
    run_id: str,
    turn_id: str | None,
    proposal_row_id: str,
    proposal_id: str,
    proposal_version: int,
    actor_uid: str,
    expires_at: datetime,
) -> BotDecision:
    """为领域提案建立唯一接受/拒绝决定，正文仍留在领域服务。"""
    return await create_business_decision(
        db,
        instance_id=instance_id,
        thread_id=thread_id,
        run_id=run_id,
        turn_id=turn_id,
        interaction_kind="PROPOSAL",
        subject_kind="PROPOSAL",
        subject_id=str(proposal_row_id),
        payload={
            "proposal_id": str(proposal_id),
            "proposal_version": int(proposal_version),
        },
        expires_at=expires_at.replace(tzinfo=UTC) if expires_at.tzinfo is None else expires_at,
        request_id=f"proposal-decision:{proposal_row_id}",
        required_actor_uid=actor_uid,
    )


async def ensure_tool_confirmation(
    db: AsyncSession,
    *,
    run: AgentRun,
    decision_payload: dict[str, Any],
) -> AgentRun:
    """把工具确认等待记录在 AgentRun 自己身上，不创建业务决定或第二 Owner。"""
    if str(decision_payload.get("kind") or "") != "approval":
        return run
    if run.bot_interaction_kind == "TOOL_CONFIRMATION":
        return run
    expires_at = _parse_deadline(
        decision_payload.get("expires_at") or (datetime.now(UTC) + timedelta(hours=DECISION_TTL_HOURS))
    )
    action_count = max(1, int(decision_payload.get("action_request_count") or 1))
    canonical_payload = {
        "kind": "approval",
        "action_request_count": action_count,
        "expires_at": format_utc_datetime(expires_at),
    }
    run.bot_interaction_kind = "TOOL_CONFIRMATION"
    run.bot_interaction_revision = 1
    run.bot_interaction_expires_at = expires_at
    run.bot_interaction_idempotency_key = collaboration_digest({"run_id": str(run.id), "payload": canonical_payload})[
        :128
    ]
    run.bot_interaction_payload = canonical_payload
    await db.flush()
    repository = BotContinuityRepository(db)
    link = await repository.get_run_link(str(run.id))
    if link is not None:
        thread = await repository.get_thread(str(link.thread_id))
    else:
        thread = None
    if link is not None and thread is not None:
        await record_activity(
            db,
            instance_id=str(thread.instance_id),
            thread_id=str(link.thread_id),
            run_id=str(run.id),
            turn_id=str(link.turn_id) if link.turn_id else None,
            task_id=str(link.task_id) if link.task_id else None,
            activity_type="run.waiting",
            ref_kind="RUN",
            ref_id=str(run.id),
            dedup_key=f"run:{run.id}:tool-confirmation",
        )
    return run


def _decision_status_error(decision: BotDecision) -> BotError:
    """把非等待决定映射为稳定不可执行错误。"""
    if decision.status == "EXPIRED":
        return BotError("bot_decision_expired", "决定已过期")
    if decision.status == "CANCELLED":
        return BotError("bot_decision_not_executable", "关联运行已关闭或决定已取消")
    if decision.status == "SUPERSEDED":
        return BotError("bot_decision_not_executable", "决定已被新交互取代")
    return BotError("bot_decision_already_resolved", "决定已处理")


def _resolution_matches(decision: BotDecision, *, actor_uid: str, action: str, resolution: Any) -> bool:
    """核对同幂等键重放是否携带相同决定结果。"""
    stored = decision.resolution if isinstance(decision.resolution, dict) else {}
    return (
        str(decision.resolved_by or "") == str(actor_uid)
        and str(stored.get("action") or "") == str(action).upper()
        and stored.get("value") == resolution
    )


async def _record_decision_activity(
    db: AsyncSession,
    decision: BotDecision,
    *,
    activity_type: str,
    dedup_suffix: str,
) -> None:
    """追加决定生命周期活动，仅保存引用。"""
    related = [{"kind": "RUN", "id": str(decision.run_id)}] if decision.run_id else []
    await record_activity(
        db,
        instance_id=str(decision.instance_id),
        thread_id=str(decision.thread_id),
        run_id=str(decision.run_id) if decision.run_id else None,
        turn_id=str(decision.turn_id) if decision.turn_id else None,
        activity_type=activity_type,
        ref_kind="DECISION",
        ref_id=str(decision.id),
        related_refs=related,
        dedup_key=f"decision:{decision.id}:{dedup_suffix}",
    )


async def _mark_decision_terminal(
    db: AsyncSession,
    decision: BotDecision,
    *,
    status: str,
    actor_uid: str | None = None,
    request_id: str | None = None,
    action: str | None = None,
    resolution: Any = None,
    commit: bool = False,
) -> BotDecision:
    """原子写入决定终态，保证下一次提交只看到不可执行结果。"""
    now = utc_now_naive()
    decision.status = status
    decision.revision = int(decision.revision) + 1
    decision.updated_at = now
    if actor_uid:
        decision.resolved_by = str(actor_uid)
    if request_id:
        decision.resolution_request_id = str(request_id)
    if resolution is not None or action:
        decision.resolution = {"action": str(action or "").upper(), "value": resolution}
    if status in {"ACCEPTED", "REJECTED", "EXPIRED", "CANCELLED", "SUPERSEDED"}:
        decision.resolved_at = now
    await _record_decision_activity(
        db,
        decision,
        activity_type=f"decision.{status.lower()}",
        dedup_suffix=status.lower(),
    )
    if commit:
        await db.commit()
    return decision


def _run_closes_decision(decision: BotDecision, snapshot: dict[str, Any] | None) -> bool:
    """判断决定绑定的 Run 是否已关闭或不再等待。"""
    if not decision.run_id:
        return False
    if snapshot is None:
        return True
    status = str(snapshot.get("status") or "")
    if status in {"cancelled", "failed"}:
        return True
    if decision.interaction_kind in {"QUESTION", "TARGET", "DELIVERY", "REVIEWER"}:
        return status != "interrupted"
    return False


async def validate_decision_submission(
    db: AsyncSession,
    decision: BotDecision,
    *,
    actor_uid: str,
    expected_revision: int,
    action: str,
) -> None:
    """在已锁定的决定上校验身份、修订、期限与 Run Owner 状态。"""
    if str(decision.required_actor_uid) != str(actor_uid):
        raise BotError("bot_decision_forbidden", "只有该交互的发起者可以提交决定")
    normalized_action = str(action or "").upper()
    if normalized_action not in {"ACCEPT", "REJECT", "SUBMIT"}:
        raise BotError("bot_invalid_request", "决定动作不合法")
    if _expected_revision(expected_revision) != int(decision.revision):
        raise BotError("bot_decision_revision_conflict", "决定修订已经变化，请刷新后重试")
    now = utc_now_naive()
    if decision.expires_at <= now:
        await _mark_decision_terminal(db, decision, status="EXPIRED", commit=False)
        raise BotError("bot_decision_expired", "决定已过期")
    repository = BotContinuityRepository(db)
    snapshot = await repository.get_run_snapshot(str(decision.run_id), lock=True) if decision.run_id else None
    if _run_closes_decision(decision, snapshot):
        await _mark_decision_terminal(db, decision, status="CANCELLED", commit=False)
        raise BotError("bot_decision_not_executable", "关联运行已关闭，决定不能再提交")


async def mark_decision_resolved(
    db: AsyncSession,
    decision: BotDecision,
    *,
    actor_uid: str,
    request_id: str,
    action: str,
    resolution: Any = None,
) -> BotDecision:
    """在事务内写入成功决定，由调用方与 Run/执行尝试共同提交。"""
    normalized_action = str(action or "").upper()
    status = "REJECTED" if normalized_action == "REJECT" else "ACCEPTED"
    repository = BotContinuityRepository(db)
    resolution_key = _require_text(request_id, "request_id", 190)
    await repository.lock_resolution_request(
        instance_id=str(decision.instance_id),
        request_id=resolution_key,
    )
    existing = await repository.get_decision_by_resolution_request(
        instance_id=str(decision.instance_id),
        request_id=resolution_key,
    )
    if existing is not None and str(existing.id) != str(decision.id):
        raise BotError("bot_request_conflict", "request_id 已被其他决定复用")
    return await _mark_decision_terminal(
        db,
        decision,
        status=status,
        actor_uid=actor_uid,
        request_id=_require_text(request_id, "request_id", 190),
        action=normalized_action,
        resolution=sanitize_generic_payload(resolution),
        commit=False,
    )


async def close_pending_decision(
    db: AsyncSession,
    decision: BotDecision,
    *,
    status: str,
    actor_uid: str | None = None,
    request_id: str | None = None,
    commit: bool = False,
) -> BotDecision:
    """把尚未满足的决定收敛为过期、取消或替代终态。"""
    normalized = str(status or "").upper()
    if normalized not in {"EXPIRED", "CANCELLED", "SUPERSEDED"}:
        raise BotError("bot_invalid_request", "决定关闭状态不合法")
    if decision.status != "PENDING":
        return decision
    return await _mark_decision_terminal(
        db,
        decision,
        status=normalized,
        actor_uid=actor_uid,
        request_id=request_id,
        commit=commit,
    )


async def resolve_business_decision(
    db: AsyncSession,
    *,
    decision_id: str,
    actor_uid: str,
    expected_revision: int,
    request_id: str,
    action: str,
    resolution: Any = None,
    commit: bool = True,
) -> BotDecision:
    """解析业务决定的唯一提交入口；并发时只允许一个结果成功。"""
    repository = BotContinuityRepository(db)
    decision = await repository.get_decision(str(decision_id), lock=True)
    if decision is None:
        raise BotError("bot_decision_not_found", "决定不存在")
    if str(decision.required_actor_uid) != str(actor_uid):
        raise BotError("bot_decision_forbidden", "只有该交互的发起者可以提交决定")
    normalized_action = str(action or "").upper()
    if decision.status != "PENDING":
        if (
            decision.resolution_request_id
            and str(decision.resolution_request_id) == str(request_id)
            and _resolution_matches(
                decision,
                actor_uid=str(actor_uid),
                action=normalized_action,
                resolution=sanitize_generic_payload(resolution),
            )
        ):
            return decision
        raise _decision_status_error(decision)
    try:
        await validate_decision_submission(
            db,
            decision,
            actor_uid=str(actor_uid),
            expected_revision=_expected_revision(expected_revision),
            action=normalized_action,
        )
    except BotError:
        if commit:
            await db.commit()
        raise
    await mark_decision_resolved(
        db,
        decision,
        actor_uid=str(actor_uid),
        request_id=request_id,
        action=normalized_action,
        resolution=resolution,
    )
    if commit:
        await db.commit()
    return decision


async def expire_pending_decisions(
    db: AsyncSession,
    *,
    item_id: str | None = None,
    run_id: str | None = None,
    limit: int = 100,
    terminal_status: str = "EXPIRED",
) -> int:
    """把指定运行下的待处理决定收敛；没有运行归属时不以整个 Thread 代替。"""
    repository = BotContinuityRepository(db)
    normalized_status = str(terminal_status or "").upper()
    if normalized_status not in {"EXPIRED", "CANCELLED"}:
        raise BotError("bot_invalid_request", "决定终态只能是 EXPIRED 或 CANCELLED")
    if run_id:
        decisions = await repository.list_decisions_by_run(str(run_id), limit=limit)
    else:
        decisions = []
    terminal = 0
    for listed in decisions:
        decision = await repository.get_decision(str(listed.id), lock=True)
        if decision is None or decision.status != "PENDING":
            continue
        if normalized_status == "EXPIRED" and decision.expires_at > utc_now_naive():
            continue
        await _mark_decision_terminal(db, decision, status=normalized_status, commit=False)
        terminal += 1
    return terminal


async def build_thread_history(
    db: AsyncSession,
    *,
    thread_id: str,
    limit: int = 6,
) -> list[dict[str, str]]:
    """从 Thread 的 Turn 与各 Run 自己的输出组装有界对话历史。"""
    repository = BotContinuityRepository(db)
    turns = list(reversed(await repository.list_turns_desc(str(thread_id), limit=min(max(1, limit), 20))))
    history: list[dict[str, str]] = []
    for turn in turns:
        brief = await repository.get_brief(str(turn.id))
        if brief is None:
            continue
        try:
            brief_model = TaskBrief.model_validate(brief.payload or {})
        except Exception:
            continue
        history.append({"role": "user", "content": brief_model.intent[:THREAD_HISTORY_TEXT_LIMIT]})
        output = await repository.get_turn_result_text(str(turn.id))
        if output and output.strip():
            history.append({"role": "assistant", "content": output.strip()[:THREAD_HISTORY_TEXT_LIMIT]})
    return history[-limit * 2 :]


async def get_thread_projection(
    db: AsyncSession,
    *,
    thread: BotThread,
    viewer_uid: str | None = None,
) -> dict[str, Any]:
    """完全从 canonical 事实与 AgentRun 重建 Thread 运行/交互投影。"""
    repository = BotContinuityRepository(db)
    turns = list(reversed(await repository.list_turns_desc(str(thread.id), limit=100)))
    turn_items = []
    for turn in turns:
        brief = await repository.get_brief(str(turn.id))
        turn_items.append(
            {
                "sequence": int(turn.sequence),
                "actor_uid": str(turn.actor_uid),
                "channel": str(turn.channel),
                "created_at": format_utc_datetime(turn.created_at),
                "turn_ref": serialize_turn_ref(turn, brief),
            }
        )
    runs = []
    all_run_states = await repository.list_run_links(str(thread.id), limit=500)
    run_status_by_id = {str(link.run_id): state["status"] for link, state in all_run_states}
    resumed_run_ids = {str(state["created_by_run_id"]) for _link, state in all_run_states if state["created_by_run_id"]}
    for link, state in all_run_states:
        interaction = None
        if state["interaction_kind"] == "TOOL_CONFIRMATION" and state["interaction_revision"]:
            interaction_status = "PENDING"
            if str(link.run_id) in resumed_run_ids:
                interaction_status = "RESOLVED"
            elif state["status"] != "interrupted":
                interaction_status = "CANCELLED"
            elif state["interaction_expires_at"] is not None and state["interaction_expires_at"] <= utc_now_naive():
                interaction_status = "EXPIRED"
            interaction = {
                "interaction_ref": InteractionRef(
                    kind="TOOL_CONFIRMATION",
                    owner_type="AGENT_RUN",
                    owner_id=str(link.run_id),
                    revision=int(state["interaction_revision"]),
                ).model_dump(mode="json", by_alias=True),
                "revision": int(state["interaction_revision"]),
                "expires_at": format_utc_datetime(state["interaction_expires_at"]),
                "idempotency_key": str(state["interaction_idempotency_key"] or ""),
                "status": interaction_status,
                "can_act": bool(
                    interaction_status == "PENDING" and viewer_uid and str(viewer_uid) == str(state["uid"] or "")
                ),
            }
        runs.append(
            {
                "run_id": str(link.run_id),
                "thread_id": str(link.thread_id),
                "turn_id": link.turn_id,
                "task_id": link.task_id,
                "trigger_source": str(link.trigger_source),
                "trigger_ref": link.trigger_ref,
                "status": state["status"],
                "request_id": state["request_id"],
                "started_at": format_utc_datetime(state["started_at"]),
                "finished_at": format_utc_datetime(state["finished_at"]),
                "interaction": interaction,
                "created_at": format_utc_datetime(link.created_at),
            }
        )
    activities = [
        {
            "seq": int(row.seq),
            "type": str(row.activity_type),
            "run_id": row.run_id,
            "turn_id": row.turn_id,
            "task_id": row.task_id,
            "refs": [{"kind": str(row.ref_kind), "id": str(row.ref_id)}, *list(row.related_refs or [])],
            "created_at": format_utc_datetime(row.created_at),
        }
        for row in await repository.list_activities(str(thread.id), limit=500)
    ]
    findings = [serialize_finding(row) for row in await repository.list_findings(str(thread.id), limit=500)]
    decisions = [
        serialize_decision(
            row,
            viewer_uid=viewer_uid,
            run_status=run_status_by_id.get(str(row.run_id)) if row.run_id else None,
        )
        for row in await repository.list_decisions_by_thread(str(thread.id), limit=500)
    ]
    tasks = [
        {
            "task_id": str(task.id),
            "title": task.title,
            "status": task.status,
            "source": task.source,
            "created_at": format_utc_datetime(task.created_at),
            "updated_at": format_utc_datetime(task.updated_at),
        }
        for task in await repository.list_thread_tasks(str(thread.id))
    ]
    return {
        "thread": serialize_thread_ref(thread),
        "thread_id": str(thread.id),
        "instance_id": str(thread.instance_id),
        "title": thread.title,
        "status": thread.status,
        "created_at": format_utc_datetime(thread.created_at),
        "updated_at": format_utc_datetime(thread.updated_at),
        "turns": turn_items,
        "runs": runs,
        "activities": activities,
        "findings": findings,
        "decisions": decisions,
        "tasks": tasks,
    }


async def get_thread_projection_for_user(
    db: AsyncSession,
    *,
    thread_id: str,
    user_uid: str,
) -> dict[str, Any]:
    """只向仍有实例可见权的 Thread 所有者返回持续协作投影。"""
    thread = await BotContinuityRepository(db).get_thread(str(thread_id))
    if thread is None or str(thread.owner_uid) != str(user_uid):
        raise BotError("bot_thread_not_found", "Thread 不存在或不可见")
    from yuxi.repositories.bot_repository import BotRepository
    from yuxi.services import bot_service

    instance = await BotRepository(db).get_instance(str(thread.instance_id))
    user = await db.scalar(select(User).where(User.uid == str(user_uid), User.is_deleted == 0))
    if instance is None or user is None or not await bot_service.can_view_instance(db, user=user, instance=instance):
        raise BotError("bot_thread_not_found", "Thread 不存在或不可见")
    return await get_thread_projection(db, thread=thread, viewer_uid=str(user_uid))


async def list_threads(
    db: AsyncSession,
    *,
    instance_id: str,
    owner_uid: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """列出 Thread 的稳定引用，不携带活动正文。"""
    rows = await BotContinuityRepository(db).list_threads(
        instance_id=str(instance_id),
        owner_uid=str(owner_uid),
        limit=limit,
    )
    return [
        {
            "thread": serialize_thread_ref(row),
            "thread_id": str(row.id),
            "title": row.title,
            "status": row.status,
            "created_at": format_utc_datetime(row.created_at),
            "updated_at": format_utc_datetime(row.updated_at),
        }
        for row in rows
    ]


__all__ = [
    "append_user_turn",
    "build_thread_history",
    "build_turn_brief",
    "close_pending_decision",
    "create_business_decision",
    "create_thread",
    "create_thread_for_user",
    "ensure_proposal_decision",
    "ensure_question_decision",
    "ensure_tool_confirmation",
    "expire_pending_decisions",
    "get_or_create_main_thread",
    "get_thread_projection",
    "get_thread_projection_for_user",
    "link_run",
    "list_threads",
    "mark_decision_resolved",
    "record_activity",
    "record_finding",
    "resolve_business_decision",
    "serialize_decision",
    "serialize_finding",
    "serialize_thread_ref",
    "serialize_tool_confirmation_ref",
    "serialize_turn_ref",
    "validate_decision_submission",
]
