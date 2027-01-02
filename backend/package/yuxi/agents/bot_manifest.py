"""Synlora Bot 声明 v2 的本地解析、v1 派生与目录发布。

Bot 就是带 ``bot`` 声明的主智能体：声明描述身份、职责、头像、能力与默认自动化，
不授予任何权限。目录发布时按「无人值守约束是否满足」与「是否获平台管理员批准」
计算实际生效的 ``surfaces`` 与 ``automation_state``。
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Annotated, Any, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    ValidationError,
    field_validator,
    model_validator,
)

from yuxi.agents.manifest import _validate_inline_schema

BOT_SCHEMA_ID = "synlora-bot-manifest.v2"
MAX_DECLARATION_BYTES = 16 * 1024

# 内置头像集由 Synlora 拥有；每类 4 个，客户端按 key 渲染扁平 SVG。
BUILTIN_AVATAR_KEYS = (
    "patrol-owl",
    "patrol-hound",
    "patrol-cat",
    "patrol-fox",
    "review-fox",
    "review-owl",
    "review-badger",
    "review-magpie",
    "data-octopus",
    "data-beaver",
    "data-otter",
    "data-turtle",
    "research-rabbit",
    "research-deer",
    "research-whale",
    "research-hedgehog",
    "admin-penguin",
    "admin-elephant",
    "admin-bear",
    "admin-goat",
    "general-bot",
    "general-duck",
    "general-cat",
    "general-panda",
)
BOT_CATEGORIES = ("patrol", "review", "data", "research", "admin", "general")
BOT_DEFAULT_AVATARS = {
    "patrol": "patrol-owl",
    "review": "review-fox",
    "data": "data-octopus",
    "research": "research-rabbit",
    "admin": "admin-penguin",
    "general": "general-bot",
}
BOT_SURFACES = ("dispatch", "automation")
# v2 工具档位词表；展开与收窄由 Plane 负责，未登记的档位不能绑定。
BOT_TOOL_TIERS = (
    "research.read",
    "research.experiment_read",
    "administrative.read",
    "workspace.read",
    "workspace.propose",
    "research.propose",
)
# 展示名随声明词表维护；未知标识保持原样，不能回退成内置领域名称。
BOT_TOOL_TIER_LABELS = {
    "research.read": "科研只读",
    "research.experiment_read": "实验只读",
    "administrative.read": "行政只读",
    "workspace.read": "工作区只读",
    "workspace.propose": "工作区写提案",
    "research.propose": "科研写提案",
}
# v1 事件键词表由 Plane 拥有。
BOT_EVENT_KEYS = (
    "research_chain.stage_submitted",
    "research_chain.material_uploaded",
    "research_chain.task_updated",
    "work_item.status_changed",
    "reagent.alert_created",
)
# 人工派发时使用的只读查询角色：声明它的预置把 dispatch 当查询任务（主角色留给无值守）。
DISPATCH_QUERY_ROLE = "administrative.query"
# 内置自动化角色只留给可信预置；自建 Bot 不能占用。
BUILTIN_ROLE_PREFIXES = (
    "research_alert.",
    "reagent.",
    "research.topic_patrol",
    "research.experiment_watch",
    "research.weekly_report",
    "administrative.gfz_patrol",
    DISPATCH_QUERY_ROLE,
)
BOT_ROLE_LABELS = {
    "research.topic_patrol": "课题巡检",
    "research.experiment_watch": "实验记录巡检",
    "research.weekly_report": "周报",
    "research_alert.action_match": "预警判定",
    "research.alert_judge": "预警判定",
    "administrative.gfz_patrol": "管理巡检",
    "administrative.query": "只读查询",
}

AUTOMATION_STATE_NONE = "none"
AUTOMATION_STATE_PENDING = "pending_approval"
AUTOMATION_STATE_BLOCKED = "blocked"
AUTOMATION_STATE_APPROVED = "approved"

_SEMVER_PATTERN = r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$"
_TIME_PATTERN = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"


class BotDeclarationError(ValueError):
    """Bot 声明不符合协议。"""


class _DeclarationModel(BaseModel):
    """声明字段均按原始 JSON 类型解析；可选字段必须省略而不是 null。"""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    @field_validator("*", mode="before")
    @classmethod
    def _reject_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("请省略可选字段，不要填写 null")
        return value


def _unique_identifiers(values: list[str]) -> list[str]:
    """保留声明顺序并拒绝重复标识。"""
    if len(values) != len(set(values)):
        raise ValueError("标识不得重复")
    return values


_NonBlankText = Annotated[str, Field(pattern=r"\S")]
_Identifiers = Annotated[list[_NonBlankText], AfterValidator(_unique_identifiers)]
_SchemaObject = dict[str, JsonValue]


class _Avatar(_DeclarationModel):
    """头像：内置 key 或已上传的公开 URL。"""

    kind: Literal["builtin", "upload"]
    key: str | None = None
    url: str | None = None

    @model_validator(mode="after")
    def _validate_shape(self) -> Self:
        if self.kind == "builtin":
            if not self.key:
                raise ValueError("内置头像必须填写 key")
            if self.key not in BUILTIN_AVATAR_KEYS:
                raise ValueError(f"未知头像 key：{self.key}")
            if self.url is not None:
                raise ValueError("内置头像不能同时填写 url")
        else:
            if not self.url:
                raise ValueError("上传头像必须填写 url")
            if self.key is not None:
                raise ValueError("上传头像不能同时填写 key")
            parts = urlsplit(self.url)
            if parts.scheme not in ("http", "https") or not parts.netloc or len(self.url) > 2048:
                raise ValueError("上传头像必须是公开的 http(s) URL")
        return self


class _Capabilities(_DeclarationModel):
    """能力声明：角色、工具档位与结果种类；不授予权限。"""

    roles: _Identifiers = Field(default_factory=list)
    requires_tools: _Identifiers = Field(min_length=1)
    result_kind: Literal["findings", "report", "json"] = "report"
    output_schema: _SchemaObject | None = None

    @field_validator("requires_tools")
    @classmethod
    def _validate_tiers(cls, values: list[str]) -> list[str]:
        unknown = [value for value in values if value not in BOT_TOOL_TIERS]
        if unknown:
            raise ValueError(f"未登记的工具档位：{', '.join(unknown)}")
        return values

    @field_validator("output_schema")
    @classmethod
    def _validate_output_schema(cls, schema: _SchemaObject) -> _SchemaObject:
        _validate_inline_schema(schema)
        return schema


class _BotSchedule(_DeclarationModel):
    """实例新建自动化时预填的周期。"""

    every: Literal["hourly", "daily", "workdays", "weekly"] = "daily"
    at: str = Field(default="08:00", pattern=_TIME_PATTERN)
    weekdays: list[int] | None = None
    times: list[str] | None = None
    timezone: str = "Asia/Shanghai"

    @model_validator(mode="after")
    def _validate_weekdays(self) -> Self:
        if self.every == "weekly":
            if not self.weekdays:
                raise ValueError("每周周期必须填写 weekdays")
            if any(isinstance(day, bool) or not 1 <= day <= 7 for day in self.weekdays):
                raise ValueError("weekdays 只能取 1 到 7（周一为 1）")
            if len(self.weekdays) != len(set(self.weekdays)):
                raise ValueError("weekdays 不得重复")
        elif self.weekdays is not None:
            raise ValueError("只有每周周期可以填写 weekdays")
        if self.times is not None:
            if self.every == "hourly":
                raise ValueError("每小时周期不能填写 times")
            if not 1 <= len(self.times) <= 24:
                raise ValueError("times 必须包含 1 到 24 个时间")
            if any(not re.fullmatch(_TIME_PATTERN, item) for item in self.times):
                raise ValueError("times 的每项必须是 HH:MM")
            if len(self.times) != len(set(self.times)):
                raise ValueError("times 不得重复")
            if min(self.times) != self.at:
                raise ValueError("at 必须等于 times 中最早的时间")
        return self

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        if value in {"localtime", "posixrules"} or value.startswith(("posix/", "right/")):
            raise ValueError("timezone 必须是 IANA 时区")
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError, OSError) as exc:
            raise ValueError("timezone 必须是 IANA 时区") from exc
        return value


class _AutomationDefaults(_DeclarationModel):
    """实例新建自动化时的预填值；声明不等于已启用任何自动化。"""

    schedule: _BotSchedule | None = None
    params_schema: _SchemaObject | None = None
    events: _Identifiers | None = None

    @field_validator("params_schema")
    @classmethod
    def _validate_params_schema(cls, schema: _SchemaObject) -> _SchemaObject:
        _validate_flat_params_schema(schema)
        return schema

    @field_validator("events")
    @classmethod
    def _validate_events(cls, values: list[str]) -> list[str]:
        unknown = [value for value in values if value not in BOT_EVENT_KEYS]
        if unknown:
            raise ValueError(f"未知事件键：{', '.join(unknown)}")
        return values


class _EntryHint(_DeclarationModel):
    """只影响派发建议顺序与文案的提示。"""

    page_kinds: _Identifiers
    label: _NonBlankText


class _Template(_DeclarationModel):
    """模板标记：官方模板为真，对普通用户只读。"""

    is_template: bool = False
    version: str = Field(default="1.0.0", pattern=_SEMVER_PATTERN)


class _Memory(_DeclarationModel):
    """是否使用实例级记忆；实例可在启用时覆盖。"""

    enabled: bool = False


class _NotificationRecipients(_DeclarationModel):
    """通知收件人：启用者、可问成员或 Plane 角色。"""

    mode: Literal["owner", "ask_scope", "roles"] = "owner"
    roles: _Identifiers = Field(default_factory=list)
    include_owner: bool = True

    @model_validator(mode="after")
    def _validate_roles(self) -> Self:
        if self.mode == "roles" and not self.roles:
            raise ValueError("roles 模式必须填写 roles")
        if self.mode != "roles" and self.roles:
            raise ValueError("只有 roles 模式可以填写 roles")
        return self


class _InstanceNotificationRecipients(_DeclarationModel):
    """实例通知收件人；在声明默认值之外允许按既有实例契约指定成员。"""

    mode: Literal["owner", "ask_scope", "roles", "users"] = "owner"
    roles: _Identifiers = Field(default_factory=list)
    user_ids: Annotated[list[_NonBlankText], AfterValidator(_unique_identifiers), Field(max_length=100)] = Field(
        default_factory=list
    )
    include_owner: bool = True

    @field_validator("user_ids")
    @classmethod
    def _validate_user_ids(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            try:
                user_id = str(uuid.UUID(value))
            except ValueError as exc:
                raise ValueError("user_ids 必须是 UUID") from exc
            if user_id in normalized:
                raise ValueError("user_ids 不得重复")
            normalized.append(user_id)
        return normalized

    @model_validator(mode="after")
    def _validate_selection(self) -> Self:
        if self.mode == "roles" and not self.roles:
            raise ValueError("roles 模式必须填写 roles")
        if self.mode != "roles" and self.roles:
            raise ValueError("只有 roles 模式可以填写 roles")
        if self.mode == "users" and not self.user_ids:
            raise ValueError("users 模式必须填写 user_ids")
        if self.mode != "users" and self.user_ids:
            raise ValueError("只有 users 模式可以填写 user_ids")
        return self


class _NotificationEscalation(_DeclarationModel):
    """待处理决策超时后的升级策略。"""

    enabled: bool = True
    after_hours: int = Field(default=24, ge=1, le=720)
    mode: Literal["owner", "roles"] = "owner"
    roles: _Identifiers = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_roles(self) -> Self:
        if self.mode == "roles" and not self.roles:
            raise ValueError("roles 模式必须填写 roles")
        if self.mode != "roles" and self.roles:
            raise ValueError("只有 roles 模式可以填写 roles")
        return self


class _NotificationLimits(_DeclarationModel):
    """同一工作区的通知频率限制。"""

    daily_cap: int = Field(default=5, ge=0, le=100)
    cooldown_hours: int = Field(default=24, ge=0, le=720)


class _Notification(_DeclarationModel):
    """Bot 实例的收件、升级与频率配置；投递渠道由 Plane 工作区策略决定。"""

    recipients: _NotificationRecipients = Field(default_factory=_NotificationRecipients)
    escalation: _NotificationEscalation = Field(default_factory=_NotificationEscalation)
    limits: _NotificationLimits = Field(default_factory=_NotificationLimits)

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_channels(cls, value):
        """读取旧声明时忽略已迁移到 Plane 工作区设置的渠道字段。"""
        if isinstance(value, dict) and "channels" in value:
            cleaned = dict(value)
            cleaned.pop("channels", None)
            return cleaned
        return value


class _InstanceNotification(_Notification):
    """实例通知覆盖；收件人比声明默认值多支持具体成员。"""

    recipients: _InstanceNotificationRecipients = Field(default_factory=_InstanceNotificationRecipients)


class BotDeclaration(_DeclarationModel):
    """带 ``bot`` 声明的主智能体的对外声明。"""

    schema_id: Literal[BOT_SCHEMA_ID] = Field(alias="schema")
    purpose: str = Field(min_length=1, max_length=200)
    purpose_pending: bool = False
    avatar: _Avatar
    category: Literal["patrol", "review", "data", "research", "admin", "general"]
    surfaces: Annotated[list[Literal["dispatch", "automation"]], AfterValidator(_unique_identifiers)] = Field(
        default_factory=list
    )
    capabilities: _Capabilities | None = None
    automation_defaults: _AutomationDefaults | None = None
    notification_defaults: _Notification | None = None
    approval: Literal["default", "always_trust"] = "default"
    entry_hints: list[_EntryHint] | None = None
    # 存储标记：自建 Bot 必须由平台管理员置真才能启用无值守自动化；不进目录。
    unattended_approved: bool = False
    template: _Template | None = None
    memory: _Memory | None = None

    @field_validator("purpose")
    @classmethod
    def _validate_purpose(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("purpose 不能为空白")
        if len(stripped) > 200:
            raise ValueError("purpose 不能超过 200 字")
        return stripped

    @model_validator(mode="after")
    def _validate_surfaces(self) -> Self:
        if "automation" in self.surfaces and self.capabilities is None:
            raise ValueError("automation 入口必须声明 capabilities")
        return self

    def persisted(self) -> dict[str, Any]:
        """返回随记录持久化的声明（保留 ``unattended_approved``）。"""
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


def parse_bot_declaration(raw: dict) -> BotDeclaration:
    """解析并验证 Bot 声明。

    Args:
        raw: 待验证的声明 JSON 对象。

    Returns:
        解析后的声明。

    Raises:
        BotDeclarationError: 声明不合法。
    """
    if not isinstance(raw, dict):
        raise BotDeclarationError("Bot 声明必须是对象")
    _validate_json_size(raw)
    try:
        declaration = BotDeclaration.model_validate(raw)
    except ValidationError as exc:
        raise BotDeclarationError(str(exc)) from exc
    _validate_json_size(declaration.persisted())
    return declaration


def parse_notification_config(raw: Any) -> dict[str, Any]:
    """解析实例通知配置的覆盖值；空对象表示沿用声明默认值。

    Args:
        raw: 实例提交的通知配置覆盖值。

    Returns:
        规范化后的 JSON 对象，只保留显式设置的字段。

    Raises:
        BotDeclarationError: 配置不合法。
    """
    if raw in (None, {}):
        return {}
    if not isinstance(raw, dict):
        raise BotDeclarationError("notification 必须是对象")
    if "channels" in raw:
        raise BotDeclarationError("notification.channels 已迁移到 Plane 工作区通知设置")
    try:
        parsed = _InstanceNotification.model_validate(raw)
    except ValidationError as exc:
        raise BotDeclarationError(str(exc)) from exc
    return parsed.model_dump(mode="json", exclude_none=True, exclude_unset=True)


def declaration_revision(declaration: dict[str, Any]) -> str:
    """计算声明规范化 JSON 的 SHA-256；实例据此发现声明变更。"""
    canonical = json.dumps(declaration or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def publish_declaration(
    declaration: BotDeclaration,
    *,
    is_preset: bool,
    compliant: bool,
) -> tuple[dict[str, Any], str]:
    """计算目录发布的声明与 ``automation_state``。

    Args:
        declaration: 已解析的声明。
        is_preset: 是否为代码拥有的可信预置（预置由代码保证批准）。
        compliant: 当前配置是否满足无人值守约束。

    Returns:
        ``(目录里的声明, automation_state)``；目录声明的 ``surfaces`` 是实际生效的入口。
    """
    surfaces = list(declaration.surfaces)
    state = AUTOMATION_STATE_NONE
    if "automation" in surfaces:
        if not compliant:
            state = AUTOMATION_STATE_BLOCKED
            surfaces.remove("automation")
        elif not (is_preset or declaration.unattended_approved):
            state = AUTOMATION_STATE_PENDING
            surfaces.remove("automation")
        else:
            state = AUTOMATION_STATE_APPROVED
    published = declaration.persisted()
    published.pop("unattended_approved", None)
    published["surfaces"] = surfaces
    return published, state


def derive_v1_manifest(declaration: BotDeclaration, *, automation_allowed: bool = True) -> dict[str, Any]:
    """按固定规则派生 v1 清单，保证旧 Plane 不受影响。

    Args:
        declaration: 已解析的声明。
        automation_allowed: 自动化入口是否生效；未获批准时派生结果不含定时入口与 task。

    v1 无法表达工作日与多星期周期：这类声明不发布定时入口（连同 task 一起省略），
    避免旧 Plane 拿到一个错误的周期预填。
    """
    surfaces: list[str] = []
    if "dispatch" in declaration.surfaces:
        surfaces.append("chat")
    automation = "automation" in declaration.surfaces and automation_allowed
    if automation:
        surfaces.append("schedule")
    manifest: dict[str, Any] = {"schema": "synlora-agent-manifest.v1", "surfaces": surfaces}
    if automation and declaration.capabilities is not None:
        capabilities = declaration.capabilities
        task: dict[str, Any] = {
            "roles": list(capabilities.roles),
            "requires_tools": list(capabilities.requires_tools),
            "result_kind": capabilities.result_kind,
        }
        if capabilities.output_schema is not None:
            task["output_schema"] = capabilities.output_schema
        manifest["task"] = task
        defaults = declaration.automation_defaults
        if defaults is not None and defaults.schedule is not None:
            v1_default = _v1_schedule_default(defaults.schedule)
            if v1_default is None:
                manifest["surfaces"] = [surface for surface in surfaces if surface != "schedule"]
                manifest.pop("task", None)
            else:
                schedule: dict[str, Any] = {"scope": "workspace", "default": v1_default}
                if defaults.params_schema is not None:
                    schedule["params_schema"] = defaults.params_schema
                manifest["schedule"] = schedule
    if declaration.entry_hints:
        manifest["entry_hints"] = [
            {"page_kinds": list(hint.page_kinds), "label": hint.label} for hint in declaration.entry_hints
        ]
    return manifest


def _v1_schedule_default(schedule: _BotSchedule) -> dict[str, Any] | None:
    """把 v2 周期映射为 v1 预填；v1 无法表达时返回 None。"""
    if schedule.every == "workdays":
        return None
    if schedule.times is not None and len(schedule.times) != 1:
        return None
    if schedule.every == "weekly":
        if not schedule.weekdays or len(schedule.weekdays) != 1:
            return None
        return {
            "every": "weekly",
            "at": schedule.at,
            "timezone": schedule.timezone,
            "weekday": schedule.weekdays[0],
        }
    return {"every": schedule.every, "at": schedule.at, "timezone": schedule.timezone}


def _validate_flat_params_schema(schema: _SchemaObject) -> None:
    """参数表单只消费一层对象中的标量或枚举。"""
    _validate_inline_schema(schema)
    root_keys = {"type", "properties", "required", "additionalProperties", "title", "description"}
    if schema.get("type") != "object" or schema.keys() - root_keys:
        raise ValueError("params_schema 必须声明扁平对象")
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        raise ValueError("params_schema 的 additionalProperties 只接受布尔值")

    field_keys = {
        "type",
        "title",
        "description",
        "default",
        "enum",
        "const",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
    }
    for name, field in schema.get("properties", {}).items():
        if not isinstance(field, dict) or field.keys() - field_keys:
            raise ValueError(f"参数 {name} 必须是简单字段声明")
        if "type" in field:
            if field["type"] not in ("string", "integer", "number", "boolean"):
                raise ValueError(f"参数 {name} 必须声明标量类型")
        elif "enum" not in field:
            raise ValueError(f"参数 {name} 必须声明类型或枚举")

        values = [field[key] for key in ("default", "const") if key in field] + field.get("enum", [])
        if not all(isinstance(value, str | int | float) for value in values):
            raise ValueError(f"参数 {name} 的默认值、常量和枚举只接受标量")


def _validate_json_size(value: dict) -> None:
    """限制紧凑 UTF-8 JSON 的大小，不含传输层空白。"""
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise BotDeclarationError("Bot 声明必须是有效的 UTF-8 JSON") from exc
    if len(encoded) > MAX_DECLARATION_BYTES:
        raise BotDeclarationError("Bot 声明不得超过 16 KiB")
