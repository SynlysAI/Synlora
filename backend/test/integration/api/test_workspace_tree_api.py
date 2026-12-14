"""通过真实 HTTP 与隔离 Schema 的 PostgreSQL 验证个人空间「对话产物」可见性。"""

from __future__ import annotations

import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from server.main import app
from server.utils.auth_middleware import get_current_user, get_db
from yuxi.storage.postgres.manager import PostgresManager
from yuxi.storage.postgres.models_business import Conversation, Project
from yuxi.utils.datetime_utils import utc_now_naive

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


async def _seed_users_and_agent(session_factory, users: list[SimpleNamespace]) -> None:
    """隔离 Schema 内的种子数据：两个普通用户与一个默认智能体。"""
    async with session_factory() as session:
        for user in users:
            await session.execute(
                text(
                    "INSERT INTO users (username, uid, password_hash, role, is_deleted, login_failed_count)"
                    " VALUES (:username, :uid, 'x', 'user', 0, 0)"
                ),
                {"username": user.username, "uid": user.uid},
            )
        await session.execute(
            text(
                "INSERT INTO agents (slug, backend_id, name, pics, config_json, share_config, is_default, is_subagent)"
                " VALUES ('default-chatbot', 'chatbot', 'IT 助手', '[]'::jsonb, '{}'::jsonb,"
                ' (\'{ "version": 2, "read_scope": { "access_level": "global",'
                ' "department_ids": [], "user_uids": [] } }\')::jsonb, TRUE, FALSE)'
            )
        )
        await session.commit()


async def _add_conversation(
    session_factory, *, uid: str, project_id: str, title: str, metadata: dict, age: timedelta, status: str = "active"
) -> None:
    """直接写入一条带指定更新时间与状态的对话，用于验证排序与可见口径。"""
    async with session_factory() as session:
        session.add(
            Conversation(
                thread_id=f"thread-{uuid.uuid4().hex[:12]}",
                uid=uid,
                agent_id="default-chatbot",
                title=title,
                status=status,
                project_id=project_id,
                extra_metadata=metadata,
                updated_at=utc_now_naive() - age,
            )
        )
        await session.commit()


async def _add_linked_project_sharing_workdir(session_factory, *, uid: str, workdir_path: str) -> str:
    """再建一个绑定同一 Workdir 的 linked Project，验证共享目录时对话数与最近对话合并。"""
    async with session_factory() as session:
        project = Project(
            id=str(uuid.uuid4()),
            uid=uid,
            name="共享目录的项目",
            selection_status="selectable",
            workdir_path=workdir_path,
            directory_mode="linked",
            status="active",
        )
        session.add(project)
        await session.commit()
        return project.id


