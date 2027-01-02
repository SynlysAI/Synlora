"""任务简报表单的目录投影、只读解析与失败关闭测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yuxi.services import bot_collaboration_client, bot_task_brief_service
from yuxi.services.bot_capability_runtime import parse_catalog
from yuxi.services.bot_errors import BotError
from yuxi.services.bot_run_contract_service import (
    CURRENT_THREAD_ARTIFACT_OBJECT_ID,
    bind_current_thread_artifact,
    collaboration_requires_plane_contract,
)


def _descriptor(**changes) -> dict:
    payload = {
        "capability_id": "plane.report.save_draft",
        "version": "1",
        "provider": "plane",
        "protocol_version": 1,
        "title": "保存报告草稿",
        "description": "保存完整正文。",
        "action_key": "report.save_draft",
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["body_markdown"],
            "properties": {
                "body_markdown": {
                    "type": "string",
                    "title": "正文",
                    "minLength": 1,
                    "maxLength": 50000,
                }
            },
        },
        "target_kinds": ["periodic_report"],
        "delivery_kinds": ["DOMAIN_OBJECT"],
        "required_confirmation_rules": [],
        "risk": "medium",
        "reversible": True,
        "unattended_policy": "approval_required",
        "lifecycle": "active",
        "policy_id": "plane.report.v1",
    }
    payload.update(changes)
    return payload


def _catalog(*descriptors: dict):
    return parse_catalog(
        {
            "schema_version": "plane-bot-capability-catalog.v1",
            "catalog_revision": "catalog-rev-1",
            "capabilities": list(descriptors or (_descriptor(),)),
        }
    )


def _instance(*, params_schema: dict | None = None) -> SimpleNamespace:
    defaults = {"params_schema": params_schema} if params_schema is not None else {}
    return SimpleNamespace(
        id="11111111-1111-4111-8111-111111111111",
        manifest_snapshot={"automation_defaults": defaults},
        plane_workspace_id="22222222-2222-4222-8222-222222222222",
    )


def _report_ref(version: str = "report-v1") -> dict:
    return {
        "provider": "plane",
        "kind": "periodic_report",
        "object_id": "33333333-3333-4333-8333-333333333333",
        "version": version,
    }


def _delivery_ref(version: str = "report-v1") -> dict:
    return {
        "provider": "plane",
        "kind": "DOMAIN_OBJECT",
        "object_id": _report_ref()["object_id"],
        "version": version,
    }


def test_directory_projects_form_fields_without_exposing_raw_input_schema():
    """五节表单保留目录能力和不可用原因，原始输入 Schema 不进入响应。"""
    payload = bot_task_brief_service.build_task_brief_directory(
        _instance(
            params_schema={
                "type": "object",
                "required": ["lookback_days"],
                "properties": {
                    "lookback_days": {
                        "type": "integer",
                        "title": "回看天数",
                        "minimum": 1,
                        "maximum": 30,
                    }
                },
            }
        ),
        _catalog(
            _descriptor(),
            _descriptor(
                capability_id="plane.chain_task.create",
                title="创建任务",
                action_key="chain_task.create",
                target_kinds=[],
                delivery_kinds=[],
                lifecycle="retired",
                policy_id="plane.chain-task.v1",
            ),
        ),
        surface="dispatch",
    )

    assert set(payload) >= {
        "scope",
        "target",
        "delivery",
        "time_window",
        "write_policy",
    }
    assert payload["scope"]["available"] is True
    assert payload["target"]["available"] is False
    assert payload["delivery"]["available"] is False
    assert payload["scope"]["options"][0]["key"] == "responsible"
    assert payload["time_window"]["available"] is True
    assert payload["time_window"]["fields"] == [
        {
            "key": "lookback_days",
            "label": "回看天数",
            "description": "",
            "type": "integer",
            "required": True,
            "choices": [],
            "minimum": 1,
            "maximum": 30,
        }
    ]
    by_id = {item["capability_id"]: item for item in payload["write_policy"]["items"]}
    assert by_id["plane.report.save_draft"]["input_fields"][0] == {
        "key": "body_markdown",
        "label": "正文",
        "description": "",
        "type": "string",
        "required": True,
        "choices": [],
        "min_length": 1,
        "max_length": 50000,
    }
    assert by_id["plane.chain_task.create"]["available"] is False
    assert by_id["plane.chain_task.create"]["reason_code"] == "capability_unavailable"
    rendered = str(payload)
    assert "input_schema" not in rendered
    assert "additionalProperties" not in rendered


def test_time_window_without_manifest_schema_returns_stable_reason():
    """时间窗只有清单声明时才出现，缺失时返回稳定原因而不是空表单。"""
    payload = bot_task_brief_service.build_task_brief_directory(
        _instance(),
        _catalog(),
        surface="dispatch",
    )
    assert payload["time_window"] == {
        "available": False,
        "reason_code": "time_window_not_declared",
        "reason": "当前 Bot 没有声明时间窗或运行参数。",
        "fields": [],
    }


def test_external_form_labels_reject_absolute_paths():
    """目录与输入字段的展示文本不能夹带宿主机路径。"""
    payload = bot_task_brief_service.build_task_brief_directory(
        _instance(),
        _catalog(
            _descriptor(
                title="见《/workspace/secret/report.md》",
                description="见“/workspace/secret/a.md”",
                action_key="plane:///workspace/secret/action",
                target_kinds=["periodic_report", "~/secret/kind", "见！/workspace/secret/kind"],
                required_confirmation_rules=[
                    "见（file:///workspace/secret/rule）",
                    "路径 |/workspace/secret/rule|",
                ],
                input_schema={
                    "type": "object",
                    "properties": {
                        "body": {
                            "type": "string",
                            "title": "见。/workspace/secret/body.md",
                            "description": "见：\\\\host\\share\\old.md",
                            "enum": ["正常值", "~/secret/choice", "\\\\host\\share\\uri"],
                            "default": '见"/workspace/secret/default"',
                        },
                        "punctuation": {
                            "type": "string",
                            "title": "`/workspace/secret/body.md`",
                            "description": "见？/workspace/secret/description.md；见、/workspace/secret/other.md",
                        },
                    },
                },
            )
        ),
        surface="dispatch",
    )
    item = payload["write_policy"]["items"][0]
    assert item["title"] == "plane.report.save_draft"
    assert item["description"] == ""
    assert item["action_key"] == ""
    assert item["available"] is False
    assert item["target_kinds"] == ["periodic_report"]
    assert item["required_confirmation_rules"] == []
    assert item["input_fields"][0]["label"] == "body"
    assert item["input_fields"][0]["description"] == ""
    assert item["input_fields"][0]["choices"] == ["正常值"]
    assert "default" not in item["input_fields"][0]
    assert item["input_fields"][1]["label"] == "punctuation"
    assert item["input_fields"][1]["description"] == ""
    assert "/workspace/secret" not in str(payload)
    assert "~/secret" not in str(payload)
    assert "host\\share" not in str(payload)


@pytest.mark.asyncio
async def test_external_resolution_text_rejects_absolute_paths(monkeypatch):
    """范围、目标和游标中的外部文本同样不能回显宿主机路径。"""
    target = _report_ref()

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [
                {
                    **target,
                    "reasons": ["responsible", "见“/workspace/secret/reason”"],
                    "valid_until": "见《/workspace/secret/deadline》",
                }
            ],
            "truncated": True,
            "next_cursor": "见：\\\\host\\share\\cursor",
        }

    async def resolve_target(_db, **_kwargs):
        return {
            "status": "resolved",
            "target": target,
            "candidates": [
                {
                    "ref": target,
                    "label": "年度报告",
                    "status": "见。/workspace/secret/status",
                }
            ],
            "truncated": False,
        }

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="dispatch",
        catalog=_catalog(),
        catalog_reason_code="",
        payload={"target": target},
    )

    assert result["scope"]["resolved"]["objects"][0]["reasons"] == ["responsible"]
    assert result["scope"]["resolved"]["objects"][0]["valid_until"] is None
    assert result["scope"]["resolved"]["next_cursor"] is None
    assert result["target"]["groups"][0]["choices"][0]["status"] == ""
    assert result["target"]["selected"]["status"] == "resolved"
    assert "/workspace/secret" not in str(result)
    assert "host\\share" not in str(result)


def test_draft_normalization_rejects_unknown_fields_and_non_scalar_params():
    """草稿只能携带白名单字段和标量参数。"""
    with pytest.raises(BotError) as unknown:
        bot_task_brief_service.normalize_task_brief_draft({"prompt": "secret"})
    assert unknown.value.code == "bot_collaboration_invalid_request"

    with pytest.raises(BotError) as nested:
        bot_task_brief_service.normalize_task_brief_draft({"params": {"window": {"start": "x"}}})
    assert nested.value.code == "bot_automation_invalid"

    with pytest.raises(BotError) as delivery:
        bot_task_brief_service.normalize_task_brief_draft({"delivery": {"kind": "UNKNOWN"}})

    with pytest.raises(BotError) as host_path:
        bot_task_brief_service.normalize_task_brief_draft(
            {"delivery": {"kind": "PROJECT_FILE", "path": "file:///workspace/secret/report.md"}}
        )
    assert host_path.value.code == "bot_collaboration_invalid_request"

    with pytest.raises(BotError) as host_param:
        bot_task_brief_service.normalize_task_brief_draft({"params": {"note": "见 /workspace/secret/report.md"}})
    assert host_param.value.code == "bot_automation_invalid"
    assert delivery.value.code == "bot_collaboration_delivery_not_allowed"


@pytest.mark.asyncio
async def test_resolve_uses_plane_scope_target_and_delivery_without_writing(monkeypatch):
    """选择报告或任务能力时，预览通过 Plane 解析引用并返回可提交结果。"""
    calls: list[tuple[str, dict]] = []
    target = _report_ref()

    async def resolve_scope(_db, *, user, workspace_id, payload):
        calls.append(("scope", payload))
        assert user.uid == "u1"
        assert workspace_id == "22222222-2222-4222-8222-222222222222"
        return {
            "provider": "plane",
            "relation_modes": payload.get("relation_modes") or ["responsible", "mentor"],
            "objects": [
                {
                    **target,
                    "reasons": ["responsible"],
                    "valid_until": None,
                }
            ],
            "truncated": False,
            "next_cursor": None,
        }

    async def resolve_target(_db, *, user, workspace_id, payload):
        calls.append(("target", payload))
        candidate = {
            "ref": target,
            "label": "年度报告",
            "status": "DRAFT",
        }
        if payload.get("object_id"):
            return {
                "status": "resolved",
                "kind": payload["kind"],
                "target": target,
                "candidates": [candidate],
                "truncated": False,
            }
        return {
            "status": "resolved",
            "kind": payload["kind"],
            "target": target,
            "candidates": [candidate],
            "truncated": False,
        }

    async def resolve_delivery(_db, *, user, workspace_id, payload):
        calls.append(("delivery", payload))
        assert payload == {
            "kind": "DOMAIN_OBJECT",
            "object_kind": "periodic_report",
            "object_id": target["object_id"],
        }
        return {
            "status": "resolved",
            "delivery": _delivery_ref(),
            "writable": True,
        }

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", resolve_delivery)

    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="automation",
        catalog=_catalog(
            _descriptor(),
            _descriptor(
                capability_id="plane.chain_task.create",
                title="创建任务",
                action_key="chain_task.create",
                target_kinds=["research_chain"],
                delivery_kinds=["DOMAIN_OBJECT"],
                policy_id="plane.chain-task.v1",
            ),
        ),
        catalog_reason_code="",
        payload={
            "scope": {"relation_modes": ["responsible"]},
            "target": target,
            "delivery": {"kind": "DOMAIN_OBJECT"},
            "declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}],
        },
    )

    assert result["can_submit"] is True, result["errors"]
    assert result["target"]["selected"]["object_id"] == target["object_id"]
    assert result["delivery"]["resolved"]["delivery"] == _delivery_ref()
    assert result["write_policy"]["items"][0]["selected"] is True
    assert {name for name, _ in calls} == {"scope", "target", "delivery"}
    assert [payload["kind"] for name, payload in calls if name == "target"] == [
        "periodic_report",
        "periodic_report",
    ]
    assert result["scope"]["resolved"]["object_count"] == 1


@pytest.mark.asyncio
async def test_resolve_reports_changed_target_and_delivery_instead_of_reselecting(monkeypatch):
    """旧目标和旧交付引用发生变化时失败关闭，不静默替换成新版本。"""
    current = _report_ref("report-v2")

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def resolve_target(_db, **_kwargs):
        return {
            "status": "resolved",
            "target": current,
            "candidates": [{"ref": current, "label": "年度报告", "status": "DRAFT"}],
            "truncated": False,
        }

    async def resolve_delivery(_db, **_kwargs):
        return {
            "status": "resolved",
            "delivery": _delivery_ref("report-v2"),
            "writable": True,
        }

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", resolve_delivery)

    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="dispatch",
        catalog=_catalog(),
        catalog_reason_code="",
        payload={
            "scope": {"relation_modes": ["responsible"]},
            "target": _report_ref("report-v1"),
            "delivery": {
                "kind": "DOMAIN_OBJECT",
                "delivery_ref": _delivery_ref("report-v1"),
            },
            "declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}],
        },
    )

    assert result["can_submit"] is False
    assert result["target"]["selected"] is None
    assert any(
        item["section"] == "target" and item["reason_code"] == "bot_collaboration_target_changed"
        for item in result["errors"]
    )


@pytest.mark.asyncio
async def test_capability_without_target_does_not_request_targets(monkeypatch):
    """没有目标要求的能力不显示目标配置，也不读取目标目录。"""
    target_calls = 0

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def resolve_target(*_args, **_kwargs):
        nonlocal target_calls
        target_calls += 1
        raise AssertionError("不应读取目标")

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)

    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="dispatch",
        catalog=_catalog(_descriptor(target_kinds=[], delivery_kinds=[])),
        catalog_reason_code="",
        payload={"declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}]},
    )

    assert target_calls == 0
    assert result["target"]["available"] is False
    assert result["target"]["reason_code"] == "target_not_required"
    assert result["delivery"]["available"] is True
    assert [item["kind"] for item in result["delivery"]["kinds"]] == ["THREAD_ARTIFACT"]
    assert result["can_submit"] is True


@pytest.mark.asyncio
async def test_unavailable_selected_capability_and_invalid_params_block_submission(monkeypatch):
    """不可用能力和非法时间窗参数都保留原因并阻止继续。"""

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(
            params_schema={
                "type": "object",
                "required": ["source_period_key"],
                "properties": {
                    "source_period_key": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 8,
                    }
                },
            }
        ),
        surface="dispatch",
        catalog=_catalog(_descriptor(capability_id="plane.retired", lifecycle="retired")),
        catalog_reason_code="",
        payload={
            "declared_capabilities": [{"capability_id": "plane.retired", "version": "1"}],
            "params": {"source_period_key": ""},
        },
    )

    assert result["can_submit"] is False
    assert any(item["section"] == "write_policy" for item in result["errors"])
    assert any(item["section"] == "time_window" for item in result["errors"])

    ranged = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(
            params_schema={
                "type": "object",
                "properties": {
                    "lookback_days": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 30,
                    }
                },
            }
        ),
        surface="dispatch",
        catalog=_catalog(_descriptor(target_kinds=[], delivery_kinds=[])),
        catalog_reason_code="",
        payload={"params": {"lookback_days": 31}},
    )
    assert ranged["can_submit"] is True
    assert ranged["selection"]["params"]["lookback_days"] == 30
    assert not any(item["section"] == "time_window" for item in ranged["errors"])


@pytest.mark.asyncio
async def test_selected_capability_requires_matching_target_and_delivery(monkeypatch):
    """声明能力后缺少目标或交付时阻止提交，不把空白选择交给运行层再失败。"""

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def resolve_target(_db, **_kwargs):
        return {
            "status": "resolved",
            "candidates": [],
            "truncated": False,
        }

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)

    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="dispatch",
        catalog=_catalog(),
        catalog_reason_code="",
        payload={"declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}]},
    )

    assert result["can_submit"] is False
    assert any(item["section"] == "target" and item["reason_code"] == "target_required" for item in result["errors"])
    assert any(
        item["section"] == "delivery" and item["reason_code"] == "delivery_required" for item in result["errors"]
    )


@pytest.mark.asyncio
async def test_existing_thread_artifact_survives_automation_parameter_edit(monkeypatch):
    """已有自动化的对话产物绑定不因只改时间参数而被要求重新解析。"""

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def resolve_target(_db, **_kwargs):
        return {
            "status": "no_match",
            "candidates": [],
            "truncated": False,
        }

    async def fail_delivery(*_args, **_kwargs):
        raise AssertionError("已有 Thread 产物不应重新请求 Plane 交付解析")

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", fail_delivery)

    thread_ref = {
        "provider": "synlora",
        "kind": "THREAD_ARTIFACT",
        "object_id": "thread-1",
        "version": "1",
    }
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(
            params_schema={
                "type": "object",
                "properties": {"lookback_days": {"type": "integer", "default": 7}},
            }
        ),
        surface="automation",
        catalog=_catalog(),
        catalog_reason_code="",
        payload={
            "delivery": {"kind": "THREAD_ARTIFACT", "delivery_ref": thread_ref},
            "params": {"lookback_days": 14},
        },
        saved_task_brief={"delivery": thread_ref},
    )

    assert result["can_submit"] is True
    assert result["delivery"]["resolved"]["delivery"] == thread_ref


@pytest.mark.asyncio
async def test_new_automation_can_select_runtime_bound_thread_artifact(monkeypatch):
    """新自动化默认可选当前对话产物，保存前只返回稳定占位并由运行层绑定 Thread。"""

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def fail_target(*_args, **_kwargs):
        raise AssertionError("Thread 产物不应读取目标目录")

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", fail_target)

    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="automation",
        catalog=_catalog(
            _descriptor(
                target_kinds=[],
                delivery_kinds=["THREAD_ARTIFACT"],
            )
        ),
        catalog_reason_code="",
        payload={"delivery": {"kind": "THREAD_ARTIFACT"}},
    )

    assert result["can_submit"] is True
    assert result["delivery"]["resolved"]["delivery"] == {
        "provider": "synlora",
        "kind": "THREAD_ARTIFACT",
        "object_id": CURRENT_THREAD_ARTIFACT_OBJECT_ID,
        "version": "1",
    }
    bound = bind_current_thread_artifact(
        {"delivery": result["delivery"]["resolved"]["delivery"]},
        "thread-real",
    )
    assert bound["delivery"]["object_id"] == "thread-real"
    rebound = bind_current_thread_artifact(
        {
            "delivery": {
                "provider": "synlora",
                "kind": "THREAD_ARTIFACT",
                "object_id": "other-thread",
                "version": "1",
            }
        },
        "thread-real",
        only_placeholder=False,
    )
    assert rebound["delivery"]["object_id"] == "thread-real"
    assert collaboration_requires_plane_contract(bound) is False
    assert collaboration_requires_plane_contract({**bound, "scope": {"relation_modes": ["responsible"]}}) is True


@pytest.mark.asyncio
async def test_unknown_declared_capability_blocks_and_does_not_fall_back(monkeypatch):
    """目录之外的能力必须报错，不能静默回退到其他可用能力。"""

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def fail_target(*_args, **_kwargs):
        raise AssertionError("目录中的能力不应触发目标读取")

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", fail_target)
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="dispatch",
        catalog=_catalog(),
        catalog_reason_code="",
        payload={"declared_capabilities": [{"capability_id": "plane.removed", "version": "1"}]},
    )

    assert result["can_submit"] is False
    assert any(
        item["section"] == "write_policy" and item["reason_code"] == "capability_unavailable"
        for item in result["errors"]
    )
    assert result["target"]["available"] is False


@pytest.mark.asyncio
async def test_delivery_response_kind_must_match_selected_kind(monkeypatch):
    """Plane 返回的交付类型与用户选择不一致时必须失败关闭。"""
    target = _report_ref()
    misdirected = {
        "provider": "plane",
        "kind": "PROJECT_FILE",
        "object_id": "encoded-file",
        "version": "v1",
    }

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def resolve_target(_db, **_kwargs):
        return {"status": "resolved", "target": target, "candidates": [], "truncated": False}

    async def resolve_delivery(_db, **_kwargs):
        return {"status": "resolved", "delivery": misdirected}

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", resolve_delivery)
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="dispatch",
        catalog=_catalog(_descriptor(delivery_kinds=["DOMAIN_OBJECT", "PROJECT_FILE"])),
        catalog_reason_code="",
        payload={
            "target": target,
            "delivery": {"kind": "DOMAIN_OBJECT"},
        },
    )

    assert result["can_submit"] is False
    assert result["delivery"]["resolved"]["delivery"] is None
    assert any(
        item["section"] == "delivery" and item["reason_code"] == "bot_collaboration_target_changed"
        for item in result["errors"]
    )


@pytest.mark.asyncio
async def test_existing_project_file_delivery_is_preserved_without_path(monkeypatch):
    """已有项目文件绑定在未改路径时沿用原引用，不要求用户猜回规范路径。"""
    target = _report_ref()
    changed_target = _report_ref("report-v2")
    delivery_ref = {
        "provider": "plane",
        "kind": "PROJECT_FILE",
        "object_id": "encoded-file",
        "version": "commit-1",
    }

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def fail_delivery(*_args, **_kwargs):
        raise AssertionError("未修改的项目文件绑定不应重新解析")

    selected_calls = []

    async def resolve_target(_db, *, payload, **_kwargs):
        if not payload.get("object_id"):
            return {"status": "no_match", "candidates": [], "truncated": False}
        selected_calls.append(payload["object_id"])
        selected = target if len(selected_calls) == 1 else changed_target
        return {
            "status": "resolved",
            "target": selected,
            "candidates": [],
            "truncated": False,
        }

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_target", resolve_target)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", fail_delivery)
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="automation",
        catalog=_catalog(_descriptor(target_kinds=["periodic_report"], delivery_kinds=["PROJECT_FILE"])),
        catalog_reason_code="",
        payload={"target": target, "delivery": {"kind": "PROJECT_FILE", "delivery_ref": delivery_ref}},
        saved_task_brief={"target": target, "delivery": delivery_ref},
    )

    assert result["can_submit"] is True, result["errors"]
    assert result["delivery"]["resolved"]["delivery"] == delivery_ref
    assert result["delivery"]["resolved"]["binding_label"] == "沿用已绑定的项目文件位置"

    changed = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="automation",
        catalog=_catalog(_descriptor(target_kinds=["periodic_report"], delivery_kinds=["PROJECT_FILE"])),
        catalog_reason_code="",
        payload={"target": changed_target, "delivery": {"kind": "PROJECT_FILE", "delivery_ref": delivery_ref}},
        saved_task_brief={"target": target, "delivery": delivery_ref},
    )

    assert changed["can_submit"] is False
    assert changed["delivery"]["resolved"]["delivery"] is None
    assert any(
        item["section"] == "delivery" and item["reason_code"] == "delivery_path_required" for item in changed["errors"]
    )


@pytest.mark.asyncio
async def test_unsaved_delivery_reference_cannot_bypass_resolution(monkeypatch):
    """请求伪造的旧交付引用不能绕过 Plane 解析。"""

    async def resolve_scope(_db, **_kwargs):
        return {
            "provider": "plane",
            "relation_modes": ["responsible"],
            "objects": [],
            "truncated": False,
            "next_cursor": None,
        }

    async def fail_delivery(*_args, **_kwargs):
        raise AssertionError("未保存的引用不应被当作已解析")

    monkeypatch.setattr(bot_collaboration_client, "resolve_scope", resolve_scope)
    monkeypatch.setattr(bot_collaboration_client, "resolve_delivery", fail_delivery)
    result = await bot_task_brief_service.resolve_task_brief_form(
        object(),
        user=SimpleNamespace(uid="u1"),
        instance=_instance(),
        surface="automation",
        catalog=_catalog(_descriptor(target_kinds=[], delivery_kinds=["PROJECT_FILE"])),
        catalog_reason_code="",
        payload={
            "delivery": {
                "kind": "PROJECT_FILE",
                "delivery_ref": {
                    "provider": "plane",
                    "kind": "PROJECT_FILE",
                    "object_id": "forged-file",
                    "version": "forged",
                },
            }
        },
    )

    assert result["can_submit"] is False
    assert result["delivery"]["resolved"] is None
    assert any(
        item["section"] == "delivery" and item["reason_code"] == "bot_collaboration_delivery_unverified"
        for item in result["errors"]
    )
