"""协作能力的目录协商、适配器注册与强制确认规则。

目录由 Plane 领域代码拥有；本模块只接受协议兼容、适配器存在且强制规则已安装的
精确能力版本。未登记的版本永不回退到其他版本。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from yuxi.services.bot_errors import BotError

CATALOG_SCHEMA_VERSION = "plane-bot-capability-catalog.v1"
SUPPORTED_CAPABILITY_PROTOCOL_VERSIONS = frozenset({1})
BASE_ACCEPTANCE_RULE_VERSION = "synlora.proposal.acceptance.v1"
CAPABILITY_TOOL_PREFIX = "plane_capability_"
# 契约能力的执行方式：无人值守批准下自动执行，或只生成提案等待人工决定。
EXECUTION_MODE_AUTO = "auto_execute"
EXECUTION_MODE_PROPOSAL_ONLY = "proposal_only"
_TOOL_NAME_PATTERN = re.compile(r"[^a-z0-9_]+")
_UUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)

# 精确能力版本的 Provider 适配器。行为或映射变化时发布新的版本键。
CAPABILITY_ADAPTERS: dict[tuple[str, str], str] = {
    ("plane.project_file.write", "1"): "synlora.plane.project_file.v1",
    ("plane.report.save_draft", "1"): "synlora.plane.report.v1",
    ("plane.report.submit", "1"): "synlora.plane.report.v1",
    ("plane.chain_task.create", "1"): "synlora.plane.chain_task.v1",
    ("plane.chain_task.complete", "1"): "synlora.plane.chain_task.v1",
    ("plane.chain_task.cancel", "1"): "synlora.plane.chain_task.v1",
}

# 强制确认规则由执行层安装，能力目录只声明依赖，声明本身不等于已安装。
CONFIRMATION_RULE_BINDINGS: dict[str, tuple[str, str]] = {
    "plane.report.submit.confirmation.v1": ("plane.report.submit", "1"),
    "plane.chain_task.cancel.confirmation.v1": ("plane.chain_task.cancel", "1"),
}


class CapabilityDescriptor(BaseModel):
    """Plane 目录中的一项不可变能力描述。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    capability_id: str = Field(min_length=1, max_length=128)
    version: str = Field(min_length=1, max_length=32)
    provider: str = Field(min_length=1, max_length=32)
    protocol_version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    action_key: str = Field(min_length=1, max_length=128)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    target_kinds: tuple[str, ...] = ()
    delivery_kinds: tuple[str, ...] = ()
    required_confirmation_rules: tuple[str, ...] = ()
    risk: Literal["low", "medium", "high"] = "medium"
    reversible: bool = False
    unattended_policy: Literal["allowed", "approval_required", "forbidden"] = "forbidden"
    lifecycle: str = Field(min_length=1, max_length=32)
    policy_id: str = Field(min_length=1, max_length=128)

    @field_validator("input_schema")
    @classmethod
    def input_schema_is_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        """输入 Schema 必须描述一个 JSON 对象。"""
        if value.get("type") != "object":
            raise ValueError("input_schema.type 必须是 object")
        return value


