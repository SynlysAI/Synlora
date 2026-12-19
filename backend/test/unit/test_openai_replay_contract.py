"""确定性模型替身的协议拒绝条件。"""

import json
import threading
from http.server import ThreadingHTTPServer

import httpx
import pytest

from test.support import openai_replay_server as replay

validate_request = replay.validate_request


@pytest.mark.parametrize(
    ("authorization", "change", "expected_error"),
    [
        (None, {}, "invalid_authorization"),
        ("Bearer ci-replay-key", {"model": "other-model"}, "invalid_model"),
        ("Bearer ci-replay-key", {"stream": False}, "stream_required"),
        ("Bearer ci-replay-key", {"messages": [{"role": "user", "content": "wrong"}]}, "expected_input_missing"),
        (
            "Bearer ci-replay-key",
            {"messages": [{"role": "user", "content": "DETERMINISTIC_AGENT_E2E_OK"}]},
            "preloaded_skill_missing",
        ),
        ("Bearer ci-replay-key", {"tools": []}, "preloaded_tool_missing"),
    ],
)
def test_replay_rejects_invalid_model_contract(authorization, change, expected_error):
    """模型替身必须拒绝未经过预期适配层的请求。"""
    body = {
        "model": "deterministic-chat",
        "stream": True,
        "messages": [
            {"role": "system", "content": "# 图片生成技能"},
            {"role": "user", "content": "DETERMINISTIC_AGENT_E2E_OK"},
        ],
        "tools": [{"type": "function", "function": {"name": "present_artifacts"}}],
    }
    assert validate_request(authorization, {**body, **change}) == expected_error


def test_replay_rejects_unexpected_tool_result():
    """工具结果与 replay 剧本不一致时拒绝继续。"""
    body = {
        "model": "deterministic-chat",
        "stream": True,
        "messages": [
            {"role": "system", "content": "# 图片生成技能"},
            {"role": "user", "content": "DETERMINISTIC_AGENT_E2E_OK"},
            {"role": "tool", "tool_call_id": "call-preloaded-tool", "content": "unexpected result"},
        ],
        "tools": [{"type": "function", "function": {"name": "present_artifacts"}}],
    }
    assert validate_request("Bearer ci-replay-key", body) == "tool_execution_result_missing"


def _plane_body(marker: str, tool_names: list[str]) -> dict:
    return {
        "model": "deterministic-chat",
        "stream": True,
        "messages": [{"role": "user", "content": marker}],
        "tools": [{"type": "function", "function": {"name": name}} for name in tool_names],
    }


def test_replay_enforces_plane_judge_zero_capability_and_streams_judgement():
    """JUDGE 剧本拒绝提问/子智能体工具，合法请求返回固定的 plane-agent-result.v1 信封。"""
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_AUTOMATION_E2E", ["ask_user_question"])) == (
        "plane_judge_tool_policy_violation"
    )
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_AUTOMATION_E2E", ["read_file"])) is None
    payloads = replay._stream_payloads("deterministic-chat", [{"role": "user", "content": "PLANE_AUTOMATION_E2E"}])
    content = payloads[0]["choices"][0]["delta"]["content"]
    assert json.loads(content)["findings"][0]["evidence_refs"] == ["task:task-e2e-1"]
    assert payloads[-1]["choices"][0]["finish_reason"] == "stop"


def test_replay_interrupt_script_requires_ask_tool_and_emits_tool_call():
    """中断剧本必须有 ask_user_question 工具，并流式返回该工具调用。"""
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_INTERRUPT_E2E", ["read_file"])) == (
        "plane_ask_tool_missing"
    )
    assert validate_request("Bearer ci-replay-key", _plane_body("PLANE_INTERRUPT_E2E", ["ask_user_question"])) is None
    payloads = replay._stream_payloads("deterministic-chat", [{"role": "user", "content": "PLANE_INTERRUPT_E2E"}])
    call = payloads[0]["choices"][0]["delta"]["tool_calls"][0]
    assert call["function"]["name"] == "ask_user_question"
    assert json.loads(call["function"]["arguments"])["questions"][0]["question_id"] == "q-e2e"


