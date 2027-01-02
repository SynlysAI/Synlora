"""协作 Bot 的追加式运行契约：目录协商、授权、持久化与查询。"""

from __future__ import annotations

import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from yuxi.repositories.bot_collaboration_repository import BotCollaborationRepository
from yuxi.services import bot_collaboration_client
from yuxi.services.bot_capability_runtime import (
    CAPABILITY_ADAPTERS,
    CONFIRMATION_RULE_BINDINGS,
    EXECUTION_MODE_AUTO,
    EXECUTION_MODE_PROPOSAL_ONLY,
    CapabilityCatalog,
    CatalogNegotiation,
    InstalledCapability,
    installed_rules_payload,
    negotiate_declared_capabilities,
    negotiate_effective_capabilities,
    parse_catalog,
    tool_surface,
)
from yuxi.services.bot_collaboration_contract import (
    COLLABORATION_CONTRACT_SCHEMA,
    CONTRACT_PROTOCOL_VERSION,
    CapabilityRef,
    DeliveryRef,
    ResourceRef,
    RunContractRevision,
    ScopeResolution,
    TaskBrief,
)
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    BotInstance,
    BotRunContractRevision,
    User,
)
from yuxi.utils.datetime_utils import format_utc_datetime

DEFAULT_RUN_CONTRACT_TTL_SECONDS = 3600
MAX_DECLARED_CAPABILITIES = 100
CURRENT_THREAD_ARTIFACT_OBJECT_ID = "current"


@dataclass(frozen=True)
class PreparedCollaborationContract:
    """运行创建前完成的目录协商与授权结果。"""

    contract: RunContractRevision
    negotiation: CatalogNegotiation
    installed: tuple[InstalledCapability, ...]
    workspace_id: str
    unattended: bool = False
    auto_capabilities: frozenset[tuple[str, str]] = frozenset()
    approval_references: dict[tuple[str, str], str] = field(default_factory=dict)


def _parse_aware_datetime(value: Any, *, fallback: datetime | None = None) -> datetime:
    """把接口期限解析为带时区时间；缺失时使用调用方提供的 UTC 默认值。"""
    if value in (None, ""):
        if fallback is None:
            raise BotError("bot_collaboration_invalid_request", "缺少契约期限")
        return fallback
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise BotError("bot_collaboration_invalid_request", "契约期限格式不合法") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise BotError("bot_collaboration_invalid_request", "契约期限必须包含时区")
    return parsed.astimezone(UTC)


def normalize_declared_capabilities(value: Any) -> list[dict[str, str]]:
    """校验运行声明的精确能力版本；不接受缺版本或重复项。"""
    if not isinstance(value, list) or len(value) > MAX_DECLARED_CAPABILITIES:
        raise BotError("bot_collaboration_invalid_request", "declared_capabilities 必须是有限数组")
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in value:
        if not isinstance(item, dict):
            raise BotError("bot_collaboration_invalid_request", "能力声明必须是对象")
        if set(item) - {"capability_id", "version"}:
            raise BotError("bot_collaboration_invalid_request", "能力声明含未知字段")
        capability_id = str(item.get("capability_id") or "").strip()
        version = str(item.get("version") or "").strip()
        if not capability_id or not version or len(capability_id) > 128 or len(version) > 32:
            raise BotError("bot_collaboration_invalid_request", "能力声明缺少精确版本")
        key = (capability_id, version)
        if key in seen:
            raise BotError("bot_collaboration_invalid_request", "能力声明不能重复")
        seen.add(key)
        result.append({"capability_id": capability_id, "version": version})
    return result


