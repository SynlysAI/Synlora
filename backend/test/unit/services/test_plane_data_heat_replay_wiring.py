"""数据热区 E2E 夹具与生产代码的接线：假 Plane MCP 的封装必须被真实客户端正确解读。"""

from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from test.support import openai_replay_server as replay
from yuxi.services import plane_data_backflow_service as backflow_mod
from yuxi.services import plane_mcp_client as client_mod
from yuxi.services import plane_proposal_service as proposal_mod
from yuxi.services import plane_workspace_tree_service as tree_mod
from yuxi.services.plane_mcp_client import PlaneMcpError, PlaneUnifiedMcpClient


@pytest.fixture
def replay_server():
    """进程内启动回放服务，让生产代码走真实 HTTP 访问假端点。"""
    with replay.PLANE_DATA_MCP_LOCK:
        replay.PLANE_DATA_MCP_CALLS.clear()
    replay.PLANE_DATA_FAIL_WRITES = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), replay.ReplayHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        replay.PLANE_DATA_FAIL_WRITES = False


def _client(base_url: str, token: str = replay.PLANE_DATA_MCP_TOKEN) -> PlaneUnifiedMcpClient:
    return PlaneUnifiedMcpClient(url=f"{base_url}{replay.PLANE_DATA_MCP_PATH}", token=token, timeout=10)


async def test_fake_mcp_envelope_is_understood_by_real_client(replay_server):
    """tools/list、正常结果、stale 错误与 401 都按真实客户端的错误分类落地。"""
    client = _client(replay_server)
    listed = await client.list_tools()
    assert {tool["name"] for tool in listed} == set(
        replay.PLANE_DATA_READ_TOOLS + replay.PLANE_DATA_WRITE_TOOLS + replay.PLANE_PROPOSAL_TOOLS
    )

    raw = await client.call_tool(
        "plane_get_workspace_tree",
        {"workspace_slug": replay.PLANE_DATA_WORKSPACE_SLUG, "scope": "group"},
    )
    assert json.loads(raw)["data"]["tree_version"] == replay.PLANE_DATA_TREE_VERSION

    with pytest.raises(PlaneMcpError) as stale:
        await client.call_tool(
            "plane_get_workspace_tree",
            {"workspace_slug": replay.PLANE_DATA_WORKSPACE_SLUG, "tree_version": replay.PLANE_DATA_TREE_VERSION - 1},
        )
    # 树服务靠这两个判定决定「重取最新快照并标记 stale」
    assert tree_mod._error_code(stale.value) == "workspace_tree_stale"
    assert tree_mod._is_stale_error(stale.value)
    # Plane 把最新版本号一并带回，供调用方判断差距
    assert stale.value.error["latest_tree_version"] == replay.PLANE_DATA_TREE_VERSION

    with pytest.raises(PlaneMcpError) as rejected:
        await _client(replay_server, token="pum-expired").list_tools()
    # 树服务把该错误码映射为 409 plane_token_expired
    assert rejected.value.error == {"code": "plane_token_invalid"}


async def test_runtime_tools_assemble_reads_only_and_call_the_fake(replay_server, monkeypatch):
    """假端点的 inputSchema 能被装配成可调用工具，且写工具不进 Agent 工具面。"""

    async def _token(_thread_id: str) -> str:
        return replay.PLANE_DATA_MCP_TOKEN

    monkeypatch.setattr(client_mod, "load_plane_mcp_token", _token)
    plane_mcp = {
        "url": f"{replay_server}{replay.PLANE_DATA_MCP_PATH}",
        "connection_id": replay.PLANE_DATA_CONTEXT["context_id"],
        "allowed_tools": list(replay.PLANE_DATA_READ_TOOLS),
    }
    tools = await client_mod.build_plane_runtime_tools("thr-wiring", plane_mcp)
    assert [tool.name for tool in tools] == list(replay.PLANE_DATA_READ_TOOLS)

    asset = next(tool for tool in tools if tool.name == "plane_get_data_asset")
    # 模型给出的参数经 args_schema 校验后原样到达假端点
    raw = await asset.ainvoke(
        {
            "workspace_slug": replay.PLANE_DATA_WORKSPACE_SLUG,
            "asset_revision_id": replay.PLANE_DATA_ASSET_REVISION_ID,
        }
    )
    assert json.loads(raw)["data"]["asset"]["asset_revision_id"] == replay.PLANE_DATA_ASSET_REVISION_ID