async def test_workspace_tree_lists_implicit_workdir_for_owner_only(monkeypatch, tmp_path):
    """implicit Workdir 以最近对话标题出现在本人个人空间，共享目录合并计数；其他用户与未绑定目录不可见。"""

    monkeypatch.setenv("YUXI_USER_DATA_DIR", str(tmp_path / "threads"))
    schema = f"pytest_workspace_tree_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    scoped_engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        pool_pre_ping=True,
        connect_args={"server_settings": {"search_path": schema}},
    )
    previous_overrides = app.dependency_overrides.copy()
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        manager = object.__new__(PostgresManager)
        PostgresManager.__init__(manager)
        manager.async_engine = scoped_engine
        manager._initialized = True
        session_factory = async_sessionmaker(scoped_engine, expire_on_commit=False)

        async def provide_db():
            async with session_factory() as session:
                yield session

        owner = SimpleNamespace(id=1, uid="tree-owner", username="tree_owner", role="user", department_id=1)
        outsider = SimpleNamespace(id=2, uid="tree-outsider", username="tree_outsider", role="user", department_id=1)
        current_user = {"value": owner}

        async def provide_user(authorization: str | None = Header(None)):
            return current_user["value"] if authorization else None

        await manager.create_business_tables()
        await _seed_users_and_agent(session_factory, [owner, outsider])
        app.dependency_overrides[get_db] = provide_db
        app.dependency_overrides[get_current_user] = provide_user

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            created = await client.post(
                "/api/chat/thread",
                json={"agent_id": "default-chatbot", "title": "较新的对话", "metadata": {}},
                headers={"Authorization": "Bearer test"},
            )
            assert created.status_code == 200, created.text
            thread = created.json()
            workdir_name = thread["workdir_path"].rsplit("/", 1)[-1]
            for title, metadata, age, status in (
                ("较旧的对话", {}, timedelta(days=1), "active"),
                ("归档对话", {}, timedelta(hours=1), "archived"),
                ("调用会话", {"source": "agent_call"}, timedelta(minutes=30), "active"),
            ):
                await _add_conversation(
                    session_factory,
                    uid=owner.uid,
                    project_id=thread["project_id"],
                    title=title,
                    metadata=metadata,
                    age=age,
                    status=status,
                )
            implicit_projects = await client.get(
                "/api/workspace/tree", params={"path": "/projects"}, headers={"Authorization": "Bearer t"}
            )
            assert implicit_projects.status_code == 200, implicit_projects.text
            implicit_entries = {entry["name"]: entry for entry in implicit_projects.json()["entries"]}
            assert implicit_entries[workdir_name]["conversation_count"] == 2

            shared_project_id = await _add_linked_project_sharing_workdir(
                session_factory, uid=owner.uid, workdir_path=thread["workdir_path"]
            )
            await _add_conversation(
                session_factory,
                uid=owner.uid,
                project_id=shared_project_id,
                title="共享目录里的对话",
                metadata={},
                age=timedelta(days=2),
            )

            root = await client.get("/api/workspace/tree", params={"path": "/"}, headers={"Authorization": "Bearer t"})
            assert root.status_code == 200, root.text
            root_entries = {entry["name"]: entry for entry in root.json()["entries"]}
            assert root_entries["agents"]["title"] == "智能体文件"
            assert root_entries["projects"]["title"] == "对话产物"
            assert "saved_artifacts" not in root_entries

            projects = await client.get(
                "/api/workspace/tree", params={"path": "/projects"}, headers={"Authorization": "Bearer t"}
            )
            assert projects.status_code == 200, projects.text
            entries = {entry["name"]: entry for entry in projects.json()["entries"]}
            assert entries[workdir_name]["title"] == "较新的对话"
            assert entries[workdir_name]["thread_id"] == thread["id"]
            assert entries[workdir_name]["conversation_count"] == 3
            assert entries[workdir_name]["description"] == "IT 助手 · 3 个对话"
            assert entries[workdir_name]["conversation_updated_at"]

            # 未绑定任何 Project 的孤儿目录对本人也隐藏。
            orphan_root = tmp_path / "threads" / "shared" / owner.uid / "workspace" / "projects"
            (orphan_root / "2026-01-01_00-00-00_00000000").mkdir(parents=True)
            with_orphan = await client.get(
                "/api/workspace/tree", params={"path": "/projects"}, headers={"Authorization": "Bearer t"}
            )
            assert {
                entry["name"] for entry in with_orphan.json()["entries"] if entry["name"].endswith("_00000000")
            } == set()

            # 另一用户即使在自己的 Workspace 里放了同名目录，也不会因为同名而可见。
            (tmp_path / "threads" / "shared" / outsider.uid / "workspace" / "projects" / workdir_name).mkdir(
                parents=True
            )
            current_user["value"] = outsider
            outsider_view = await client.get(
                "/api/workspace/tree", params={"path": "/projects"}, headers={"Authorization": "Bearer t"}
            )
            assert outsider_view.status_code == 200, outsider_view.text
            assert workdir_name not in {entry["name"] for entry in outsider_view.json()["entries"]}
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()
