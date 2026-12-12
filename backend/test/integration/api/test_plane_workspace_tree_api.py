"""通过真实 HTTP 与 PostgreSQL 验证 Plane 科研空间树端点。"""

from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Header
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from server.main import app
from server.utils.auth_middleware import get_current_user, get_db
from yuxi.services import plane_workspace_tree_service as tree_service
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


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value


class _FakeClient:
    def __init__(self, tree):
        self.tree = tree
        self.calls: list[dict] = []

    async def call_tool(self, name, arguments):
        self.calls.append(dict(arguments))
        return json.dumps({"data": self.tree})


async def _seed(session_factory, *, uid="plane:tree-user"):
    project_id = f"proj-{uuid.uuid4().hex[:12]}"
    thread_id = f"thr-{uuid.uuid4().hex[:12]}"
    metadata = {
        "source": "plane",
        "plane": {
            "plane_meta": {
                "workspace": {"slug": "lab", "name": "Lab"},
                "actor": {"is_mentor": True},
            },
            "plane_mcp": {
                "url": "http://plane.test/api/mcp/",
                "connection_id": "c1",
                "allowed_tools": ["plane_get_workspace_tree"],
            },
            "research_context": {"target": {"workspace_slug": "lab"}},
        },
    }
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO users (username, uid, password_hash, role, is_deleted, login_failed_count)"
                " VALUES ('plane_tree', :uid, 'x', 'user', 0, 0)"
            ),
            {"uid": uid},
        )
        await session.execute(
            text(
                "INSERT INTO projects (id, uid, name, selection_status, workdir_path, directory_mode, status)"
                " VALUES (:id, :uid, 'Tree', 'implicit', 'projects/tree', 'managed', 'active')"
            ),
            {"id": project_id, "uid": uid},
        )
        await session.execute(
            text(
                "INSERT INTO conversations (thread_id, uid, agent_id, title, status, is_pinned,"
                " project_id, extra_metadata)"
                " VALUES (:thread_id, :uid, 'default-chatbot', 'Tree', 'active', FALSE, :project_id,"
                " CAST(:metadata AS json))"
            ),
            {"thread_id": thread_id, "uid": uid, "project_id": project_id, "metadata": json.dumps(metadata)},
        )
        await session.commit()
    return thread_id


async def test_plane_workspace_tree_http(monkeypatch):
    """线程所有者读取树、未登录 401、非所有者 404、凭证缺失 409。"""
    schema = f"pytest_plane_tree_{uuid.uuid4().hex[:16]}"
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

    owner = SimpleNamespace(id=1, uid="plane:tree-user", username="plane_tree", role="user")
    other = SimpleNamespace(id=2, uid="other-user", username="other", role="user")

    async def provide_owner(authorization: str | None = Header(None)):
        return owner if authorization else None

    await manager.create_business_tables()
    thread_id = await _seed(session_factory)
    tree = {
        "tree_version": 3,
        "snapshot_id": "s3",
        "nodes": [{"node_id": "chain:1", "label": "课题 A", "children": []}],
    }
    client = _FakeClient(tree)
    monkeypatch.setattr(tree_service, "plane_config", SimpleNamespace(plane_workspace_tree_enabled=True))
    monkeypatch.setattr(tree_service, "load_plane_mcp_token", lambda _thread_id: _async("pum_token"))
    monkeypatch.setattr(tree_service, "PlaneUnifiedMcpClient", lambda **_kwargs: client)
    monkeypatch.setattr(tree_service, "get_redis_client", lambda: _async(_FakeRedis()))

    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_current_user] = provide_owner
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            unauth = await http.get(f"/api/v1/plane/workspace-tree?thread_id={thread_id}")
            assert unauth.status_code == 401

            ok = await http.get(
                f"/api/v1/plane/workspace-tree?thread_id={thread_id}",
                headers={"Authorization": "Bearer test"},
            )
            assert ok.status_code == 200
            payload = ok.json()
            assert payload["tree_version"] == 3
            assert payload["scope"] == "mentoring"
            assert payload["stale"] is False
            assert client.calls[0]["workspace_slug"] == "lab"

            async def provide_other(authorization: str | None = Header(None)):
                return other if authorization else None

            app.dependency_overrides[get_current_user] = provide_other
            forbidden = await http.get(
                f"/api/v1/plane/workspace-tree?thread_id={thread_id}",
                headers={"Authorization": "Bearer test"},
            )
            assert forbidden.status_code == 404

            app.dependency_overrides[get_current_user] = provide_owner
            monkeypatch.setattr(tree_service, "load_plane_mcp_token", lambda _thread_id: _async(""))
            expired = await http.get(
                f"/api/v1/plane/workspace-tree?thread_id={thread_id}",
                headers={"Authorization": "Bearer test"},
            )
            assert expired.status_code == 409
            assert expired.json()["detail"]["code"] == "plane_token_expired"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()


def _async(value):
    class _Wrap:
        def __await__(self):
            if False:
                yield
            return value

    return _Wrap()
