"""智能体清单 v1 的纯解析契约。"""

import json

import pytest
from yuxi.agents.manifest import AgentManifest, parse_agent_manifest, validate_headless_agent

pytestmark = pytest.mark.unit

_SCHEMA = "synlora-agent-manifest.v1"
_CAPABILITIES = ("tools", "skills", "preload_skills", "subagents", "mcps", "knowledges")


def _scheduled(**overrides: object) -> dict:
    """生成可覆盖字段的最小定时清单。"""
    return {
        "schema": _SCHEMA,
        "surfaces": ["chat", "schedule"],
        "task": {"requires_tools": ["research.read"]},
        "schedule": {},
        **overrides,
    }


def test_chat_manifest_defaults_and_uses_wire_schema_alias():
    """未声明其他入口时只提供对话，输出保留协议字段名。"""
    manifest = parse_agent_manifest({"schema": _SCHEMA})

    assert isinstance(manifest, AgentManifest)
    assert manifest.surfaces == ["chat"]
    assert manifest.model_dump(mode="json", by_alias=True, exclude_none=True) == {
        "schema": _SCHEMA,
        "surfaces": ["chat"],
    }
    assert parse_agent_manifest({"schema": _SCHEMA, "surfaces": []}).surfaces == []


def test_schedule_manifest_fills_defaults_and_round_trips():
    """默认周期、工作区范围和结果种类可经 wire 清单回读。"""
    raw = _scheduled(entry_hints=[{"page_kinds": ["research_chain"], "label": "巡检本课题"}])

    manifest = parse_agent_manifest(raw)
    wire = manifest.model_dump(mode="json", by_alias=True, exclude_none=True)

    assert wire == {
        **raw,
        "task": {"roles": [], "requires_tools": ["research.read"], "result_kind": "report"},
        "schedule": {"scope": "workspace", "default": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}},
    }
    assert parse_agent_manifest(wire) == manifest


@pytest.mark.parametrize("result_kind", ["findings", "report", "json"])
def test_builtin_task_role_does_not_require_schedule_settings(result_kind):
    """纯模型不判断角色信任或 Plane 工具档位是否可绑定。"""
    manifest = parse_agent_manifest(
        {
            "schema": _SCHEMA,
            "surfaces": ["schedule"],
            "task": {
                "requires_tools": ["future.read"],
                "roles": ["research_alert.action_match"],
                "result_kind": result_kind,
            },
        }
    )

    assert manifest.task.roles == ["research_alert.action_match"]
    assert manifest.task.result_kind == result_kind
    assert "schedule" not in manifest.model_dump(mode="json", by_alias=True, exclude_none=True)


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param({}, id="required-schema"),
        pytest.param({"schema": "synlora-agent-manifest.v2"}, id="unknown-version"),
        pytest.param({"schema": _SCHEMA, "system_prompt": "不公开"}, id="private-field"),
        pytest.param({"schema": _SCHEMA, "surfaces": ["webhook"]}, id="unknown-surface"),
        pytest.param({"schema": _SCHEMA, "surfaces": ["chat", "chat"]}, id="duplicate-surface"),
        pytest.param({"schema": _SCHEMA, "surfaces": "chat"}, id="invalid-surfaces-type"),
        pytest.param({"schema": _SCHEMA, "surfaces": ["schedule"]}, id="missing-task"),
        pytest.param({"schema": _SCHEMA, "task": {"requires_tools": ["research.read"]}}, id="task-without-surface"),
        pytest.param({"schema": _SCHEMA, "task": None}, id="null-task"),
        pytest.param({"schema": _SCHEMA, "schedule": {}}, id="settings-without-surface"),
        pytest.param(_scheduled(task={}), id="missing-tool-tier"),
        pytest.param(_scheduled(task={"requires_tools": []}), id="empty-tool-tiers"),
        pytest.param(_scheduled(task={"requires_tools": ["  "]}), id="blank-tool-tier"),
        pytest.param(_scheduled(task={"requires_tools": ["a", "a"]}), id="duplicate-tool-tier"),
        pytest.param(_scheduled(task={"requires_tools": [1]}), id="non-string-tool-tier"),
        pytest.param(_scheduled(task={"requires_tools": ["a"], "roles": ["r", "r"]}), id="duplicate-role"),
        pytest.param(_scheduled(task={"requires_tools": ["a"], "result_kind": "text"}), id="invalid-result-kind"),
        pytest.param(_scheduled(task={"requires_tools": ["a"], "tools": ["x"]}), id="unknown-task-field"),
        pytest.param(_scheduled(schedule={"scope": "project"}), id="invalid-scope"),
        pytest.param(_scheduled(schedule=None), id="null-schedule"),
        pytest.param(_scheduled(schedule={"params": {}}), id="unknown-schedule-field"),
        pytest.param(_scheduled(entry_hints=[{"page_kinds": ["x", "x"], "label": "推荐"}]), id="duplicate-page-kind"),
        pytest.param(_scheduled(entry_hints=[{"page_kinds": ["x"], "label": " "}]), id="blank-label"),
        pytest.param(
            _scheduled(entry_hints=[{"page_kinds": ["x"], "label": "推荐", "extra": 1}]), id="unknown-hint-field"
        ),
        pytest.param(_scheduled(schedule={"default": {"extra": 1}}), id="unknown-cadence-field"),
    ],
)
def test_manifest_rejects_invalid_fields(raw):
    """未知字段、版本、标识和互斥入口均不能发布。"""
    with pytest.raises(ValueError):
        parse_agent_manifest(raw)