def normalize_collaboration_request(value: Any) -> dict[str, Any]:
    """在创建事项前按白名单规范化协作请求，拒绝未知字段与敏感扩展。"""
    if not isinstance(value, dict):
        raise BotError("bot_collaboration_invalid_request", "collaboration 必须是对象")
    allowed = {"intent", "scope", "target", "delivery", "declared_capabilities", "unattended"}
    if set(value) - allowed:
        raise BotError("bot_collaboration_invalid_request", "collaboration 含未知字段")
    intent = value.get("intent")
    if intent is not None:
        if not isinstance(intent, str) or not intent.strip() or len(intent) > 4000:
            raise BotError("bot_collaboration_invalid_request", "任务简报不能为空且不超过 4000 字")
        intent = intent.strip()
    raw_scope = value.get("scope") or {}
    if not isinstance(raw_scope, dict) or set(raw_scope) - {"relation_modes", "object_ids", "limit"}:
        raise BotError("bot_collaboration_invalid_request", "scope 请求不合法")
    scope: dict[str, Any] = {}
    if "relation_modes" in raw_scope:
        modes = raw_scope["relation_modes"]
        if (
            not isinstance(modes, list)
            or not modes
            or any(
                not isinstance(item, str) or item not in {"responsible", "mentor", "member", "viewer"} for item in modes
            )
        ):
            raise BotError("bot_collaboration_invalid_request", "relation_modes 不合法")
        scope["relation_modes"] = list(dict.fromkeys(modes))
    if "object_ids" in raw_scope:
        object_ids = raw_scope["object_ids"]
        if not isinstance(object_ids, list) or any(not isinstance(item, str) for item in object_ids):
            raise BotError("bot_collaboration_invalid_request", "object_ids 不合法")
        scope["object_ids"] = list(dict.fromkeys(object_ids))
    if "limit" in raw_scope:
        limit = raw_scope["limit"]
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise BotError("bot_collaboration_invalid_request", "scope.limit 不合法")
        scope["limit"] = limit
    target = _resource_ref(value.get("target"), "target")
    delivery = _delivery_ref(value.get("delivery"))
    raw_unattended = value.get("unattended", False)
    if not isinstance(raw_unattended, bool):
        raise BotError("bot_collaboration_invalid_request", "unattended 必须是布尔值")
    normalized: dict[str, Any] = {
        "scope": scope,
        "target": target.model_dump() if target else None,
        "delivery": delivery.model_dump() if delivery else None,
        "declared_capabilities": normalize_declared_capabilities(value.get("declared_capabilities") or []),
        "unattended": raw_unattended,
    }
    if intent is not None:
        normalized["intent"] = intent
    return normalized


def bind_current_thread_artifact(
    value: dict[str, Any],
    thread_id: str,
    *,
    only_placeholder: bool = True,
) -> dict[str, Any]:
    """把表单中的当前对话产物占位符绑定为 Owner 的真实 Thread 引用。"""
    if not isinstance(value, dict):
        return value
    delivery = value.get("delivery")
    if not (
        isinstance(delivery, dict)
        and delivery.get("provider") == "synlora"
        and delivery.get("kind") == "THREAD_ARTIFACT"
        and (not only_placeholder or delivery.get("object_id") == CURRENT_THREAD_ARTIFACT_OBJECT_ID)
    ):
        return value
    bound = deepcopy(value)
    bound["delivery"] = {
        "provider": "synlora",
        "kind": "THREAD_ARTIFACT",
        "object_id": str(thread_id),
        "version": "1",
    }
    return bound


def collaboration_requires_plane_contract(value: dict[str, Any] | None) -> bool:
    """只有原生对话产物且没有 Plane 范围、目标或能力时，不需要 Plane 运行契约。"""
    if not isinstance(value, dict):
        return False
    delivery = value.get("delivery")
    native_thread_delivery = (
        isinstance(delivery, dict)
        and delivery.get("provider") == "synlora"
        and delivery.get("kind") == "THREAD_ARTIFACT"
    )
    if not native_thread_delivery:
        return True
    scope = value.get("scope") if isinstance(value.get("scope"), dict) else {}
    return bool(
        value.get("target")
        or value.get("declared_capabilities")
        or scope.get("relation_modes")
        or scope.get("object_ids")
        or scope.get("objects")
    )


def _resource_ref(value: Any, field: str) -> ResourceRef | None:
    """解析显式目标引用；不猜对象或版本。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise BotError("bot_collaboration_invalid_request", f"{field} 必须是对象")
    if set(value) - {"provider", "kind", "object_id", "version"}:
        raise BotError("bot_collaboration_invalid_request", f"{field} 含未知字段")
    try:
        return ResourceRef.model_validate(value)
    except Exception as exc:
        raise BotError("bot_collaboration_invalid_request", f"{field} 不合法") from exc


def _delivery_ref(value: Any) -> DeliveryRef | None:
    """解析显式交付位置；不猜路径或领域对象。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise BotError("bot_collaboration_invalid_request", "delivery 必须是对象")
    if set(value) - {"provider", "kind", "object_id", "version"}:
        raise BotError("bot_collaboration_invalid_request", "delivery 含未知字段")
    try:
        return DeliveryRef.model_validate(value)
    except Exception as exc:
        raise BotError("bot_collaboration_invalid_request", "delivery 不合法") from exc


