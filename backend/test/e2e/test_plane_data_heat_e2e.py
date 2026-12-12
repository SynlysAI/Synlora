"""Plane 数据热区端到端：工作区树镜像、引用回流与凭证失效收敛。

真实 API、worker、PostgreSQL 与确定性 replay 模型，不依赖外部密钥；Plane 统一 MCP
由 replay 服务的假端点充当（``/api/mcp/``）。委托换票需要测试环境配置
``PLANE_SERVICE_TOKEN``，并开启 ``PLANE_WORKSPACE_TREE_ENABLED`` 与
``PLANE_DATA_BACKFLOW_ENABLED``。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from uuid import uuid5

import httpx
import pytest
import pytest_asyncio
from e2e_helpers import delete_agent

import test_plane_automation_e2e as automation
from test.support import openai_replay_server as replay
from yuxi.services.plane_data_backflow_service import SOURCE_NAMESPACE
from yuxi.services.run_queue_service import get_redis_client

pytestmark = [pytest.mark.asyncio, pytest.mark.e2e, pytest.mark.slow, pytest.mark.timeout(600)]

CITATION_TOOL = "plane_record_data_citation"
ASSET_TOOL = "plane_get_data_asset"
# 测试进程与回放服务同在 api 容器内；签发方与 MCP 地址仍用容器内可解析的 api 主机名
REPLAY_LOCAL_ORIGIN = "http://localhost:8765"


async def _replay_request(client: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    return await client.request(method, f"{REPLAY_LOCAL_ORIGIN}{path}", timeout=30.0, **kwargs)


async def _reset_replay_writes(client: httpx.AsyncClient, *, fail_writes: bool) -> None:
    """清空调用记录，并决定之后的回流写调用是否被 Plane 拒绝。"""
    response = await _replay_request(client, "POST", "/plane-data-mcp/reset", json={"fail_writes": fail_writes})
    assert response.status_code == 200 and response.json()["fail_writes"] is fail_writes, response.text


async def _wait_for_write_call(client: httpx.AsyncClient, name: str, *, failed: bool, timeout: float = 60.0) -> dict:
    """轮询假端点的调用记录，直到出现指定成功/失败状态的写调用。"""
    deadline = asyncio.get_running_loop().time() + timeout
    calls: list[dict] = []
    while asyncio.get_running_loop().time() < deadline:
        response = await _replay_request(client, "GET", "/plane-data-mcp/calls")
        assert response.status_code == 200, response.text
        calls = response.json()["calls"]
        for call in calls:
            if (
                call["method"] == "tools/call"
                and call["params"].get("name") == name
                and bool(call.get("failed")) is failed
            ):
                return call
        await asyncio.sleep(1.0)
    pytest.fail(f"未在 {timeout}s 内看到 {name}（failed={failed}）: {json.dumps(calls, ensure_ascii=False)[:2000]}")


async def _create_data_agent(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    """零内置能力的临时智能体：工具面只含 Plane 会话运行时注入的工具。"""
    slug = f"ci-plane-data-{uuid.uuid4().hex[:8]}"
    response = await client.post(
        "/api/agent",
        json={
            "name": f"Plane data heat E2E {slug[-8:]}",
            "slug": slug,
            "backend_id": "ChatbotAgent",
            "is_subagent": False,
            "description": "Plane 数据热区 E2E 临时智能体",
            "config_json": {
                "context": {
                    "model": "",
                    "system_prompt": "按剧本调用只读数据工具，再基于工具结果回答。",
                    "tools": [],
                    "knowledges": [],
                    "mcps": [],
                    "skills": [],
                    "preload_skills": [],
                    "subagents": [],
                }
            },
            "share_config": {
                "version": 2,
                "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
            },
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return slug


async def _bound_thread(
    e2e_client: httpx.AsyncClient,
    e2e_headers: dict[str, str],
    *,
    context: dict,
    context_token: str,
    slug: str,
    allowed_tools: tuple[str, ...],
    approval_mode: str,
    title: str,
) -> SimpleNamespace:
    """委托用户 + 零能力智能体 + 绑定指定 Plane 上下文与统一 MCP 的 v1 会话。"""
    plane_user_id = f"data-heat-e2e-{uuid.uuid4().hex[:12]}"
    # 换票可能因缺少 PLANE_SERVICE_TOKEN 而跳过：先于任何创建动作执行
    token = await automation._delegated_token(e2e_client, plane_user_id)
    agent_slug = await _create_data_agent(e2e_client, e2e_headers)
    await automation._create_provider(e2e_client, e2e_headers)
    auth = {
        "Authorization": f"Bearer {token}",
        "X-Research-Context-Token": context_token,
        "X-Plane-MCP-Token": replay.PLANE_DATA_MCP_TOKEN,
    }
    created = await e2e_client.post(
        "/api/v1/sessions",
        json={
            "title": title,
            "assistant_id": agent_slug,
            "model_provider_id": automation.MODEL_SPEC,
            "approval_mode": approval_mode,
            "research_context": context,
            "plane_mcp": {
                "url": f"{replay.PLANE_FIXTURE_ORIGIN}{replay.PLANE_DATA_MCP_PATH}",
                "connection_id": context["context_id"],
                "allowed_tools": list(allowed_tools),
            },
            "plane_meta": {
                "workspace": {"id": replay.PLANE_DATA_WORKSPACE_ID, "slug": slug, "name": "CI Data Heat"},
                "target": {"type": "WORKSPACE", "id": replay.PLANE_DATA_WORKSPACE_ID},
                "actor": {
                    "id": context["subject"]["plane_user_id"],
                    "display_name": "数据热区 PI（E2E）",
                    "is_main_pi": True,
                },
            },
        },
        headers=auth,
    )
    assert created.status_code == 201, created.text
    return SimpleNamespace(
        plane_user_id=plane_user_id, token=token, auth=auth, thread_id=created.json()["_id"], agent_slug=agent_slug
    )


async def _release_thread(e2e_client: httpx.AsyncClient, e2e_headers: dict[str, str], session: SimpleNamespace) -> None:
    await automation._purge_plane_test_user(f"plane:{session.plane_user_id}", session.thread_id)
    await delete_agent(e2e_client, e2e_headers, session.agent_slug)
    await automation._delete_provider(e2e_client, e2e_headers)
    await _reset_replay_writes(e2e_client, fail_writes=False)


async def _thread_fixture(e2e_client: httpx.AsyncClient, e2e_headers: dict[str, str], **kwargs):
    await automation._require_replay_server()
    await _reset_replay_writes(e2e_client, fail_writes=False)
    session = await _bound_thread(e2e_client, e2e_headers, **kwargs)
    try:
        yield session
    finally:
        await _release_thread(e2e_client, e2e_headers, session)


@pytest_asyncio.fixture
async def data_heat_thread(e2e_client: httpx.AsyncClient, e2e_headers: dict[str, str]):
    """数据热区会话：只读数据工具，完全信任。"""
    async for session in _thread_fixture(
        e2e_client,
        e2e_headers,
        context=replay.PLANE_DATA_CONTEXT,
        context_token=replay.PLANE_DATA_CONTEXT_TOKEN,
        slug=replay.PLANE_DATA_WORKSPACE_SLUG,
        allowed_tools=replay.PLANE_DATA_READ_TOOLS,
        approval_mode="always_allow",
        title="[数据热区] workspace tree · e2e",
    ):
        yield session


@pytest_asyncio.fixture
async def proposal_thread(e2e_client: httpx.AsyncClient, e2e_headers: dict[str, str]):
    """提案会话：读工具 + 提案工具；危险操作需审批，提案本身不单独审批。"""
    async for session in _thread_fixture(
        e2e_client,
        e2e_headers,
        context=replay.PLANE_PROPOSAL_CONTEXT,
        context_token=replay.PLANE_PROPOSAL_CONTEXT_TOKEN,
        slug=replay.PLANE_PROPOSAL_SLUG,
        allowed_tools=(*replay.PLANE_DATA_READ_TOOLS, *replay.PLANE_PROPOSAL_TOOLS),
        approval_mode="ask_for_dangerous",
        title="[数据热区] research proposal · e2e",
    ):
        yield session


async def _submit_run(client: httpx.AsyncClient, session: SimpleNamespace, label: str) -> str:
    """提交一轮「读资产后作答」的 run，返回稳定的 v1 run id。"""
    submitted = await client.post(
        f"/api/v1/sessions/{session.thread_id}/runs",
        json={
            "text": f"{replay.PLANE_DATA_MARKER} 请读取 DH-A 的资产并给出结论。{label}",
            "external_run_id": f"data-heat:{uuid.uuid4()}",
            "plane_user": {"id": session.plane_user_id, "display_name": "数据热区(E2E)"},
        },
        headers=session.auth,
    )
    assert submitted.status_code == 202, submitted.text
    return str(submitted.json()["run_id"])


async def _read_asset_events(client: httpx.AsyncClient, session: SimpleNamespace) -> list[dict]:
    """等到 turn/end，并断言读资产成功且回答来自回放剧本。"""
    events = await automation._wait_for_event(client, session.token, session.thread_id, "turn/end")
    results = [event["payload"] for event in events if event["type"] == "tool/result"]
    read = next(item for item in results if item["name"] == ASSET_TOOL)
    assert read["ok"] is True, json.dumps(results, ensure_ascii=False)[:1000]
    assistant = next(event for event in events if event["type"] == "assistant/message")
    assert assistant["payload"]["content"] == replay.PLANE_DATA_OUTPUT
    return events


async def test_plane_data_heat_tree_mirror_and_citation_backflow(
    e2e_client: httpx.AsyncClient, data_heat_thread: SimpleNamespace
):
    """读资产 → 引用回流；树按角色默认范围返回、stale 自动重取、非所有者 404、凭证缺失 409。"""
    session = data_heat_thread
    v1_run_id = await _submit_run(e2e_client, session, "第一轮")
    await _read_asset_events(e2e_client, session)

    citation = await _wait_for_write_call(e2e_client, CITATION_TOOL, failed=False)
    arguments = citation["params"]["arguments"]
    assert arguments["workspace_slug"] == replay.PLANE_DATA_WORKSPACE_SLUG
    assert arguments["asset_revision_id"] == replay.PLANE_DATA_ASSET_REVISION_ID
    assert arguments["asset_version"] == 1
    assert arguments["source_type"] == "SYNLORA"
    assert arguments["source_id"] == str(uuid5(SOURCE_NAMESPACE, f"synlora-thread:{session.thread_id}"))
    assert arguments["run_id"] == v1_run_id

    params = {"thread_id": session.thread_id}
    tree = await e2e_client.get("/api/v1/plane/workspace-tree", params=params, headers=session.auth)
    assert tree.status_code == 200, tree.text
    body = tree.json()
    assert (body["tree_version"], body["scope"], body["stale"]) == (
        replay.PLANE_DATA_TREE_VERSION,
        # scope 是服务端回填的请求值；Plane 返回的大写值在节点数据里
        "group",
        False,
    )
    assert [node["type"] for node in body["nodes"]] == ["WORKSPACE", "CHAIN", "ASSET"]

    stale = await e2e_client.get(
        "/api/v1/plane/workspace-tree",
        params={**params, "tree_version": replay.PLANE_DATA_TREE_VERSION - 1},
        headers=session.auth,
    )
    assert stale.status_code == 200, stale.text
    # 带旧版本请求：Plane 返回 stale，服务端重取最新快照并如实标记
    assert (stale.json()["tree_version"], stale.json()["stale"]) == (replay.PLANE_DATA_TREE_VERSION, True)

    other_plane_user_id = f"{session.plane_user_id}-other"
    try:
        other_token = await automation._delegated_token(e2e_client, other_plane_user_id)
        forbidden = await e2e_client.get(
            "/api/v1/plane/workspace-tree",
            params=params,
            headers={"Authorization": f"Bearer {other_token}"},
        )
        # 非线程所有者拿不到树，也不泄露会话是否存在
        assert forbidden.status_code == 404, forbidden.text
    finally:
        await automation._purge_plane_test_user(f"plane:{other_plane_user_id}", f"none-{uuid.uuid4()}")

    redis = await get_redis_client()
    await redis.delete(f"plane:mcp:{session.thread_id}")
    expired = await e2e_client.get("/api/v1/plane/workspace-tree", params=params, headers=session.auth)
    assert expired.status_code == 409, expired.text
    assert expired.json()["detail"]["code"] == "plane_token_expired"


async def test_plane_data_heat_backflow_failure_does_not_fail_the_run(
    e2e_client: httpx.AsyncClient, data_heat_thread: SimpleNamespace
):
    """回流被拒不拖垮对话：run 照常收敛并给出回答；恢复后下一轮把引用补上。"""
    session = data_heat_thread
    await _reset_replay_writes(e2e_client, fail_writes=True)
    await _submit_run(e2e_client, session, "回流失败")
    await _read_asset_events(e2e_client, session)
    await _wait_for_write_call(e2e_client, CITATION_TOOL, failed=True)

    await _reset_replay_writes(e2e_client, fail_writes=False)
    recovered_run_id = await _submit_run(e2e_client, session, "回流恢复")
    await _read_asset_events(e2e_client, session)
    citation = await _wait_for_write_call(e2e_client, CITATION_TOOL, failed=False)
    assert citation["params"]["arguments"]["run_id"] == recovered_run_id


async def test_plane_data_heat_proposal_is_projected_without_agent_execution(
    e2e_client: httpx.AsyncClient, proposal_thread: SimpleNamespace
):
    """Agent 提交提案后停下：不触发审批中断，投影为 research/operation，且 Agent 没有执行工具。"""
    session = proposal_thread
    submitted = await e2e_client.post(
        f"/api/v1/sessions/{session.thread_id}/runs",
        json={
            "text": f"{replay.PLANE_PROPOSAL_MARKER} 请为课题创建补传原始数据的任务。",
            "external_run_id": f"proposal:{uuid.uuid4()}",
            "plane_user": {"id": session.plane_user_id, "display_name": "数据热区(E2E)"},
        },
        headers=session.auth,
    )
    assert submitted.status_code == 202, submitted.text
    v1_run_id = submitted.json()["run_id"]

    events = await automation._wait_for_event(e2e_client, session.token, session.thread_id, "turn/end")
    prepared = next(
        event["payload"]
        for event in events
        if event["type"] == "tool/result" and event["payload"]["name"] == "plane_prepare_research_operation"
    )
    assert prepared["ok"] is True
    assistant = next(event for event in events if event["type"] == "assistant/message")
    assert assistant["payload"]["content"] == replay.PLANE_PROPOSAL_OUTPUT
    # 提案不单独审批：会话要求危险操作审批，但 run 直接到终态
    assert (await automation._read_run_row(v1_run_id))["status"] == "completed"

    operations = [event["payload"] for event in events if event["type"] == "research/operation"]
    assert len(operations) == 1
    operation = operations[0]
    assert (
        operation["operation_id"],
        operation["action"],
        operation["status"],
        operation["workspace_slug"],
    ) == (
        replay.PLANE_PROPOSAL_OPERATION_ID,
        "create_task",
        "PROPOSED",
        replay.PLANE_PROPOSAL_SLUG,
    )
    assert operation["payload"]["title"] == replay.PLANE_PROPOSAL_PAYLOAD["title"]
    assert "execute_research_operation" in operation["allowed_actions"]

    # 执行只由提案卡触发：Agent 工具面没有执行工具，Plane 没有收到任何执行 / 取消调用
    response = await _replay_request(e2e_client, "GET", "/plane-data-mcp/calls")
    executed = [
        call
        for call in response.json()["calls"]
        if call["method"] == "tools/call"
        and call["params"].get("name") in {"plane_execute_research_operation", "plane_cancel_research_operation"}
    ]
    assert executed == []
