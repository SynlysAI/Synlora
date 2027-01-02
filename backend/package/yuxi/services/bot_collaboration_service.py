"""协作提案接受、强制确认与持久执行尝试。

Plane 拥有提案正文、对象版本和业务提交；本模块只保存不可提交的引用与展示
投影，并在接受/执行事务中重新核对绑定，再通过持久 outbox 单次提交。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_collaboration_repository import BotCollaborationRepository
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_collaboration_client
from yuxi.services.bot_capability_runtime import (
    EXECUTION_MODE_AUTO,
    EXECUTION_MODE_PROPOSAL_ONLY,
    validate_capability_input,
)
from yuxi.services.bot_collaboration_contract import (
    CapabilityRef,
    ConfirmationBinding,
    DeliveryRef,
    ProposalRef,
    ResourceRef,
    RunContractRevision,
    collaboration_digest,
)
from yuxi.services.bot_config import OUTBOX_RETRY_SECONDS
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    BotCollaborationProposal,
    BotExecutionAttempt,
    BotInstance,
    BotItem,
    BotOutboxCall,
    BotRunContractRevision,
    User,
)
from yuxi.utils.datetime_utils import format_utc_datetime, utc_now_naive
from yuxi.utils.logging_config import logger

EXECUTE_PROPOSAL_CALL_KIND = "execute_proposal"
PROPOSAL_RESPONSE_SCHEMA = "plane-bot-proposal.v1"
ATTEMPT_LEASE_SECONDS = 120
PROPOSAL_DISPLAY_LIMIT = 32 * 1024
TERMINAL_PROPOSAL_STATUSES = frozenset({"COMMITTED", "CANCELLED", "EXPIRED", "INVALID", "REJECTED", "FAILED"})
TRANSIENT_COLLABORATION_CODES = frozenset(
    {
        "bot_collaboration_delivery_busy",
        "bot_collaboration_delivery_unavailable",
        "bot_collaboration_catalog_unavailable",
        "bot_collaboration_unavailable",
        "plane_unavailable",
        "bot_run_busy",
        "bot_grant_in_flight",
    }
)
_PROPOSAL_RESPONSE_KEYS = frozenset(
    {
        "schema_version",
        "proposal_id",
        "proposal_version",
        "instance_id",
        "capability",
        "action_key",
        "target",
        "delivery",
        "input",
        "input_hash",
        "diff",
        "policy_revision",
        "catalog_revision",
        "required_confirmation_rules",
        "risk",
        "reversible",
        "unattended",
        "scope_relation_modes",
        "expires_at",
        "status",
        "operation_id",
        "result",
        "failure",
        "created_at",
    }
)
_FORBIDDEN_PROJECTION_KEYS = frozenset(
    {
        "token",
        "mcp_token",
        "service_token",
        "access_token",
        "refresh_token",
        "authorization",
        "cookie",
        "set-cookie",
        "headers",
        "provider_url",
        "mcp_url",
        "host_path",
        "host-path",
        "provider-url",
        "mcp-url",
    }
)


def _aware(value: datetime) -> datetime:
    """把数据库中的无时区 UTC 时间还原为带时区时间。"""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _naive_utc(value: datetime) -> datetime:
    """把带时区时间换算成数据库使用的无时区 UTC。"""
    return _aware(value).astimezone(UTC).replace(tzinfo=None)


def _parse_aware(value: Any, *, field: str) -> datetime:
    """解析必须带时区的接口时间。"""
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise BotError("bot_collaboration_proposal_invalid", f"{field} 时间格式不合法") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BotError("bot_collaboration_proposal_invalid", f"{field} 必须包含时区")
    return parsed.astimezone(UTC)


def _require_digest(value: Any, field: str) -> str:
    """验证 64 位十六进制 SHA-256 摘要。"""
    digest = str(value or "")
    if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
        raise BotError("bot_collaboration_proposal_invalid", f"{field} 摘要不合法")
    return digest


def _require_request_id(value: Any) -> str:
    """校验提案创建/接受请求的稳定幂等键。"""
    request_id = str(value or "").strip()
    if not 8 <= len(request_id) <= 128:
        raise BotError("bot_collaboration_invalid_request", "request_id 必须是 8 到 128 个字符")
    return request_id


def _validate_proposal_wire(body: dict[str, Any]) -> tuple[str, int]:
    """严格验证 Plane 提案响应的协议、字段集合和输入摘要绑定。"""
    if not isinstance(body, dict) or set(body) - _PROPOSAL_RESPONSE_KEYS:
        raise BotError("bot_collaboration_proposal_invalid", "提案响应含未知字段")
    if str(body.get("schema_version") or "") != PROPOSAL_RESPONSE_SCHEMA:
        raise BotError("bot_collaboration_proposal_invalid", "提案响应协议版本不匹配")
    input_value = body.get("input")
    if not isinstance(input_value, dict):
        raise BotError("bot_collaboration_proposal_invalid", "提案响应缺少规范化输入")
    input_digest = _require_digest(body.get("input_hash"), "input_hash")
    if collaboration_digest(input_value) != input_digest:
        raise BotError("bot_collaboration_proposal_invalid", "提案输入摘要与规范化输入不一致")
    try:
        proposal_version = int(body.get("proposal_version"))
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_proposal_invalid", "提案版本不合法") from exc
    if proposal_version < 1:
        raise BotError("bot_collaboration_proposal_invalid", "提案版本不合法")
    return input_digest, proposal_version


def _validate_proposal_binding(
    body: dict[str, Any],
    *,
    row: BotCollaborationProposal,
    contract_row: BotRunContractRevision | None = None,
) -> None:
    """把 Plane 返回的提案重新绑定到已冻结的本地安全上下文。"""
    input_digest, proposal_version = _validate_proposal_wire(body)
    capability = body.get("capability") if isinstance(body.get("capability"), dict) else {}
    if (
        str(body.get("proposal_id") or "") != str(row.proposal_id)
        or proposal_version != int(row.proposal_version)
        or str(body.get("instance_id") or "") != str(row.instance_id)
        or str(capability.get("capability_id") or "") != str(row.capability_id)
        or str(capability.get("version") or "") != str(row.capability_version)
        or str(body.get("action_key") or "") != str(row.action_key)
        or body.get("target") != dict(row.target or {})
        or body.get("delivery") != dict(row.delivery or {})
        or input_digest != str(row.input_digest)
        or str(body.get("policy_revision") or "") != str(row.policy_revision)
        or str(body.get("catalog_revision") or "") != str(row.catalog_revision)
    ):
        raise BotError("bot_collaboration_target_changed", "提案内容、对象或策略已经变化")
    raw_rules = body.get("required_confirmation_rules")
    if (
        not isinstance(raw_rules, list)
        or any(not isinstance(rule, str) or not rule for rule in raw_rules)
        or len(raw_rules) != len(set(raw_rules))
        or set(raw_rules) != set(row.required_rules or [])
    ):
        raise BotError("bot_collaboration_target_changed", "提案强制规则已经变化")
    if _parse_aware(body.get("expires_at"), field="expires_at") != _aware(row.expires_at):
        raise BotError("bot_collaboration_target_changed", "提案期限已经变化")
    if not isinstance(body.get("risk"), str) or str(body.get("risk")) != str(row.risk):
        raise BotError("bot_collaboration_target_changed", "提案风险等级已经变化")
    if not isinstance(body.get("reversible"), bool) or body.get("reversible") != bool(row.reversible):
        raise BotError("bot_collaboration_target_changed", "提案可撤销性已经变化")
    if contract_row is not None:
        contract = RunContractRevision.model_validate(contract_row.contract_payload)
        raw_modes = body.get("scope_relation_modes")
        execution = _capability_execution(contract_row, row.capability_id, row.capability_version)
        if (
            not isinstance(raw_modes, list)
            or any(not isinstance(mode, str) for mode in raw_modes)
            or list(raw_modes) != list(contract.task.scope.relation_modes)
            or not isinstance(body.get("unattended"), bool)
            or body.get("unattended") != execution.unattended
        ):
            raise BotError("bot_collaboration_target_changed", "提案范围或无人值守上下文已经变化")


@dataclass(frozen=True)
class _CapabilityExecution:
    """契约对一项能力的执行约束：无人值守上下文、是否自动执行与依据的批准。"""

    unattended: bool
    auto_execute: bool
    approval_id: str | None = None


def _capability_execution(
    contract_row: BotRunContractRevision,
    capability_id: str,
    version: str,
) -> _CapabilityExecution:
    """按契约修订判定一项能力的执行约束；旧修订没有标注时沿用原无人值守上下文且需要人工决定。"""
    for spec in contract_row.capability_descriptors or []:
        if str(spec.get("capability_id") or "") == str(capability_id) and str(spec.get("version") or "") == str(
            version
        ):
            if "execution_mode" not in spec:
                return _CapabilityExecution(unattended=bool(contract_row.unattended), auto_execute=False)
            mode = spec.get("execution_mode")
            if mode not in (EXECUTION_MODE_AUTO, EXECUTION_MODE_PROPOSAL_ONLY):
                raise BotError("bot_collaboration_capability_unavailable", "协作能力执行方式不合法")
            auto_execute = mode == EXECUTION_MODE_AUTO
            return _CapabilityExecution(
                unattended=auto_execute,
                auto_execute=auto_execute,
                approval_id=str(spec.get("unattended_approval_id") or "") or None,
            )
    raise BotError("bot_collaboration_capability_unavailable", "契约缺少该能力的执行方式")


def _sanitize_projection(value: Any, *, depth: int = 0) -> Any:
    """移除凭据/路由键并限制展示投影大小，不复制可提交正文。"""
    if depth > 12:
        return None
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            normalized = str(key).strip().lower().replace("_", "-")
            if normalized in _FORBIDDEN_PROJECTION_KEYS or "token" in normalized or "cookie" in normalized:
                continue
            result[str(key)] = _sanitize_projection(item, depth=depth + 1)
        return result
    if isinstance(value, list):
        return [_sanitize_projection(item, depth=depth + 1) for item in value[:200]]
    if isinstance(value, str):
        return value[:8192]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:1024]


def _bounded_projection(value: Any) -> Any:
    """保证展示投影可序列化且不超过固定大小。"""
    sanitized = _sanitize_projection(value)
    encoded = json.dumps(sanitized if sanitized is not None else {}, ensure_ascii=False, default=str)
    if len(encoded.encode("utf-8")) <= PROPOSAL_DISPLAY_LIMIT:
        return sanitized if sanitized is not None else {}
    summary = sanitized.get("summary") if isinstance(sanitized, dict) else ""
    return {"summary": str(summary or "")[:2000], "truncated": True}


def _proposal_key(row: BotCollaborationProposal) -> dict[str, Any]:
    """构造无凭据的提案状态投影。"""
    return {
        "proposal_id": str(row.proposal_id),
        "proposal_version": int(row.proposal_version),
        "instance_id": str(row.instance_id),
        "item_id": str(row.item_id),
        "run_id": str(row.run_id),
        "capability": {
            "capability_id": row.capability_id,
            "version": row.capability_version,
        },
        "action_key": row.action_key,
        "target": dict(row.target or {}),
        "delivery": dict(row.delivery or {}),
        "input_digest": row.input_digest,
        "policy_revision": row.policy_revision,
        "catalog_revision": row.catalog_revision,
        "required_confirmation_rules": list(row.required_rules or []),
        "confirmation_rule_version": row.rule_version,
        "confirmation_digest": row.confirmation_digest,
        "diff": dict(row.diff or {}),
        "risk": row.risk,
        "reversible": bool(row.reversible),
        "status": row.status,
        "expires_at": format_utc_datetime(row.expires_at),
        "result": row.result,
        "failure": row.failure,
        "created_at": format_utc_datetime(row.created_at),
        "updated_at": format_utc_datetime(row.updated_at),
    }


def serialize_attempt(attempt: BotExecutionAttempt | None) -> dict[str, Any] | None:
    """序列化一次执行尝试；只包含稳定引用与结果。"""
    if attempt is None:
        return None
    return {
        "attempt_id": str(attempt.id),
        "operation_id": attempt.operation_id,
        "operation_fingerprint": attempt.operation_fingerprint,
        "proposal_id": str(attempt.proposal_id),
        "status": attempt.status,
        "attempts": int(attempt.attempts or 0),
        "next_attempt_at": format_utc_datetime(attempt.next_attempt_at),
        "last_error": attempt.last_error,
        "result": attempt.result,
        "created_at": format_utc_datetime(attempt.created_at),
        "updated_at": format_utc_datetime(attempt.updated_at),
    }


def serialize_proposal(
    row: BotCollaborationProposal,
    attempt: BotExecutionAttempt | None = None,
    *,
    viewer_uid: str | None = None,
) -> dict[str, Any]:
    """序列化提案引用、差异、确认与执行结果。"""
    payload = {
        "schema_version": "synlora-bot-collaboration-proposal.v1",
        **_proposal_key(row),
        "attempt": serialize_attempt(attempt),
    }
    if viewer_uid is not None:
        payload["can_accept"] = str(viewer_uid) == str(row.actor_uid)
    return payload


async def _event(
    db: AsyncSession,
    *,
    proposal: BotCollaborationProposal,
    event_type: str,
    payload: dict[str, Any],
    source_key: str | None = None,
) -> None:
    """写入提案相关事项事件，并更新实例活跃时间。"""
    repo = BotRepository(db)
    await repo.append_event(
        item_id=str(proposal.item_id),
        instance_id=str(proposal.instance_id),
        event_type=event_type,
        payload=_bounded_projection(payload),
        source_key=source_key,
    )
    instance = await repo.get_instance(str(proposal.instance_id))
    if instance is not None:
        instance.last_activity_at = utc_now_naive()


def _operation_fingerprint(row: BotCollaborationProposal) -> str:
    """绑定提案版本、目标、交付、输入、执行者与规则版本的稳定指纹。"""
    return collaboration_digest(
        {
            "workspace_id": str(row.workspace_id),
            "proposal_id": str(row.proposal_id),
            "proposal_version": int(row.proposal_version),
            "capability_id": row.capability_id,
            "capability_version": row.capability_version,
            "target": dict(row.target or {}),
            "delivery": dict(row.delivery or {}),
            "input_digest": row.input_digest,
            "policy_revision": row.policy_revision,
            "catalog_revision": row.catalog_revision,
            "rule_version": row.rule_version,
            "actor_uid": row.actor_uid,
        }
    )


def _operation_id(row: BotCollaborationProposal) -> str:
    """为同一提案派生稳定的逻辑操作编号。"""
    fingerprint = _operation_fingerprint(row)
    material = f"{row.workspace_id}:{row.proposal_id}:{fingerprint}".encode()
    return f"botop-{hashlib.sha256(material).hexdigest()[:48]}"


def _build_binding(row: BotCollaborationProposal) -> ConfirmationBinding:
    """从本地引用重建完整确认绑定并校验字段一致性。"""
    try:
        target = ResourceRef.model_validate(row.target)
        delivery = DeliveryRef.model_validate(row.delivery)
    except Exception as exc:
        raise BotError("bot_collaboration_proposal_invalid", "提案目标或交付引用不合法") from exc
    return ConfirmationBinding(
        run_id=str(row.run_id),
        contract_revision=int(row.contract_revision),
        action_key=row.action_key,
        capability=CapabilityRef(capability_id=row.capability_id, version=row.capability_version),
        input_digest=row.input_digest,
        target=target,
        delivery=delivery,
        policy_revision=row.policy_revision,
        rule_version=row.rule_version,
        operation_id=_operation_id(row),
        expires_at=_aware(row.expires_at),
    )


def _proposal_ref(row: BotCollaborationProposal) -> ProposalRef:
    """构造共享契约使用的精确提案引用。"""
    binding = _build_binding(row)
    return ProposalRef(
        proposal_id=str(row.proposal_id),
        version=int(row.proposal_version),
        capability=binding.capability,
        action_key=row.action_key,
        target=binding.target,
        delivery=binding.delivery,
        input_digest=row.input_digest,
        expires_at=_aware(row.expires_at),
    )


def _contract_spec(contract_row: BotRunContractRevision, capability_id: str, version: str) -> dict[str, Any]:
    """取得当前契约里已安装的精确能力描述；不在契约中直接拒绝。"""
    contract = RunContractRevision.model_validate(contract_row.contract_payload)
    if (capability_id, str(version)) not in {(item.capability_id, item.version) for item in contract.capabilities}:
        raise BotError("bot_collaboration_capability_unavailable", "该能力不在本次运行契约中")
    for spec in contract_row.capability_descriptors or []:
        if str(spec.get("capability_id") or "") == capability_id and str(spec.get("version") or "") == str(version):
            return dict(spec)
    raise BotError("bot_collaboration_adapter_missing", "契约缺少能力适配器描述")


async def _require_task_action_allows_capability(db: AsyncSession, capability_id: str, item: BotItem) -> None:
    """拒绝与任务显式动作相冲突的高后果能力，避免只依赖模型提示词。"""
    if capability_id != "plane.report.submit":
        return
    events = await BotRepository(db).list_item_events(str(item.id), limit=1)
    if not events or events[0].type != "item.created":
        raise BotError(
            "bot_collaboration_capability_denied",
            "当前任务缺少显式提交动作，不能创建正式提交提案",
        )
    payload = events[0].payload
    params = payload.get("params") if isinstance(payload, dict) else None
    action = params.get("action") if isinstance(params, dict) else None
    if str(action or "") != "submit":
        raise BotError(
            "bot_collaboration_capability_denied",
            "当前任务缺少显式提交动作，不能创建正式提交提案",
        )


def _validate_proposal_response(
    body: dict[str, Any],
    *,
    instance_id: str,
    contract: RunContractRevision,
    spec: dict[str, Any],
    target: ResourceRef,
    delivery: DeliveryRef,
    unattended: bool,
) -> dict[str, Any]:
    """严格校验 Plane 提案响应，不让未知字段或敏感配置进入通用层。"""
    input_digest, proposal_version = _validate_proposal_wire(body)
    if str(body.get("status") or "") != "PROPOSED":
        raise BotError("bot_collaboration_proposal_not_executable", "新提案状态不是 PROPOSED")
    if str(body.get("instance_id") or "") != str(instance_id):
        raise BotError("bot_collaboration_proposal_invalid", "提案实例与运行不一致")
    try:
        proposal_uuid = str(uuid.UUID(str(body.get("proposal_id"))))
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_proposal_invalid", "提案 ID 不合法") from exc
    capability = body.get("capability") if isinstance(body.get("capability"), dict) else {}
    if str(capability.get("capability_id") or "") != str(spec.get("capability_id")) or str(
        capability.get("version") or ""
    ) != str(spec.get("version")):
        raise BotError("bot_collaboration_proposal_invalid", "提案能力与运行契约不一致")
    if str(body.get("action_key") or "") != str(spec.get("action_key") or ""):
        raise BotError("bot_collaboration_proposal_invalid", "提案动作与能力定义不一致")
    if body.get("target") != target.model_dump():
        raise BotError("bot_collaboration_target_changed", "提案目标与运行契约不一致")
    if body.get("delivery") != delivery.model_dump():
        raise BotError("bot_collaboration_target_changed", "提案交付与运行契约不一致")
    if str(body.get("policy_revision") or "") != contract.policy_revision:
        raise BotError("bot_collaboration_target_changed", "策略修订已变化")
    if str(body.get("catalog_revision") or "") != contract.catalog_revision:
        raise BotError("bot_collaboration_target_changed", "目录修订已变化")
    required_rules = body.get("required_confirmation_rules")
    expected_rules = set(spec.get("required_confirmation_rules") or [])
    if (
        not isinstance(required_rules, list)
        or any(not isinstance(rule, str) or not rule for rule in required_rules)
        or len(required_rules) != len(set(required_rules))
        or set(required_rules) != expected_rules
    ):
        raise BotError("bot_collaboration_rule_missing", "提案强制规则与安装规则不一致")
    if not isinstance(body.get("risk"), str) or body.get("risk") not in {"low", "medium", "high"}:
        raise BotError("bot_collaboration_proposal_invalid", "提案风险等级不合法")
    if not isinstance(body.get("reversible"), bool):
        raise BotError("bot_collaboration_proposal_invalid", "提案可撤销性不合法")
    if body.get("risk") != str(spec.get("risk") or "medium") or body.get("reversible") != bool(
        spec.get("reversible", False)
    ):
        raise BotError("bot_collaboration_proposal_invalid", "提案风险信息与安装能力不一致")
    raw_modes = body.get("scope_relation_modes")
    if (
        not isinstance(raw_modes, list)
        or any(not isinstance(mode, str) for mode in raw_modes)
        or list(raw_modes) != list(contract.task.scope.relation_modes)
        or not isinstance(body.get("unattended"), bool)
        or body.get("unattended") != bool(unattended)
    ):
        raise BotError("bot_collaboration_proposal_invalid", "提案范围或无人值守上下文不合法")
    expires_at = _parse_aware(body.get("expires_at"), field="expires_at")
    if expires_at <= datetime.now(UTC):
        raise BotError("bot_collaboration_proposal_expired", "提案已过期")
    diff = body.get("diff") if isinstance(body.get("diff"), dict) else {}
    if not diff:
        raise BotError("bot_collaboration_proposal_invalid", "提案缺少差异")
    return {
        "proposal_id": proposal_uuid,
        "proposal_version": proposal_version,
        "action_key": str(body.get("action_key") or ""),
        "target": target,
        "delivery": delivery,
        "input_digest": input_digest,
        "policy_revision": str(body.get("policy_revision") or ""),
        "catalog_revision": str(body.get("catalog_revision") or ""),
        "required_rules": list(required_rules),
        "risk": str(body["risk"]),
        "reversible": bool(body["reversible"]),
        "diff": _bounded_projection(diff),
        "expires_at": expires_at,
    }


async def create_proposal_for_run(
    db: AsyncSession,
    *,
    instance: BotInstance,
    item: BotItem,
    user: User,
    run_id: str,
    capability_id: str,
    capability_version: str,
    input_value: Any,
    request_id: str | None = None,
    unattended: bool | None = None,
) -> BotCollaborationProposal:
    """在运行契约约束下请求 Plane 创建不可变提案并保存引用。

    ``unattended`` 是调用方声明的运行上下文，只用于与契约核对；提案的无人值守上下文与是否
    自动执行由契约对该能力的执行方式决定。
    """
    from yuxi.services import bot_run_contract_service

    repository = BotCollaborationRepository(db)
    contract_row = await repository.get_latest_contract_revision(str(run_id))
    if contract_row is None:
        raise BotError("bot_collaboration_invalid_request", "运行尚无协作契约")
    contract = RunContractRevision.model_validate(contract_row.contract_payload)
    if _aware(contract.expires_at) <= datetime.now(UTC):
        raise BotError("bot_collaboration_proposal_expired", "运行契约已过期")
    if (
        getattr(instance, "archived_at", None) is not None
        or str(instance.status or "") != "ACTIVE"
        or str(instance.plane_workspace_id or "") != str(contract_row.workspace_id)
    ):
        raise BotError("bot_collaboration_instance_not_bound", "Bot 绑定或状态已经变化")
    if (
        str(contract_row.run_id) != str(run_id)
        or str(contract_row.instance_id) != str(instance.id)
        or str(contract_row.item_id) != str(item.id)
        or str(item.instance_id) != str(instance.id)
    ):
        raise BotError("bot_collaboration_invalid_request", "运行契约与当前事项不一致")
    contract_unattended = bool(contract_row.unattended)
    if unattended is not None and bool(unattended) != contract_unattended:
        raise BotError("bot_collaboration_target_changed", "无值守上下文与运行契约不一致")
    bot_run_contract_service.validate_contract_runtime_context(
        bot_run_contract_service.runtime_context_from_row(contract_row)
    )
    spec = _contract_spec(contract_row, capability_id, str(capability_version))
    # 契约决定提案上下文：已获无人值守批准的精确命令自动执行，其余只生成提案等待人工决定。
    execution = _capability_execution(contract_row, capability_id, str(capability_version))
    target = contract.task.target
    delivery = contract.task.delivery
    if target is None or delivery is None:
        raise BotError("bot_collaboration_invalid_request", "协作能力需要明确目标和交付")
    if target.kind not in (spec.get("target_kinds") or []):
        raise BotError("bot_collaboration_invalid_request", "目标类型不被该能力支持")
    if delivery.kind not in (spec.get("delivery_kinds") or []):
        raise BotError("bot_collaboration_invalid_request", "交付类型不被该能力支持")
    normalized_input = validate_capability_input(spec.get("input_schema") or {}, input_value)
    await _require_task_action_allows_capability(db, capability_id, item)
    input_digest = collaboration_digest(normalized_input)
    if not request_id:
        material = (
            f"{run_id}:{contract_row.id}:{contract_row.revision}:{contract_row.contract_digest}:"
            f"{capability_id}:{capability_version}:{input_digest}"
        ).encode()
        request_id = f"botprop-{hashlib.sha256(material).hexdigest()[:48]}"
    request_id = _require_request_id(request_id)
    body = await bot_collaboration_client.create_proposal(
        db,
        user=user,
        workspace_id=str(instance.plane_workspace_id),
        payload={
            "request_id": request_id,
            "capability": {"capability_id": capability_id, "version": str(capability_version)},
            "target": target.model_dump(),
            "delivery": delivery.model_dump(),
            "input": normalized_input,
            "instance_id": str(instance.id),
            "unattended": execution.unattended,
            "scope_relation_modes": list(contract.task.scope.relation_modes),
            "declared_capabilities": [
                {"capability_id": capability.capability_id, "version": capability.version}
                for capability in contract.capabilities
            ],
        },
    )
    validated = _validate_proposal_response(
        body,
        instance_id=str(instance.id),
        contract=contract,
        spec=spec,
        target=target,
        delivery=delivery,
        unattended=execution.unattended,
    )
    existing = await repository.get_proposal_by_plane_id(
        str(instance.plane_workspace_id),
        validated["proposal_id"],
    )

    def matches_existing(candidate: BotCollaborationProposal) -> bool:
        return (
            candidate.proposal_version == validated["proposal_version"]
            and candidate.input_digest == validated["input_digest"]
            and candidate.run_id == str(run_id)
            and candidate.instance_id == str(instance.id)
            and candidate.item_id == str(item.id)
            and candidate.contract_revision_id == str(contract_row.id)
            and int(candidate.contract_revision) == int(contract_row.revision)
            and candidate.capability_id == str(capability_id)
            and candidate.capability_version == str(capability_version)
        )

    if existing is not None:
        if matches_existing(existing):
            return existing
        raise BotError("bot_collaboration_request_conflict", "提案请求发生并发冲突")
    rule_version = str(spec.get("confirmation_rule_version") or "synlora.proposal.acceptance.v1")
    row = BotCollaborationProposal(
        id=str(uuid.uuid4()),
        workspace_id=str(instance.plane_workspace_id),
        instance_id=str(instance.id),
        item_id=str(item.id),
        run_id=str(run_id),
        contract_revision_id=str(contract_row.id),
        contract_revision=int(contract_row.revision),
        proposal_id=validated["proposal_id"],
        proposal_version=validated["proposal_version"],
        capability_id=capability_id,
        capability_version=str(capability_version),
        action_key=validated["action_key"],
        target=target.model_dump(),
        delivery=delivery.model_dump(),
        input_digest=validated["input_digest"],
        policy_revision=validated["policy_revision"],
        catalog_revision=validated["catalog_revision"],
        rule_version=rule_version,
        required_rules=list(validated["required_rules"]),
        actor_uid=str(user.uid),
        diff=validated["diff"],
        risk=validated["risk"],
        reversible=validated["reversible"],
        status="PROPOSED",
        confirmation_digest="0" * 64,
        expires_at=_naive_utc(validated["expires_at"]),
    )
    binding = _build_binding(row)
    row.confirmation_digest = binding.binding_digest()
    try:
        async with db.begin_nested():
            await repository.add_proposal(row)
    except IntegrityError as exc:
        existing = await repository.get_proposal_by_plane_id(
            str(instance.plane_workspace_id),
            validated["proposal_id"],
        )
        if existing is not None and matches_existing(existing):
            if row in db:
                db.expunge(row)
            return existing
        raise BotError("bot_collaboration_request_conflict", "提案请求发生并发冲突") from exc
    await _event(
        db,
        proposal=row,
        event_type="item.proposal",
        payload={
            **serialize_proposal(row),
            "unattended": execution.unattended,
            "auto_execute": execution.auto_execute,
            "proposal_ref": _proposal_ref(row).model_dump(mode="json", by_alias=True),
        },
        source_key=f"proposal:{row.proposal_id}:created",
    )
    if execution.auto_execute:
        # 无人值守批准已在契约与 Plane 授权中确认；这里只登记执行尝试，不创建人工决定。
        await _queue_accepted_proposal(
            db,
            row=row,
            contract_row=contract_row,
            request_id=f"auto-accept:{row.proposal_id}",
        )
        await db.commit()
        return row
    from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
    from yuxi.services import bot_continuity_service

    continuity_repository = BotContinuityRepository(db)
    run_link = await continuity_repository.get_run_link(str(run_id))
    if run_link is not None:
        thread = await continuity_repository.get_thread(str(run_link.thread_id))
        if thread is not None:
            await bot_continuity_service.ensure_proposal_decision(
                db,
                instance_id=str(instance.id),
                thread_id=str(thread.id),
                run_id=str(run_id),
                turn_id=str(run_link.turn_id) if run_link.turn_id else None,
                proposal_row_id=str(row.id),
                proposal_id=str(row.proposal_id),
                proposal_version=int(row.proposal_version),
                actor_uid=str(row.actor_uid),
                expires_at=row.expires_at,
            )
    await db.commit()
    return row


async def _proposal_and_attempt(
    db: AsyncSession,
    *,
    proposal_row_id: str,
) -> tuple[BotCollaborationProposal | None, BotExecutionAttempt | None]:
    """按固定 proposal → attempt 顺序锁定提案与执行尝试。"""
    repository = BotCollaborationRepository(db)
    proposal = await repository.get_proposal(proposal_row_id, lock=True)
    if proposal is None:
        return None, None
    attempt = await repository.get_attempt_by_proposal(
        str(proposal.workspace_id),
        str(proposal.proposal_id),
        lock=True,
    )
    return proposal, attempt


def _assert_actor_access(row: BotCollaborationProposal, user: User) -> None:
    """只有绑定执行者可以接受或拒绝提案；确认不转交给其他成员。"""
    if str(user.uid) != str(row.actor_uid):
        raise BotError("bot_collaboration_capability_denied", "只有本次提案的执行者可以处理该确认")


def _expire_local_proposal(row: BotCollaborationProposal) -> None:
    """在内存中把过期提案标记为终态。"""
    row.status = "EXPIRED"
    row.failure = {"code": "bot_collaboration_proposal_expired", "message": "提案已过期"}
    row.updated_at = utc_now_naive()


def _validate_confirmation_payload(
    row: BotCollaborationProposal,
    *,
    proposal_version: int | None,
    confirmation_digest: str | None,
    confirmed_rules: list[str] | None,
) -> None:
    """校验客户端确认绑定与强制规则，不能绕过已安装规则。"""
    if proposal_version is not None and int(proposal_version) != int(row.proposal_version):
        raise BotError("bot_collaboration_target_changed", "提案版本已经变化")
    if confirmation_digest and str(confirmation_digest) != str(row.confirmation_digest):
        raise BotError("bot_collaboration_target_changed", "确认绑定的安全字段已经变化")
    required = list(row.required_rules or [])
    if required:
        supplied = confirmed_rules if isinstance(confirmed_rules, list) else []
        normalized = {str(item) for item in supplied}
        if set(required) - normalized:
            raise BotError(
                "bot_collaboration_confirmation_required",
                "该能力要求确认全部强制规则后才能执行",
                details={"required_rules": required},
            )
    elif confirmed_rules is not None and not isinstance(confirmed_rules, list):
        raise BotError("bot_collaboration_invalid_request", "confirmed_rules 必须是数组")
    try:
        binding = _build_binding(row)
    except Exception as exc:
        raise BotError("bot_collaboration_proposal_invalid", "确认绑定无法重建") from exc
    if binding.binding_digest() != row.confirmation_digest:
        raise BotError("bot_collaboration_proposal_invalid", "确认绑定与提案记录不一致")


async def _plane_proposal_state(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    actor: User,
    contract_row: BotRunContractRevision,
) -> dict[str, Any]:
    """读取 Plane 当前提案，验证对象、输入、策略和规则未变化。"""
    body = await bot_collaboration_client.get_proposal(
        db,
        user=actor,
        workspace_id=str(row.workspace_id),
        proposal_id=str(row.proposal_id),
    )
    _validate_proposal_binding(body, row=row, contract_row=contract_row)
    return body


async def _mark_proposal_invalid(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    code: str,
    message: str,
) -> None:
    """把不可继续的提案收敛为失效终态并追加可审计事件。"""
    row.status = "INVALID"
    row.failure = {"code": code, "message": message}
    row.updated_at = utc_now_naive()
    from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
    from yuxi.services import bot_continuity_service

    decision = await BotContinuityRepository(db).get_decision_by_subject(
        instance_id=str(row.instance_id),
        subject_kind="PROPOSAL",
        subject_id=str(row.id),
        interaction_kind="PROPOSAL",
        lock=True,
    )
    if decision is not None:
        await bot_continuity_service.close_pending_decision(
            db,
            decision,
            status="CANCELLED",
            request_id=f"proposal-invalid:{row.id}",
        )
    await _event(
        db,
        proposal=row,
        event_type="item.proposal.invalidated",
        payload={"proposal_id": row.proposal_id, "reason": code},
    )
    await db.commit()


async def accept_proposal(
    db: AsyncSession,
    *,
    user: User,
    proposal_id: str,
    request_id: str,
    proposal_version: int | None = None,
    confirmation_digest: str | None = None,
    confirmed_rules: list[str] | None = None,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """接受精确提案并登记唯一持久执行尝试；不调用模型。"""
    request_id = _require_request_id(request_id)
    repository = BotCollaborationRepository(db)
    located = await repository.get_proposal_by_plane_id_global(proposal_id)
    if located is None:
        raise BotError("bot_collaboration_proposal_not_found", "提案不存在")
    row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(located.id))
    if row is None:
        raise BotError("bot_collaboration_proposal_not_found", "提案不存在")
    _assert_actor_access(row, user)
    if expected_revision is not None:
        try:
            expected_revision = int(expected_revision)
        except (TypeError, ValueError) as exc:
            raise BotError("bot_collaboration_invalid_request", "交互修订不合法") from exc
    if proposal_version is None or not confirmation_digest:
        raise BotError(
            "bot_collaboration_confirmation_required",
            "接受提案必须携带提案版本与确认绑定摘要",
        )
    try:
        parsed_proposal_version = int(proposal_version)
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_invalid_request", "提案版本不合法") from exc
    if row.status in {"ACCEPTED", "EXECUTING", "COMMITTED"}:
        if parsed_proposal_version != int(row.proposal_version):
            raise BotError("bot_collaboration_target_changed", "提案版本已经变化")
        if str(confirmation_digest) != str(row.confirmation_digest):
            raise BotError("bot_collaboration_target_changed", "确认绑定的安全字段已经变化")
        if attempt is not None:
            return {"proposal": serialize_proposal(row, attempt), "attempt": serialize_attempt(attempt)}
        if row.status == "COMMITTED":
            return {"proposal": serialize_proposal(row), "attempt": None}
    if row.status in TERMINAL_PROPOSAL_STATUSES:
        raise BotError("bot_collaboration_proposal_not_executable", "提案已失效或已处理")
    from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
    from yuxi.services import bot_continuity_service

    decision = await BotContinuityRepository(db).get_decision_by_subject(
        instance_id=str(row.instance_id),
        subject_kind="PROPOSAL",
        subject_id=str(row.id),
        interaction_kind="PROPOSAL",
        lock=True,
    )
    if decision is not None:
        if decision.status == "EXPIRED":
            _expire_local_proposal(row)
            await _event(
                db,
                proposal=row,
                event_type="item.proposal.expired",
                payload={"proposal_id": row.proposal_id},
            )
            await db.commit()
            raise BotError("bot_collaboration_proposal_expired", "提案已过期")
        if decision.status != "PENDING":
            raise BotError("bot_collaboration_proposal_not_executable", "提案决定已处理或已失效")
        decision_payload = decision.payload if isinstance(decision.payload, dict) else {}
        if str(decision_payload.get("proposal_id") or "") != str(row.proposal_id) or int(
            decision_payload.get("proposal_version") or 0
        ) != int(row.proposal_version):
            await _mark_proposal_invalid(
                db,
                row=row,
                code="bot_collaboration_target_changed",
                message="提案版本与业务决定不一致",
            )
            raise BotError("bot_collaboration_target_changed", "提案版本已经变化")
        if expected_revision is not None and expected_revision != int(decision.revision):
            raise BotError("bot_collaboration_target_changed", "交互修订已经变化")
        try:
            await bot_continuity_service.validate_decision_submission(
                db,
                decision,
                actor_uid=str(user.uid),
                expected_revision=int(decision.revision),
                action="ACCEPT",
            )
        except BotError as exc:
            if exc.code == "bot_decision_expired":
                _expire_local_proposal(row)
                await _event(
                    db,
                    proposal=row,
                    event_type="item.proposal.expired",
                    payload={"proposal_id": row.proposal_id},
                )
                await db.commit()
                raise BotError("bot_collaboration_proposal_expired", "提案已过期") from exc
            if exc.code == "bot_decision_revision_conflict":
                raise BotError("bot_collaboration_target_changed", "交互修订已经变化") from exc
            if exc.code == "bot_decision_not_executable":
                row.status = "CANCELLED"
                row.failure = {"code": "bot_collaboration_proposal_not_executable", "message": "关联运行已关闭"}
                await _event(
                    db,
                    proposal=row,
                    event_type="item.proposal.cancelled",
                    payload={"proposal_id": row.proposal_id},
                )
                await db.commit()
                raise BotError("bot_collaboration_proposal_not_executable", "关联运行已关闭") from exc
            raise
    instance = await BotRepository(db).get_instance(str(row.instance_id))
    if instance is None or instance.archived_at is not None:
        await _mark_proposal_invalid(
            db,
            row=row,
            code="bot_instance_archived",
            message="提案所属 Bot 已不可用",
        )
        raise BotError("bot_instance_archived", "提案所属 Bot 已不可用")
    if str(instance.status or "") != "ACTIVE" or str(instance.plane_workspace_id or "") != str(row.workspace_id):
        await _mark_proposal_invalid(
            db,
            row=row,
            code="bot_collaboration_instance_not_bound",
            message="Bot 当前绑定或状态已经变化",
        )
        raise BotError("bot_collaboration_instance_not_bound", "Bot 当前绑定或状态已经变化")
    item = await BotRepository(db).get_item(str(row.item_id))
    if item is not None and item.closed_reason in {"cancelled", "dismissed", "expired"}:
        row.status = "CANCELLED"
        row.failure = {"code": "bot_collaboration_proposal_not_executable", "message": "关联事项已取消"}
        if decision is not None:
            await bot_continuity_service.close_pending_decision(
                db,
                decision,
                status="CANCELLED",
                request_id=f"proposal-cancel:{row.id}",
            )
        await _event(db, proposal=row, event_type="item.proposal.cancelled", payload={"proposal_id": row.proposal_id})
        await db.commit()
        raise BotError("bot_collaboration_proposal_not_executable", "关联事项已取消")
    if _aware(row.expires_at) <= datetime.now(UTC):
        _expire_local_proposal(row)
        if decision is not None:
            await bot_continuity_service.close_pending_decision(
                db,
                decision,
                status="EXPIRED",
                request_id=f"proposal-expire:{row.id}",
            )
        await _event(db, proposal=row, event_type="item.proposal.expired", payload={"proposal_id": row.proposal_id})
        await db.commit()
        raise BotError("bot_collaboration_proposal_expired", "提案已过期")
    _validate_confirmation_payload(
        row,
        proposal_version=parsed_proposal_version,
        confirmation_digest=confirmation_digest,
        confirmed_rules=confirmed_rules,
    )
    latest_contract = await repository.get_latest_contract_revision(str(row.run_id))
    if (
        latest_contract is None
        or int(latest_contract.revision) != int(row.contract_revision)
        or str(latest_contract.instance_id) != str(row.instance_id)
        or str(latest_contract.workspace_id) != str(row.workspace_id)
    ):
        await _mark_proposal_invalid(
            db,
            row=row,
            code="bot_collaboration_target_changed",
            message="运行契约已产生新修订",
        )
        raise BotError("bot_collaboration_target_changed", "运行契约已经变化，请重新预览")
    contract_model = RunContractRevision.model_validate(latest_contract.contract_payload)
    contract_expiry = min(
        _aware(contract_model.expires_at),
        _aware(latest_contract.expires_at),
    )
    if contract_expiry <= datetime.now(UTC):
        _expire_local_proposal(row)
        if decision is not None:
            await bot_continuity_service.close_pending_decision(
                db,
                decision,
                status="EXPIRED",
                request_id=f"proposal-contract-expire:{row.id}",
            )
        await _event(db, proposal=row, event_type="item.proposal.expired", payload={"proposal_id": row.proposal_id})
        await db.commit()
        raise BotError("bot_collaboration_proposal_expired", "运行契约已过期")
    from yuxi.services import bot_run_contract_service

    try:
        bot_run_contract_service.validate_contract_runtime_context(
            bot_run_contract_service.runtime_context_from_row(latest_contract)
        )
    except BotError as exc:
        await _mark_proposal_invalid(db, row=row, code=exc.code, message=exc.message)
        raise
    try:
        plane_state = await _plane_proposal_state(
            db,
            row=row,
            actor=user,
            contract_row=latest_contract,
        )
    except BotError as exc:
        if exc.code in {"bot_collaboration_target_changed", "bot_collaboration_proposal_invalid"}:
            await _mark_proposal_invalid(db, row=row, code=exc.code, message=exc.message)
        raise
    plane_status = str(plane_state.get("status") or "")
    if plane_status == "COMMITTED":
        result = _bounded_projection(plane_state.get("result") or {})
        if decision is not None and decision.status == "PENDING":
            await bot_continuity_service.mark_decision_resolved(
                db,
                decision,
                actor_uid=str(user.uid),
                request_id=request_id,
                action="ACCEPT",
                resolution={"proposal_id": row.proposal_id, "proposal_version": row.proposal_version},
            )
        row.status = "COMMITTED"
        row.result = result
        row.failure = None
        row.updated_at = utc_now_naive()
        committed_attempt = _new_attempt(row, request_id=request_id, status="COMMITTED", result=result)
        await repository.add_attempt(committed_attempt)
        await _event(
            db,
            proposal=row,
            event_type="item.proposal.executed",
            payload=serialize_proposal(row, committed_attempt),
        )
        await db.commit()
        return {"proposal": serialize_proposal(row, committed_attempt), "attempt": serialize_attempt(committed_attempt)}
    if plane_status in {"EXPIRED", "CANCELLED", "REJECTED"}:
        if decision is not None:
            await bot_continuity_service.close_pending_decision(
                db,
                decision,
                status="EXPIRED" if plane_status == "EXPIRED" else "CANCELLED",
                request_id=request_id,
            )
        row.status = plane_status
        row.failure = {"code": f"bot_collaboration_{plane_status.lower()}", "message": "提案当前不可执行"}
        await db.commit()
        raise BotError("bot_collaboration_proposal_not_executable", "提案当前不可执行")
    if plane_status != "PROPOSED":
        raise BotError("bot_collaboration_proposal_not_executable", "提案当前状态不可执行")
    if attempt is not None:
        return {"proposal": serialize_proposal(row, attempt), "attempt": serialize_attempt(attempt)}
    if decision is not None and decision.status == "PENDING" and decision.expires_at <= utc_now_naive():
        await bot_continuity_service.close_pending_decision(
            db,
            decision,
            status="EXPIRED",
            actor_uid=str(user.uid),
            request_id=request_id,
        )
        _expire_local_proposal(row)
        await _event(
            db,
            proposal=row,
            event_type="item.proposal.expired",
            payload={"proposal_id": row.proposal_id},
        )
        await db.commit()
        raise BotError("bot_collaboration_proposal_expired", "提案已过期")
    if decision is not None:
        await bot_continuity_service.mark_decision_resolved(
            db,
            decision,
            actor_uid=str(user.uid),
            request_id=request_id,
            action="ACCEPT",
            resolution={"proposal_id": row.proposal_id, "proposal_version": row.proposal_version},
        )
    attempt = await _queue_accepted_proposal(db, row=row, contract_row=latest_contract, request_id=request_id)
    await db.commit()
    return {"proposal": serialize_proposal(row, attempt), "attempt": serialize_attempt(attempt)}


def _new_attempt(
    row: BotCollaborationProposal,
    *,
    request_id: str,
    status: str = "QUEUED",
    result: dict[str, Any] | None = None,
) -> BotExecutionAttempt:
    """构造稳定操作指纹的一次持久执行尝试。"""
    now = utc_now_naive()
    return BotExecutionAttempt(
        id=str(uuid.uuid4()),
        workspace_id=str(row.workspace_id),
        instance_id=str(row.instance_id),
        item_id=str(row.item_id),
        run_id=str(row.run_id),
        proposal_row_id=str(row.id),
        proposal_id=str(row.proposal_id),
        operation_id=_operation_id(row),
        operation_fingerprint=_operation_fingerprint(row),
        accept_request_id=request_id,
        status=status,
        attempts=0,
        lease_owner=None,
        lease_expires_at=None,
        next_attempt_at=now,
        last_error="",
        result=result,
        created_at=now,
        updated_at=now,
    )


async def _queue_accepted_proposal(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    contract_row: BotRunContractRevision,
    request_id: str,
) -> BotExecutionAttempt:
    """登记唯一执行尝试并排入持久队列；人工接受与无人值守自动执行共用同一入口。"""
    attempt = _new_attempt(row, request_id=request_id, status="QUEUED")
    await BotCollaborationRepository(db).add_attempt(attempt)
    row.status = "ACCEPTED"
    row.updated_at = utc_now_naive()
    call_id = f"execute_proposal:{row.id}"
    if await db.scalar(select(BotOutboxCall.id).where(BotOutboxCall.id == call_id)) is None:
        db.add(
            BotOutboxCall(
                id=call_id,
                kind=EXECUTE_PROPOSAL_CALL_KIND,
                payload={"attempt_id": str(attempt.id), "proposal_row_id": str(row.id)},
                attempts=0,
                next_attempt_at=utc_now_naive(),
                last_error="",
            )
        )
        await db.flush()
    execution = _capability_execution(contract_row, row.capability_id, row.capability_version)
    payload = {
        **serialize_proposal(row, attempt),
        "unattended": execution.unattended,
        "auto_execute": execution.auto_execute,
    }
    if execution.approval_id:
        payload["unattended_approval_id"] = execution.approval_id
    await _event(
        db,
        proposal=row,
        event_type="item.proposal.accepted",
        payload=payload,
        source_key=f"proposal:{row.proposal_id}:accepted:{request_id}",
    )
    return attempt


async def reject_proposal(
    db: AsyncSession,
    *,
    user: User,
    proposal_id: str,
    request_id: str,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """拒绝提案并取消尚未完成的执行尝试，阻止后续恢复。"""
    _require_request_id(request_id)
    repository = BotCollaborationRepository(db)
    located = await repository.get_proposal_by_plane_id_global(proposal_id)
    if located is None:
        raise BotError("bot_collaboration_proposal_not_found", "提案不存在")
    _assert_actor_access(located, user)
    if located.status in TERMINAL_PROPOSAL_STATUSES:
        if located.status == "REJECTED":
            attempt = await repository.get_attempt_by_proposal(str(located.workspace_id), str(located.proposal_id))
            return serialize_proposal(located, attempt, viewer_uid=str(user.uid))
        raise BotError("bot_collaboration_proposal_not_executable", "提案已是终态，不能撤销")
    await BotRepository(db).delete_call(f"execute_proposal:{located.id}")
    row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(located.id))
    if row is None:
        raise BotError("bot_collaboration_proposal_not_found", "提案不存在")
    _assert_actor_access(row, user)
    if expected_revision is not None:
        try:
            expected_revision = int(expected_revision)
        except (TypeError, ValueError) as exc:
            raise BotError("bot_collaboration_invalid_request", "交互修订不合法") from exc
    if row.status == "REJECTED":
        return serialize_proposal(row, attempt, viewer_uid=str(user.uid))
    if row.status in TERMINAL_PROPOSAL_STATUSES or (attempt is not None and attempt.status in {"COMMITTED", "FAILED"}):
        raise BotError("bot_collaboration_proposal_not_executable", "提案已是终态，不能撤销")
    from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
    from yuxi.services import bot_continuity_service

    decision = await BotContinuityRepository(db).get_decision_by_subject(
        instance_id=str(row.instance_id),
        subject_kind="PROPOSAL",
        subject_id=str(row.id),
        interaction_kind="PROPOSAL",
        lock=True,
    )
    if decision is not None:
        if decision.status != "PENDING":
            raise BotError("bot_collaboration_proposal_not_executable", "提案决定已处理或已失效")
        if expected_revision is not None and expected_revision != int(decision.revision):
            raise BotError("bot_collaboration_target_changed", "交互修订已经变化")
        now = utc_now_naive()
        if decision.expires_at <= now:
            await bot_continuity_service.close_pending_decision(
                db,
                decision,
                status="EXPIRED",
                actor_uid=str(user.uid),
                request_id=request_id,
            )
            await db.commit()
            raise BotError("bot_collaboration_proposal_expired", "提案已过期")
        await bot_continuity_service.mark_decision_resolved(
            db,
            decision,
            actor_uid=str(user.uid),
            request_id=request_id,
            action="REJECT",
            resolution={"proposal_id": row.proposal_id, "proposal_version": row.proposal_version},
        )
    row.status = "REJECTED"
    row.failure = {"code": "proposal_rejected", "message": "用户拒绝了该提案"}
    row.updated_at = utc_now_naive()
    if attempt is not None:
        attempt.status = "CANCELLED"
        attempt.lease_owner = None
        attempt.lease_expires_at = None
        attempt.updated_at = utc_now_naive()
    await _event(
        db,
        proposal=row,
        event_type="item.proposal.rejected",
        payload={"proposal_id": row.proposal_id, "request_id": request_id},
        source_key=f"proposal:{row.proposal_id}:rejected:{request_id}",
    )
    await db.commit()
    return serialize_proposal(row, attempt, viewer_uid=str(user.uid))


async def cancel_pending_proposals(
    db: AsyncSession,
    *,
    run_id: str | None = None,
    item_id: str | None = None,
) -> int:
    """取消尚未提交的提案与执行尝试，并删除对应持久队列调用。"""
    if run_id is None and item_id is None:
        return 0
    repository = BotCollaborationRepository(db)
    rows = await repository.list_proposals(run_id=run_id, item_id=item_id)
    cancelled = 0
    from yuxi.repositories.bot_continuity_repository import BotContinuityRepository
    from yuxi.services import bot_continuity_service

    continuity_repository = BotContinuityRepository(db)
    for located in rows:
        # 与 worker 保持 outbox call → proposal → attempt 的固定锁序。
        await BotRepository(db).delete_call(f"execute_proposal:{located.id}")
        row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(located.id))
        if row is None or row.status in TERMINAL_PROPOSAL_STATUSES:
            continue
        if attempt is not None and attempt.status in {"COMMITTED", "CANCELLED", "FAILED"}:
            continue
        row.status = "CANCELLED"
        row.failure = {"code": "bot_collaboration_proposal_not_executable", "message": "关联运行或事项已取消"}
        row.updated_at = utc_now_naive()
        decision = await continuity_repository.get_decision_by_subject(
            instance_id=str(row.instance_id),
            subject_kind="PROPOSAL",
            subject_id=str(row.id),
            interaction_kind="PROPOSAL",
            lock=True,
        )
        if decision is not None:
            await bot_continuity_service.close_pending_decision(
                db,
                decision,
                status="CANCELLED",
                request_id=f"proposal-cancel:{run_id or item_id}:{row.id}",
            )
        if attempt is not None:
            attempt.status = "CANCELLED"
            attempt.lease_owner = None
            attempt.lease_expires_at = None
            attempt.updated_at = utc_now_naive()
        await _event(
            db,
            proposal=row,
            event_type="item.proposal.cancelled",
            payload={
                "proposal_id": row.proposal_id,
                "reason": "run_or_item_cancelled",
            },
            source_key=f"proposal:{row.proposal_id}:cancelled:{run_id or item_id}",
        )
        cancelled += 1
    return cancelled


async def execute_proposal_call(db: AsyncSession, call: BotOutboxCall) -> None:
    """执行一次已接受提案；瞬时冲突重排，权限/版本/撤销直接终止。"""
    payload = call.payload if isinstance(call.payload, dict) else {}
    attempt_id = str(payload.get("attempt_id") or "")
    proposal_row_id = str(payload.get("proposal_row_id") or "")
    repository = BotCollaborationRepository(db)
    located = await repository.get_proposal(proposal_row_id) if proposal_row_id else None
    if located is None:
        attempt = await repository.get_attempt(attempt_id) if attempt_id else None
        if attempt is None:
            return
        located = await repository.get_proposal(str(attempt.proposal_row_id))
    if located is None:
        return
    row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(located.id))
    if row is None:
        return
    if attempt is None:
        attempt = await repository.get_attempt(attempt_id) if attempt_id else None
    if attempt is None:
        return
    if str(attempt.proposal_row_id) != str(row.id):
        return
    now = utc_now_naive()
    if attempt.status in {"COMMITTED", "CANCELLED", "FAILED"} or row.status in TERMINAL_PROPOSAL_STATUSES:
        return
    if attempt.status == "RUNNING" and attempt.lease_expires_at and attempt.lease_expires_at > now:
        raise BotError("bot_run_busy", "该提案正在由其他 worker 执行")
    item = await BotRepository(db).get_item(str(row.item_id))
    if item is not None and item.closed_reason in {"cancelled", "dismissed", "expired"}:
        await _mark_attempt_cancelled(db, row=row, attempt=attempt)
        return
    instance = await BotRepository(db).get_instance(str(row.instance_id))
    if (
        instance is None
        or instance.archived_at is not None
        or str(instance.status or "") != "ACTIVE"
        or str(instance.plane_workspace_id or "") != str(row.workspace_id)
    ):
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="INVALID",
            code="bot_collaboration_instance_not_bound",
            message="Bot 当前绑定或状态已经变化",
        )
        return
    if _aware(row.expires_at) <= datetime.now(UTC):
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="EXPIRED",
            code="bot_collaboration_proposal_expired",
            message="提案已过期",
        )
        return
    try:
        binding = _build_binding(row)
    except Exception:
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="INVALID",
            code="bot_collaboration_proposal_invalid",
            message="确认绑定不合法",
        )
        return
    if binding.binding_digest() != row.confirmation_digest:
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="INVALID",
            code="bot_collaboration_proposal_invalid",
            message="确认绑定已经变化",
        )
        return
    latest_contract = await repository.get_latest_contract_revision(str(row.run_id))
    if (
        latest_contract is None
        or int(latest_contract.revision) != int(row.contract_revision)
        or str(latest_contract.instance_id) != str(row.instance_id)
        or str(latest_contract.workspace_id) != str(row.workspace_id)
    ):
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="INVALID",
            code="bot_collaboration_target_changed",
            message="运行契约已经产生新修订",
        )
        return
    contract_model = RunContractRevision.model_validate(latest_contract.contract_payload)
    contract_expiry = min(
        _aware(contract_model.expires_at),
        _aware(latest_contract.expires_at),
    )
    if contract_expiry <= datetime.now(UTC):
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="EXPIRED",
            code="bot_collaboration_proposal_expired",
            message="运行契约已过期",
        )
        return
    from yuxi.services import bot_run_contract_service

    try:
        bot_run_contract_service.validate_contract_runtime_context(
            bot_run_contract_service.runtime_context_from_row(latest_contract)
        )
    except BotError as exc:
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="INVALID",
            code=exc.code,
            message=exc.message,
        )
        return
    actor = await db.scalar(select(User).where(User.uid == str(row.actor_uid), User.is_deleted == 0))
    if actor is None:
        await _mark_attempt_terminal(
            db,
            row=row,
            attempt=attempt,
            status="FAILED",
            code="bot_collaboration_capability_denied",
            message="提案执行者已不可用",
        )
        return
    lease_owner = f"proposal:{attempt.id}:{uuid.uuid4().hex[:12]}"
    attempt.status = "RUNNING"
    attempt.attempts = int(attempt.attempts or 0) + 1
    attempt.lease_owner = lease_owner
    attempt.lease_expires_at = _naive_utc(datetime.now(UTC) + timedelta(seconds=ATTEMPT_LEASE_SECONDS))
    attempt.updated_at = now
    row.status = "EXECUTING"
    row.updated_at = now
    # 保持 outbox call → proposal → attempt 行锁直到 HTTP 执行收敛；
    # 取消会等待此锁，避免 RUNNING 提交后、外部执行前的取消竞态。
    await db.flush()
    try:
        result = await bot_collaboration_client.execute_proposal(
            db,
            user=actor,
            workspace_id=str(row.workspace_id),
            proposal_id=str(row.proposal_id),
        )
        if str(result.get("status") or "") != "COMMITTED":
            raise BotError("bot_collaboration_proposal_not_executable", "Plane 没有提交该提案")
        _validate_proposal_binding(result, row=row, contract_row=latest_contract)
        safe_result = _bounded_projection(result.get("result") or {})
        row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(row.id))
        if row is None or attempt is None:
            return
        if attempt.status != "RUNNING" or attempt.lease_owner != lease_owner:
            await db.commit()
            return
        row.status = "COMMITTED"
        row.result = safe_result
        row.failure = None
        row.updated_at = utc_now_naive()
        attempt.status = "COMMITTED"
        attempt.result = safe_result
        attempt.last_error = ""
        attempt.lease_owner = None
        attempt.lease_expires_at = None
        attempt.updated_at = utc_now_naive()
        await _event(
            db,
            proposal=row,
            event_type="item.proposal.executed",
            payload=serialize_proposal(row, attempt),
            source_key=f"proposal:{row.proposal_id}:executed",
        )
        await db.commit()
    except BotError as exc:
        row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(row.id))
        if row is None or attempt is None:
            return
        if attempt.status in {"CANCELLED", "COMMITTED", "FAILED"} or row.status in TERMINAL_PROPOSAL_STATUSES:
            await db.commit()
            return
        if attempt.lease_owner != lease_owner:
            await db.commit()
            return
        if exc.code in TRANSIENT_COLLABORATION_CODES:
            attempt.status = "QUEUED"
            attempt.last_error = exc.code[:128]
            attempt.lease_owner = None
            attempt.lease_expires_at = None
            attempt.next_attempt_at = utc_now_naive() + timedelta(seconds=OUTBOX_RETRY_SECONDS)
            attempt.updated_at = utc_now_naive()
            row.status = "ACCEPTED"
            row.updated_at = utc_now_naive()
            await db.commit()
            raise
        await _finish_terminal_error(db, row=row, attempt=attempt, error=exc)
    except Exception:
        row, attempt = await _proposal_and_attempt(db, proposal_row_id=str(row.id))
        if row is None or attempt is None:
            return
        if attempt.status in {"CANCELLED", "COMMITTED", "FAILED"} or row.status in TERMINAL_PROPOSAL_STATUSES:
            await db.commit()
            return
        if attempt.lease_owner == lease_owner:
            attempt.status = "QUEUED"
            attempt.last_error = "proposal_execution_failed"
            attempt.lease_owner = None
            attempt.lease_expires_at = None
            attempt.next_attempt_at = utc_now_naive() + timedelta(seconds=OUTBOX_RETRY_SECONDS)
            attempt.updated_at = utc_now_naive()
            row.status = "ACCEPTED"
            row.updated_at = utc_now_naive()
        await db.commit()
        logger.warning("proposal execution retry scheduled: attempt=%s", attempt_id)
        raise


async def _mark_attempt_cancelled(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    attempt: BotExecutionAttempt,
) -> None:
    """把执行尝试收敛为取消。"""
    now = utc_now_naive()
    row.status = "CANCELLED"
    row.failure = {"code": "bot_collaboration_proposal_not_executable", "message": "关联事项已取消"}
    row.updated_at = now
    attempt.status = "CANCELLED"
    attempt.lease_owner = None
    attempt.lease_expires_at = None
    attempt.updated_at = now
    await BotRepository(db).delete_call(f"execute_proposal:{row.id}")
    await db.commit()


async def _mark_attempt_terminal(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    attempt: BotExecutionAttempt,
    status: str,
    code: str,
    message: str,
) -> None:
    """把执行尝试与提案收敛到稳定终态并记录事件。"""
    now = utc_now_naive()
    row.status = status
    row.failure = {"code": code, "message": message}
    row.updated_at = now
    attempt.status = "FAILED"
    attempt.last_error = code[:128]
    attempt.lease_owner = None
    attempt.lease_expires_at = None
    attempt.updated_at = now
    await _event(
        db,
        proposal=row,
        event_type="item.proposal.failed",
        payload=serialize_proposal(row, attempt),
        source_key=f"proposal:{row.proposal_id}:failed:{code}",
    )
    await db.commit()


async def _finish_terminal_error(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    attempt: BotExecutionAttempt,
    error: BotError,
) -> None:
    """把不可重试的业务拒绝记录为终态，不再占用持久队列。"""
    if error.code == "bot_collaboration_proposal_expired":
        status = "EXPIRED"
    elif error.code in {
        "bot_collaboration_target_changed",
        "bot_collaboration_proposal_invalid",
        "bot_collaboration_adapter_missing",
        "bot_collaboration_rule_missing",
        "bot_collaboration_instance_not_bound",
        "bot_instance_archived",
    }:
        status = "INVALID"
    else:
        status = "FAILED"
    await _mark_attempt_terminal(
        db,
        row=row,
        attempt=attempt,
        status=status,
        code=error.code,
        message=error.message,
    )


async def fail_execution_attempt(db: AsyncSession, *, call: BotOutboxCall, failure: Exception | None = None) -> None:
    """重试耗尽时把尝试与提案收敛为失败，避免悬挂。"""
    payload = call.payload if isinstance(call.payload, dict) else {}
    proposal_row_id = str(payload.get("proposal_row_id") or "")
    if not proposal_row_id:
        return
    located = await BotCollaborationRepository(db).get_proposal(proposal_row_id)
    if located is None:
        return
    row, attempt = await _proposal_and_attempt(db, proposal_row_id=proposal_row_id)
    if row is None or attempt is None:
        return
    if row.status in TERMINAL_PROPOSAL_STATUSES or attempt.status in {
        "COMMITTED",
        "CANCELLED",
        "FAILED",
    }:
        return
    code = str(getattr(failure, "code", "") or "bot_execution_attempt_failed")
    message = str(getattr(failure, "message", "") or "执行尝试重试耗尽")
    await _mark_attempt_terminal(
        db,
        row=row,
        attempt=attempt,
        status="FAILED",
        code=code,
        message=message,
    )


async def recover_pending_executions(
    db: AsyncSession,
    *,
    run_id: str | None = None,
    limit: int = 100,
) -> int:
    """为到期未完成的执行尝试补齐持久重试调用。"""
    repository = BotCollaborationRepository(db)
    attempts = await repository.list_due_attempts(
        now=utc_now_naive(),
        run_id=run_id,
        limit=limit,
    )
    queued = 0
    for attempt in attempts:
        if attempt.status == "RUNNING" and attempt.lease_expires_at and attempt.lease_expires_at > utc_now_naive():
            continue
        await BotRepository(db).enqueue_call(
            call_id=f"execute_proposal:{attempt.proposal_row_id}",
            kind=EXECUTE_PROPOSAL_CALL_KIND,
            payload={
                "attempt_id": str(attempt.id),
                "proposal_row_id": str(attempt.proposal_row_id),
            },
            next_attempt_at=utc_now_naive(),
        )
        queued += 1
    return queued


async def get_proposal_for_user(
    db: AsyncSession,
    *,
    user: User,
    proposal_id: str,
) -> dict[str, Any]:
    """读取提案状态、差异、确认绑定与执行结果。"""
    repository = BotCollaborationRepository(db)
    row = await repository.get_proposal_by_plane_id_global(str(proposal_id))
    if row is None:
        raise BotError("bot_collaboration_proposal_not_found", "提案不存在")
    instance = await BotRepository(db).get_instance(str(row.instance_id))
    if instance is None or (str(user.uid) != str(row.actor_uid) and str(user.uid) != str(instance.owner_uid)):
        raise BotError("bot_collaboration_proposal_not_found", "提案不存在")
    attempt = await repository.get_attempt_by_proposal(str(row.workspace_id), str(row.proposal_id))
    return serialize_proposal(row, attempt, viewer_uid=str(user.uid))


async def list_item_proposals(
    db: AsyncSession,
    *,
    user: User,
    item_id: str,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """列出事项或运行的提案引用与执行状态。"""
    repository = BotCollaborationRepository(db)
    rows = await repository.list_proposals(run_id=run_id, item_id=item_id)
    visible: list[dict[str, Any]] = []
    for row in rows:
        attempt = await repository.get_attempt_by_proposal(str(row.workspace_id), str(row.proposal_id))
        if str(user.uid) == str(row.actor_uid) or await _is_instance_owner(db, row=row, user=user):
            visible.append(serialize_proposal(row, attempt, viewer_uid=str(user.uid)))
    return visible


async def list_instance_proposals(
    db: AsyncSession,
    *,
    user: User,
    instance_id: str,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """列出实例内当前用户可处理的提案与执行状态。"""
    from yuxi.services import bot_service

    instance = await bot_service.get_instance(db, user=user, instance_id=instance_id)
    rows = await BotCollaborationRepository(db).list_proposals_by_instance(
        str(instance.id),
        limit=limit,
    )
    visible: list[dict[str, Any]] = []
    for row in rows:
        if str(user.uid) not in {str(row.actor_uid), str(instance.owner_uid)}:
            continue
        attempt = await BotCollaborationRepository(db).get_attempt_by_proposal(
            str(row.workspace_id),
            str(row.proposal_id),
        )
        visible.append(serialize_proposal(row, attempt, viewer_uid=str(user.uid)))
    return visible


async def _is_instance_owner(
    db: AsyncSession,
    *,
    row: BotCollaborationProposal,
    user: User,
) -> bool:
    """判断用户是否为提案所属实例启用者。"""
    instance = await BotRepository(db).get_instance(str(row.instance_id))
    return bool(instance and str(instance.owner_uid) == str(user.uid))


async def list_run_proposals(
    db: AsyncSession,
    *,
    run_id: str,
    viewer_uid: str | None = None,
) -> list[dict[str, Any]]:
    """列出运行关联的全部提案与执行尝试。"""
    repository = BotCollaborationRepository(db)
    rows = await repository.list_proposals(run_id=str(run_id))
    instances: dict[str, Any] = {}
    result: list[dict[str, Any]] = []
    for row in rows:
        if viewer_uid is not None and str(viewer_uid) != str(row.actor_uid):
            instance = instances.get(str(row.instance_id))
            if instance is None:
                instance = await BotRepository(db).get_instance(str(row.instance_id))
                instances[str(row.instance_id)] = instance
            if instance is None or str(instance.owner_uid) != str(viewer_uid):
                continue
        result.append(
            serialize_proposal(
                row,
                await repository.get_attempt_by_proposal(str(row.workspace_id), str(row.proposal_id)),
                viewer_uid=viewer_uid,
            )
        )
    return result


__all__ = [
    "EXECUTE_PROPOSAL_CALL_KIND",
    "TRANSIENT_COLLABORATION_CODES",
    "accept_proposal",
    "cancel_pending_proposals",
    "create_proposal_for_run",
    "execute_proposal_call",
    "fail_execution_attempt",
    "get_proposal_for_user",
    "list_instance_proposals",
    "list_item_proposals",
    "list_run_proposals",
    "recover_pending_executions",
    "reject_proposal",
    "serialize_attempt",
    "serialize_proposal",
]
