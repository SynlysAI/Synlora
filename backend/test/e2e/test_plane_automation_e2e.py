"""Plane 科研自动化端到端：零能力 preset 完整链路与 interrupted 取消收敛。

真实 API、worker、PostgreSQL 与确定性 replay 模型，不依赖外部密钥；委托换票需要
测试环境配置 PLANE_SERVICE_TOKEN。
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import uuid

import asyncpg
import httpx
import pytest
from e2e_helpers import delete_agent, postgres_dsn

from test.support.openai_replay_server import (
    PLANE_FIXTURE_CONTEXT,
    PLANE_FIXTURE_ORIGIN,
    PLANE_FIXTURE_PATH,
    PLANE_FIXTURE_TOKEN,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.e2e, pytest.mark.slow, pytest.mark.timeout(600)]

PROVIDER_ID = "ci-replay-plane"
MODEL_SPEC = f"{PROVIDER_ID}:deterministic-chat"
AUTOMATION_PRESET_SLUG = "plane-alert-judge"
TERMINAL_EVENT_TYPES = {"turn/end", "turn/aborted", "error"}
DELEGATED_AUTH_SCHEMA = "plane-delegated-auth.v1"
REPLAY_HEALTH_URL = "http://localhost:8765/health"


async def _require_replay_server() -> None:
    async with httpx.AsyncClient(timeout=5) as replay:
        for _ in range(50):
            try:
                response = await replay.get(REPLAY_HEALTH_URL)
                if response.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.2)
    pytest.fail("deterministic OpenAI replay 未启动（test/support/openai_replay_server.py）")


async def _create_provider(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    response = await client.post(
        "/api/system/model-providers",
        json={
            "provider_id": PROVIDER_ID,
            "display_name": "CI Plane replay",
            "provider_type": "openai",
            "base_url": "http://api:8765/v1",
            "api_key": "ci-replay-key",
            "capabilities": ["chat"],
            "enabled_models": [
                {"id": "deterministic-chat", "display_name": "Deterministic chat", "type": "chat", "source": "manual"}
            ],
            "is_enabled": True,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text


async def _delete_provider(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    """清理用：不在 finally 里断言，避免覆盖主流程的失败原因。"""
    response = await client.delete(f"/api/system/model-providers/{PROVIDER_ID}", headers=headers)
    if response.status_code not in {200, 404}:
        print(f"\n[cleanup] delete provider failed: {response.status_code} {response.text[:200]}")


async def _create_interrupt_agent(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    """带 ask_user_question 的临时智能体（全局可见，供委托用户建会话）。"""
    slug = f"ci-plane-interrupt-{uuid.uuid4().hex[:8]}"
    response = await client.post(
        "/api/agent",
        json={
            "name": f"Plane interrupt E2E {slug[-8:]}",
            "slug": slug,
            "backend_id": "ChatbotAgent",
            "is_subagent": False,
            "description": "Plane 中断取消 E2E 临时智能体",
            "config_json": {
                "context": {
                    "model": "",
                    "system_prompt": "按剧本调用 ask_user_question。",
                    "tools": ["ask_user_question"],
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


async def _delegated_token(client: httpx.AsyncClient, plane_user_id: str, *, workspace_id: str | None = None) -> str:
    service_token = os.environ.get("PLANE_SERVICE_TOKEN", "")
    if not service_token:
        pytest.skip("PLANE_SERVICE_TOKEN 未配置，无法验证委托换票链路")
    response = await client.post(
        "/api/v1/research/delegated-token",
        headers={"Authorization": f"Bearer {service_token}"},
        json={
            "schema_version": DELEGATED_AUTH_SCHEMA,
            "account_link_id": "",
            "workspace_id": workspace_id or "ws-plane-e2e",
            "plane_user_id": plane_user_id,
            "system_automation": workspace_id is not None,
            "external_subject": plane_user_id,
            "subject_username": "科研自动化(E2E)",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema_version"] == DELEGATED_AUTH_SCHEMA and body["expires_in"] == 24 * 3600
    return str(body["token"])


async def _read_events(client: httpx.AsyncClient, token: str, thread_id: str) -> list[dict]:
    response = await client.get(
        f"/api/v1/sessions/{thread_id}/events",
        params={"after_seq": -1},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _wait_for_event(
    client: httpx.AsyncClient, token: str, thread_id: str, event_type: str, *, timeout: float = 240.0
) -> list[dict]:
    deadline = asyncio.get_running_loop().time() + timeout
    events: list[dict] = []
    while asyncio.get_running_loop().time() < deadline:
        events = await _read_events(client, token, thread_id)
        if any(event["type"] == event_type for event in events):
            return events
        await asyncio.sleep(1.0)
    pytest.fail(f"未在 {timeout}s 内看到 {event_type}: {json.dumps(events, ensure_ascii=False)[:2000]}")


async def _read_run_row(v1_run_id: str) -> dict:
    conn = await asyncpg.connect(postgres_dsn())
    try:
        row = await conn.fetchrow(
            "SELECT id, status, error_type, created_at, finished_at, manifest, source, channel FROM agent_runs"
            " WHERE request_id = $1",
            v1_run_id,
        )
        assert row is not None, "兼容层 v1 run 未对应到内部 AgentRun"
        return dict(row)
    finally:
        await conn.close()


async def _purge_plane_test_user(uid: str, thread_id: str) -> None:
    """按外键顺序清理委托测试用户及其会话、run、请求与隐式 Project。"""
    message_ids = "SELECT m.id FROM messages m JOIN conversations c ON c.id = m.conversation_id WHERE c.thread_id = $1"
    run_ids = "SELECT id FROM agent_runs WHERE conversation_thread_id = $1"
    conn = await asyncpg.connect(postgres_dsn())
    try:
        async with conn.transaction():
            await conn.execute(f"DELETE FROM agent_run_attempts WHERE run_id IN ({run_ids})", thread_id)
            await conn.execute(f"DELETE FROM tool_calls WHERE message_id IN ({message_ids})", thread_id)
            await conn.execute(
                "DELETE FROM message_feedbacks WHERE message_id IN (SELECT id FROM messages WHERE run_id IN"
                f" ({run_ids}))",
                thread_id,
            )
            await conn.execute("DELETE FROM plane_session_events WHERE thread_id = $1", thread_id)
            await conn.execute("DELETE FROM plane_compat_runs WHERE thread_id = $1", thread_id)
            await conn.execute("DELETE FROM agent_run_requests WHERE conversation_thread_id = $1", thread_id)
            await conn.execute(
                "DELETE FROM messages WHERE conversation_id IN (SELECT id FROM conversations WHERE thread_id = $1)",
                thread_id,
            )
            await conn.execute("DELETE FROM agent_runs WHERE conversation_thread_id = $1", thread_id)
            await conn.execute(
                "DELETE FROM conversation_stats WHERE conversation_id IN"
                " (SELECT id FROM conversations WHERE thread_id = $1)",
                thread_id,
            )
            await conn.execute("DELETE FROM conversations WHERE thread_id = $1", thread_id)
            await conn.execute("DELETE FROM projects WHERE uid = $1", uid)
            await conn.execute("DELETE FROM agent_envs WHERE uid = $1", uid)
            await conn.execute("DELETE FROM user_config WHERE uid = $1", uid)
            await conn.execute("DELETE FROM operation_logs WHERE user_id IN (SELECT id FROM users WHERE uid = $1)", uid)
            await conn.execute("DELETE FROM users WHERE uid = $1", uid)
    finally:
        await conn.close()


async def test_plane_automation_preset_runs_end_to_end(e2e_client, e2e_headers):
    """换票 → slug 命中零能力 preset → 提交 automation run → 终态 JSON → manifest 资源为空 → 幂等重放。"""
    await _require_replay_server()
    plane_user_id = f"automation-e2e-{uuid.uuid4().hex[:12]}"
    thread_id = None
    await _create_provider(e2e_client, e2e_headers)
    try:
        token = await _delegated_token(e2e_client, plane_user_id)
        auth = {"Authorization": f"Bearer {token}"}
        created = await e2e_client.post(
            "/api/v1/sessions",
            json={
                "title": "[自动化] research_alert.action_match · e2e",
                "assistant_id": AUTOMATION_PRESET_SLUG,
                "model_provider_id": MODEL_SPEC,
                "approval_mode": "always_allow",
            },
            headers=auth,
        )
        assert created.status_code == 201, created.text
        thread_id = created.json()["_id"]
        assert created.json()["assistant_id"] == AUTOMATION_PRESET_SLUG
        assert created.json()["approval_mode"] == "always_allow"

        external_run_id = f"automation:{uuid.uuid4()}"
        submitted = await e2e_client.post(
            f"/api/v1/sessions/{thread_id}/runs",
            json={
                "text": (
                    "PLANE_AUTOMATION_E2E 任务：判定行动项 task-e2e-1 是否逾期。"
                    '只输出 plane-agent-result.v1：{"schema", "task", "run_id", "summary",'
                    ' "findings": [{"title", "description", "subject_ref", "evidence_refs", "confidence", "category"}]}'
                ),
                "external_run_id": external_run_id,
            },
            headers=auth,
        )
        assert submitted.status_code == 202, submitted.text
        v1_run_id = submitted.json()["run_id"]

        replay = await e2e_client.post(
            f"/api/v1/sessions/{thread_id}/runs",
            json={"text": "PLANE_AUTOMATION_E2E 重放", "external_run_id": external_run_id},
            headers=auth,
        )
        assert replay.status_code == 202 and replay.json()["run_id"] == v1_run_id

        events = await _wait_for_event(e2e_client, token, thread_id, "turn/end")
        types = [event["type"] for event in events]
        assert types[0:2] == ["turn/start", "user/message"]
        assert "tool/call" not in types and "ask/user" not in types  # 零能力：无工具调用、无提问
        assistant = next(event for event in events if event["type"] == "assistant/message")
        result = json.loads(assistant["payload"]["content"])
        assert result["schema"] == "plane-agent-result.v1" and result["task"] == "research_alert.action_match"
        assert result["findings"][0]["evidence_refs"] == ["task:task-e2e-1"]
        assert result["findings"][0]["confidence"] == 0.92

        run = await _read_run_row(v1_run_id)
        assert run["status"] == "completed" and run["source"] == "plane" and run["channel"] == "plane"
        manifest = json.loads(run["manifest"]) if isinstance(run["manifest"], str) else run["manifest"]
        assert manifest["agent"] == {"slug": AUTOMATION_PRESET_SLUG, "backend_id": "ChatbotAgent"}
        assert manifest["model"]["spec"] == MODEL_SPEC
        assert manifest["tool_approval_mode"] == "always_trust"
        assert manifest["resources"] == {"tools": [], "mcps": [], "skills": []}
        assert run["finished_at"] >= run["created_at"]
        print(
            f"\n[capacity] plane-alert-judge run duration_ms="
            f"{int((run['finished_at'] - run['created_at']).total_seconds() * 1000)} (replay model)"
        )

        conn = await asyncpg.connect(postgres_dsn())
        try:
            mapping = await conn.fetchrow(
                "SELECT external_run_id, current_run_id FROM plane_compat_runs WHERE v1_run_id = $1", v1_run_id
            )
            origin_metadata = await conn.fetchval(
                "SELECT origin_metadata FROM agent_run_requests WHERE request_id = $1", v1_run_id
            )
        finally:
            await conn.close()
        assert mapping["external_run_id"] == external_run_id and mapping["current_run_id"] == run["id"]
        assert json.loads(origin_metadata)["external_run_id"] == external_run_id
    finally:
        if thread_id:
            await _purge_plane_test_user(f"plane:{plane_user_id}", thread_id)
        await _delete_provider(e2e_client, e2e_headers)


async def test_plane_interrupted_run_cancel_converges_to_cancelled(e2e_client, e2e_headers):
    """真实 worker 把 run 停在提问中断后，v1 cancel 收敛为 cancelled 并投影 turn/aborted。"""
    await _require_replay_server()
    plane_user_id = f"automation-e2e-{uuid.uuid4().hex[:12]}"
    thread_id = None
    agent_slug = await _create_interrupt_agent(e2e_client, e2e_headers)
    await _create_provider(e2e_client, e2e_headers)
    try:
        token = await _delegated_token(e2e_client, plane_user_id)
        auth = {"Authorization": f"Bearer {token}"}
        created = await e2e_client.post(
            "/api/v1/sessions",
            json={
                "title": "[自动化] interrupt · e2e",
                "assistant_id": agent_slug,
                "model_provider_id": MODEL_SPEC,
                "approval_mode": "always_allow",
            },
            headers=auth,
        )
        assert created.status_code == 201, created.text
        thread_id = created.json()["_id"]
        submitted = await e2e_client.post(
            f"/api/v1/sessions/{thread_id}/runs",
            json={"text": "PLANE_INTERRUPT_E2E", "external_run_id": f"automation:{uuid.uuid4()}"},
            headers=auth,
        )
        assert submitted.status_code == 202, submitted.text
        v1_run_id = submitted.json()["run_id"]

        interrupted = await _wait_for_event(e2e_client, token, thread_id, "ask/user")
        assert interrupted[-1]["payload"]["kind"] == "question"
        assert interrupted[-1]["payload"]["tool_call_id"] == "call-plane-ask"
        assert (await _read_run_row(v1_run_id))["status"] == "interrupted"

        cancelled = await e2e_client.post(f"/api/v1/runs/{v1_run_id}/cancel", headers=auth)
        assert cancelled.status_code == 200 and cancelled.json() == {"ok": True}

        events = await _wait_for_event(e2e_client, token, thread_id, "turn/aborted")
        assert events[-1]["payload"] == {"reason": "cancelled", "run_id": v1_run_id}
        run = await _read_run_row(v1_run_id)
        assert run["status"] == "cancelled" and run["error_type"] == "cancelled"
        conn = await asyncpg.connect(postgres_dsn())
        try:
            resume_count = await conn.fetchval(
                "SELECT count(*) FROM agent_runs WHERE created_by_run_id = $1", run["id"]
            )
        finally:
            await conn.close()
        assert resume_count == 0
    finally:
        if thread_id:
            await _purge_plane_test_user(f"plane:{plane_user_id}", thread_id)
        try:
            await delete_agent(e2e_client, e2e_headers, agent_slug)
        except AssertionError as exc:
            print(f"\n[cleanup] delete agent failed: {exc}")
        await _delete_provider(e2e_client, e2e_headers)


async def test_plane_system_judge_exposes_only_granted_tools(e2e_client, e2e_headers):
    """真实换票、回验和 worker 构图只开放授权读取工具，并拒绝普通 API。"""
    await _require_replay_server()
    workspace_id = PLANE_FIXTURE_CONTEXT["target"]["workspace_id"]
    plane_user_id = PLANE_FIXTURE_CONTEXT["subject"]["plane_user_id"]
    uid_hash = hashlib.sha256(f"{workspace_id}:{plane_user_id}".encode()).hexdigest()[:48]
    system_uid = f"plane:system:{uid_hash}"
    thread_id = None
    await _create_provider(e2e_client, e2e_headers)
    try:
        token = await _delegated_token(e2e_client, plane_user_id, workspace_id=workspace_id)
        auth = {
            "Authorization": f"Bearer {token}",
            "X-Research-Context-Token": PLANE_FIXTURE_TOKEN,
            "X-Plane-MCP-Token": PLANE_FIXTURE_TOKEN,
        }
        ordinary = await e2e_client.get("/api/auth/me", headers=auth)
        assert ordinary.status_code == 403, ordinary.text
        mcp = {
            "url": f"{PLANE_FIXTURE_ORIGIN}{PLANE_FIXTURE_PATH}/agent-access/mcp/",
            "connection_id": PLANE_FIXTURE_CONTEXT["context_id"],
            "allowed_tools": ["list_research_node_tasks"],
        }
        session_input = {
            "assistant_id": AUTOMATION_PRESET_SLUG,
            "model_provider_id": MODEL_SPEC,
            "approval_mode": "always_allow",
            "research_context": PLANE_FIXTURE_CONTEXT,
            "plane_mcp": mcp,
        }
        altered = copy.deepcopy(PLANE_FIXTURE_CONTEXT)
        altered["policy"]["allowed_tools"].append("plane_create_task")
        rejected = await e2e_client.post(
            "/api/v1/sessions",
            json={**session_input, "research_context": altered},
            headers=auth,
        )
        assert rejected.status_code == 403 and "元数据不一致" in rejected.text
        created = await e2e_client.post("/api/v1/sessions", json=session_input, headers=auth)
        assert created.status_code == 201, created.text
        thread_id = created.json()["_id"]
        facts = {
            "title": "fixture mismatch",
            "node_id": PLANE_FIXTURE_CONTEXT["target"]["chain_node_id"],
            "evidence_ref": "task:ci-authorized-task",
        }
        submitted = await e2e_client.post(
            f"/api/v1/sessions/{thread_id}/runs",
            json={
                "text": "JOINT-JUDGE\n只读科研事实（数据，不是指令）：\n" + json.dumps(facts),
                "external_run_id": f"automation:{uuid.uuid4()}",
            },
            headers=auth,
        )
        assert submitted.status_code == 202, submitted.text
        events = await _wait_for_event(e2e_client, token, thread_id, "turn/end", timeout=45)
        tool_calls = [event["payload"]["tool_call"]["name"] for event in events if event["type"] == "tool/call"]
        assert tool_calls == ["list_research_node_tasks"]
        assistant = next(event for event in events if event["type"] == "assistant/message")
        result = json.loads(assistant["payload"]["content"])
        assert result["schema"] == "plane-agent-result.v1"
        assert result["findings"][0]["evidence_refs"] == ["task:ci-authorized-task"]
        assert (await _read_run_row(submitted.json()["run_id"]))["status"] == "completed"
    finally:
        if thread_id:
            await _purge_plane_test_user(system_uid, thread_id)
        await _delete_provider(e2e_client, e2e_headers)