@pytest.mark.parametrize(
    "cadence",
    [
        {"every": "hourly", "at": "00:00", "timezone": "UTC"},
        {"every": "weekly", "at": "23:59", "timezone": "America/New_York", "weekday": 7},
    ],
)
def test_schedule_preserves_valid_cadence(cadence):
    """保留有效周期、分钟、时区和星期。"""
    manifest = parse_agent_manifest(_scheduled(schedule={"default": cadence}))

    assert manifest.model_dump(mode="json", by_alias=True, exclude_none=True)["schedule"]["default"] == cadence


@pytest.mark.parametrize(
    "cadence",
    [
        {"every": "monthly"},
        {"at": "8:00"},
        {"at": "24:00"},
        {"at": "08:60"},
        {"at": "08:00\n"},
        {"timezone": "Asia/Not_A_Zone"},
        {"timezone": "+08:00"},
        {"timezone": "localtime"},
        pytest.param({"timezone": "x" * 300}, id="overlong-timezone"),
        {"weekday": 1},
        {"every": "weekly"},
        {"every": "weekly", "weekday": 0},
        {"every": "weekly", "weekday": 8},
        {"every": "weekly", "weekday": "1"},
        {"every": "weekly", "weekday": True},
    ],
)
def test_schedule_rejects_invalid_cadence(cadence):
    """拒绝非法时间和星期，不把布尔或字符串转为星期数字。"""
    with pytest.raises(ValueError):
        parse_agent_manifest(_scheduled(schedule={"default": cadence}))


def test_params_schema_preserves_flat_primitives_and_enum():
    """参数表单接受标量字段、枚举和默认值。"""
    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "default": "课题"},
            "lookback_days": {"type": "integer", "minimum": 1, "maximum": 30, "default": 7},
            "threshold": {"type": "number", "default": 0.5},
            "include_closed": {"type": "boolean", "default": False},
            "period": {"enum": ["last_week", "last_month"], "default": "last_week"},
        },
        "required": ["lookback_days"],
        "additionalProperties": False,
    }

    manifest = parse_agent_manifest(_scheduled(schedule={"params_schema": schema}))

    assert manifest.model_dump(mode="json", by_alias=True, exclude_none=True)["schedule"]["params_schema"] == schema


@pytest.mark.parametrize(
    "field",
    [
        {"type": "object", "properties": {"nested": {"type": "string"}}},
        {"type": "array", "items": {"type": "string"}},
        {"type": ["string", "null"]},
        {"type": "string", "default": ["nested"]},
        {"type": "string", "minLength": "1"},
        {"enum": [{"nested": "object"}]},
        {"enum": []},
        {"$ref": "https://example.invalid/params"},
        {"type": "string", "script": "not executed"},
        {},
    ],
)
def test_param_fields_reject_non_scalar_or_indirect_declarations(field):
    """不把嵌套、引用或脚本交给定时表单。"""
    schema = {"type": "object", "properties": {"query": field}}

    with pytest.raises(ValueError):
        parse_agent_manifest(_scheduled(schedule={"params_schema": schema}))


@pytest.mark.parametrize(
    "schema",
    [
        [],
        {"type": "string"},
        {"type": "object", "properties": []},
        {"type": "object", "additionalProperties": {"type": "array"}},
        {"type": "object", "required": ["x", "x"]},
    ],
)
def test_params_schema_requires_an_object_declaration(schema):
    """参数 schema 顶层描述对象，属性由名称映射到声明。"""
    with pytest.raises(ValueError):
        parse_agent_manifest(_scheduled(schedule={"params_schema": schema}))


def test_output_schema_preserves_nested_declarations_and_treats_property_names_as_data():
    """只检查 schema 位置，不把普通属性名和值当作指令。"""
    schema = {
        "type": "object",
        "properties": {"$ref": {"type": "array", "items": {"type": "string"}}},
        "required": ["$ref"],
        "default": {"$ref": ["普通值"]},
        "additionalProperties": False,
    }

    manifest = parse_agent_manifest(_scheduled(task={"requires_tools": ["research.read"], "output_schema": schema}))

    assert manifest.model_dump(mode="json", by_alias=True, exclude_none=True)["task"]["output_schema"] == schema


