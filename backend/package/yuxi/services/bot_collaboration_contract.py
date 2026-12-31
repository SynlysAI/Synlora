"""通用协作 Bot 的版本化运行契约。

该模块只定义跨组件共享的安全字段和摘要规则，不保存业务状态，也不包含
Provider 路由或凭据。后续领域适配器和运行服务复用这里的模型。
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from enum import Enum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

COLLABORATION_CONTRACT_SCHEMA = "synlora-bot-collaboration.v1"
CONTRACT_PROTOCOL_VERSION = 1

Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NonEmpty = Annotated[str, Field(min_length=1, max_length=255)]
LongNonEmpty = Annotated[str, Field(min_length=1, max_length=8192)]


def _canonical_value(value):
    """递归归一规范摘要输入：UTC 时间、稳定枚举与非 JSON 标量。"""
    if isinstance(value, BaseModel):
        return _canonical_value(value.model_dump(by_alias=True))
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("规范摘要时间必须包含时区")
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return _canonical_value(value.value)
    if isinstance(value, dict):
        return {str(key): _canonical_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    return value


class _ContractModel(BaseModel):
    """禁止未知字段并冻结已解析契约，防止后续步骤修改授权上下文。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    def canonical_payload(self) -> dict:
        """返回可稳定序列化的 JSON 载荷。"""
        return _canonical_value(self.model_dump(by_alias=True))

    def digest(self) -> str:
        """计算当前契约的 SHA-256 摘要。"""
        return collaboration_digest(self.canonical_payload())