def test_replay_data_heat_script_keeps_write_tools_out_of_agent_surface():
    """数据热区剧本：Agent 工具面必须有只读数据工具，写工具不得出现。"""
    marker = replay.PLANE_DATA_MARKER
    assert validate_request("Bearer ci-replay-key", _plane_body(marker, ["read_file"])) == "plane_data_tool_missing"
    assert (
        validate_request(
            "Bearer ci-replay-key", _plane_body(marker, ["plane_get_data_asset", "plane_record_data_citation"])
        )
        == "plane_data_write_tool_leaked"
    )
    assert (
        validate_request(
            "Bearer ci-replay-key",
            _plane_body(marker, ["plane_get_workspace_tree", "plane_get_data_asset"]),
        )
        is None
    )


def test_replay_data_heat_script_reads_asset_then_answers():
    """数据热区剧本：先调 plane_get_data_asset，拿到结果后给出固定结论。"""
    messages = [{"role": "user", "content": replay.PLANE_DATA_MARKER}]
    first = replay._stream_payloads("deterministic-chat", messages)
    call = first[0]["choices"][0]["delta"]["tool_calls"][0]
    assert call["id"] == replay.PLANE_DATA_TOOL_ID
    assert call["function"]["name"] == "plane_get_data_asset"
    assert json.loads(call["function"]["arguments"]) == {
        "workspace_slug": replay.PLANE_DATA_WORKSPACE_SLUG,
        "asset_revision_id": replay.PLANE_DATA_ASSET_REVISION_ID,
    }
    assert first[-1]["choices"][0]["finish_reason"] == "tool_calls"
    answered = replay._stream_payloads(
        "deterministic-chat",
        [
            *messages,
            {"role": "assistant", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": replay.PLANE_DATA_TOOL_ID, "content": '{"ok": true}'},
        ],
    )
    assert answered[0]["choices"][0]["delta"]["content"] == replay.PLANE_DATA_OUTPUT
    assert answered[-1]["choices"][0]["finish_reason"] == "stop"
    # 同一会话的下一轮带着上一轮的工具结果：仍要为本轮重新读取资产
    next_turn = replay._stream_payloads(
        "deterministic-chat",
        [
            *messages,
            {"role": "assistant", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": replay.PLANE_DATA_TOOL_ID, "content": '{"ok": true}'},
            {"role": "assistant", "content": replay.PLANE_DATA_OUTPUT},
            {"role": "user", "content": replay.PLANE_DATA_MARKER},
        ],
    )
    again = next_turn[0]["choices"][0]["delta"]["tool_calls"][0]
    assert again["function"]["name"] == "plane_get_data_asset"
    assert next_turn[-1]["choices"][0]["finish_reason"] == "tool_calls"


@pytest.fixture
def replay_server():
    """进程内启动回放服务，验证 Plane 统一 MCP 假端点的真实 HTTP 行为。"""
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


def _mcp(base_url: str, method: str, params: dict | None = None, token: str | None = replay.PLANE_DATA_MCP_TOKEN):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return httpx.post(
        f"{base_url}{replay.PLANE_DATA_MCP_PATH}",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers=headers,
        timeout=10,
    )


def test_replay_plane_data_mcp_serves_context_tree_asset_and_records_writes(replay_server):
    """假端点按真实 MCP 封装响应：401、tools/list、stale、树、资产与回流回执。"""
    context_url = f"{replay_server}{replay.PLANE_DATA_CONTEXT_PATH}/context/"
    context_headers = {
        "X-Research-Context-Token": replay.PLANE_DATA_CONTEXT_TOKEN,
        "X-Research-Context-Hash": replay.PLANE_DATA_CONTEXT["context_hash"],
    }
    assert httpx.get(context_url, timeout=10).status_code == 401
    context = httpx.get(context_url, headers=context_headers, timeout=10)
    assert context.status_code == 200 and context.json()["context"] == replay.PLANE_DATA_CONTEXT

    assert _mcp(replay_server, "tools/list", token="pum-expired").status_code == 401
    listed = _mcp(replay_server, "tools/list").json()["result"]["tools"]
    assert {tool["name"] for tool in listed} == set(
        replay.PLANE_DATA_READ_TOOLS + replay.PLANE_DATA_WRITE_TOOLS + replay.PLANE_PROPOSAL_TOOLS
    )
    asset_tool = next(tool for tool in listed if tool["name"] == "plane_get_data_asset")
    assert asset_tool["inputSchema"]["required"] == ["workspace_slug", "asset_revision_id"]

    stale = _mcp(
        replay_server,
        "tools/call",
        {"name": "plane_get_workspace_tree", "arguments": {"workspace_slug": "ci-data-heat", "tree_version": 2}},
    ).json()["result"]
    assert stale["isError"] is True
    assert json.loads(stale["content"][0]["text"])["error_code"] == "workspace_tree_stale"
    latest = _mcp(
        replay_server,
        "tools/call",
        {"name": "plane_get_workspace_tree", "arguments": {"workspace_slug": "ci-data-heat", "scope": "group"}},
    ).json()["result"]
    tree = json.loads(latest["content"][0]["text"])["data"]
    assert tree["tree_version"] == replay.PLANE_DATA_TREE_VERSION and tree["scope"] == "GROUP"
    assert [node["type"] for node in tree["nodes"]] == ["WORKSPACE", "CHAIN", "ASSET"]

    asset = _mcp(
        replay_server,
        "tools/call",
        {
            "name": "plane_get_data_asset",
            "arguments": {
                "workspace_slug": "ci-data-heat",
                "asset_revision_id": replay.PLANE_DATA_ASSET_REVISION_ID,
            },
        },
    ).json()["result"]
    assert (
        json.loads(asset["content"][0]["text"])["data"]["asset"]["asset_revision_id"]
        == replay.PLANE_DATA_ASSET_REVISION_ID
    )
    citation = _mcp(
        replay_server,
        "tools/call",
        {"name": "plane_record_data_citation", "arguments": {"source_type": "SYNLORA"}},
    ).json()["result"]
    assert json.loads(citation["content"][0]["text"])["ok"] is True

    calls = httpx.get(f"{replay_server}/plane-data-mcp/calls", timeout=10).json()["calls"]
    assert [call["params"]["name"] for call in calls if call["method"] == "tools/call" and not call.get("failed")] == [
        "plane_get_workspace_tree",
        "plane_get_workspace_tree",
        "plane_get_data_asset",
        "plane_record_data_citation",
    ]
    assert httpx.post(f"{replay_server}/plane-data-mcp/reset", timeout=10).json()["reset"] is True
    assert httpx.get(f"{replay_server}/plane-data-mcp/calls", timeout=10).json()["calls"] == []


def test_replay_plane_data_mcp_can_expire_writes_only(replay_server):
    """回流凭证失效只拒绝写调用并留下失败记录；读调用照常。"""
    assert (
        httpx.post(f"{replay_server}/plane-data-mcp/reset", json={"fail_writes": True}, timeout=10).json()[
            "fail_writes"
        ]
        is True
    )
    rejected = _mcp(replay_server, "tools/call", {"name": "plane_record_data_citation", "arguments": {}})
    assert rejected.status_code == 401
    read = _mcp(
        replay_server,
        "tools/call",
        {"name": "plane_get_workspace_tree", "arguments": {"workspace_slug": "ci-data-heat"}},
    )
    assert read.status_code == 200 and read.json()["result"]["isError"] is False
    calls = httpx.get(f"{replay_server}/plane-data-mcp/calls", timeout=10).json()["calls"]
    assert [(call["params"]["name"], call.get("failed", False)) for call in calls] == [
        ("plane_record_data_citation", True),
        ("plane_get_workspace_tree", False),
    ]


def test_replay_proposal_script_keeps_execution_out_of_agent_surface():
    """提案剧本：Agent 能提交提案，但拿不到执行工具；提交后停下等用户确认。"""
    marker = replay.PLANE_PROPOSAL_MARKER
    assert (
        validate_request("Bearer ci-replay-key", _plane_body(marker, ["plane_get_data_asset"]))
        == "plane_proposal_tool_missing"
    )
    assert (
        validate_request(
            "Bearer ci-replay-key",
            _plane_body(marker, ["plane_prepare_research_operation", "plane_execute_research_operation"]),
        )
        == "plane_proposal_execute_leaked"
    )
    assert validate_request("Bearer ci-replay-key", _plane_body(marker, ["plane_prepare_research_operation"])) is None
    payloads = replay._stream_payloads("deterministic-chat", [{"role": "user", "content": marker}])
    call = payloads[0]["choices"][0]["delta"]["tool_calls"][0]
    assert call["function"]["name"] == "plane_prepare_research_operation"
    assert json.loads(call["function"]["arguments"])["action"] == "create_task"
    assert payloads[-1]["choices"][0]["finish_reason"] == "tool_calls"
    answered = replay._stream_payloads(
        "deterministic-chat",
        [
            {"role": "user", "content": marker},
            {"role": "assistant", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": replay.PLANE_PROPOSAL_TOOL_ID, "content": "{}"},
        ],
    )
    assert answered[0]["choices"][0]["delta"]["content"] == replay.PLANE_PROPOSAL_OUTPUT