def _scope_from_plane(payload: dict[str, Any]) -> ScopeResolution:
    """把 Plane 范围响应投影成共享契约，丢弃显示名称与原因等非安全字段。"""
    objects = []
    for item in payload.get("objects") or []:
        if not isinstance(item, dict):
            raise BotError("bot_collaboration_invalid_request", "范围对象不合法")
        objects.append(
            {
                "provider": str(item.get("provider") or ""),
                "kind": str(item.get("kind") or ""),
                "object_id": str(item.get("object_id") or ""),
                "version": str(item.get("version") or ""),
            }
        )
    try:
        return ScopeResolution.model_validate(
            {
                "provider": str(payload.get("provider") or "plane"),
                "relation_modes": tuple(payload.get("relation_modes") or ()),
                "objects": tuple(objects),
                "truncated": bool(payload.get("truncated", False)),
                "next_cursor": payload.get("next_cursor"),
            }
        )
    except Exception as exc:
        raise BotError("bot_collaboration_invalid_request", "Plane 范围响应不合法") from exc


def _contract_expiry(authorize: dict[str, Any]) -> datetime:
    """为运行契约固定有效期，避免把无期限授权持久化。"""
    fallback = datetime.now(UTC) + timedelta(seconds=DEFAULT_RUN_CONTRACT_TTL_SECONDS)
    return _parse_aware_datetime(authorize.get("expires_at"), fallback=fallback)


