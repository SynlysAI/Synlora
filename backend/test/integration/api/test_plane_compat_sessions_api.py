"""通过真实 HTTP 与 PostgreSQL 验证 Plane v1 Sessions 兼容面主链路。"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Header
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from server.main import app
from server.utils.auth_middleware import get_current_user, get_db, get_plane_runtime_user
from yuxi.services.agent_config_service import initialize_agent_presets
from yuxi.storage.postgres.models_business import Conversation
from yuxi.storage.postgres.manager import PostgresManager

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """该测试使用独立 Schema，不依赖运行中的 API 数据库版本。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """该测试不创建知识库资源。"""
    yield


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """该测试不创建 Sandbox 资源。"""
    yield


async def _seed(session_factory):
    """种子数据：联邦用户与默认智能体。"""
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO users (username, uid, password_hash, role, is_deleted, login_failed_count)"
                " VALUES ('plane_it', 'plane:it-user', 'x', 'user', 0, 0)"
            )
        )
        await session.execute(
            text(
                "INSERT INTO agents (slug, backend_id, name, pics, config_json, share_config, is_default, is_subagent)"
                " VALUES ('default-chatbot', 'chatbot', 'IT', '[]'::jsonb, '{}'::jsonb,"
                ' (\'{ "version": 2, "read_scope": { "access_level": "global",'
                ' "department_ids": [], "user_uids": [] } }\')::jsonb, TRUE, FALSE)'
            )
        )
        await session.commit()


async def test_plane_v1_sessions_http_round_trip(monkeypatch):
    """会话 CRUD、run 提交幂等、事件回放与取消在真实 HTTP+PG 上闭环。"""
    schema = f"pytest_plane_api_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = scoped_engine
    manager._initialized = True
    session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)

    async def provide_db():
        async with session_factory() as session:
            yield session

    test_user = SimpleNamespace(id=1, uid="plane:it-user", username="plane_it", role="user")

    async def provide_user(authorization: str | None = Header(None)):
        # 模拟真实中间件行为：无凭证返回 None（端点统一 401）
        if not authorization:
            return None
        return test_user

    await manager.create_business_tables()
    await _seed(session_factory)

    import yuxi.services.plane_session_compat_service as compat_service

    submitted: list[dict] = []

    async def fake_submit(*, request_input, current_user, db):
        submitted.append({"request_id": request_input.request_id, "policy": request_input.queue_policy})
        return {"run_id": "run-http-1", "status": "dispatched"}

    monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_current_user] = provide_user
    app.dependency_overrides[get_plane_runtime_user] = provide_user
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            health = await client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["deployment_id"]

            unauth = await client.get("/api/v1/sessions")
            assert unauth.status_code == 401

            created = await client.post(
                "/api/v1/sessions",
                json={"title": "IT 会话", "approval_mode": "ask_for_dangerous"},
                headers={"Authorization": "Bearer test"},
            )
            assert created.status_code == 201
            session_doc = created.json()
            thread_id = session_doc["_id"]
            assert session_doc["origin"] == "plane"
            assert session_doc["approval_mode"] == "ask_for_dangerous"

            async with session_factory() as session:
                session.add(
                    Conversation(
                        thread_id=f"bot-{uuid.uuid4().hex[:8]}",
                        uid=test_user.uid,
                        agent_id="default-chatbot",
                        title="Bot 执行线程",
                        status="active",
                        project_id=session_doc["project_id"],
                        extra_metadata={"source": "bot"},
                    )
                )
                await session.commit()

            listed = await client.get("/api/v1/sessions", headers={"Authorization": "Bearer test"})
            assert [item["_id"] for item in listed.json()] == [thread_id]

            patched = await client.patch(
                f"/api/v1/sessions/{thread_id}",
                json={"approval_mode": "always_allow"},
                headers={"Authorization": "Bearer test"},
            )
            assert patched.status_code == 200
            assert patched.json()["approval_mode"] == "always_allow"

            run = await client.post(
                f"/api/v1/sessions/{thread_id}/runs",
                json={"text": "你好", "external_run_id": "ext-run-1"},
                headers={"Authorization": "Bearer test"},
            )
            assert run.status_code == 202
            v1_run_id = run.json()["run_id"]
            assert submitted and submitted[-1]["policy"] == "reject"

            replay = await client.post(
                f"/api/v1/sessions/{thread_id}/runs",
                json={"text": "你好", "external_run_id": "ext-run-1"},
                headers={"Authorization": "Bearer test"},
            )
            assert replay.status_code == 202
            assert replay.json()["run_id"] == v1_run_id
            assert len(submitted) == 1  # 幂等重放未重复提交

            events = await client.get(f"/api/v1/sessions/{thread_id}/events", headers={"Authorization": "Bearer test"})
            assert events.status_code == 200
            types = [item["type"] for item in events.json()]
            assert types == ["turn/start", "user/message"]
            assert all(item["payload"]["run_id"] == v1_run_id for item in events.json())

            runs = await client.get(f"/api/v1/sessions/{thread_id}/runs", headers={"Authorization": "Bearer test"})
            assert runs.status_code == 200
            assert runs.json()[0]["external_run_id"] == "ext-run-1"

            cancel = await client.post(f"/api/v1/runs/{v1_run_id}/cancel", headers={"Authorization": "Bearer test"})
            assert cancel.status_code == 200
            assert cancel.json() == {"ok": False}  # 内部 run 不存在于隔离库

            deleted = await client.delete(f"/api/v1/sessions/{thread_id}", headers={"Authorization": "Bearer test"})
            assert deleted.status_code == 200
            after_delete = await client.get(
                f"/api/v1/sessions/{thread_id}/events", headers={"Authorization": "Bearer test"}
            )
            assert after_delete.status_code == 404
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()