async def test_citation_backflow_records_once_and_tolerates_rejection(replay_server, monkeypatch):
    """引用回流成功计 1 次；写调用被拒时返回 0 且不抛异常。"""

    async def _token(_thread_id: str) -> str:
        return replay.PLANE_DATA_MCP_TOKEN

    monkeypatch.setattr(backflow_mod, "load_plane_mcp_token", _token)
    message = SimpleNamespace(
        extra_metadata={"tool_name": "plane_get_data_asset"},
        execution_status="completed",
        content=json.dumps(
            {
                "ok": True,
                "data": {"asset": {"asset_revision_id": replay.PLANE_DATA_ASSET_REVISION_ID, "asset_version": 1}},
            }
        ),
    )
    plane_mcp = {"url": f"{replay_server}{replay.PLANE_DATA_MCP_PATH}"}
    recorded = await backflow_mod.record_data_citations(
        "thr-wiring", "run-1", [message], plane_mcp=plane_mcp, workspace_slug=replay.PLANE_DATA_WORKSPACE_SLUG
    )
    assert recorded == 1

    httpx.post(f"{replay_server}/plane-data-mcp/reset", json={"fail_writes": True}, timeout=10).raise_for_status()
    rejected = await backflow_mod.record_data_citations(
        "thr-wiring", "run-2", [message], plane_mcp=plane_mcp, workspace_slug=replay.PLANE_DATA_WORKSPACE_SLUG
    )
    assert rejected == 0


async def test_proposal_surface_and_projection_against_fake(replay_server, monkeypatch):
    """Data Agent 开启：执行工具不装配、提案免审批；假端点的提案投影能被归一为事件负载。"""

    async def _token(_thread_id: str) -> str:
        return replay.PLANE_DATA_MCP_TOKEN

    monkeypatch.setattr(client_mod, "load_plane_mcp_token", _token)
    monkeypatch.setattr(client_mod, "_write_tools_enabled", lambda: True)
    monkeypatch.setattr(client_mod, "_data_agent_enabled", lambda: True)
    tools = await client_mod.build_plane_runtime_tools(
        "thr-proposal",
        {
            "url": f"{replay_server}{replay.PLANE_DATA_MCP_PATH}",
            "allowed_tools": [*replay.PLANE_DATA_READ_TOOLS, *replay.PLANE_PROPOSAL_TOOLS],
        },
    )
    by_name = {tool.name: tool for tool in tools}
    assert "plane_execute_research_operation" not in by_name
    assert by_name["plane_prepare_research_operation"].metadata["requires_approval"] is False

    raw = await by_name["plane_prepare_research_operation"].ainvoke(
        {
            "node": {
                "domain": "research",
                "object_type": "ResearchChainNode",
                "workspace_slug": replay.PLANE_PROPOSAL_SLUG,
                "id": replay.PLANE_PROPOSAL_NODE_ID,
            },
            "request_id": "ci-proposal-request",
            "action": "create_task",
            "payload": replay.PLANE_PROPOSAL_PAYLOAD,
        }
    )
    operation = proposal_mod.parse_research_operation(raw)
    assert operation["operation_id"] == replay.PLANE_PROPOSAL_OPERATION_ID
    payload = proposal_mod.research_operation_payload(operation)
    assert (payload["action"], payload["status"], payload["workspace_slug"]) == (
        "create_task",
        "PROPOSED",
        replay.PLANE_PROPOSAL_SLUG,
    )
    assert payload["payload"]["title"] == replay.PLANE_PROPOSAL_PAYLOAD["title"]