async def prepare_collaboration_contract(
    db: AsyncSession,
    *,
    instance: BotInstance,
    user: User,
    run_id: str,
    intent: str,
    collaboration: dict[str, Any],
) -> PreparedCollaborationContract:
    """读取目录、解析范围并授权，形成运行的首个不可变契约修订。"""
    if not instance.plane_workspace_id:
        raise BotError("bot_plane_binding_required", "协作运行需要先接入 Plane 工作区")
    normalized = normalize_collaboration_request(collaboration)
    intent_text = str(normalized.get("intent") or intent or "").strip()
    if not intent_text or len(intent_text) > 4000:
        raise BotError("bot_collaboration_invalid_request", "任务简报不能为空且不超过 4000 字")
    scope_request = normalized["scope"]
    target = _resource_ref(normalized["target"], "target")
    delivery = _delivery_ref(normalized["delivery"])
    declared = normalized["declared_capabilities"]
    unattended = normalized["unattended"]
    workspace_id = str(instance.plane_workspace_id)
    catalog_response = await bot_collaboration_client.fetch_catalog(
        db,
        user=user,
        workspace_id=workspace_id,
    )
    catalog = parse_catalog(catalog_response)
    negotiation = negotiate_declared_capabilities(catalog, declared)
    if negotiation.fatal:
        raise _negotiation_error(negotiation)
    scope_response = await bot_collaboration_client.resolve_scope(
        db,
        user=user,
        workspace_id=workspace_id,
        payload=scope_request,
    )
    scope = _scope_from_plane(scope_response)
    if target is not None:
        target_state = await bot_collaboration_client.resolve_target(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={"kind": target.kind, "object_id": target.object_id},
        )
        if target_state.get("status") != "resolved" or target_state.get("target") != target.model_dump():
            raise BotError("bot_collaboration_target_changed", "目标当前版本或权限已经变化")
    if target is not None and delivery is not None and delivery.kind == "DOMAIN_OBJECT":
        delivery_state = await bot_collaboration_client.resolve_delivery(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "kind": "DOMAIN_OBJECT",
                "object_kind": target.kind,
                "object_id": delivery.object_id,
            },
        )
        if delivery_state.get("status") != "resolved" or delivery_state.get("delivery") != delivery.model_dump():
            raise BotError("bot_collaboration_target_changed", "交付当前位置或权限已经变化")
    # 契约先按有人值守规则确认哪些能力可以创建提案；无人值守自动执行资格在下面单独授权。
    authorization = await bot_collaboration_client.authorize_capabilities(
        db,
        user=user,
        workspace_id=workspace_id,
        payload={
            "instance_id": str(instance.id),
            "target": target.model_dump() if target else None,
            "delivery": delivery.model_dump() if delivery else None,
            "declared_capabilities": declared,
            "unattended": False,
            "scope_relation_modes": list(scope.relation_modes),
        },
    )
    authorization_ref, policy_revision, effective, denied_by_key = _validated_authorization(
        authorization,
        catalog=catalog,
        declared=declared,
    )
    for item in declared:
        key = (str(item["capability_id"]), str(item["version"]))
        if key in denied_by_key:
            raise _authorization_denial_error(
                capability_id=key[0],
                version=key[1],
                reason=denied_by_key[key],
            )
        if key not in effective:
            raise BotError(
                "bot_collaboration_capability_denied",
                f"授权响应遗漏了已声明能力：{key[0]}@{key[1]}",
                details={"capability_id": key[0], "version": key[1], "reason": "not_authorized"},
            )
    effective_negotiation = negotiate_effective_capabilities(catalog, list(effective.values()))
    if effective_negotiation.fatal:
        raise _negotiation_error(effective_negotiation)
    installed = tuple(sorted(effective_negotiation.accepted.values(), key=lambda item: item.key))
    expires_at = _contract_expiry(authorization)
    auto_capabilities: frozenset[tuple[str, str]] = frozenset()
    approval_references: dict[tuple[str, str], str] = {}
    if unattended:
        unattended_authorization = await bot_collaboration_client.authorize_capabilities(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "instance_id": str(instance.id),
                "target": target.model_dump() if target else None,
                "delivery": delivery.model_dump() if delivery else None,
                "declared_capabilities": declared,
                "unattended": True,
                "scope_relation_modes": list(scope.relation_modes),
            },
        )
        _unattended_ref, unattended_policy_revision, unattended_effective, _unattended_denied = (
            _validated_authorization(
                unattended_authorization,
                catalog=catalog,
                declared=declared,
            )
        )
        if unattended_policy_revision != policy_revision:
            raise BotError("bot_collaboration_target_changed", "无人值守授权期间策略修订发生变化，请重试")
        # 只有实时批准命中、且不带强制确认规则的能力可以在无人值守下自动执行。
        references = {key: _approval_reference(item) for key, item in unattended_effective.items()}
        auto_capabilities = frozenset(
            key
            for key, reference in references.items()
            if reference is not None and not effective_negotiation.accepted[key].installed_rules
        )
        approval_references = {key: str(references[key]) for key in auto_capabilities}
        expires_at = min(expires_at, _contract_expiry(unattended_authorization))
    contract = RunContractRevision(
        schema=COLLABORATION_CONTRACT_SCHEMA,
        protocol_version=CONTRACT_PROTOCOL_VERSION,
        run_id=str(run_id),
        revision=1,
        catalog_revision=catalog.catalog_revision,
        task=TaskBrief(intent=intent_text, scope=scope, target=target, delivery=delivery),
        capabilities=tuple(
            CapabilityRef(capability_id=item.descriptor.capability_id, version=item.descriptor.version)
            for item in installed
        ),
        authorization_ref=authorization_ref,
        policy_revision=policy_revision,
        expires_at=expires_at,
    )
    return PreparedCollaborationContract(
        contract=contract,
        negotiation=effective_negotiation,
        installed=installed,
        workspace_id=workspace_id,
        unattended=unattended,
        auto_capabilities=auto_capabilities,
        approval_references=approval_references,
    )


