"""Synlora 智能体清单 v1 的本地解析。"""

import json
from typing import Annotated, Literal, Self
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

_MAX_MANIFEST_BYTES = 16 * 1024


class AgentManifestError(ValueError):
    """清单或无人值守配置不符合协议。"""


class _ManifestModel(BaseModel):
    """所有清单字段均按原始 JSON 类型解析。"""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    @field_validator("*", mode="before")
    @classmethod
    def _reject_null(cls, value: object) -> object:
        """可选字段应省略，不用 null 表示未声明。"""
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


class _Task(_ManifestModel):
    """任务声明；角色信任和档位展开由调用方处理。"""

    roles: _Identifiers = Field(default_factory=list)
    requires_tools: _Identifiers = Field(min_length=1)
    result_kind: Literal["findings", "report", "json"] = "report"
    output_schema: _SchemaObject | None = None

    @field_validator("output_schema")
    @classmethod
    def _validate_output_schema(cls, schema: _SchemaObject) -> _SchemaObject:
        """只检查结果 schema 的内联声明。"""
        _validate_inline_schema(schema)
        return schema


class _ScheduleDefault(_ManifestModel):
    """定时计划的预填周期。"""

    every: Literal["hourly", "daily", "weekly"] = "daily"
    at: str = Field(default="08:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    timezone: str = "Asia/Shanghai"
    weekday: int | None = Field(default=None, ge=1, le=7)

    @model_validator(mode="after")
    def _validate_weekday(self) -> Self:
        """每周必须填写星期；其他周期禁止填写。"""
        if (self.every == "weekly") != (self.weekday is not None):
            raise ValueError("weekday 仅在每周周期中填写，且每周必填")
        return self

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        """只接受 IANA 时区，不接受系统本地时钟别名。"""
        if value in {"localtime", "posixrules"} or value.startswith(("posix/", "right/")):
            raise ValueError("timezone 必须是 IANA 时区")
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError, OSError) as exc:
            raise ValueError("timezone 必须是 IANA 时区") from exc
        return value


class _Schedule(_ManifestModel):
    """Dock 可配置的工作区定时计划。"""

    scope: Literal["workspace"] = "workspace"
    default: _ScheduleDefault = Field(default_factory=_ScheduleDefault)
    params_schema: _SchemaObject | None = None
    # 平台管理员发布时写入；存量声明没有这个标记，不进入发布目录。只存库，不进目录。
    approved: bool = Field(default=False, exclude=True)

    @field_validator("params_schema")
    @classmethod
    def _validate_params_schema(cls, schema: _SchemaObject) -> _SchemaObject:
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
        return schema


class _EntryHint(_ManifestModel):
    """只影响相关页面入口排序的提示。"""

    page_kinds: _Identifiers
    label: _NonBlankText


class AgentManifest(_ManifestModel):
    """用于发布的智能体能力声明，不授予权限。"""

    schema_id: Literal["synlora-agent-manifest.v1"] = Field(alias="schema")
    surfaces: Annotated[list[Literal["chat", "schedule"]], AfterValidator(_unique_identifiers)] = Field(
        default_factory=lambda: ["chat"]
    )
    task: _Task | None = None
    schedule: _Schedule | None = None
    entry_hints: list[_EntryHint] | None = None

    @model_validator(mode="after")
    def _validate_surfaces(self) -> Self:
        """未暴露任务入口时不允许声明任务或定时配置。"""
        if "schedule" in self.surfaces:
            if self.task is None:
                raise ValueError("schedule 入口必须声明 task")
        elif self.task is not None or self.schedule is not None:
            raise ValueError("只有 schedule 入口可以声明 task 或 schedule 配置")
        return self


def parse_agent_manifest(raw: dict) -> AgentManifest:
    """解析并验证待发布的智能体清单。"""
    _validate_json_size(raw)
    try:
        manifest = AgentManifest.model_validate(raw)
    except ValidationError as exc:
        raise AgentManifestError(str(exc)) from exc
    _validate_json_size(manifest.model_dump(mode="json", by_alias=True, exclude_none=True))
    return manifest


def validate_headless_agent(*, backend_id: str, context: dict) -> None:
    """拒绝非主智能体或具备自带能力的无人值守配置。"""
    if backend_id != "ChatbotAgent":
        raise AgentManifestError("无人值守智能体必须使用 ChatbotAgent 后端")
    if not isinstance(context, dict):
        raise AgentManifestError("无人值守智能体的 context 必须是对象")
    for key in ("tools", "skills", "preload_skills", "subagents", "mcps", "knowledges"):
        value = context.get(key, [])
        if not isinstance(value, list) or value:
            raise AgentManifestError(f"无人值守智能体的 {key} 必须缺省或为空数组")


def _validate_json_size(value: dict) -> None:
    """限制紧凑 UTF-8 JSON 的大小，不含传输层空白。"""
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise AgentManifestError("清单必须是有效的 UTF-8 JSON") from exc
    if len(encoded) > _MAX_MANIFEST_BYTES:
        raise AgentManifestError("清单不得超过 16 KiB")


def _validate_inline_schema(schema: JsonValue, depth: int = 0) -> None:
    """只遍历有限的内联声明位置；不校验参数或结果数据。"""
    if depth > 32:
        raise ValueError("schema 的嵌套深度不得超过 32")
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise ValueError("内联子声明必须是对象或布尔值")

    for key, value in schema.items():
        match key:
            case "properties" if isinstance(value, dict):
                for child in value.values():
                    _validate_inline_schema(child, depth + 1)
            case "items" | "additionalProperties" | "contains" | "not":
                _validate_inline_schema(value, depth + 1)
            case "allOf" | "anyOf" | "oneOf" | "prefixItems" if isinstance(value, list) and value:
                for child in value:
                    _validate_inline_schema(child, depth + 1)
            case "type":
                types = value if isinstance(value, list) else [value]
                allowed = ("object", "array", "string", "integer", "number", "boolean", "null")
                if not types or any(item not in allowed for item in types):
                    raise ValueError("schema 的 type 无效")
                _unique_identifiers(types)
            case "required" if isinstance(value, list) and all(isinstance(item, str) for item in value):
                _unique_identifiers(value)
            case "title" | "description" if isinstance(value, str):
                pass
            case "minimum" | "maximum" | "exclusiveMinimum" | "exclusiveMaximum" | "multipleOf" if type(value) in (
                int,
                float,
            ):
                pass
            case "minLength" | "maxLength" | "minItems" | "maxItems" | "minProperties" | "maxProperties" if (
                type(value) is int and value >= 0
            ):
                pass
            case "uniqueItems" if isinstance(value, bool):
                pass
            case "enum" if isinstance(value, list) and value:
                pass
            case "default" | "const":
                pass
            case _:
                raise ValueError(f"不支持或无效的内联 schema 关键字：{key}")