class CapabilityCatalog(BaseModel):
    """一次读取到的不可变能力目录快照。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str
    catalog_revision: str = Field(min_length=1, max_length=128)
    capabilities: tuple[CapabilityDescriptor, ...]
    workspace_id: str | None = None
    can_approve_unattended: bool | None = None
    workspace_member: bool | None = None

    @field_validator("capabilities")
    @classmethod
    def unique_capabilities(cls, value: tuple[CapabilityDescriptor, ...]) -> tuple[CapabilityDescriptor, ...]:
        """同一能力版本只能出现一次。"""
        keys = [(item.capability_id, item.version) for item in value]
        if len(keys) != len(set(keys)):
            raise ValueError("capabilities 不能重复")
        return value


@dataclass(frozen=True)
class InstalledCapability:
    """通过协议、适配器和强制规则校验的能力版本。"""

    descriptor: CapabilityDescriptor
    adapter_version: str
    installed_rules: tuple[str, ...]

    @property
    def key(self) -> tuple[str, str]:
        return self.descriptor.capability_id, self.descriptor.version

    @property
    def tool_name(self) -> str:
        return capability_tool_name(self.descriptor.capability_id, self.descriptor.version)

    @property
    def confirmation_rule_version(self) -> str:
        if not self.installed_rules:
            return BASE_ACCEPTANCE_RULE_VERSION
        return ",".join(self.installed_rules)


@dataclass(frozen=True)
class CatalogNegotiation:
    """目录协商结果：成功安装的能力与被拒绝的能力原因。"""

    catalog: CapabilityCatalog
    accepted: dict[tuple[str, str], InstalledCapability]
    rejected: tuple[dict[str, str], ...]

    @property
    def fatal(self) -> bool:
        """声明了但缺少协议、适配器、规则或版本的能力必须失败关闭。"""
        return bool(self.rejected)


def parse_catalog(payload: dict[str, Any]) -> CapabilityCatalog:
    """严格解析 Plane 目录响应；Schema 或字段不符合时失败关闭。"""
    if not isinstance(payload, dict):
        raise BotError("bot_collaboration_catalog_unavailable", "能力目录不是对象", status_code=503)
    try:
        catalog = CapabilityCatalog.model_validate(payload)
    except ValidationError as exc:
        raise BotError("bot_collaboration_catalog_unavailable", "能力目录不符合当前协议", status_code=503) from exc
    if catalog.schema_version != CATALOG_SCHEMA_VERSION:
        raise BotError("bot_collaboration_protocol_unsupported", "能力目录协议版本不受支持")
    return catalog


def negotiate_declared_capabilities(
    catalog: CapabilityCatalog,
    declared: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> CatalogNegotiation:
    """按精确 capability_id + version 协商声明能力，不猜测或回退版本。"""
    indexed = {(item.capability_id, item.version): item for item in catalog.capabilities}
    accepted: dict[tuple[str, str], InstalledCapability] = {}
    rejected: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in declared:
        if not isinstance(raw, dict):
            raise BotError("bot_collaboration_invalid_request", "能力声明必须是对象")
        capability_id = str(raw.get("capability_id") or "").strip()
        version = str(raw.get("version") or "").strip()
        if not capability_id or not version or len(capability_id) > 128 or len(version) > 32:
            raise BotError("bot_collaboration_invalid_request", "能力声明缺少精确版本")
        key = (capability_id, version)
        if key in seen:
            raise BotError("bot_collaboration_invalid_request", "能力声明不能重复")
        seen.add(key)
        descriptor = indexed.get(key)
        if descriptor is None:
            rejected.append({"capability_id": capability_id, "version": version, "reason": "capability_unavailable"})
            continue
        reason = _descriptor_installation_reason(descriptor)
        if reason is not None:
            rejected.append({"capability_id": capability_id, "version": version, "reason": reason})
            continue
        accepted[key] = _install_descriptor(descriptor)
    return CatalogNegotiation(catalog=catalog, accepted=accepted, rejected=tuple(rejected))


def negotiate_effective_capabilities(
    catalog: CapabilityCatalog,
    effective: list[dict[str, Any]],
) -> CatalogNegotiation:
    """校验 Plane 授权返回的每项有效能力都已安装；缺失时整体失败关闭。"""
    declared = [
        {"capability_id": item.get("capability_id"), "version": item.get("version")}
        for item in effective
        if isinstance(item, dict)
    ]
    if len(declared) != len(effective):
        raise BotError("bot_collaboration_capability_unavailable", "有效能力描述不合法")
    return negotiate_declared_capabilities(catalog, declared)


def install_capability(catalog: CapabilityCatalog, capability_id: str, version: str) -> InstalledCapability:
    """按精确版本取得已安装能力；未知或缺失组件直接拒绝。"""
    negotiation = negotiate_declared_capabilities(
        catalog,
        [{"capability_id": capability_id, "version": version}],
    )
    if negotiation.rejected:
        reason = negotiation.rejected[0]["reason"]
        code = {
            "protocol_unsupported": "bot_collaboration_protocol_unsupported",
            "adapter_missing": "bot_collaboration_adapter_missing",
            "rule_missing": "bot_collaboration_rule_missing",
        }.get(reason, "bot_collaboration_capability_unavailable")
        raise BotError(code, f"能力版本不可用：{reason}")
    return negotiation.accepted[(capability_id, str(version))]


def capability_tool_name(capability_id: str, version: str) -> str:
    """生成固定、可读且包含精确版本的能力工具名。"""
    normalized = _TOOL_NAME_PATTERN.sub("_", capability_id.lower()).strip("_")
    suffix = _TOOL_NAME_PATTERN.sub("_", str(version).lower()).strip("_")
    name = f"{CAPABILITY_TOOL_PREFIX}{normalized}_v{suffix}"
    if len(name) > 64:
        digest = hashlib.sha256(f"{capability_id}:{version}".encode()).hexdigest()[:12]
        name = f"{name[:51]}_{digest}"
    return name


def installed_rules_payload(negotiation: CatalogNegotiation) -> list[dict[str, str]]:
    """把已安装规则投影为无凭据的持久化字段。"""
    rows: list[dict[str, str]] = []
    for installed in sorted(negotiation.accepted.values(), key=lambda item: item.key):
        descriptor = installed.descriptor
        for rule in installed.installed_rules:
            rows.append(
                {
                    "rule_id": rule,
                    "rule_version": rule.rsplit(".", 1)[-1],
                    "capability_id": descriptor.capability_id,
                    "capability_version": descriptor.version,
                    "adapter_version": installed.adapter_version,
                }
            )
    return rows


def tool_surface(
    installed: list[InstalledCapability] | tuple[InstalledCapability, ...],
    *,
    auto_execute: Iterable[tuple[str, str]] = (),
) -> list[dict[str, Any]]:
    """生成模型可见的精确能力工具面；``auto_execute`` 中的能力标注为无人值守自动执行。"""
    auto_keys = set(auto_execute)
    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for item in installed:
        if item.tool_name in names:
            raise BotError("bot_collaboration_adapter_missing", "能力工具名冲突")
        names.add(item.tool_name)
        descriptor = item.descriptor
        result.append(
            {
                "name": item.tool_name,
                "capability_id": descriptor.capability_id,
                "version": descriptor.version,
                "protocol_version": descriptor.protocol_version,
                "lifecycle": descriptor.lifecycle,
                "title": descriptor.title,
                "description": descriptor.description,
                "action_key": descriptor.action_key,
                "input_schema": descriptor.input_schema,
                "target_kinds": list(descriptor.target_kinds),
                "delivery_kinds": list(descriptor.delivery_kinds),
                "required_confirmation_rules": list(item.installed_rules),
                "risk": descriptor.risk,
                "reversible": descriptor.reversible,
                "unattended_policy": descriptor.unattended_policy,
                "policy_id": descriptor.policy_id,
                "execution_mode": EXECUTION_MODE_AUTO if item.key in auto_keys else EXECUTION_MODE_PROPOSAL_ONLY,
                "adapter_version": item.adapter_version,
                "confirmation_rule_version": item.confirmation_rule_version,
            }
        )
    return result


def validate_capability_input(schema: dict[str, Any], value: Any) -> dict[str, Any]:
    """按目录输入 Schema 校验模型输入，拒绝未知字段与错误类型。"""
    errors: list[str] = []
    _validate_schema_value(schema, value, path="input", errors=errors)
    if errors or not isinstance(value, dict):
        raise BotError(
            "bot_collaboration_invalid_request",
            f"能力输入不合法：{errors[0] if errors else 'input 必须是对象'}",
        )
    return dict(value)


def build_capability_args_schema(descriptor: CapabilityDescriptor | dict[str, Any]):
    """从目录 input_schema 构造 LangChain 使用的参数模型。"""
    from pydantic import create_model

    if isinstance(descriptor, dict):
        capability_id = str(descriptor.get("capability_id") or "")
        version = str(descriptor.get("version") or "")
        input_schema = descriptor.get("input_schema") or {}
    else:
        capability_id = descriptor.capability_id
        version = descriptor.version
        input_schema = descriptor.input_schema
    properties = input_schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        raise BotError("bot_collaboration_invalid_request", "能力缺少输入参数定义")
    required = set(input_schema.get("required") or [])
    fields: dict[str, tuple[Any, Any]] = {}
    for name, raw in properties.items():
        if not isinstance(raw, dict):
            raw = {}
        annotation, default = _pydantic_field(raw, required=name in required)
        fields[str(name)] = (annotation, default)
    return create_model(
        f"PlaneCapability_{_TOOL_NAME_PATTERN.sub('_', capability_id)}_v{version}",
        __config__=ConfigDict(extra="forbid", frozen=True),
        **fields,
    )


def _descriptor_installation_reason(descriptor: CapabilityDescriptor) -> str | None:
    """检查协议、生命周期、适配器与强制规则是否齐全。"""
    if descriptor.provider != "plane":
        return "adapter_missing"
    if descriptor.protocol_version not in SUPPORTED_CAPABILITY_PROTOCOL_VERSIONS:
        return "protocol_unsupported"
    if descriptor.lifecycle != "active":
        return "capability_unavailable"
    if (descriptor.capability_id, descriptor.version) not in CAPABILITY_ADAPTERS:
        return "adapter_missing"
    expected_rules = {
        rule
        for rule, binding in CONFIRMATION_RULE_BINDINGS.items()
        if binding == (descriptor.capability_id, descriptor.version)
    }
    if not expected_rules.issubset(set(descriptor.required_confirmation_rules)):
        return "rule_missing"
    for rule in descriptor.required_confirmation_rules:
        binding = CONFIRMATION_RULE_BINDINGS.get(rule)
        if binding != (descriptor.capability_id, descriptor.version):
            return "rule_missing"
    return None


def _install_descriptor(descriptor: CapabilityDescriptor) -> InstalledCapability:
    """生成一项已安装能力及其精确规则版本。"""
    return InstalledCapability(
        descriptor=descriptor,
        adapter_version=CAPABILITY_ADAPTERS[(descriptor.capability_id, descriptor.version)],
        installed_rules=tuple(descriptor.required_confirmation_rules),
    )


def _validate_schema_value(schema: Any, value: Any, *, path: str, errors: list[str]) -> None:
    """实现当前目录输入所需的严格 JSON Schema 子集。"""
    if not isinstance(schema, dict):
        return
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            errors.append(f"{path} 必须是对象")
            return
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = set(schema.get("required") or [])
        for field in sorted(required - set(value)):
            errors.append(f"{path}.{field} 必填")
        if schema.get("additionalProperties") is False:
            for field in sorted(set(value) - set(properties)):
                errors.append(f"{path}.{field} 是未知字段")
        for field, field_schema in properties.items():
            if field in value:
                _validate_schema_value(field_schema, value[field], path=f"{path}.{field}", errors=errors)
        return
    if expected == "array":
        if not isinstance(value, list):
            errors.append(f"{path} 必须是数组")
            return
        if len(value) < int(schema.get("minItems", 0)):
            errors.append(f"{path} 元素过少")
        if schema.get("maxItems") is not None and len(value) > int(schema["maxItems"]):
            errors.append(f"{path} 元素过多")
        if schema.get("uniqueItems"):
            markers = [repr(item) for item in value]
            if len(markers) != len(set(markers)):
                errors.append(f"{path} 不能有重复元素")
        item_schema = schema.get("items") if isinstance(schema.get("items"), dict) else {}
        for index, item in enumerate(value):
            _validate_schema_value(item_schema, item, path=f"{path}[{index}]", errors=errors)
        return
    if expected == "string":
        if not isinstance(value, str):
            errors.append(f"{path} 必须是字符串")
            return
        if len(value) < int(schema.get("minLength", 0)):
            errors.append(f"{path} 过短")
        if schema.get("maxLength") is not None and len(value) > int(schema["maxLength"]):
            errors.append(f"{path} 过长")
        if schema.get("format") == "uuid" and _UUID_PATTERN.match(value) is None:
            errors.append(f"{path} 必须是 UUID")
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append(f"{path} 必须是整数")
        else:
            _validate_number_bounds(schema, value, path=path, errors=errors)
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"{path} 必须是数字")
        else:
            _validate_number_bounds(schema, value, path=path, errors=errors)
    elif expected == "boolean" and not isinstance(value, bool):
        errors.append(f"{path} 必须是布尔值")
    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and value not in enum_values:
        errors.append(f"{path} 不在允许枚举中")


def _validate_number_bounds(schema: dict[str, Any], value: int | float, *, path: str, errors: list[str]) -> None:
    """检查 JSON Schema 数值上下界。"""
    if schema.get("minimum") is not None and value < schema["minimum"]:
        errors.append(f"{path} 小于最小值")
    if schema.get("maximum") is not None and value > schema["maximum"]:
        errors.append(f"{path} 大于最大值")


def _pydantic_field(schema: dict[str, Any], *, required: bool):
    """把目录属性映射为宽松类型与显式默认值，最终仍由 JSON Schema 校验。"""
    from pydantic import Field

    default = ... if required else schema.get("default", None)
    expected = schema.get("type")
    annotation: Any
    if expected == "string":
        annotation = str
    elif expected == "integer":
        annotation = int
    elif expected == "number":
        annotation = float
    elif expected == "boolean":
        annotation = bool
    elif expected == "array":
        annotation = list
    elif expected == "object":
        annotation = dict
    else:
        annotation = Any
    kwargs: dict[str, Any] = {"default": default, "description": str(schema.get("description") or "")[:200]}
    if schema.get("minLength") is not None and annotation is str:
        kwargs["min_length"] = int(schema["minLength"])
    if schema.get("maxLength") is not None and annotation is str:
        kwargs["max_length"] = int(schema["maxLength"])
    if schema.get("minimum") is not None and annotation in (int, float):
        kwargs["ge"] = schema["minimum"]
    if schema.get("maximum") is not None and annotation in (int, float):
        kwargs["le"] = schema["maximum"]
    return annotation, Field(**kwargs)


__all__ = [
    "BASE_ACCEPTANCE_RULE_VERSION",
    "CAPABILITY_ADAPTERS",
    "CATALOG_SCHEMA_VERSION",
    "CONFIRMATION_RULE_BINDINGS",
    "EXECUTION_MODE_AUTO",
    "EXECUTION_MODE_PROPOSAL_ONLY",
    "CapabilityCatalog",
    "CapabilityDescriptor",
    "CatalogNegotiation",
    "InstalledCapability",
    "build_capability_args_schema",
    "capability_tool_name",
    "install_capability",
    "installed_rules_payload",
    "negotiate_declared_capabilities",
    "negotiate_effective_capabilities",
    "parse_catalog",
    "tool_surface",
    "validate_capability_input",
]