def _validated_authorization(
    body: dict[str, Any],
    *,
    catalog: CapabilityCatalog,
    declared: list[dict[str, str]],
) -> tuple[str, str, dict[tuple[str, str], dict[str, Any]], dict[tuple[str, str], str]]:
    """校验一次 Plane 授权响应，返回授权引用、策略修订、有效能力与逐项拒绝原因。"""
    if str(body.get("catalog_revision") or "") != catalog.catalog_revision:
        raise BotError("bot_collaboration_catalog_unavailable", "目录在授权期间发生变化，请重试", status_code=409)
    authorization_ref = str(body.get("authorization_ref") or "").strip()
    policy_revision = str(body.get("policy_revision") or "").strip()
    if not authorization_ref or len(authorization_ref) > 128 or not policy_revision or len(policy_revision) > 128:
        raise BotError("bot_collaboration_capability_unavailable", "授权响应缺少契约引用")
    raw_effective = body.get("effective_capabilities")
    raw_denied = body.get("denied")
    if not isinstance(raw_effective, list):
        raise BotError("bot_collaboration_capability_unavailable", "有效能力响应不完整")
    if not isinstance(raw_denied, list):
        raise BotError("bot_collaboration_capability_unavailable", "能力拒绝响应不完整")
    declared_keys = {(str(item["capability_id"]), str(item["version"])) for item in declared}
    denied: dict[tuple[str, str], str] = {}
    for item in raw_denied:
        if not isinstance(item, dict):
            raise BotError("bot_collaboration_capability_denied", "授权拒绝响应不合法")
        capability_id = str(item.get("capability_id") or "").strip()
        version = str(item.get("version") or "").strip()
        reason = str(item.get("reason") or "").strip()
        key = (capability_id, version)
        if not capability_id or not version or key not in declared_keys or key in denied:
            raise BotError("bot_collaboration_capability_denied", "授权拒绝响应与能力声明不一致")
        if not reason or len(reason) > 64:
            raise BotError("bot_collaboration_capability_denied", "授权拒绝原因不合法")
        denied[key] = reason
    effective: dict[tuple[str, str], dict[str, Any]] = {}
    for item in raw_effective:
        if not isinstance(item, dict):
            raise BotError("bot_collaboration_capability_denied", "有效能力响应不合法")
        capability_id = str(item.get("capability_id") or "").strip()
        version = str(item.get("version") or "").strip()
        key = (capability_id, version)
        if not capability_id or not version or len(capability_id) > 128 or len(version) > 32:
            raise BotError("bot_collaboration_capability_denied", "有效能力响应不合法")
        if key not in declared_keys or key in denied or key in effective:
            raise BotError("bot_collaboration_capability_denied", "授权响应扩大了声明能力")
        effective[key] = item
    return authorization_ref, policy_revision, effective, denied


def _approval_reference(item: dict[str, Any]) -> str | None:
    """读取无人值守授权返回的批准引用；存在但不合法时失败关闭。"""
    value = item.get("approval_id")
    if value in (None, ""):
        return None
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise BotError("bot_collaboration_capability_denied", "无人值守批准引用不合法") from exc


def _is_uuid_text(value: Any) -> bool:
    """判断值是否为 UUID 文本；用于复核契约里的批准引用。"""
    try:
        UUID(str(value))
    except (TypeError, ValueError):
        return False
    return True


def contract_capability_descriptors(prepared: PreparedCollaborationContract) -> list[dict[str, Any]]:
    """生成契约修订持久化的能力描述，并标注执行方式与自动执行依据的批准。"""
    surface = tool_surface(prepared.installed, auto_execute=prepared.auto_capabilities)
    for spec in surface:
        key = (str(spec["capability_id"]), str(spec["version"]))
        spec["unattended_approval_id"] = prepared.approval_references.get(key)
    return surface


def _execution_annotations(descriptors: list[dict[str, Any]]) -> dict[tuple[str, str], tuple[str, str | None]]:
    """按能力归一执行方式与批准引用，用于判断契约修订是否真的没有变化。"""
    return {
        (str(spec.get("capability_id") or ""), str(spec.get("version") or "")): (
            str(spec.get("execution_mode") or EXECUTION_MODE_PROPOSAL_ONLY),
            str(spec.get("unattended_approval_id") or "") or None,
        )
        for spec in descriptors
    }


def _negotiation_error(negotiation: CatalogNegotiation) -> BotError:
    """把目录协商拒绝归为稳定失败关闭错误。"""
    first = negotiation.rejected[0] if negotiation.rejected else {}
    reason = str(first.get("reason") or "capability_unavailable")
    code = {
        "protocol_unsupported": "bot_collaboration_protocol_unsupported",
        "adapter_missing": "bot_collaboration_adapter_missing",
        "rule_missing": "bot_collaboration_rule_missing",
    }.get(reason, "bot_collaboration_capability_unavailable")
    return BotError(
        code,
        f"协作能力未通过安装检查：{reason}",
        details={
            "capability_id": str(first.get("capability_id") or ""),
            "version": str(first.get("version") or ""),
            "reason": reason,
        },
    )