async def test_plane_v1_session_binds_automation_preset_and_rejects_concurrent_run(monkeypatch):
    """自动化 preset 可按 slug 绑定、审批模式覆盖语义成立，同会话并发提交返回 429 且不写映射。"""
    schema = f"pytest_plane_automation_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = scoped_engine
    manager._initialized = True
    session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)

    async def provide_db():
        async with session_factory() as session:
            yield session

    test_user = SimpleNamespace(id=1, uid="plane:it-user", username="plane_it", role="user")

    async def provide_user(authorization: str | None = Header(None)):
        return test_user if authorization else None

    await manager.create_business_tables()
    await _seed(session_factory)
    async with session_factory() as session:
        await initialize_agent_presets(session)

    import yuxi.services.plane_session_compat_service as compat_service
    from yuxi.services.plane_auth_service import PlaneConfig

    real_submit = compat_service.submit_agent_request
    submitted: list[dict] = []

    async def fake_submit(*, request_input, current_user, db):
        submitted.append(
            {
                "agent_slug": request_input.agent_slug,
                "approval": request_input.tool_approval_mode,
                "external_run_id": (request_input.origin.metadata or {}).get("external_run_id"),
            }
        )
        return {"run_id": f"run-http-{len(submitted)}", "status": "dispatched"}

    monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
    monkeypatch.setattr(compat_service, "plane_config", PlaneConfig(plane_default_approval_mode="always_allow"))
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_current_user] = provide_user
    app.dependency_overrides[get_plane_runtime_user] = provide_user
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            headers = {"Authorization": "Bearer test"}
            created = await client.post(
                "/api/v1/sessions",
                json={
                    "title": "[自动化] research_alert.action_match · e2e",
                    "assistant_id": "plane-alert-judge",
                    "approval_mode": "ask_for_dangerous",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            session_doc = created.json()
            thread_id = session_doc["_id"]
            assert session_doc["assistant_id"] == "plane-alert-judge"
            assert session_doc["approval_mode"] == "ask_for_dangerous"
            async with session_factory() as session:
                context = (
                    await session.execute(
                        text("SELECT config_json->'context' FROM agents WHERE slug = 'plane-alert-judge'")
                    )
                ).scalar_one()
            assert context["tools"] == [] and context["skills"] == [] and context["subagents"] == []
            assert "不向用户提问" in context["system_prompt"]

            # 部署默认 always_allow 为覆盖语义：会话要求 ask_for_dangerous 仍提交 always_trust
            run = await client.post(
                f"/api/v1/sessions/{thread_id}/runs",
                json={"text": "判定", "external_run_id": "automation:run-1"},
                headers=headers,
            )
            assert run.status_code == 202, run.text
            assert submitted[-1] == {
                "agent_slug": "plane-alert-judge",
                "approval": "always_trust",
                "external_run_id": "automation:run-1",
            }

            # 部署默认非 always_allow 时按会话审批模式映射
            monkeypatch.setattr(
                compat_service, "plane_config", PlaneConfig(plane_default_approval_mode="ask_for_dangerous")
            )
            second = await client.post(
                f"/api/v1/sessions/{thread_id}/runs",
                json={"text": "再判定", "external_run_id": "automation:run-2"},
                headers=headers,
            )
            assert second.status_code == 202, second.text
            assert submitted[-1]["approval"] == "default"

            # 同会话已有 FIFO 队头：真实提交路径按老平台口径 429，且不写兼容映射
            monkeypatch.setattr(compat_service, "submit_agent_request", real_submit)
            async with session_factory() as session:
                conversation_id = (
                    await session.execute(text("SELECT id FROM conversations WHERE thread_id = :t"), {"t": thread_id})
                ).scalar_one()
                message_id = (
                    await session.execute(
                        text(
                            "INSERT INTO messages (conversation_id, role, content, message_type, delivery_status)"
                            " VALUES (:cid, 'user', '排队的请求', 'text', 'complete') RETURNING id"
                        ),
                        {"cid": conversation_id},
                    )
                ).scalar_one()
                await session.execute(
                    text(
                        "INSERT INTO agent_run_requests (request_id, uid, agent_slug, conversation_thread_id, source,"
                        " channel, origin_metadata, queue_policy, status, input_message_id, input_payload,"
                        " created_at, updated_at)"
                        " VALUES ('queued-head', :uid, 'plane-alert-judge', :thread, 'plane', 'plane', '{}'::json,"
                        " 'enqueue', 'queued', :mid, '{}'::json, now(), now())"
                    ),
                    {"uid": test_user.uid, "thread": thread_id, "mid": message_id},
                )
                await session.commit()
            concurrent = await client.post(
                f"/api/v1/sessions/{thread_id}/runs",
                json={"text": "并发", "external_run_id": "automation:run-3"},
                headers=headers,
            )
            assert concurrent.status_code == 429, concurrent.text
            async with session_factory() as session:
                mappings = (
                    (
                        await session.execute(
                            text("SELECT external_run_id FROM plane_compat_runs WHERE thread_id = :t"), {"t": thread_id}
                        )
                    )
                    .scalars()
                    .all()
                )
            assert "automation:run-3" not in mappings
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()


@pytest.mark.asyncio
async def test_plane_sessions_get_isolated_implicit_projects(monkeypatch):
    """带 plane_meta 的每个会话各自获得 implicit Project 与独立 Workdir，不再共享 Plane 工作区项目。"""
    import yuxi.services.plane_context_service as context_service
    import yuxi.services.plane_session_compat_service as compat_service

    schema = f"pytest_plane_proj_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = scoped_engine
    manager._initialized = True
    session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)

    async def provide_db():
        async with session_factory() as session:
            yield session

    test_user = SimpleNamespace(id=1, uid="plane:it-user", username="plane_it", role="user")

    async def provide_user(authorization: str | None = Header(None)):
        return test_user if authorization else None

    async def fake_validate(*, token, expected):
        return None

    await manager.create_business_tables()
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO users (username, uid, password_hash, role, is_deleted, login_failed_count)"
                " VALUES ('plane_it', 'plane:it-user', 'x', 'user', 0, 0)"
            )
        )
        await session.execute(
            text(
                "INSERT INTO agents (slug, backend_id, name, pics, config_json, share_config, is_default, is_subagent)"
                " VALUES ('default-chatbot', 'chatbot', 'IT', '[]'::jsonb, '{}'::jsonb,"
                ' (\'{ "version": 2, "read_scope": { "access_level": "global",'
                ' "department_ids": [], "user_uids": [] } }\')::jsonb, TRUE, FALSE)'
            )
        )
        await session.commit()

    monkeypatch.setattr(context_service, "validate_research_context", fake_validate)
    import server.routers.plane_compat_router as router_mod

    monkeypatch.setattr(router_mod, "validate_research_context", fake_validate)
    monkeypatch.setattr(compat_service, "validate_research_context", fake_validate)

    async def fake_submit(*, request_input, current_user, db):
        return {"run_id": "run-isolated-1", "status": "dispatched"}

    monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_current_user] = provide_user
    app.dependency_overrides[get_plane_runtime_user] = provide_user
    try:
        plane_meta = {
            "workspace": {"id": "ws-uuid-1", "slug": "ws", "name": "研发工作区"},
            "target": {"type": "WORKSPACE"},
        }
        research_context = {
            "schema_version": "agent-context.v3",
            "context_id": "ctx-1",
            "context_hash": "h1",
            "issuer": "http://plane.test",
            "target": {"type": "WORKSPACE", "workspace_id": "ws-uuid-1", "workspace_slug": "ws"},
            "subject": {"plane_user_id": "u1"},
            "policy": {"policy_id": "p1", "policy_hash": "ph1", "allowed_tools": []},
        }
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post(
                "/api/v1/sessions",
                json={"title": "节点 A", "plane_meta": plane_meta, "research_context": research_context},
                headers={"Authorization": "Bearer test", "X-Research-Context-Token": "t"},
            )
            assert created.status_code == 201, created.text
            first_project_id = created.json()["project_id"]
            assert str(uuid.UUID(first_project_id)) == first_project_id  # 必须是合法 UUID
            async with session_factory() as session:
                rows = await session.execute(
                    text(
                        "SELECT id, name, selection_status, workdir_path FROM projects"
                        " WHERE uid = :uid ORDER BY created_at, id"
                    ),
                    {"uid": test_user.uid},
                )
                projects = rows.all()
            assert [(row.id, row.selection_status, row.name) for row in projects] == [
                (first_project_id, "implicit", None)
            ]
            workdir_paths = {row.workdir_path for row in projects}

            # 同一 Plane 工作区的第二个会话获得另一个 implicit Project 与 Workdir
            again = await client.post(
                "/api/v1/sessions",
                json={"title": "节点 B", "plane_meta": plane_meta, "research_context": research_context},
                headers={"Authorization": "Bearer test", "X-Research-Context-Token": "t"},
            )
            assert again.status_code == 201, again.text
            second_project_id = again.json()["project_id"]
            assert second_project_id != first_project_id
            async with session_factory() as session:
                rows = await session.execute(
                    text("SELECT id, selection_status, workdir_path FROM projects WHERE uid = :uid"),
                    {"uid": test_user.uid},
                )
                projects = rows.all()
            assert {row.id for row in projects} == {first_project_id, second_project_id}
            assert {row.selection_status for row in projects} == {"implicit"}
            assert {row.workdir_path for row in projects} != workdir_paths
            assert len({row.workdir_path for row in projects}) == 2

            # 提交 run 不再把会话重绑到共享工作区项目
            run = await client.post(
                f"/api/v1/sessions/{created.json()['_id']}/runs",
                json={"text": "继续", "plane_meta": plane_meta, "research_context": research_context},
                headers={"Authorization": "Bearer test", "X-Research-Context-Token": "t"},
            )
            assert run.status_code == 202, run.text
            async with session_factory() as session:
                row = await session.execute(
                    text("SELECT project_id FROM conversations WHERE thread_id = :tid"),
                    {"tid": created.json()["_id"]},
                )
                assert row.scalar_one() == first_project_id

            # plane_meta 的工作区仍必须与签名上下文一致
            mismatched = dict(plane_meta, workspace={"id": "ws-other", "slug": "other", "name": "别处"})
            rejected = await client.post(
                "/api/v1/sessions",
                json={"title": "越权", "plane_meta": mismatched, "research_context": research_context},
                headers={"Authorization": "Bearer test", "X-Research-Context-Token": "t"},
            )
            assert rejected.status_code == 403, rejected.text
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()