def collaboration_digest(payload: object) -> str:
    """按 UTF-8、键排序与 UTC 时间戳计算跨服务一致的 SHA-256 摘要。"""
    canonical = json.dumps(
        _canonical_value(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_aware_datetime(value: datetime) -> datetime:
    """拒绝没有时区的期限，避免不同服务按本地时间判断失效。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("契约期限必须包含时区")
    return value


class CapabilityRef(_ContractModel):
    """对一项不可变领域能力的精确引用。"""

    capability_id: NonEmpty
    version: NonEmpty


class ResourceRef(_ContractModel):
    """领域对象、目标或交付位置的稳定引用。"""

    provider: NonEmpty
    kind: NonEmpty
    object_id: NonEmpty
    version: NonEmpty


class ScopeResolution(_ContractModel):
    """领域服务解析后的实际分析范围；显示名称不进入安全摘要。"""

    provider: NonEmpty
    relation_modes: tuple[NonEmpty, ...] = ()
    objects: tuple[ResourceRef, ...] = ()
    truncated: bool = False
    next_cursor: Annotated[str, Field(min_length=1)] | None = None

    @field_validator("relation_modes")
    @classmethod
    def unique_relation_modes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """拒绝重复关系模式，避免同一范围出现两种解释。"""
        if len(set(value)) != len(value):
            raise ValueError("relation_modes 不能重复")
        return value

    @field_validator("objects")
    @classmethod
    def unique_objects(cls, value: tuple[ResourceRef, ...]) -> tuple[ResourceRef, ...]:
        """拒绝重复对象，确保范围对象与命中原因一一对应。"""
        keys = [(item.provider, item.kind, item.object_id, item.version) for item in value]
        if len(keys) != len(set(keys)):
            raise ValueError("objects 不能重复")
        return value

    @model_validator(mode="after")
    def cursor_requires_truncation(self) -> Self:
        """截断范围才能提供继续读取位置。"""
        if self.next_cursor is not None and not self.truncated:
            raise ValueError("next_cursor 只属于截断范围")
        return self


class DeliveryRef(_ContractModel):
    """用户取得结果的规范位置，不携带宿主机路径或访问凭据。"""

    provider: NonEmpty
    kind: Literal["THREAD_ARTIFACT", "PROJECT_FILE", "DOMAIN_OBJECT"]
    object_id: LongNonEmpty
    version: NonEmpty


class TaskBrief(_ContractModel):
    """一次运行的用户任务简报；意图不扩大有效能力。"""

    intent: Annotated[str, Field(min_length=1, max_length=4000)]
    scope: ScopeResolution
    target: ResourceRef | None = None
    delivery: DeliveryRef | None = None


class ThreadRef(_ContractModel):
    """持续对话的稳定引用；具体消息和状态由对话 Owner 保存。"""

    thread_id: NonEmpty


class TurnRef(_ContractModel):
    """持续对话中的一次用户输入及其任务简报引用。"""

    thread_id: NonEmpty
    turn_id: NonEmpty
    brief: TaskBrief


class FindingRef(_ContractModel):
    """只读发现的稳定引用；合并和已读状态不修改原始证据。"""

    finding_id: NonEmpty
    subject: ResourceRef
    evidence_refs: tuple[NonEmpty, ...]

    @field_validator("evidence_refs")
    @classmethod
    def findings_require_evidence(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """没有证据的结果不能伪装成发现。"""
        if not value:
            raise ValueError("发现至少需要一项证据")
        if len(set(value)) != len(value):
            raise ValueError("evidence_refs 不能重复")
        return value


class ProposalRef(_ContractModel):
    """领域操作提案的精确版本引用。"""

    proposal_id: NonEmpty
    version: Annotated[int, Field(ge=1)]
    capability: CapabilityRef
    action_key: NonEmpty
    target: ResourceRef
    delivery: DeliveryRef | None = None
    input_digest: Digest
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def aware_expiry(cls, value: datetime) -> datetime:
        """要求提案期限带时区。"""
        return _require_aware_datetime(value)


class ExecutionAttemptRef(_ContractModel):
    """一个已接受提案的一次逻辑执行及稳定幂等引用。"""

    attempt_id: NonEmpty
    proposal: ProposalRef
    operation_id: NonEmpty


class RunContractRevision(_ContractModel):
    """一次 Run 的追加式不可变契约修订。"""

    schema_id: Literal["synlora-bot-collaboration.v1"] = Field(alias="schema")
    protocol_version: Literal[1]
    run_id: NonEmpty
    revision: Annotated[int, Field(ge=1)]
    catalog_revision: NonEmpty
    task: TaskBrief
    capabilities: tuple[CapabilityRef, ...]
    authorization_ref: NonEmpty
    policy_revision: NonEmpty
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def aware_expiry(cls, value: datetime) -> datetime:
        """要求契约期限带时区。"""
        return _require_aware_datetime(value)

    @field_validator("capabilities")
    @classmethod
    def unique_capabilities(cls, value: tuple[CapabilityRef, ...]) -> tuple[CapabilityRef, ...]:
        """每项能力版本只能出现一次。"""
        keys = [(item.capability_id, item.version) for item in value]
        if len(keys) != len(set(keys)):
            raise ValueError("capabilities 不能重复")
        return value

    def digest(self) -> str:
        """对无序集合排序后计算摘要，避免等价能力或范围产生不同修订号。"""
        payload = self.canonical_payload()
        payload["capabilities"] = sorted(
            payload["capabilities"],
            key=lambda item: (item["capability_id"], item["version"]),
        )
        scope = payload["task"]["scope"]
        scope["relation_modes"] = sorted(scope["relation_modes"])
        scope["objects"] = sorted(
            scope["objects"],
            key=lambda item: (item["provider"], item["kind"], item["object_id"], item["version"]),
        )
        return collaboration_digest(payload)


class ConfirmationBinding(_ContractModel):
    """用户一次确认所绑定的完整安全上下文。"""

    run_id: NonEmpty
    contract_revision: Annotated[int, Field(ge=1)]
    action_key: NonEmpty
    capability: CapabilityRef
    input_digest: Digest
    target: ResourceRef
    delivery: DeliveryRef
    policy_revision: NonEmpty
    rule_version: NonEmpty
    operation_id: NonEmpty
    expires_at: datetime

    @field_validator("expires_at")
    @classmethod
    def aware_expiry(cls, value: datetime) -> datetime:
        """要求确认期限带时区。"""
        return _require_aware_datetime(value)

    def binding_digest(self) -> str:
        """计算确认必须原子复查的安全字段摘要。"""
        return collaboration_digest(
            {
                "run_id": self.run_id,
                "contract_revision": self.contract_revision,
                "action_key": self.action_key,
                "capability": self.capability.canonical_payload(),
                "input_digest": self.input_digest,
                "target": self.target.canonical_payload(),
                "delivery": self.delivery.canonical_payload(),
                "policy_revision": self.policy_revision,
                "rule_version": self.rule_version,
                "operation_id": self.operation_id,
                "expires_at": self.expires_at,
            }
        )


class InteractionRef(_ContractModel):
    """对唯一交互 Owner 记录的稳定引用，不保存可提交副本。"""

    kind: Literal["QUESTION", "TARGET", "DELIVERY", "REVIEWER", "PROPOSAL", "TOOL_CONFIRMATION"]
    owner_type: Literal["AGENT_RUN", "BOT_ITEM_DECISION"]
    owner_id: NonEmpty
    revision: Annotated[int, Field(ge=0)]


__all__ = [
    "COLLABORATION_CONTRACT_SCHEMA",
    "CONTRACT_PROTOCOL_VERSION",
    "CapabilityRef",
    "ConfirmationBinding",
    "DeliveryRef",
    "ExecutionAttemptRef",
    "FindingRef",
    "InteractionRef",
    "ProposalRef",
    "ResourceRef",
    "RunContractRevision",
    "ScopeResolution",
    "TaskBrief",
    "ThreadRef",
    "TurnRef",
    "collaboration_digest",
]