def _authorization_denial_error(*, capability_id: str, version: str, reason: str) -> BotError:
    """把 Plane 授权拒绝映射为稳定的失败关闭错误。"""
    code = {
        "target_changed": "bot_collaboration_target_changed",
        "domain_state_conflict": "bot_collaboration_target_changed",
        "capability_unavailable": "bot_collaboration_capability_unavailable",
        "target_required": "bot_collaboration_invalid_request",
        "delivery_required": "bot_collaboration_invalid_request",
        "target_not_allowed": "bot_collaboration_invalid_request",
        "delivery_not_allowed": "bot_collaboration_invalid_request",
        "mandatory_confirmation": "bot_collaboration_confirmation_required",
        "delivery_unavailable": "bot_collaboration_delivery_unavailable",
        "delivery_busy": "bot_collaboration_delivery_busy",
    }.get(reason, "bot_collaboration_capability_denied")
    return BotError(
        code,
        f"能力 {capability_id}@{version} 未通过实时授权：{reason or 'denied'}",
        details={
            "capability_id": capability_id,
            "version": version,
            "reason": reason,
        },
    )


async def persist_prepared_contract(
    db: AsyncSession,
    *,
    prepared: PreparedCollaborationContract,
    instance: BotInstance,
    item_id: str,
) -> BotRunContractRevision:
    """把首个契约修订写入追加式账本；旧修订永不更新。"""
    contract = prepared.contract
    row = BotRunContractRevision(
        id=str(uuid.uuid4()),
        run_id=contract.run_id,
        item_id=str(item_id),
        instance_id=str(instance.id),
        workspace_id=prepared.workspace_id,
        revision=contract.revision,
        catalog_revision=contract.catalog_revision,
        policy_revision=contract.policy_revision,
        authorization_ref=contract.authorization_ref,
        contract_digest=contract.digest(),
        contract_payload=contract.model_dump(mode="json", by_alias=True),
        unattended=prepared.unattended,
        capability_versions=[
            {"capability_id": item.descriptor.capability_id, "version": item.descriptor.version}
            for item in prepared.installed
        ],
        capability_descriptors=contract_capability_descriptors(prepared),
        installed_rules=installed_rules_payload(prepared.negotiation),
        expires_at=contract.expires_at.astimezone(UTC).replace(tzinfo=None),
    )
    return await BotCollaborationRepository(db).add_contract_revision(row)


async def append_contract_revision(
    db: AsyncSession,
    *,
    latest: BotRunContractRevision,
    prepared: PreparedCollaborationContract,
    instance: BotInstance,
    item_id: str,
) -> BotRunContractRevision:
    """追加新的契约修订；输入语义不变时返回现有修订，绝不覆盖历史。"""
    repository = BotCollaborationRepository(db)
    latest_model = RunContractRevision.model_validate(latest.contract_payload)
    new_model = prepared.contract.model_copy(
        update={
            "run_id": str(latest.run_id),
            "revision": latest.revision + 1,
        }
    )
    comparison = new_model.model_copy(update={"revision": latest_model.revision})
    if new_model.expires_at >= latest_model.expires_at:
        comparison = comparison.model_copy(update={"expires_at": latest_model.expires_at})
    if comparison.digest() == latest_model.digest() and _execution_annotations(
        list(latest.capability_descriptors or [])
    ) == _execution_annotations(contract_capability_descriptors(prepared)):
        return latest
    row = BotRunContractRevision(
        id=str(uuid.uuid4()),
        run_id=str(latest.run_id),
        item_id=str(item_id),
        instance_id=str(instance.id),
        workspace_id=prepared.workspace_id,
        revision=new_model.revision,
        catalog_revision=new_model.catalog_revision,
        policy_revision=new_model.policy_revision,
        authorization_ref=new_model.authorization_ref,
        contract_digest=new_model.digest(),
        contract_payload=new_model.model_dump(mode="json", by_alias=True),
        unattended=prepared.unattended,
        capability_versions=[
            {"capability_id": item.descriptor.capability_id, "version": item.descriptor.version}
            for item in prepared.installed
        ],
        capability_descriptors=contract_capability_descriptors(prepared),
        installed_rules=installed_rules_payload(prepared.negotiation),
        expires_at=new_model.expires_at.astimezone(UTC).replace(tzinfo=None),
    )
    return await repository.add_contract_revision(row)


async def revise_collaboration_contract(
    db: AsyncSession,
    *,
    instance: BotInstance,
    user: User,
    run_id: str,
    collaboration: dict[str, Any],
) -> BotRunContractRevision:
    """按新的任务简报/目标/交付重新授权并追加修理，保留旧修订。"""
    repository = BotCollaborationRepository(db)
    for _ in range(3):
        latest = await repository.get_latest_contract_revision(str(run_id), lock=True)
        if latest is None:
            raise BotError("bot_collaboration_invalid_request", "运行尚无契约，不能追加修订")
        latest_model = RunContractRevision.model_validate(latest.contract_payload)
        prepared = await prepare_collaboration_contract(
            db,
            instance=instance,
            user=user,
            run_id=str(run_id),
            intent=str(collaboration.get("intent") or latest_model.task.intent),
            collaboration=collaboration,
        )
        try:
            async with db.begin_nested():
                return await append_contract_revision(
                    db,
                    latest=latest,
                    prepared=prepared,
                    instance=instance,
                    item_id=str(latest.item_id),
                )
        except IntegrityError:
            continue
    raise BotError("bot_collaboration_request_conflict", "运行契约修订发生并发冲突，请重试")


