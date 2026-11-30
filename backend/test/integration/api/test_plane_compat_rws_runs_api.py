"""通过真实 HTTP 与 PostgreSQL 验证 Plane RWS 共享执行回执链路。"""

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
from server.utils.auth_middleware import get_current_user, get_db
from yuxi.services.plane_auth_service import PlaneConfig
from yuxi.services.plane_rws_runtime import PlaneRwsRuntimeError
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
    """该测试不创建 Sandbox 资源（执行器由替身接管）。"""
    yield


async def _seed_user(session_factory):
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO users (username, uid, password_hash, role, is_deleted, login_failed_count)"
                " VALUES ('plane_rws_it', 'plane:rws-it-user', 'x', 'user', 0, 0)"
            )
        )
        await session.commit()


async def test_plane_rws_runs_http_receipt_round_trip(monkeypatch):
    """服务凭证、503/502 语义与回执幂等落库在真实 HTTP+PG 上闭环。"""
    schema = f"pytest_plane_rws_{uuid.uuid4().hex[:16]}"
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

    test_user = SimpleNamespace(id=1, uid="plane:rws-it-user", username="plane_rws_it", role="user")

    async def provide_user(authorization: str | None = Header(None)):
        return test_user if authorization else None

    await manager.create_business_tables()
    await _seed_user(session_factory)

    import server.routers.plane_compat_router as router_mod
    import yuxi.services.plane_rws_runtime as runtime_mod

    executed: list[dict] = []

    class FakeRuntime:
        def __init__(self, *, config, executor):
            pass

        async def execute(self, **kwargs):
            executed.append(kwargs)
            if kwargs["run_id"] == "run-fail-1":
                raise PlaneRwsRuntimeError("Plane run binding 失效")
            return {
                "run_id": kwargs["run_id"],
                "study_id": "study-1",
                "working_copy_id": "copy-1",
                "grant_id": "grant-1",
                "branch": "agent/run-1",
                "execution_workspace": "/srv/rws/copies/run-1/workspace",
                "execution_assets": "/srv/rws/assets/grant-1",
                "ok": True,
                "content": "shared output",
                "changed_paths": ["out/result.txt"],
                "outputs": {"result_path": "out/result.txt"},
                "plane_receipt": {"run": {"status": "SUCCEEDED"}},
            }

    monkeypatch.setattr(runtime_mod, "PlaneRwsRuntime", FakeRuntime)
    monkeypatch.setattr(router_mod, "plane_config", PlaneConfig(plane_service_token="svc-secret"))
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_current_user] = provide_user
    body = {
        "run_id": "run-http-1",
        "token": "short-term-token-value",
        "argv": ["/bin/sh", "-c", "cat /assets/data/a.csv"],
        "changed_paths": ["out/result.txt"],
        "outputs": {"result_path": "out/result.txt"},
        "request_id": "receipt-1",
    }
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            denied = await client.post("/api/v1/research/rws-runs", json=body)
            assert denied.status_code == 403
            assert executed == []

            unconfigured = await client.post(
                "/api/v1/research/rws-runs", json=body, headers={"Authorization": "Bearer svc-secret"}
            )
            assert unconfigured.status_code == 503
            assert executed == []

            monkeypatch.setattr(
                router_mod,
                "plane_config",
                PlaneConfig(
                    plane_service_token="svc-secret",
                    plane_rws_api_url="http://plane",
                    plane_rws_runner_url="http://rws-runner",
                    plane_rws_runner_token="runner-secret",
                ),
            )
            monkeypatch.setattr(router_mod, "plane_rws_configured", lambda _config: True)
            invalid = await client.post(
                "/api/v1/research/rws-runs",
                json={**body, "run_id": "bad run"},
                headers={"Authorization": "Bearer svc-secret"},
            )
            assert invalid.status_code == 422

            accepted = await client.post(
                "/api/v1/research/rws-runs", json=body, headers={"Authorization": "Bearer svc-secret"}
            )
            assert accepted.status_code == 200, accepted.text
            receipt = accepted.json()
            assert receipt["ok"] is True
            assert receipt["grant_id"] == "grant-1"
            assert isinstance(receipt["created_at"], float)
            assert "short-term-token-value" not in accepted.text

            replayed = await client.post(
                "/api/v1/research/rws-runs", json=body, headers={"Authorization": "Bearer svc-secret"}
            )
            assert replayed.status_code == 200
            assert replayed.json()["run_id"] == "run-http-1"

            failed = await client.post(
                "/api/v1/research/rws-runs",
                json={**body, "run_id": "run-fail-1"},
                headers={"Authorization": "Bearer svc-secret"},
            )
            assert failed.status_code == 502
            assert failed.json()["detail"] == "Plane run binding 失效"

            async with session_factory() as session:
                rows = await session.execute(
                    text(
                        "SELECT run_id, study_id, grant_id, ok, content, changed_paths, outputs, plane_receipt"
                        " FROM plane_rws_runs ORDER BY run_id"
                    )
                )
                receipts = rows.all()
                assert len(receipts) == 1  # 失败 run 不落回执；重放覆盖同一行
                row = receipts[0]
            assert row.run_id == "run-http-1"
            assert row.study_id == "study-1"
            assert row.grant_id == "grant-1"
            assert row.ok is True
            assert row.content == "shared output"
            assert row.changed_paths == ["out/result.txt"]
            assert row.plane_receipt == {"run": {"status": "SUCCEEDED"}}
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()
