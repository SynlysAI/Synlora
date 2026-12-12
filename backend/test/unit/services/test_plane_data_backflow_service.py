from __future__ import annotations

import importlib
import json
from types import SimpleNamespace
from uuid import UUID

import pytest

backflow = importlib.import_module("yuxi.services.plane_data_backflow_service")
client_mod = importlib.import_module("yuxi.services.plane_mcp_client")

ASSET = "11111111-1111-4111-8111-111111111111"
OTHER_ASSET = "22222222-2222-4222-8222-222222222222"


def _message(tool_name: str, content: dict, status: str = "completed") -> SimpleNamespace:
    return SimpleNamespace(
        extra_metadata={"tool_name": tool_name, "tool_call_id": "call-1"},
        content=json.dumps(content, ensure_ascii=False),
        execution_status=status,
    )


def test_extract_instrument_citation_uses_asset_revision():
    messages = [
        _message(
            "plane_read_instrument_data",
            {"data": {"citation": {"asset_revision_id": ASSET, "asset_version": 2, "excerpt": "sampled"}}},
        )
    ]
    assert backflow.extract_data_citations(messages) == [
        {"asset_revision_id": ASSET, "asset_version": 2, "excerpt": "sampled", "title": ""}
    ]


def test_extract_asset_detail_and_skip_external_references():
    messages = [
        _message(
            "plane_get_data_asset",
            {"data": {"asset": {"revision_id": OTHER_ASSET, "revision_number": 1, "file_name": "run.csv"}}},
        ),
        # 外部 SpecLabOS 引用没有 asset_revision_id，不能伪造资产引用。
        _message("plane_read_instrument_data", {"data": {"citation": {"reference_id": ASSET}}}),
    ]
    citations = backflow.extract_data_citations(messages)
    assert [item["asset_revision_id"] for item in citations] == [OTHER_ASSET]
    assert citations[0]["asset_version"] == 1 and citations[0]["title"] == "run.csv"


def test_extract_skips_failed_and_dedupes():
    messages = [
        _message(
            "plane_read_instrument_data",
            {"ok": False, "error": "token expired"},
            status="failed",
        ),
        _message(
            "plane_read_instrument_data",
            {"data": {"citation": {"asset_revision_id": ASSET, "asset_version": 1}}},
        ),
        _message(
            "plane_get_data_asset",
            {"data": {"asset": {"revision_id": ASSET, "revision_number": 1}}},
        ),
    ]
    assert len(backflow.extract_data_citations(messages)) == 1


def test_thread_source_id_is_a_stable_uuid():
    value = backflow.thread_source_id("thread-1")
    assert str(UUID(value)) == value
    assert backflow.thread_source_id("thread-1") == value
    assert backflow.thread_source_id("thread-2") != value


@pytest.mark.asyncio
async def test_record_data_citations_calls_plane_with_stable_source(monkeypatch):
    calls: list[tuple[str, dict]] = []

    class FakeClient:
        def __init__(self, url: str, token: str):
            assert url == "http://plane/api/mcp/" and token == "pum_token"

        async def call_tool(self, name: str, arguments: dict) -> str:
            calls.append((name, arguments))
            return "{}"

    monkeypatch.setattr(backflow, "PlaneUnifiedMcpClient", FakeClient)

    async def fake_load(thread_id: str) -> str:
        assert thread_id == "thread-1"
        return "pum_token"

    monkeypatch.setattr(backflow, "load_plane_mcp_token", fake_load)
    messages = [
        _message("plane_read_instrument_data", {"data": {"citation": {"asset_revision_id": ASSET, "excerpt": "x"}}})
    ]
    count = await backflow.record_data_citations(
        "thread-1",
        "run-1",
        messages,
        plane_mcp={"url": "http://plane/api/mcp/"},
        workspace_slug="ws",
    )
    assert count == 1
    name, arguments = calls[0]
    assert name == "plane_record_data_citation"
    assert arguments["asset_revision_id"] == ASSET
    assert arguments["source_type"] == "SYNLORA"
    assert arguments["source_id"] == backflow.thread_source_id("thread-1")
    assert arguments["run_id"] == "run-1"


@pytest.mark.asyncio
async def test_record_data_citations_continues_after_one_failure(monkeypatch):
    class FakeClient:
        def __init__(self, url: str, token: str):
            self.calls = 0

        async def call_tool(self, name: str, arguments: dict) -> str:
            self.calls += 1
            if self.calls == 1:
                raise client_mod.PlaneMcpError("boom")
            return "{}"

    monkeypatch.setattr(backflow, "PlaneUnifiedMcpClient", FakeClient)

    async def fake_load(_thread_id: str) -> str:
        return "pum_token"

    monkeypatch.setattr(backflow, "load_plane_mcp_token", fake_load)
    messages = [
        _message("plane_read_instrument_data", {"data": {"citation": {"asset_revision_id": ASSET}}}),
        _message("plane_get_data_asset", {"data": {"asset": {"revision_id": OTHER_ASSET, "revision_number": 1}}}),
    ]
    count = await backflow.record_data_citations(
        "thread-1",
        "run-1",
        messages,
        plane_mcp={"url": "http://plane/api/mcp/"},
        workspace_slug="ws",
    )
    assert count == 1


@pytest.mark.asyncio
async def test_record_data_citations_requires_token(monkeypatch):
    async def fake_load(_thread_id: str) -> str:
        return ""

    monkeypatch.setattr(backflow, "load_plane_mcp_token", fake_load)
    messages = [_message("plane_get_data_asset", {"data": {"asset": {"revision_id": ASSET, "revision_number": 1}}})]
    with pytest.raises(client_mod.PlaneMcpError):
        await backflow.record_data_citations(
            "thread-1",
            "run-1",
            messages,
            plane_mcp={"url": "http://plane/api/mcp/"},
            workspace_slug="ws",
        )