def serialize_contract_row(row: BotRunContractRevision) -> dict[str, Any]:
    """序列化安全契约视图，不返回任何 Provider 凭据或路由。"""
    payload = RunContractRevision.model_validate(row.contract_payload)
    return {
        "run_id": str(row.run_id),
        "revision": int(row.revision),
        "catalog_revision": payload.catalog_revision,
        "policy_revision": payload.policy_revision,
        "authorization_ref": payload.authorization_ref,
        "unattended": bool(row.unattended),
        "contract_digest": row.contract_digest,
        "task": payload.canonical_payload()["task"],
        "capabilities": [
            {"capability_id": item["capability_id"], "version": item["version"]}
            for item in payload.canonical_payload()["capabilities"]
        ],
        "installed_rules": list(row.installed_rules or []),
        "capability_versions": list(row.capability_versions or []),
        "expires_at": format_utc_datetime(row.expires_at),
        "created_at": format_utc_datetime(row.created_at),
    }


async def get_run_contract(db: AsyncSession, *, run_id: str) -> dict[str, Any]:
    """读取运行的最新契约与全部修订摘要。"""
    repository = BotCollaborationRepository(db)
    revisions = await repository.list_contract_revisions(str(run_id))
    if not revisions:
        raise BotError("bot_collaboration_invalid_request", "运行尚无协作契约", status_code=404)
    latest = revisions[0]
    return {
        "run_id": str(run_id),
        "latest": serialize_contract_row(latest),
        "revisions": [serialize_contract_row(row) for row in revisions],
    }


def runtime_context_from_row(row: BotRunContractRevision) -> dict[str, Any]:
    """把持久化修订投影为 worker 与执行入口共用的安全上下文。"""
    payload = RunContractRevision.model_validate(row.contract_payload)
    capabilities = payload.canonical_payload()["capabilities"]
    return {
        "run_id": str(row.run_id),
        "item_id": str(row.item_id),
        "instance_id": str(row.instance_id),
        "workspace_id": str(row.workspace_id),
        "revision": int(row.revision),
        "catalog_revision": payload.catalog_revision,
        "policy_revision": payload.policy_revision,
        "authorization_ref": payload.authorization_ref,
        "unattended": bool(row.unattended),
        "task": payload.canonical_payload()["task"],
        "capabilities": [{"capability_id": item["capability_id"], "version": item["version"]} for item in capabilities],
        "capability_descriptors": list(row.capability_descriptors or []),
        "installed_rules": list(row.installed_rules or []),
        "expires_at": format_utc_datetime(row.expires_at),
    }


async def load_contract_runtime_context(db: AsyncSession, *, run_id: str) -> dict[str, Any] | None:
    """加载 worker 构图所需的精确能力与规则，不包含任何凭据。"""
    row = await BotCollaborationRepository(db).get_latest_contract_revision(str(run_id))
    if row is None:
        return None
    return runtime_context_from_row(row)


