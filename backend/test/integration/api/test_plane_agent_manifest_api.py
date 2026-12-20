"""通过 Agent 与 Plane 兼容面验证清单可见性和系统任务准入。"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from server.main import app
from server.utils.auth_middleware import get_db
from yuxi.services import agent_request_service, agent_run_service, plane_context_service, plane_session_compat_service
from yuxi.agents.manifest import AgentManifestError
from yuxi.services.agent_config_service import initialize_agent_presets
from yuxi.services.agent_run_manifest_service import prepare_run_execution
from yuxi.services.plane_auth_service import PlaneConfig, issue_plane_delegated_token, system_plane_identity
from yuxi.services.workdir_service import resolve_authorized_workdir
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import Agent, AgentRun, Conversation, Department, PlaneCompatRun, User
from yuxi.storage.postgres.models_knowledge import Base as KnowledgeBase
from yuxi.utils.auth_utils import AuthUtils

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

SCHEMA = "synlora-agent-manifest.v1"
JUDGE = "plane-alert-judge"
ROLE = "research_alert.action_match"
WORKSPACE = "00000000-0000-4000-8000-000000000001"
OTHER_WORKSPACE = "00000000-0000-4000-8000-000000000002"
PLANE_USER = "00000000-0000-4000-8000-000000000003"
ISSUER = "http://plane.test"
TOOL = "list_research_node_tasks"
CONTEXT_TOKEN = "manifest-fixture-grant"


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """用例使用独立 PostgreSQL schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """用例不创建外部知识库。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """用例不创建运行沙盒。"""


@pytest.fixture
async def integration(monkeypatch, tmp_path):
    """只替换外部 Plane、Redis 与 Agent worker；身份、路由和持久化使用生产实现。"""
    monkeypatch.setenv("YUXI_USER_DATA_DIR", str(tmp_path / "user-data"))
    monkeypatch.setenv("JWT_SECRET_KEY", "synlora-manifest-integration-fixture-0001")
    url = os.environ["POSTGRES_URL"]
    schema = f"pytest_plane_manifest_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(url)
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def provide_db():
        async with factory() as session:
            yield session

    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    with monkeypatch.context() as overrides:
        overrides.setitem(app.dependency_overrides, get_db, provide_db)
        overrides.setattr(pg_manager, "_initialized", True)
        overrides.setattr(pg_manager, "AsyncSession", factory)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(User.metadata.create_all)
                await connection.run_sync(KnowledgeBase.metadata.create_all)
            async with factory() as db:
                department = Department(name="fixture")
                admin = User(username="manifest-admin", uid="manifest-admin", password_hash="unused", role="admin")
                member = User(username="manifest-member", uid="manifest-member", password_hash="unused", role="user")
                superadmin = User(
                    username="manifest-superadmin", uid="manifest-superadmin", password_hash="unused", role="superadmin"
                )
                admin.department = member.department = superadmin.department = department
                systems = {
                    ws: User(
                        username=f"system-{ws[-1]}",
                        uid=f"plane:{system_plane_identity(ws, PLANE_USER)}",
                        password_hash="unused",
                        role="user",
                    )
                    for ws in (WORKSPACE, OTHER_WORKSPACE)
                }
                db.add_all([admin, member, superadmin, *systems.values()])
                await db.commit()
                await initialize_agent_presets(db)

            def headers(token):
                return {"Authorization": f"Bearer {token}"}

            def grant_headers(ws):
                token = issue_plane_delegated_token(
                    systems[ws], plane_user_id=PLANE_USER, plane_workspace_id=ws, account_link_id="manifest-fixture"
                )
                return {
                    **headers(token),
                    "X-Research-Context-Token": CONTEXT_TOKEN,
                    "X-Plane-MCP-Token": CONTEXT_TOKEN,
                }

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                yield SimpleNamespace(
                    client=client,
                    db=factory,
                    admin=headers(AuthUtils.create_access_token({"sub": str(admin.id)})),
                    member=headers(AuthUtils.create_access_token({"sub": str(member.id)})),
                    superadmin=headers(AuthUtils.create_access_token({"sub": str(superadmin.id)})),
                    grant_headers=grant_headers,
                )
        finally:
            await engine.dispose()
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            await admin_engine.dispose()


def agent_payload(slug, manifest, *, public=False):
    """构造 Agent 管理 API 请求，清单保存在现有配置对象中。"""
    payload = {"name": slug, "slug": slug, "config_json": {"manifest": manifest}}
    if public:
        payload["share_config"] = {"version": 2, "read_scope": {"access_level": "global"}}
    return payload


def task_manifest(**task):
    """构造可无人值守的自建声明，默认不占用内置角色。"""
    return {
        "schema": SCHEMA,
        "surfaces": ["schedule"],
        "task": {"requires_tools": ["research.read"], **task},
        "schedule": {"default": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"}},
    }


async def test_manifest_directory_applies_agent_visibility_and_shows_preset_roles(integration):
    created = await integration.client.post(
        "/api/agent", headers=integration.admin, json=agent_payload("private-manifest", {"schema": SCHEMA})
    )
    assert created.status_code == 200, created.text
    admin_directory = (await integration.client.get("/api/agent", headers=integration.admin)).json()["agents"]
    member_directory = (await integration.client.get("/api/agent", headers=integration.member)).json()["agents"]
    admin_items = {item["slug"]: item for item in admin_directory}
    member_items = {item["slug"]: item for item in member_directory}
    assert "private-manifest" in admin_items and "private-manifest" not in member_items
    assert admin_items["private-manifest"]["manifest"]["surfaces"] == ["chat"]
    assert member_items["default-chatbot"]["manifest"]["surfaces"] == ["chat"]
    assert member_items[JUDGE]["manifest"]["surfaces"] == ["schedule"]
    assert member_items[JUDGE]["manifest"]["task"]["roles"] == [ROLE]
    assert "schedule" not in member_items[JUDGE]["manifest"]
    with_subagents = (
        await integration.client.get("/api/agent", headers=integration.member, params={"include_subagents": True})
    ).json()["agents"]
    subagents = [item for item in with_subagents if item["is_subagent"]]
    assert subagents
    assert all(item["manifest"] == {"schema": SCHEMA, "surfaces": []} for item in subagents)


async def test_directory_marks_preset_and_custom_origins(integration):
    """目录条目带来源：启动登记的预置是 preset，自建是 custom。"""
    await integration.client.post(
        "/api/agent", headers=integration.admin, json=agent_payload("origin-probe", {"schema": SCHEMA})
    )

    directory = (await integration.client.get("/api/agent", headers=integration.admin)).json()["agents"]

    origins = {item["slug"]: item["origin"] for item in directory}
    assert origins["default-chatbot"] == "preset"
    assert origins[JUDGE] == "preset"
    assert origins["origin-probe"] == "custom"


async def test_system_delegation_reads_the_directory_but_nothing_else(integration):
    """系统委托身份能读目录（供 Plane 按角色匹配），其余 Agent 接口仍拒绝它。"""
    created = await integration.client.post(
        "/api/agent", headers=integration.admin, json=agent_payload("system-private-probe", {"schema": SCHEMA})
    )
    assert created.status_code == 200, created.text
    async with integration.db() as db:
        system = (
            await db.scalars(select(User).where(User.uid == f"plane:{system_plane_identity(WORKSPACE, PLANE_USER)}"))
        ).one()
    token = issue_plane_delegated_token(
        system, plane_user_id=PLANE_USER, plane_workspace_id=WORKSPACE, account_link_id="manifest-fixture"
    )
    headers = {"Authorization": f"Bearer {token}"}

    listed = await integration.client.get("/api/agent", headers=headers)
    assert listed.status_code == 200, listed.text
    items = {item["slug"]: item for item in listed.json()["agents"]}
    # 系统身份按普通共享范围过滤：能看到全局共享的预置，看不到管理员私有的自建智能体。
    assert items[JUDGE]["manifest"]["task"]["roles"] == [ROLE]
    assert items[JUDGE]["manifest"]["surfaces"] == ["schedule"]
    assert "system-private-probe" not in items
    assert items[JUDGE]["origin"] == "preset"
    # 目录条目里不该有配置正文和可编辑标记。
    assert "config_json" not in items[JUDGE] or "system_prompt" not in (items[JUDGE].get("config_json") or {})

    # 同一个身份在其余 Agent 接口上仍是 403：放行只覆盖目录读取。
    for method, request, path in (
        ("get", "get", "/api/agent/default"),
        ("get", "get", f"/api/agent/{JUDGE}"),
        ("post", "post", "/api/agent"),
        ("put", "put", "/api/agent/some-slug"),
    ):
        response = await getattr(integration.client, request)(
            path, headers=headers, **({"json": {}} if method != "get" else {})
        )
        assert response.status_code == 403, f"{method.upper()} {path} -> {response.status_code} {response.text}"

    anonymous = await integration.client.get("/api/agent")
    assert anonymous.status_code == 401


async def test_directory_stops_publishing_a_preset_that_is_no_longer_headless(integration):
    # 模拟部署前由后台写入的能力漂移；当前保存边界会拒绝这种配置。
    async with integration.db() as db:
        await db.execute(
            update(Agent).where(Agent.slug == JUDGE).values(config_json={"context": {"tools": ["ask_user_question"]}})
        )
        await db.commit()
    directory = (await integration.client.get("/api/agent", headers=integration.member)).json()["agents"]
    item = next(item for item in directory if item["slug"] == JUDGE)
    assert item["manifest"] == {"schema": SCHEMA, "surfaces": []}


async def test_manifest_cannot_be_written_for_presets_or_subagents(integration):
    preset = await integration.client.put(
        f"/api/agent/{JUDGE}", headers=integration.superadmin, json={"config_json": {"manifest": {"schema": SCHEMA}}}
    )
    assert preset.status_code == 422, preset.text
    subagent = await integration.client.post(
        "/api/agent",
        headers=integration.admin,
        json={
            "name": "manifest-subagent",
            "slug": "manifest-subagent",
            "backend_id": "SubAgentBackend",
            "is_subagent": True,
            "config_json": {"manifest": {"schema": SCHEMA}},
        },
    )
    assert subagent.status_code == 422, subagent.text
    async with integration.db() as db:
        persisted = (await db.scalars(select(Agent).where(Agent.slug == JUDGE))).one()
        assert "manifest" not in persisted.config_json
        assert (await db.scalars(select(Agent).where(Agent.slug == "manifest-subagent"))).one_or_none() is None


async def test_manifest_persists_and_can_be_cleared_without_replacing_context(integration):
    payload = agent_payload("hidden-manifest", {"schema": SCHEMA, "surfaces": []})
    payload["config_json"]["context"] = {"system_prompt": "保留人设"}
    created = await integration.client.post("/api/agent", headers=integration.admin, json=payload)
    assert created.status_code == 200
    async with integration.db() as db:
        persisted = (await db.scalars(select(Agent).where(Agent.slug == "hidden-manifest"))).one()
        assert persisted.config_json["manifest"]["surfaces"] == []

    path = "/api/agent/hidden-manifest"
    edited = await integration.client.put(path, headers=integration.admin, json={"name": "已改名"})
    assert edited.json()["agent"]["manifest"]["surfaces"] == []
    cleared = await integration.client.put(path, headers=integration.admin, json={"config_json": {"manifest": None}})
    assert cleared.status_code == 200
    assert cleared.json()["agent"]["manifest"]["surfaces"] == ["chat"]
    assert cleared.json()["agent"]["config_json"]["context"]["system_prompt"] == "保留人设"


@pytest.mark.parametrize(("actor", "roles"), [("member", []), ("admin", []), ("admin", [ROLE])])
async def test_custom_manifest_cannot_publish_schedule_or_claim_builtin_role(integration, actor, roles):
    rejected = await integration.client.post(
        "/api/agent",
        headers=getattr(integration, actor),
        json=agent_payload("unauthorized-manifest", task_manifest(roles=roles)),
    )
    assert rejected.status_code == 422
    async with integration.db() as db:
        assert (await db.scalars(select(Agent).where(Agent.slug == "unauthorized-manifest"))).one_or_none() is None


async def test_superadmin_publishes_a_headless_custom_schedule(integration):
    """平台管理员可以给可无人值守的自建智能体发布定时入口；目录带 schedule，不泄露内部批准标记。"""
    created = await integration.client.post(
        "/api/agent", headers=integration.superadmin, json=agent_payload("topic-patrol", task_manifest())
    )
    assert created.status_code == 200, created.text
    published = created.json()["agent"]["manifest"]
    assert published["surfaces"] == ["schedule", "chat"] or published["surfaces"] == ["schedule"]
    assert published["task"]["requires_tools"] == ["research.read"]
    assert "approved" not in published.get("schedule", {})
    async with integration.db() as db:
        persisted = (await db.scalars(select(Agent).where(Agent.slug == "topic-patrol"))).one()
        assert persisted.config_json["manifest"]["schedule"]["approved"] is True

    listed = await integration.client.get("/api/agent", headers=integration.superadmin)
    item = next(item for item in listed.json()["agents"] if item["slug"] == "topic-patrol")
    assert "schedule" in item["manifest"]["surfaces"]
    assert "approved" not in item["manifest"].get("schedule", {})


async def test_custom_schedule_requires_headless_configuration(integration):
    """带了交互能力（如提问工具）的自建智能体不能发布定时入口，保存即拒绝。"""
    rejected = await integration.client.post(
        "/api/agent",
        headers=integration.superadmin,
        json={
            **agent_payload("interactive-patrol", task_manifest()),
            "config_json": {
                **agent_payload("interactive-patrol", task_manifest())["config_json"],
                "context": {"tools": ["ask_user_question"]},
            },
        },
    )
    assert rejected.status_code == 422, rejected.text
    async with integration.db() as db:
        assert (await db.scalars(select(Agent).where(Agent.slug == "interactive-patrol"))).one_or_none() is None


async def test_custom_schedule_cannot_claim_a_builtin_role_even_for_superadmin(integration):
    rejected = await integration.client.post(
        "/api/agent", headers=integration.superadmin, json=agent_payload("role-thief", task_manifest(roles=[ROLE]))
    )
    assert rejected.status_code == 422, rejected.text


async def test_unapproved_legacy_schedule_stays_out_of_the_directory(integration):
    """存量自建定时声明没有批准标记：目录按对话入口发布，不提供定时入口。"""
    await seed_legacy_custom_manifest(integration)
    directory = (await integration.client.get("/api/agent", headers=integration.member)).json()["agents"]
    item = next(item for item in directory if item["slug"] == "headless-manifest")
    assert "schedule" not in item["manifest"]["surfaces"]


async def test_drifted_custom_schedule_is_hidden_from_the_directory(integration):
    """批准后改配导致不再无人值守：目录隐藏定时入口，仍可作为对话智能体。"""
    created = await integration.client.post(
        "/api/agent", headers=integration.superadmin, json=agent_payload("drift-patrol", task_manifest())
    )
    assert created.status_code == 200, created.text
    async with integration.db() as db:
        stored_manifest = (
            (await db.scalars(select(Agent).where(Agent.slug == "drift-patrol"))).one().config_json["manifest"]
        )
        await db.execute(
            update(Agent)
            .where(Agent.slug == "drift-patrol")
            .values(config_json={"context": {"tools": ["ask_user_question"]}, "manifest": stored_manifest})
        )
        await db.commit()
    directory = (await integration.client.get("/api/agent", headers=integration.superadmin)).json()["agents"]
    item = next(item for item in directory if item["slug"] == "drift-patrol")
    assert item["manifest"]["surfaces"] == ["chat"]


async def test_submit_rechecks_unattended_configuration_before_creating_a_run(integration):
    """提交前复查：发布后改配的智能体不能再发起运行，403 且不写入 run。"""
    created = await integration.client.post(
        "/api/agent", headers=integration.superadmin, json=agent_payload("submit-patrol", task_manifest())
    )
    assert created.status_code == 200, created.text
    async with integration.db() as db:
        stored_manifest = (
            (await db.scalars(select(Agent).where(Agent.slug == "submit-patrol"))).one().config_json["manifest"]
        )
        await db.execute(
            update(Agent)
            .where(Agent.slug == "submit-patrol")
            .values(config_json={"context": {"tools": ["ask_user_question"]}, "manifest": stored_manifest})
        )
        await db.commit()
    response = await integration.client.post(
        "/api/agent/runs",
        headers=integration.superadmin,
        json={"agent_slug": "submit-patrol", "thread_id": "00000000-0000-4000-8000-00000000ffff", "query": "巡检"},
    )
    assert response.status_code in (403, 404, 409, 422), response.text
    if response.status_code == 403:
        assert "无人值守" in response.text
    async with integration.db() as db:
        assert (
            await db.scalar(select(func.count()).select_from(AgentRun).where(AgentRun.agent_slug == "submit-patrol"))
            == 0
        )


async def test_worker_rechecks_unattended_configuration_before_execution(integration, monkeypatch):
    """执行前复查：入队后改配的运行在 worker 准备阶段被拒绝，不开始执行。"""
    from yuxi.repositories.agent_repository import _public_manifest
    from yuxi.services import agent_request_service, agent_run_service
    from yuxi.services.agent_run_manifest_service import prepare_run_execution
    from yuxi.services.workdir_service import resolve_authorized_workdir

    async def enqueue_run(_run_id):
        return None

    monkeypatch.setattr(agent_request_service, "enqueue_agent_run", enqueue_run)
    monkeypatch.setattr(agent_run_service, "require_accessible_chat_model", lambda *_args: None)
    created = await integration.client.post(
        "/api/agent", headers=integration.superadmin, json=agent_payload("worker-patrol", task_manifest())
    )
    assert created.status_code == 200, created.text
    session = await integration.client.post(
        "/api/v1/sessions",
        headers=integration.superadmin,
        json={"title": "自建定时", "assistant_id": "worker-patrol", "model_provider_id": "fixture:replay"},
    )
    assert session.status_code == 201, session.text
    thread = session.json()["id"]
    submitted = await integration.client.post(
        f"/api/v1/sessions/{thread}/runs",
        headers=integration.superadmin,
        json={"text": "巡检", "external_run_id": "automation:custom-patrol", "model_provider_id": "fixture:replay"},
    )
    assert submitted.status_code == 202, submitted.text

    async with integration.db() as db:
        # 入队后改配：带上提问工具，不再满足无人值守约束。清单保留库里的原始记录（含批准标记）。
        stored_manifest = (
            (await db.scalars(select(Agent).where(Agent.slug == "worker-patrol"))).one().config_json["manifest"]
        )
        await db.execute(
            update(Agent)
            .where(Agent.slug == "worker-patrol")
            .values(config_json={"context": {"tools": ["ask_user_question"]}, "manifest": stored_manifest})
        )
        await db.commit()
        drifted = (await db.scalars(select(Agent).where(Agent.slug == "worker-patrol"))).one()
        # 目录层面：定时入口已被隐藏；执行层面：worker 复查必须拒绝。
        assert "schedule" not in _public_manifest(drifted).surfaces
        run = (await db.scalars(select(AgentRun).where(AgentRun.request_id == submitted.json()["run_id"]))).one()
        user = (await db.scalars(select(User).where(User.uid == run.uid))).one()
        workdir = await resolve_authorized_workdir(thread_id=thread, uid=user.uid, db=db)
        with pytest.raises(AgentManifestError, match="无人值守"):
            await prepare_run_execution(run=run, user=user, db=db, workdir_binding=workdir, worker_id="test-worker")


async def test_schedule_surface_session_is_marked_and_only_binds_schedule_agents(integration, monkeypatch):
    """Dock 定时会话带 surface=schedule：只接受发布 schedule 入口的智能体，标识随运行保存到 worker。"""
    from yuxi.services import agent_request_service, agent_run_service
    from yuxi.services.agent_run_manifest_service import prepare_run_execution
    from yuxi.services.workdir_service import resolve_authorized_workdir

    async def enqueue_run(_run_id):
        return None

    monkeypatch.setattr(agent_request_service, "enqueue_agent_run", enqueue_run)
    monkeypatch.setattr(agent_run_service, "require_accessible_chat_model", lambda *_args: None)
    created = await integration.client.post(
        "/api/agent", headers=integration.superadmin, json=agent_payload("surface-patrol", task_manifest())
    )
    assert created.status_code == 200, created.text

    # 没有 schedule 入口的智能体不能建定时会话：否则它会以 Dock 对话的装配（带本地工具）无人值守运行。
    rejected = await integration.client.post(
        "/api/v1/sessions",
        headers=integration.superadmin,
        json={"title": "伪定时", "assistant_id": "default-chatbot", "surface": "schedule"},
    )
    assert rejected.status_code == 403, rejected.text
    invalid = await integration.client.post(
        "/api/v1/sessions",
        headers=integration.superadmin,
        json={"title": "非法入口", "surface": "automation"},
    )
    assert invalid.status_code == 422, invalid.text

    session = await integration.client.post(
        "/api/v1/sessions",
        headers=integration.superadmin,
        json={
            "title": "定时",
            "assistant_id": "surface-patrol",
            "model_provider_id": "fixture:replay",
            "surface": "schedule",
        },
    )
    assert session.status_code == 201, session.text
    assert session.json()["surface"] == "schedule"
    thread = session.json()["id"]
    async with integration.db() as db:
        stored = (await db.scalars(select(Conversation).where(Conversation.thread_id == thread))).one()
        assert stored.extra_metadata["plane"]["surface"] == "schedule"

    submitted = await integration.client.post(
        f"/api/v1/sessions/{thread}/runs",
        headers=integration.superadmin,
        json={"text": "巡检", "external_run_id": "surface-run-1", "model_provider_id": "fixture:replay"},
    )
    assert submitted.status_code == 202, submitted.text
    async with integration.db() as db:
        run = (await db.scalars(select(AgentRun).where(AgentRun.request_id == submitted.json()["run_id"]))).one()
        assert run.origin_metadata["plane"]["surface"] == "schedule"
        user = (await db.scalars(select(User).where(User.uid == run.uid))).one()
        workdir = await resolve_authorized_workdir(thread_id=thread, uid=user.uid, db=db)
        prepared = await prepare_run_execution(
            run=run, user=user, db=db, workdir_binding=workdir, worker_id="test-worker"
        )
        assert prepared.context.plane_runtime["surface"] == "schedule"

        # 入队后智能体改配成只剩 chat 入口：执行前复查拒绝，这次运行不再以定时装配执行。
        await db.execute(
            update(Agent)
            .where(Agent.slug == "surface-patrol")
            .values(config_json={"context": {}, "manifest": {"schema": SCHEMA, "surfaces": ["chat"]}})
        )
        await db.commit()
        with pytest.raises(ValueError, match="不提供定时入口"):
            await prepare_run_execution(run=run, user=user, db=db, workdir_binding=workdir, worker_id="test-worker")


async def test_builtin_role_slug_stays_reserved_when_preset_row_is_missing(integration):
    # 模拟预置登记前缺行；自建 Agent 不能继承代码赋予该 slug 的角色。
    async with integration.db() as db:
        await db.execute(delete(Agent).where(Agent.slug == JUDGE))
        await db.commit()
    created = await integration.client.post(
        "/api/agent", headers=integration.admin, json=agent_payload(JUDGE, {"schema": SCHEMA})
    )
    assert created.status_code == 200, created.text
    assert created.json()["agent"]["slug"] != JUDGE


@pytest.mark.parametrize("slug", ["deep-research", "general-purpose", "default-chatbot"])
async def test_preset_slugs_stay_reserved_even_without_a_manifest(integration, slug):
    # 没有清单的预置同样不能被自建记录占用，否则启动登记会沿用这条记录。
    async with integration.db() as db:
        await db.execute(delete(Agent).where(Agent.slug == slug))
        await db.commit()
    created = await integration.client.post(
        "/api/agent", headers=integration.admin, json=agent_payload(slug, {"schema": SCHEMA})
    )
    assert created.status_code == 200, created.text
    assert created.json()["agent"]["slug"] != slug

    async with integration.db() as db:
        await initialize_agent_presets(db)
        preset_row = (await db.scalars(select(Agent).where(Agent.slug == slug))).one()
        custom = (await db.scalars(select(Agent).where(Agent.created_by == "manifest-admin", Agent.name == slug))).one()
    assert preset_row.created_by is None
    assert custom.slug != slug


async def test_legacy_custom_schedule_is_not_published(integration):
    # 旧版本允许自建配置带任意顶层键，存量声明不能替代发布批准。
    await seed_legacy_custom_manifest(integration)
    directory = await integration.client.get("/api/agent", headers=integration.member)
    item = next(item for item in directory.json()["agents"] if item["slug"] == "headless-manifest")
    assert item["manifest"]["surfaces"] == ["chat"]
    assert "manifest" not in item["config_json"]


async def seed_legacy_custom_manifest(integration):
    """插入由旧版接口任意保存的自建定时声明。"""
    async with integration.db() as db:
        db.add(
            Agent(
                slug="headless-manifest",
                name="旧版自建智能体",
                backend_id="ChatbotAgent",
                config_json={"context": {}, "manifest": task_manifest(roles=[ROLE])},
                share_config={"version": 2, "read_scope": {"access_level": "global"}},
                created_by="manifest-member",
            )
        )
        await db.commit()


@pytest.fixture
def plane_grant(monkeypatch):
    """替换外部 grant、模型注册表与队列投递，保留真实 Run 写入。"""
    context_doc = {
        "schema_version": "agent-context.v3",
        "issuer": ISSUER,
        "context_id": "manifest-context",
        "context_hash": "manifest-context-hash",
        "target": {
            "type": "RESEARCH_CHAIN_NODE",
            "workspace_id": WORKSPACE,
            "workspace_slug": "manifest-ws",
            "chain_node_id": "00000000-0000-4000-8000-000000000005",
        },
        "subject": {"scope_kind": "SYSTEM_AUTOMATION", "plane_user_id": PLANE_USER},
        "policy": {"policy_id": f"automation:{ROLE}", "allowed_tools": [TOOL]},
    }
    mcp = {
        "url": f"{ISSUER}/api/research/workspaces/manifest-ws/agent-access/mcp/",
        "connection_id": context_doc["context_id"],
        "allowed_tools": [TOOL],
    }

    def verify(request):
        assert request.url.path == "/api/research/workspaces/manifest-ws/context/"
        assert request.headers["X-Research-Context-Token"] == CONTEXT_TOKEN
        return httpx.Response(200, json={"context": context_doc})

    async def store_token(*_args):
        return None

    async def enqueue_run(_run_id):
        return None

    monkeypatch.setattr(plane_context_service, "plane_config", PlaneConfig(plane_base_url=ISSUER))
    monkeypatch.setattr(
        plane_context_service,
        "httpx",
        SimpleNamespace(
            AsyncClient=lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(verify), **kwargs),
            HTTPError=httpx.HTTPError,
        ),
    )
    monkeypatch.setattr(plane_session_compat_service, "store_plane_mcp_token", store_token)
    monkeypatch.setattr(agent_request_service, "enqueue_agent_run", enqueue_run)
    monkeypatch.setattr(agent_run_service, "require_accessible_chat_model", lambda *_args: None)
    return {
        "assistant_id": JUDGE,
        "model_provider_id": "fixture:replay",
        "research_context": context_doc,
        "plane_mcp": mcp,
    }


@pytest.mark.parametrize(
    "policy_id",
    [pytest.param(None, id="missing"), pytest.param(ROLE, id="unprefixed"), "automation:unrelated.check"],
)
async def test_only_the_verified_builtin_role_can_use_a_legacy_grant(integration, plane_grant, policy_id):
    await seed_legacy_custom_manifest(integration)
    path = "/api/v1/sessions"
    headers = integration.grant_headers(WORKSPACE)
    other = integration.grant_headers(OTHER_WORKSPACE)
    for grant_headers, body in (
        (headers, {**plane_grant, "assistant_id": "headless-manifest"}),
        (other, plane_grant),
    ):
        rejected = await integration.client.post(path, headers=grant_headers, json=body)
        assert rejected.status_code == 403, rejected.text
    policy = plane_grant["research_context"]["policy"]
    if policy_id is None:
        policy.pop("policy_id")
    else:
        policy["policy_id"] = policy_id
    rejected = await integration.client.post(path, headers=headers, json=plane_grant)
    assert rejected.status_code == 403, rejected.text
    async with integration.db() as db:
        assert await db.scalar(select(func.count()).select_from(Conversation)) == 0


async def test_same_slug_user_created_record_does_not_inherit_system_role(integration, plane_grant):
    async with integration.db() as db:
        await db.execute(update(Agent).where(Agent.slug == JUDGE).values(created_by="manifest-member"))
        await db.commit()
        await initialize_agent_presets(db)

    listed = await integration.client.get("/api/agent", headers=integration.member)
    item = next(item for item in listed.json()["agents"] if item["slug"] == JUDGE)
    assert item["manifest"] == {"schema": SCHEMA, "surfaces": []}
    response = await integration.client.post(
        "/api/v1/sessions", headers=integration.grant_headers(WORKSPACE), json=plane_grant
    )
    assert response.status_code == 403
    async with integration.db() as db:
        assert await db.scalar(select(func.count()).select_from(Conversation)) == 0


async def test_run_rechecks_current_agent_capabilities_before_reusing_system_session(integration, plane_grant):
    headers = integration.grant_headers(WORKSPACE)
    created = await integration.client.post("/api/v1/sessions", headers=headers, json=plane_grant)
    assert created.status_code == 201, created.text
    thread = created.json()["id"]

    # 模拟会话建立后，旧版服务写入不可无人值守的配置。
    async with integration.db() as db:
        await db.execute(
            update(Agent).where(Agent.slug == JUDGE).values(config_json={"context": {"tools": ["ask_user_question"]}})
        )
        await db.commit()
    rejected = await integration.client.post(
        f"/api/v1/sessions/{thread}/runs", headers=headers, json={"text": "判定", "external_run_id": "automation:drift"}
    )
    assert rejected.status_code == 403, rejected.text
    async with integration.db() as db:
        assert await db.scalar(select(func.count()).select_from(PlaneCompatRun)) == 0
        assert await db.scalar(select(func.count()).select_from(AgentRun)) == 0


async def test_worker_checks_agent_configuration_again_after_submission(integration, plane_grant):
    headers = integration.grant_headers(WORKSPACE)
    created = await integration.client.post("/api/v1/sessions", headers=headers, json=plane_grant)
    assert created.status_code == 201, created.text
    thread = created.json()["id"]
    accepted = await integration.client.post(
        f"/api/v1/sessions/{thread}/runs",
        headers=headers,
        json={"text": "判定", "external_run_id": "automation:queued"},
    )
    assert accepted.status_code == 202, accepted.text

    async with integration.db() as db:
        await db.execute(update(Agent).where(Agent.slug == JUDGE).values(config_json={"context": {"skills": ["all"]}}))
        await db.commit()

    async with integration.db() as db:
        run = (await db.scalars(select(AgentRun).where(AgentRun.request_id == accepted.json()["run_id"]))).one()
        assert run.origin_metadata["plane"]["plane_mcp"]["allowed_tools"] == [TOOL]
        user = (await db.scalars(select(User).where(User.uid == run.uid))).one()
        workdir = await resolve_authorized_workdir(thread_id=thread, uid=user.uid, db=db)
        with pytest.raises(plane_context_service.ResearchContextError, match="skills"):
            await prepare_run_execution(run=run, user=user, db=db, workdir_binding=workdir, worker_id="test-worker")


async def test_worker_does_not_expand_omitted_headless_capabilities(integration, plane_grant):
    headers = integration.grant_headers(WORKSPACE)
    created = await integration.client.post("/api/v1/sessions", headers=headers, json=plane_grant)
    assert created.status_code == 201, created.text
    thread = created.json()["id"]
    submitted = await integration.client.post(
        f"/api/v1/sessions/{thread}/runs",
        headers=headers,
        json={"text": "判定", "external_run_id": "automation:omitted-capabilities"},
    )
    assert submitted.status_code == 202, submitted.text

    async with integration.db() as db:
        await db.execute(
            update(Agent).where(Agent.slug == JUDGE).values(config_json={"context": {"system_prompt": "系统判定"}})
        )
        await db.commit()
        run = (await db.scalars(select(AgentRun).where(AgentRun.request_id == submitted.json()["run_id"]))).one()
        user = (await db.scalars(select(User).where(User.uid == run.uid))).one()
        workdir = await resolve_authorized_workdir(thread_id=thread, uid=user.uid, db=db)
        prepared = await prepare_run_execution(
            run=run, user=user, db=db, workdir_binding=workdir, worker_id="test-worker"
        )

    assert prepared.context.tools == []
    assert prepared.context.knowledges == []
    assert prepared.context.mcps == []
    assert prepared.context.skills == []
    assert prepared.context.preload_skills == []
    assert prepared.context.subagents == []
    assert prepared.manifest["resources"] == {"tools": [], "mcps": [], "skills": []}