def test_output_schema_preserves_inline_alternatives():
    """支持内联组合，保留原始标量和布尔子声明。"""
    schema = {
        "anyOf": [{"type": ["string", "null"], "maxLength": 100}, {"type": "object", "additionalProperties": False}]
    }

    manifest = parse_agent_manifest(_scheduled(task={"requires_tools": ["research.read"], "output_schema": schema}))

    assert manifest.task.output_schema == schema


@pytest.mark.parametrize(
    "schema",
    [
        [],
        {"type": "object", "properties": {"nested": {"$ref": "https://example.invalid/output"}}},
        {"type": "array", "items": {"$dynamicRef": "https://example.invalid/output"}},
        {"type": "array", "items": {"$ref": "#"}},
        {"$schema": "https://example.invalid/dialect", "type": "object"},
        {"type": "object", "properties": {"nested": {"script": "not executed"}}},
        {"type": "string", "pattern": ".*"},
        {"type": "object", "properties": {"nested": "string"}},
        {"type": "array", "items": [{"type": "string"}]},
        {"type": "not-a-json-schema-type"},
        {"allOf": []},
        {"required": ["item", "item"]},
    ],
)
def test_output_schema_rejects_invalid_or_unsafe_inline_shape(schema):
    """结果声明可嵌套，但不能启用引用、脚本或畸形子声明。"""
    with pytest.raises(ValueError):
        parse_agent_manifest(_scheduled(task={"requires_tools": ["research.read"], "output_schema": schema}))


def test_output_schema_rejects_excessively_deep_declarations():
    """体积很小的声明也不能无限嵌套。"""
    schema = {"type": "string"}
    for _ in range(40):
        schema = {"type": "array", "items": schema}

    with pytest.raises(ValueError, match="嵌套"):
        parse_agent_manifest(_scheduled(task={"requires_tools": ["research.read"], "output_schema": schema}))


def test_manifest_size_limit_counts_utf8_bytes():
    """规范的紧凑 JSON 上限包含边界值，按字节而非字符计。"""
    raw = {"schema": _SCHEMA, "surfaces": ["chat"], "entry_hints": [{"page_kinds": ["research_chain"], "label": ""}]}
    overhead = len(json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    characters, remainder = divmod(16 * 1024 - overhead, 3)
    label = "研" * characters + "x" * remainder
    raw["entry_hints"][0]["label"] = label

    assert len(json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) == 16 * 1024
    assert parse_agent_manifest(raw).entry_hints[0].label == label

    raw["entry_hints"][0]["label"] += "x"
    with pytest.raises(ValueError, match="16 KiB"):
        parse_agent_manifest(raw)


def test_defaults_must_not_make_the_published_manifest_exceed_the_limit():
    """即使原始输入未超限，补默认值后的发布清单也必须有界。"""
    raw = {"schema": _SCHEMA, "entry_hints": [{"page_kinds": ["research_chain"], "label": ""}]}
    overhead = len(json.dumps(raw, separators=(",", ":")))
    raw["entry_hints"][0]["label"] = "x" * (16 * 1024 - overhead)

    assert len(json.dumps(raw, separators=(",", ":"))) == 16 * 1024
    with pytest.raises(ValueError, match="16 KiB"):
        parse_agent_manifest(raw)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), {"not-json"}, "\ud800"])
def test_manifest_rejects_non_json_values(value):
    """无法作为标准 UTF-8 JSON 发布的值统一报 ValueError。"""
    raw = _scheduled(task={"requires_tools": ["research.read"], "output_schema": {"const": value}})

    with pytest.raises(ValueError):
        parse_agent_manifest(raw)


def test_headless_validator_accepts_missing_or_empty_capabilities():
    """人设可保留，六个能力配置只允许缺省或空数组。"""
    assert validate_headless_agent(backend_id="ChatbotAgent", context={"system_prompt": "巡检"}) is None
    assert validate_headless_agent(backend_id="ChatbotAgent", context=dict.fromkeys(_CAPABILITIES, [])) is None


def test_headless_validator_rejects_subagent_backend():
    """没有配置能力的子智能体也不能无人值守。"""
    with pytest.raises(ValueError, match="ChatbotAgent"):
        validate_headless_agent(backend_id="SubAgentBackend", context={})


@pytest.mark.parametrize("capability", _CAPABILITIES)
def test_headless_validator_rejects_each_configured_capability(capability):
    """六个能力字段中任意一个配置了值都应拒绝。"""
    with pytest.raises(ValueError, match=capability):
        validate_headless_agent(backend_id="ChatbotAgent", context={capability: ["configured"]})


@pytest.mark.parametrize("value", [None, {}, "", False, 0, ()])
def test_headless_validator_rejects_falsey_values_other_than_empty_arrays(value):
    """不能把 null、空映射等错误类型误认为未配置。"""
    with pytest.raises(ValueError, match="tools"):
        validate_headless_agent(backend_id="ChatbotAgent", context={"tools": value})