def validate_contract_runtime_context(context: dict[str, Any]) -> None:
    """在执行前复核期限、能力覆盖、适配器与强制规则仍由当前代码安装。"""
    expires_at = _parse_aware_datetime(context.get("expires_at"))
    if expires_at <= datetime.now(UTC):
        raise BotError("bot_collaboration_proposal_expired", "协作运行契约已过期")
    raw_capabilities = context.get("capabilities")
    if not isinstance(raw_capabilities, list):
        raise BotError("bot_collaboration_adapter_missing", "协作契约缺少能力列表")
    declared: set[tuple[str, str]] = set()
    for item in raw_capabilities:
        if not isinstance(item, dict):
            raise BotError("bot_collaboration_adapter_missing", "协作契约能力引用不合法")
        key = (str(item.get("capability_id") or ""), str(item.get("version") or ""))
        if not all(key) or key in declared:
            raise BotError("bot_collaboration_adapter_missing", "协作契约能力引用不合法")
        declared.add(key)
    descriptors: dict[tuple[str, str], dict[str, Any]] = {}
    for spec in context.get("capability_descriptors") or []:
        if not isinstance(spec, dict):
            raise BotError("bot_collaboration_adapter_missing", "协作契约能力描述不合法")
        capability_id = str(spec.get("capability_id") or "")
        version = str(spec.get("version") or "")
        key = (capability_id, version)
        if not capability_id or not version or key in descriptors:
            raise BotError("bot_collaboration_adapter_missing", "协作契约能力描述不合法")
        descriptors[key] = spec
    if set(descriptors) != declared:
        raise BotError("bot_collaboration_adapter_missing", "协作能力描述与契约能力不一致")
    expected_installed: set[tuple[str, str, str, str]] = set()
    for key, spec in descriptors.items():
        capability_id, version = key
        adapter_version = str(spec.get("adapter_version") or "")
        if not capability_id or not version or CAPABILITY_ADAPTERS.get((capability_id, version)) != adapter_version:
            raise BotError("bot_collaboration_adapter_missing", "协作能力适配器已不可用")
        raw_rules = spec.get("required_confirmation_rules")
        if not isinstance(raw_rules, list) or any(not isinstance(rule, str) or not rule for rule in raw_rules):
            raise BotError("bot_collaboration_rule_missing", "协作能力强制规则描述不合法")
        stored_rules = set(raw_rules)
        expected_rules = {
            rule for rule, binding in CONFIRMATION_RULE_BINDINGS.items() if binding == (capability_id, version)
        }
        if len(stored_rules) != len(raw_rules) or stored_rules != expected_rules:
            raise BotError("bot_collaboration_rule_missing", "协作能力强制规则未完整安装")
        execution_mode = spec.get("execution_mode", EXECUTION_MODE_PROPOSAL_ONLY)
        if execution_mode not in (EXECUTION_MODE_AUTO, EXECUTION_MODE_PROPOSAL_ONLY):
            raise BotError("bot_collaboration_capability_unavailable", "协作能力执行方式不合法")
        if execution_mode == EXECUTION_MODE_AUTO and stored_rules:
            raise BotError("bot_collaboration_confirmation_required", "无人值守自动执行的能力不能带强制确认规则")
        if execution_mode == EXECUTION_MODE_AUTO and not context.get("unattended"):
            raise BotError("bot_collaboration_capability_denied", "有人值守契约不能包含自动执行能力")
        approval_id = spec.get("unattended_approval_id")
        if execution_mode == EXECUTION_MODE_AUTO and not _is_uuid_text(approval_id):
            raise BotError("bot_collaboration_capability_unavailable", "无人值守自动执行缺少批准引用")
        if execution_mode != EXECUTION_MODE_AUTO and approval_id is not None:
            raise BotError("bot_collaboration_capability_unavailable", "非自动执行的能力不应带批准引用")
        for rule in stored_rules:
            expected_installed.add((rule, capability_id, version, adapter_version))
    raw_installed = context.get("installed_rules")
    if not isinstance(raw_installed, list):
        raise BotError("bot_collaboration_rule_missing", "协作契约缺少已安装规则")
    installed: set[tuple[str, str, str, str]] = set()
    for item in raw_installed:
        if not isinstance(item, dict):
            raise BotError("bot_collaboration_rule_missing", "协作契约已安装规则不合法")
        installed.add(
            (
                str(item.get("rule_id") or ""),
                str(item.get("capability_id") or ""),
                str(item.get("capability_version") or ""),
                str(item.get("adapter_version") or ""),
            )
        )
    if installed != expected_installed:
        raise BotError("bot_collaboration_rule_missing", "协作契约已安装规则与能力不一致")


def serialize_capability_preview(payload: CatalogNegotiation) -> dict[str, Any]:
    """为诊断/测试返回不含凭据的协商结果。"""
    return {
        "catalog_revision": payload.catalog.catalog_revision,
        "accepted": [
            {
                "capability_id": item.descriptor.capability_id,
                "version": item.descriptor.version,
                "tool_name": item.tool_name,
                "adapter_version": item.adapter_version,
                "required_confirmation_rules": list(item.installed_rules),
            }
            for item in sorted(payload.accepted.values(), key=lambda value: value.key)
        ],
        "rejected": [dict(item) for item in payload.rejected],
    }
