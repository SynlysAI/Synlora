"""Plane 研究提案：工具结果解析、事件投影与开关门控。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from yuxi.services import plane_session_compat_service as compat
from yuxi.services.plane_proposal_service import (
    OPERATION_EVENT,
    parse_research_operation,
    research_operation_payload,
)

OPERATION = {
    "schema_version": "unified-mcp.v1",
    "operation_id": "6f1f6f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a",
    "node_id": "8a1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a",
    "chain_id": "9b1d5f6a-6f6a-4f6a-9f6a-6f6a6f6a6f6a",
    "action": "create_task",
    "payload": {"title": "补传阶段 07 原始数据", "instruction": "上传两份原始数据并关联实验"},
    "source_refs": [{"kind": "report", "id": "r1", "usage": "metadata"}],
    "preconditions": {"chain": "digest"},
    "proposal_hash": "h1",
    "status": "PROPOSED",
    "expires_at": "2026-12-12T13:00:00+00:00",
    "effects": "Changes one target",
    "parent": {"domain": "research", "object_type": "ResearchChainNode", "workspace_slug": "demo", "id": "n1"},
    "name": "create_task",
    "url": "http://plane.test/demo/research/chains/x/",
    "allowed_actions": ["get_research_operation", "execute_research_operation"],
    "execution_mode": "proposal",
}


def test_parse_research_operation_accepts_only_proposal_projections():
    """只认带操作号的提案投影；失败结果、非对象与缺操作号的结果都不投影。"""
    assert parse_research_operation(json.dumps(OPERATION)) == OPERATION
    assert parse_research_operation(json.dumps({"ok": False, "error": "forbidden"})) is None
    assert parse_research_operation("[]") is None
    assert parse_research_operation('{"status": "PROPOSED"}') is None
    assert parse_research_operation("not json") is None
    assert parse_research_operation(None) is None


def test_research_operation_payload_keeps_rendering_fields_only():
    """事件只带渲染与确认所需字段；来源引用只报数量，前提条件与效果留在工具结果里。"""
    payload = research_operation_payload(OPERATION)
    assert payload["operation_id"] == OPERATION["operation_id"]
    assert payload["action"] == "create_task" and payload["status"] == "PROPOSED"
    assert payload["payload"]["title"] == "补传阶段 07 原始数据"
    assert payload["proposal_hash"] == "h1"
    assert payload["allowed_actions"] == ["get_research_operation", "execute_research_operation"]
    assert payload["workspace_slug"] == "demo"
    assert payload["source_ref_count"] == 1
    assert "preconditions" not in payload and "effects" not in payload and "source_refs" not in payload
    # 缺省字段不占位：非阶段提案不带 stage_id
    assert "stage_id" not in payload


@pytest.mark.asyncio
async def test_emit_research_operation_is_gated_and_idempotent_by_source_key(monkeypatch):
    """开关关闭不投影；开启后投影为 research/operation，源键沿用工具结果口径。"""
    service = object.__new__(compat.PlaneSessionCompatService)
    appended: list[dict] = []

    async def _append_event(**kwargs):
        appended.append(kwargs)
        return True

    monkeypatch.setattr(service, "_append_event", _append_event)
    message = SimpleNamespace(content=json.dumps(OPERATION))

    monkeypatch.setattr(compat, "plane_config", SimpleNamespace(plane_data_agent_enabled=False))
    await service._emit_research_operation("t1", "run-1", message, "terminal:operation:1")
    assert appended == []

    monkeypatch.setattr(compat, "plane_config", SimpleNamespace(plane_data_agent_enabled=True))
    await service._emit_research_operation("t1", "run-1", message, "terminal:operation:1")
    assert appended[0]["event_type"] == OPERATION_EVENT == "research/operation"
    assert appended[0]["run_id"] == "run-1"
    assert appended[0]["source_key"] == "terminal:operation:1"
    assert appended[0]["payload"]["operation_id"] == OPERATION["operation_id"]
    # 失败结果与非法 JSON 不投影
    await service._emit_research_operation(
        "t1", "run-1", SimpleNamespace(content='{"ok": false}'), "terminal:operation:2"
    )
    await service._emit_research_operation("t1", "run-1", SimpleNamespace(content="oops"), "terminal:operation:3")
    assert len(appended) == 1


@pytest.mark.asyncio
async def test_emit_research_operation_tolerates_side_effect_failures(monkeypatch):
    """提案投影是旁路：落库异常只告警；冲突重试耗尽仍上抛，由调用方保持游标。"""
    service = object.__new__(compat.PlaneSessionCompatService)
    message = SimpleNamespace(content=json.dumps(OPERATION))
    monkeypatch.setattr(compat, "plane_config", SimpleNamespace(plane_data_agent_enabled=True))

    async def _boom(**_kwargs):
        raise ValueError("db down")

    monkeypatch.setattr(service, "_append_event", _boom)
    await service._emit_research_operation("t1", "run-1", message, "terminal:operation:1")

    async def _conflict(**_kwargs):
        raise RuntimeError("seq conflict retries exhausted")

    monkeypatch.setattr(service, "_append_event", _conflict)
    with pytest.raises(RuntimeError):
        await service._emit_research_operation("t1", "run-1", message, "terminal:operation:1")
