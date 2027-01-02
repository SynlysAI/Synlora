"""常驻 Bot 账本的真实 PostgreSQL 语义：实例、事项状态机、运行、自动化、记忆与重试队列。"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from yuxi.models.providers.cache import model_cache
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import (
    agent_run_service,
    bot_draft_service,
    bot_automation_service,
    bot_memory_service,
    bot_observability_service,
    bot_run_service,
    bot_scheduler,
    bot_service,
    bot_task_brief_service,
    bot_workspace_service,
    conversation_service,
    plane_bot_client,
)
from yuxi.services.bot_errors import BotError
from yuxi.services.bot_config import OUTBOX_MAX_ATTEMPTS
from yuxi.storage.postgres.manager import BOT_FINDINGS_MIGRATION_SQL
from yuxi.storage.postgres.models_business import (
    Agent,
    AgentRun,
    BotAutomation,
    BotAutomationCheckpoint,
    BotAutomationEvent,
    BotDecision,
    BotDispatchSample,
    BotEventSnapshot,
    BotExecutionAttempt,
    BotInstance,
    BotItem,
    BotOutboxCall,
    BotRunContractRevision,
    BotRunLink,
    BotTaskBrief,
    BotThread,
    BotTurn,
    BotWorkspaceOperation,
    Conversation,
    ConversationStats,
    Message,
    PlaneAccountLink,
    Project,
    ToolCall,
    User,
)
from yuxi.utils.datetime_utils import coerce_any_to_utc_datetime, format_utc_datetime, utc_now_naive

pytestmark = pytest.mark.integration

DECLARATION = {
    "schema": "synlora-bot-manifest.v2",
    "purpose": "巡检回看窗口内有事件的研究链。",
    "avatar": {"kind": "builtin", "key": "patrol-owl"},
    "category": "patrol",
    "surfaces": ["dispatch", "automation"],
    "capabilities": {
        "roles": ["research.topic_patrol"],
        "requires_tools": ["research.read"],
        "result_kind": "findings",
    },
    "automation_defaults": {
        "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
        "params_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"lookback_days": {"type": "integer", "minimum": 1, "maximum": 30, "default": 7}},
        },
        "events": ["research_chain.task_updated"],
    },
    "unattended_approved": True,
    "template": {"is_template": True, "version": "1.0.0"},
    "memory": {"enabled": True},
}


class _SessionManager:
    """把全局 pg_manager 换成测试自己的会话工厂，避免跨事件循环复用连接池。"""

    def __init__(self, factory):
        self.factory = factory

    @asynccontextmanager
    async def get_async_session_context(self):
        async with self.factory() as db:
            yield db


@pytest_asyncio.fixture
async def env(monkeypatch):
    """真实数据库里的一个用户与一个带 Bot 声明的自建智能体。"""
    engine = create_async_engine(os.environ["POSTGRES_URL"], poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uid = f"bot-user-{uuid.uuid4().hex[:12]}"
    slug = f"bot-agent-{uuid.uuid4().hex[:8]}"

    async def _noop_enqueue(run_id: str) -> None:
        return None

    async def _fixed_run_config(model_spec, tool_approval_mode, agent_item, agent_backend, db=None, uid=None):
        return "test/model", (tool_approval_mode or "default")

    monkeypatch.setattr(agent_run_service, "enqueue_agent_run", _noop_enqueue)
    monkeypatch.setattr(agent_run_service, "resolve_agent_run_config", _fixed_run_config)
    manager = _SessionManager(factory)
    monkeypatch.setattr(bot_scheduler, "pg_manager", manager)
    monkeypatch.setattr(bot_run_service, "pg_manager", manager)

    namespace = SimpleNamespace(
        factory=factory,
        uid=uid,
        slug=slug,
        user_id=None,
        scope_units={},
        scope_authority={
            "is_main_pi": False,
            "is_research_admin": False,
            "is_workspace_admin": False,
        },
        monkeypatch=monkeypatch,
    )

    async def _fake_fetch_bot_scopes(db, *, user, workspace_id, org_unit_ids=None):
        """按用例登记的小组成员返回 Plane 组织范围；未登记的小组视为 Plane 没有返回。"""
        units = [
            {
                "org_unit_id": str(unit_id),
                "unit_type": "TEAM",
                "member_plane_user_ids": list(namespace.scope_units.get(str(unit_id), [])),
            }
            for unit_id in namespace.scope_units
        ]
        return {
            "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
            "is_research_member": bool(units),
            "authority": dict(namespace.scope_authority),
            "memberships": [{**unit, "org_role": "OWNER", "is_primary": True} for unit in units],
            "manageable_units": units,
            "requested_units": units,
        }

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", _fake_fetch_bot_scopes)

    async with factory() as db:
        user = User(username=uid, uid=uid, password_hash="test", role="user")
        db.add(user)
        await db.flush()
        db.add(
            Agent(
                slug=slug,
                backend_id="ChatbotAgent",
                name="巡检 Bot",
                description="测试用 Bot",
                config_json={"context": {}, "bot": DECLARATION},
                share_config={
                    "version": 2,
                    "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [uid]},
                    "manage_scope": None,
                },
                is_default=False,
                is_subagent=False,
                created_by=uid,
                updated_by=uid,
            )
        )
        await db.commit()
        user_id = user.id

    namespace.user_id = user_id
    try:
        yield namespace
    finally:
        async with factory() as db:
            conversation_ids = select(Conversation.id).where(Conversation.uid == uid)
            message_ids = select(Message.id).where(Message.conversation_id.in_(conversation_ids))
            await db.execute(delete(ToolCall).where(ToolCall.message_id.in_(message_ids)))
            await db.execute(delete(Message).where(Message.conversation_id.in_(conversation_ids)))
            await db.execute(delete(AgentRun).where(AgentRun.uid == uid))
            await db.execute(delete(ConversationStats).where(ConversationStats.conversation_id.in_(conversation_ids)))
            await db.execute(delete(Conversation).where(Conversation.uid == uid))
            await db.execute(delete(Project).where(Project.uid == uid))
            await db.execute(delete(BotOutboxCall))
            await db.execute(delete(BotInstance).where(BotInstance.owner_uid == uid))
            await db.execute(delete(Agent).where(Agent.created_by == uid))
            await db.execute(delete(User).where(User.uid == uid))
            await db.commit()
        await engine.dispose()


async def _user(db, env) -> User:
    return await db.scalar(select(User).where(User.uid == env.uid))


async def _create_instance(db, env, **changes):
    user = await _user(db, env)
    payload = {
        "request_id": f"create-{uuid.uuid4().hex[:16]}",
        "bot_slug": env.slug,
        "visibility": "personal",
        "memory_enabled": True,
        "concurrency_limit": 1,
    }
    payload.update(changes)
    workspace = payload.get("plane_workspace")
    if isinstance(workspace, dict) and workspace.get("workspace_id"):
        await _link_plane_workspace(db, user, str(workspace["workspace_id"]))
    return await bot_service.create_instance(db, user=user, payload=payload)


async def _create_pending_run(db, env) -> AgentRun:
    """创建一个满足 Run owner/shape 约束的并发占用运行。"""
    execution_thread = str(uuid.uuid4())
    run = AgentRun(
        id=str(uuid.uuid4()),
        conversation_thread_id=execution_thread,
        runtime_scope_id=execution_thread,
        agent_slug=env.slug,
        uid=env.uid,
        status="pending",
        request_id=f"run-{uuid.uuid4().hex}",
        source="bot",
        channel="web",
        origin_metadata={},
        run_type="bot",
        input_payload={},
        token_usage={},
    )
    db.add(run)
    await db.flush()
    return run


async def test_new_instance_defaults_to_full_allow_and_accepts_initial_display(env):
    """普通新建默认完全允许，名称和头像在首次落库时即可生效。"""
    async with env.factory() as db:
        instance = await _create_instance(
            db,
            env,
            display={
                "name": "首次配置完成",
                "avatar": {"kind": "builtin", "key": "research-rabbit"},
            },
        )

    assert instance.approval_mode == "always_trust"
    assert instance.display_name == "首次配置完成"
    assert instance.display_avatar == {"kind": "builtin", "key": "research-rabbit"}


@pytest.mark.asyncio
async def test_weekly_grant_is_rejected_for_unattended_run(env):
    """周报授权不能用于无人值守运行，避免绕过人工派发与审批。"""
    async with env.factory() as db:
        with pytest.raises(BotError) as excinfo:
            await bot_run_service.start_bot_run(
                db,
                instance=SimpleNamespace(id="weekly-instance"),
                item=SimpleNamespace(id="weekly-item"),
                agent=SimpleNamespace(slug="plane-weekly-report"),
                run_uid=env.uid,
                kind="automation",
                prompt="生成周报",
                request_id=f"weekly-unattended-{uuid.uuid4().hex[:16]}",
                grant={"weekly_report": {"token": "one-time"}},
            )
    assert excinfo.value.code == "bot_unattended_not_approved"


async def test_weekly_instance_defaults_full_allow_and_preserves_explicit_choice(env):
    """新的普通工具默认完全允许；强制规则独立安装，旧配置不被重写。"""
    weekly_slug = f"weekly-policy-{uuid.uuid4().hex[:8]}"
    weekly_declaration = {
        **DECLARATION,
        "capabilities": {
            **DECLARATION["capabilities"],
            "roles": ["research.weekly_report"],
        },
    }
    async with env.factory() as db:
        db.add(
            Agent(
                slug=weekly_slug,
                backend_id="ChatbotAgent",
                name="周报策略检查",
                description="验证固定审批",
                config_json={"context": {}, "bot": weekly_declaration},
                share_config={
                    "version": 2,
                    "read_scope": {
                        "access_level": "user",
                        "department_ids": [],
                        "user_uids": [env.uid],
                    },
                    "manage_scope": None,
                },
                is_default=False,
                is_subagent=False,
                created_by=env.uid,
                updated_by=env.uid,
            )
        )
        await db.flush()
        user = await _user(db, env)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"weekly-create-{uuid.uuid4().hex[:12]}",
                "bot_slug": weekly_slug,
                "visibility": "personal",
            },
        )
        assert instance.approval_mode == "always_trust"

        instance = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"weekly-update-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "approval_mode": "default",
            },
        )
        assert instance.approval_mode == "default"

        instance = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"weekly-update-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "approval_mode": "always_trust",
            },
        )
        assert instance.approval_mode == "always_trust"


async def _link_plane_workspace(db, user: User, workspace_id: str) -> PlaneAccountLink:
    """为测试用户补一条 Plane 工作区身份映射，使绑定请求进入真实重试路径。"""
    link = PlaneAccountLink(
        account_link_id=f"link-{uuid.uuid4().hex}",
        plane_workspace_id=workspace_id,
        plane_user_id=f"plane-user-{uuid.uuid4().hex[:12]}",
        synlora_user_id=user.id,
        synlora_username=user.uid,
    )
    db.add(link)
    await db.flush()
    return link


async def _scope_unit(db, env, *, member_uids, workspace_id: str = "", unit_id: str = "") -> tuple[str, str]:
    """把成员绑定到 Plane 工作区并登记小组范围，返回 ``(workspace_id, unit_id)``。

    Args:
        db: 当前数据库会话。
        env: 测试环境，提供可写的 ``scope_units`` 与 ``monkeypatch``。
        member_uids: 小组内的 Synlora 用户，必须已存在；成员快照由真实账号映射解析。
        workspace_id: 复用已有工作区；为空时新建一个。
        unit_id: 复用已有小组；为空时新建一个。

    Returns:
        工作区与小组标识。
    """

    async def _bind_ok(db, *, user, workspace_id, payload):
        """Plane 绑定写入成功桩：实例按真实状态机从 PENDING_BINDING 进入 ACTIVE。"""
        return None

    async def _noop_sync(*args, **kwargs):
        return None

    env.monkeypatch.setattr(plane_bot_client, "bind_instance", _bind_ok)
    env.monkeypatch.setattr(bot_service, "sync_instance_subscriptions", _noop_sync)

    workspace_id = str(workspace_id or uuid.uuid4())
    unit_id = str(unit_id or uuid.uuid4())
    plane_user_ids: list[str] = []
    for member_uid in dict.fromkeys(str(item) for item in member_uids):
        member = await db.scalar(select(User).where(User.uid == member_uid))
        assert member is not None, f"范围成员 {member_uid} 必须先建好用户"
        link = await _link_plane_workspace(db, member, workspace_id)
        plane_user_ids.append(str(link.plane_user_id))
    env.scope_units[unit_id] = plane_user_ids
    return workspace_id, unit_id


async def _create_team_instance(
    db, env, *, member_uids, user: User | None = None, unit_id: str = "", workspace_id: str = "", **changes
):
    """按科研小组范围创建团队实例；范围判定仍走真实 ``parse_scope``／``resolve_scope``。

    Args:
        db: 当前数据库会话。
        env: 测试环境。
        member_uids: 小组内的 Synlora 用户。
        user: 实例所有者；默认取 ``env`` 的测试用户。
        unit_id: 复用已有小组；为空时新建一个。
        workspace_id: 复用已有工作区；为空时新建一个。
        **changes: 追加到创建载荷的字段。

    Returns:
        新建或复用的团队实例。
    """
    owner = user or await _user(db, env)
    workspace_id, unit_id = await _scope_unit(
        db, env, member_uids=member_uids, workspace_id=workspace_id, unit_id=unit_id
    )
    payload = {
        "request_id": f"team-{uuid.uuid4().hex[:16]}",
        "bot_slug": env.slug,
        "visibility": "team",
        "plane_workspace": {
            "workspace_id": workspace_id,
            "workspace_slug": "lab",
            "ask_scope": "members",
        },
        "scope": {"org_unit_ids": [unit_id]},
    }
    payload.update(changes)
    return await bot_service.create_instance(db, user=owner, payload=payload)


def _attach_test_workspace(instance):
    """为不验证绑定链路的用例提供稳定的工作区身份。"""
    workspace_id = str(uuid.uuid4())
    instance.plane_workspace_id = workspace_id
    instance.plane_workspace_key = workspace_id
    return instance


async def _legacy_automation(db, instance, *, kind: str) -> BotAutomation:
    """直接登记一条存量固定种类自动化，模拟升级前已经存在的配置。"""
    now = utc_now_naive()
    automation = BotAutomation(
        id=str(uuid.uuid4()),
        instance_id=str(instance.id),
        kind=kind,
        schedule={"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
        params={},
        events=[],
        enabled=True,
        next_run_at=now - timedelta(minutes=1),
        revision=1,
        creation_request_id=f"legacy-{uuid.uuid4().hex[:16]}",
        created_at=now,
        updated_at=now,
    )
    await BotRepository(db).add_automation(automation)
    await db.commit()
    return automation


def _management_view(
    workspace_id: str,
    instance_id: str,
    *,
    status: str = "ACTIVE",
    revision: int = 2,
    can_manage: bool = False,
    owner_id: str = "",
) -> dict:
    """构造测试用最小 Plane 工作区管理视图。"""
    binding = {
        "instance_id": str(instance_id),
        "status": status,
        "revision": revision,
        "ask_scope": "members",
        "ask_user_ids": [],
        "owner_id": owner_id or "plane-owner",
    }
    return {
        "workspace": {
            "workspace_id": str(workspace_id),
            "workspace_slug": "lab",
            "workspace_name": "Lab",
            "feature_enabled": True,
        },
        "can_manage": can_manage,
        "members": [],
        "bindings": [binding],
        "bots": [
            {
                "instance_id": str(instance_id),
                "binding": binding,
                "operation": None,
                "allowed_actions": [],
                "effective_status": "active" if status == "ACTIVE" else status.lower(),
                "effective": status == "ACTIVE",
            }
        ],
    }


async def _events(db, item_id: str) -> list[str]:
    rows = await BotRepository(db).list_item_events(item_id)
    return [row.type for row in rows]


@pytest.mark.asyncio
async def test_instance_creation_is_idempotent_and_scoped(env):
    async with env.factory() as db:
        first = await _create_instance(db, env)
        assert first.status == "ACTIVE"
        assert first.visibility == "personal"

        replay = await bot_service.create_instance(
            db,
            user=await _user(db, env),
            payload={
                "request_id": first.creation_request_id,
                "bot_slug": env.slug,
                "visibility": "personal",
                "memory_enabled": True,
                "concurrency_limit": 1,
            },
        )
        assert str(replay.id) == str(first.id)

        with pytest.raises(BotError) as excinfo:
            await bot_service.create_instance(
                db,
                user=await _user(db, env),
                payload={
                    "request_id": first.creation_request_id,
                    "bot_slug": env.slug,
                    "visibility": "personal",
                    "memory_enabled": False,
                    "concurrency_limit": 1,
                },
            )
        assert excinfo.value.code == "bot_request_conflict"

        # 同一作用域重复启用返回既有实例，不新建。
        second = await _create_instance(db, env)
        assert str(second.id) == str(first.id)


@pytest.mark.asyncio
async def test_workspace_reenable_rebinds_existing_instance(env, monkeypatch):
    """已下架实例重新上架时复用原实例和绑定，并应用新的提问范围。"""
    workspace_id = str(uuid.uuid4())
    plane_member_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}

    async def fake_management(_db, *, user, workspace_id, instance_id=None):
        del user, instance_id
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": plane_member_id, "display_name": "Owner"}],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        del user, workspace_id
        action = str(payload["action"])
        expected = int(payload["expected_revision"])
        binding = binding_state["binding"]
        if action == "publish":
            if binding is None:
                assert expected == 0
                binding_state["binding"] = {
                    "instance_id": str(payload["instance_id"]),
                    "status": "PENDING",
                    "revision": 1,
                    "ask_scope": payload["ask_scope"],
                    "ask_user_ids": list(payload.get("ask_user_ids") or []),
                    "owner_id": payload["owner_user_id"],
                }
            else:
                assert binding["status"] == "REVOKED" and expected == binding["revision"]
                binding["status"] = "PENDING"
                binding["revision"] += 1
                binding["ask_scope"] = payload["ask_scope"]
                binding["ask_user_ids"] = list(payload.get("ask_user_ids") or [])
        elif action == "activate":
            assert binding["status"] == "PENDING" and expected == binding["revision"]
            binding["status"] = "ACTIVE"
            binding["revision"] += 1
        elif action == "unpublish_begin":
            assert binding["status"] == "ACTIVE" and expected == binding["revision"]
            binding["status"] = "REVOKING"
            binding["revision"] += 1
        elif action == "unpublish_finish":
            assert binding["status"] == "REVOKING" and expected == binding["revision"]
            binding["status"] = "REVOKED"
            binding["revision"] += 1
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", noop)

    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        try:
            published = await bot_workspace_service.publish_workspace_bot(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "request_id": f"workspace-first-{uuid.uuid4().hex[:12]}",
                    "expected_revision": 0,
                    "bot_slug": env.slug,
                    "ask_scope": "members",
                    "ask_user_ids": [],
                },
            )
            instance_id = str(published["instance"]["instance_id"])
            await bot_workspace_service.unpublish_workspace_bot(
                db,
                user=user,
                instance_id=instance_id,
                payload={
                    "request_id": f"workspace-off-{uuid.uuid4().hex[:12]}",
                    "expected_revision": 2,
                },
            )
            republished = await bot_workspace_service.publish_workspace_bot(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "request_id": f"workspace-again-{uuid.uuid4().hex[:12]}",
                    "expected_revision": 4,
                    "instance_id": instance_id,
                    "bot_slug": env.slug,
                    "ask_scope": "users",
                    "ask_user_ids": [plane_member_id],
                },
            )
            assert republished["instance"]["instance_id"] == instance_id
            assert republished["binding"]["ask_scope"] == "users"
            assert republished["binding"]["ask_user_ids"] == [plane_member_id]
            assert republished["instance"]["status"] == "ACTIVE"
            rows = await BotRepository(db).list_instances_for_workspace(workspace_id)
            assert [str(row.id) for row in rows] == [instance_id]
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.commit()


@pytest.mark.asyncio
async def test_unattended_run_drops_optional_body_and_dispatch_keeps_it(env, monkeypatch):
    """非人工派发运行剥离 findings 附带的正文，人工派发保留正文。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        _attach_test_workspace(instance)
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": "grant-optional-body",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-body-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
                "enabled": True,
            },
        )
        scheduled = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=f"now-body-{uuid.uuid4().hex[:12]}",
        )
        dispatched = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="巡检本课题的进度风险",
            request_id=f"dispatch-body-{uuid.uuid4().hex[:12]}",
        )

        for item in (scheduled, dispatched):
            run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
            output = Message(
                conversation_id=run.conversation_id,
                role="assistant",
                content=json.dumps(
                    {
                        "schema": "plane-agent-result.v1",
                        "task": "research.topic_patrol",
                        "run_id": f"bot:{item.id}",
                        "summary": "巡检了 1 条链。",
                        "findings": [{"title": "阶段停滞", "evidence_refs": ["stage:2"], "confidence": 0.8}],
                        "report": {"markdown": "## 结论\n阶段停滞。"},
                    },
                    ensure_ascii=False,
                ),
                message_type="text",
                run_id=run.id,
            )
            db.add(output)
            await db.flush()
            run.status = "completed"
            run.output_message_id = output.id
            run.finished_at = utc_now_naive()
        await db.commit()

        for item in (scheduled, dispatched):
            await bot_run_service.project_bot_run(db, item=item)
            await db.refresh(item)

        assert scheduled.source == "SCHEDULE"
        assert scheduled.closed_reason == "completed"
        assert "report" not in scheduled.result["envelope"]
        assert scheduled.result["envelope"]["findings"][0]["title"] == "阶段停滞"
        assert scheduled.evidence_refs == ["stage:2"]
        assert dispatched.source == "DISPATCH"
        assert dispatched.result["envelope"]["report"]["markdown"] == "## 结论\n阶段停滞。"


@pytest.mark.asyncio
async def test_successive_notification_deltas_merge_overrides(env):
    """连续提交通知增量时保留先前覆盖，而不是整对象替换。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        updated = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"notify-one-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "notification": {"limits": {"daily_cap": 7}},
            },
        )
        assert updated.notification_config == {"limits": {"daily_cap": 7}}
        updated = await bot_service.update_instance(
            db,
            user=user,
            instance=updated,
            payload={
                "request_id": f"notify-two-{uuid.uuid4().hex[:12]}",
                "revision": updated.revision,
                "notification": {"recipients": {"mode": "roles", "roles": ["PI"]}},
            },
        )
        assert updated.notification_config["limits"]["daily_cap"] == 7
        assert updated.notification_config["recipients"] == {"mode": "roles", "roles": ["PI"]}
        serialized = await bot_service.serialize_instance_detail(db, updated, user=user)
        assert serialized["notification"]["limits"]["daily_cap"] == 7
        assert serialized["notification"]["recipients"]["mode"] == "roles"


@pytest.mark.asyncio
async def test_visible_instances_include_linked_workspaces_and_isolate_dock_scope(env, monkeypatch):
    async with env.factory() as db:
        user = await _user(db, env)
        personal = await _create_instance(db, env)
        workspace_one_id = str(uuid.uuid4())
        workspace_two_id = str(uuid.uuid4())
        workspace_owned_id = str(uuid.uuid4())

        async def fake_authorize_ask(_db, *, user, workspace_id, instance_ids):
            if str(user.uid) == env.uid and str(workspace_id) == workspace_one_id:
                return {
                    "allowed": [
                        {"instance_id": str(item), "visibility": "workspace", "ask_scope": "members"}
                        for item in instance_ids
                    ],
                    "denied": [],
                }
            return {
                "allowed": [],
                "denied": [{"instance_id": str(item), "reason": "not_member"} for item in instance_ids],
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_ask", fake_authorize_ask)
        for linked_workspace in (workspace_one_id, workspace_two_id, workspace_owned_id):
            await _link_plane_workspace(db, user, linked_workspace)
        workspace_one = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-ws1-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {"workspace_id": workspace_one_id, "workspace_slug": "one"},
            },
        )
        workspace_two = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-ws2-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {"workspace_id": workspace_two_id, "workspace_slug": "two"},
            },
        )
        owned_without_link = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-owned-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {"workspace_id": workspace_owned_id, "workspace_slug": "owned"},
            },
        )
        other_user = User(
            username=f"other-{uuid.uuid4().hex[:8]}",
            uid=f"other-{uuid.uuid4().hex[:8]}",
            password_hash="test",
            role="user",
        )
        db.add(other_user)
        await db.flush()
        workspace_two.owner_uid = other_user.uid
        for workspace in (workspace_one, workspace_two, owned_without_link):
            workspace.status = "ACTIVE"
            workspace.pending_binding_since = None
        db.add(
            PlaneAccountLink(
                account_link_id=f"link-{uuid.uuid4().hex}",
                plane_workspace_id=workspace_one_id,
                plane_user_id=f"plane-user-{uuid.uuid4().hex[:8]}",
                synlora_user_id=user.id,
                synlora_username=user.uid,
            )
        )
        await db.commit()

        native, _ = await bot_service.list_visible_instances(db, user=user)
        native_ids = {item["instance_id"] for item in native}
        assert str(personal.id) in native_ids
        assert str(workspace_one.id) in native_ids
        assert str(owned_without_link.id) not in native_ids
        assert str(workspace_two.id) not in native_ids

        dock, _ = await bot_service.list_visible_instances(
            db,
            user=user,
            plane_workspace_id=workspace_one_id,
        )
        assert {item["instance_id"] for item in dock} == {str(workspace_one.id)}
        await db.delete(workspace_two)
        await db.flush()
        await db.delete(other_user)
        await db.commit()


@pytest.mark.asyncio
async def test_visible_instances_batch_workspace_permission_checks(env, monkeypatch):
    """多个工作区实例只发起一次批量 authorize-ask，而不是逐实例请求。"""
    workspace_id = str(uuid.uuid4())
    candidates = [
        BotInstance(
            id=str(uuid.uuid4()),
            bot_slug=f"bot-batch-{index}",
            visibility="workspace",
            scope_key="workspace",
            owner_uid=f"other-owner-{index}",
            plane_workspace_id=workspace_id,
            plane_workspace_key=workspace_id,
            status="ACTIVE",
        )
        for index in range(2)
    ]
    calls = []

    async def fake_authorize_ask(_db, *, user, workspace_id, instance_ids):
        calls.append((str(workspace_id), list(instance_ids)))
        return {"allowed": [{"instance_id": str(candidates[0].id)}]}

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_ask", fake_authorize_ask)
    async with env.factory() as db:
        user = await _user(db, env)
        visible = await bot_service._visible_instances(db, user=user, candidates=candidates)

    assert [str(item.id) for item in visible] == [str(candidates[0].id)]
    assert calls == [(workspace_id, [str(candidates[0].id), str(candidates[1].id)])]


@pytest.mark.asyncio
async def test_dispatch_creates_first_class_run_and_projects_completion(env):
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        dispatch_request_id = f"dispatch-{uuid.uuid4().hex[:16]}"
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="巡检本课题的进度风险",
            request_id=dispatch_request_id,
            params={"lookback_days": 7},
        )
        assert item.status == "IN_PROGRESS"
        assert item.run_id and item.thread_id
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        assert run is not None
        assert run.run_type == "bot"
        assert run.runtime_scope_id == run.conversation_thread_id
        assert (run.origin_metadata or {})["bot"]["item_id"] == str(item.id)
        assert (run.origin_metadata or {})["bot"]["kind"] == "dispatch"
        assert await _events(db, str(item.id)) == ["item.created", "item.status_changed", "run.started"]
        with pytest.raises(BotError) as conflict:
            await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="巡检本课题的进度风险",
                request_id=dispatch_request_id,
                params={"lookback_days": 14},
            )
        assert conflict.value.code == "bot_request_conflict"

        # 并发上限：第二条派发被拒绝，不隐藏排队。
        with pytest.raises(BotError) as excinfo:
            await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="再巡检一次",
                request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
            )
        assert excinfo.value.code == "bot_run_busy"

        # 终态投影：运行完成并带结果信封。
        envelope = {
            "schema": "plane-agent-result.v1",
            "task": "research.topic_patrol",
            "run_id": f"bot:{item.id}",
            "summary": "巡检了 2 条链，没有发现风险。",
            "findings": [
                {
                    "title": "阶段停滞",
                    "evidence_refs": ["ResearchChainNodeTask:1", "ResearchChainNodeTask:1", "stage:2"],
                    "confidence": 0.8,
                }
            ],
        }
        output = Message(
            conversation_id=run.conversation_id,
            role="assistant",
            content=__import__("json").dumps(envelope, ensure_ascii=False),
            message_type="text",
            run_id=run.id,
        )
        db.add(output)
        await db.flush()
        run.status = "completed"
        run.output_message_id = output.id
        run.finished_at = utc_now_naive()
        await db.commit()

        await bot_run_service.project_bot_run(db, item=item)
        await db.refresh(item)
        assert item.status == "CLOSED"
        assert item.closed_reason == "completed"
        assert item.result["envelope"]["summary"] == "巡检了 2 条链，没有发现风险。"
        assert item.evidence_refs == ["ResearchChainNodeTask:1", "stage:2"]
        assert "run.completed" in await _events(db, str(item.id))
        assert "item.closed" in await _events(db, str(item.id))
        persisted = await bot_service.list_item_events(db, user=user, item_id=str(item.id))
        assert [event["type"] for event in persisted] == await _events(db, str(item.id))
        assert all(event["item_id"] == str(item.id) for event in persisted)
        tail = await bot_service.list_item_events(
            db,
            user=user,
            item_id=str(item.id),
            after_seq=int(persisted[-2]["seq"]),
        )
        assert [event["type"] for event in tail] == [persisted[-1]["type"]]
        latest = await bot_service.list_item_events(
            db,
            user=user,
            item_id=str(item.id),
            limit=2,
            tail=True,
        )
        assert [event["seq"] for event in latest] == [event["seq"] for event in persisted[-2:]]

        # 重复投影不产生重复事件。
        before = await _events(db, str(item.id))
        await bot_run_service.project_bot_run(db, item=item)
        assert await _events(db, str(item.id)) == before

        counts = await BotRepository(db).counts_for_instances([str(instance.id)])
        assert counts[str(instance.id)] == {"needs_you": 0, "in_progress": 0, "suggested": 0, "planned": 0}


@pytest.mark.asyncio
async def test_waiting_run_does_not_block_new_turn_in_same_thread(env):
    """同一 Thread 的等待 Run 不占实例容量，新 Turn/Run 使用自己的执行线程。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=1)
        instance_id = str(instance.id)
        user = await _user(db, env)
        await db.commit()
        first = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="等待目标确认",
            request_id=f"wait-thread-first-{uuid.uuid4().hex[:12]}",
        )
        first_run = await db.scalar(select(AgentRun).where(AgentRun.id == first.run_id))
        assert first_run is not None
        thread_id = str(first.bot_thread_id)
        first_run.status = "interrupted"
        first_run.finished_at = utc_now_naive()
        first.status = "NEEDS_YOU"
        first.decision = {
            "kind": "question",
            "run_id": first_run.id,
            "created_at": "2027-01-01T00:00:00Z",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
            "required_actor_uid": env.uid,
            "questions": [],
        }
        await db.commit()

    async with env.factory() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        user = await _user(db, env)
        second = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="等待期间继续下一项",
            request_id=f"wait-thread-second-{uuid.uuid4().hex[:12]}",
            thread_id=thread_id,
        )
        assert second.status == "IN_PROGRESS"
        second_run = await db.scalar(select(AgentRun).where(AgentRun.id == second.run_id))
        assert second_run is not None
        assert second_run.conversation_thread_id != first_run.conversation_thread_id
        thread = await db.get(BotThread, thread_id)
        assert thread is not None
        turns = list((await db.scalars(select(BotTurn).where(BotTurn.thread_id == thread_id))).all())
        links = list((await db.scalars(select(BotRunLink).where(BotRunLink.thread_id == thread_id))).all())
        assert len(turns) == 2
        assert {str(link.run_id) for link in links} == {str(first_run.id), str(second_run.id)}


async def test_chat_history_is_private_and_reuses_only_completed_turns(env):
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        user = await _user(db, env)
        first = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="整理本周实验进展",
            request_id=f"chat-first-{uuid.uuid4().hex[:12]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == first.run_id))
        output = Message(
            conversation_id=run.conversation_id,
            role="assistant",
            content=json.dumps(
                {
                    "schema": "plane-agent-result.v1",
                    "task": "research.topic_patrol",
                    "run_id": f"bot:{first.id}",
                    "summary": "已整理出三条实验进展。",
                    "findings": [],
                },
                ensure_ascii=False,
            ),
            message_type="text",
            run_id=run.id,
        )
        db.add(output)
        await db.flush()
        run.status = "completed"
        run.output_message_id = output.id
        run.finished_at = utc_now_naive()
        await db.commit()
        await bot_run_service.project_bot_run(db, item=first)

        other = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="另一个人的对话",
            intent="不应进入我的主对话",
            requester={"kind": "user", "uid": "another-user", "label": "另一名成员"},
            request_id=f"chat-other-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()

        second = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="继续补充下周计划",
            request_id=f"chat-second-{uuid.uuid4().hex[:12]}",
        )
        chat_items = await bot_service.list_chat(
            db,
            user=user,
            instance_id=str(instance.id),
            limit=20,
        )
        assert [item["item_id"] for item in chat_items] == [str(first.id), str(second.id)]
        assert str(other.id) not in {item["item_id"] for item in chat_items}

        second_run = await db.scalar(select(AgentRun).where(AgentRun.id == second.run_id))
        input_message = await db.scalar(select(Message).where(Message.id == second_run.input_message_id))
        assert input_message is not None
        assert "整理本周实验进展" in input_message.content
        assert "已整理出三条实验进展。" in input_message.content
        assert "不应进入我的主对话" not in input_message.content
        assert '"chat_history"' in input_message.content


@pytest.mark.asyncio
async def test_weekly_report_result_requires_valid_report_envelope(env):
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        snapshot = dict(instance.manifest_snapshot or {})
        snapshot["capabilities"] = {
            "roles": ["research.weekly_report"],
            "requires_tools": ["research.read"],
            "result_kind": "report",
        }
        instance.manifest_snapshot = snapshot
        await db.commit()
        user = await _user(db, env)

        async def completed_item(request_id: str, envelope: dict) -> BotItem:
            item = await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="生成个人周报",
                request_id=request_id,
                params={"lookback_days": 7},
            )
            run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
            output = Message(
                conversation_id=run.conversation_id,
                role="assistant",
                content=json.dumps(envelope, ensure_ascii=False),
                message_type="text",
                run_id=run.id,
            )
            db.add(output)
            await db.flush()
            run.status = "completed"
            run.output_message_id = output.id
            run.finished_at = utc_now_naive()
            await db.commit()
            return item

        invalid = await completed_item(
            f"weekly-invalid-{uuid.uuid4().hex[:10]}",
            {
                "schema": "plane-agent-result.v1",
                "task": "research.weekly_report",
                "run_id": "bot:wrong",
                "summary": "错误信封",
                "report": {"markdown": "正文"},
            },
        )
        await bot_run_service.project_bot_run(db, item=invalid)
        await db.refresh(invalid)
        assert invalid.status == "CLOSED" and invalid.closed_reason == "failed"
        assert "bot_result_invalid" in invalid.summary

        valid = await completed_item(
            f"weekly-valid-{uuid.uuid4().hex[:10]}",
            {
                "schema": "plane-agent-result.v1",
                "task": "research.weekly_report",
                "run_id": "bot:pending",
                "summary": "周报已保存",
                "report": {"markdown": "## 本周完成\n\n完成验证。"},
            },
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == valid.run_id))
        message = await db.scalar(select(Message).where(Message.id == run.output_message_id))
        envelope = json.loads(message.content)
        envelope["run_id"] = f"bot:{valid.id}"
        message.content = json.dumps(envelope, ensure_ascii=False)
        await db.commit()
        await bot_run_service.project_bot_run(db, item=valid)
        await db.refresh(valid)
        assert valid.status == "CLOSED" and valid.closed_reason == "completed"


@pytest.mark.asyncio
async def test_decision_interrupt_answer_and_expiry(env, monkeypatch):
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        user = await _user(db, env)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="需要确认的巡检",
            request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        run.status = "interrupted"
        run.error_type = "ask_user_question_required"
        await db.commit()

        await bot_run_service.notify_bot_run_interrupt(
            run_id=str(run.id),
            chunk={
                "status": "ask_user_question_required",
                "questions": [
                    {
                        "question_id": "q-1",
                        "question": "巡检哪条链？",
                        "options": [{"label": "链 A", "value": "a"}],
                        "multi_select": False,
                        "allow_other": True,
                    }
                ],
            },
        )
        await db.refresh(item)
        assert item.status == "NEEDS_YOU"
        assert item.decision["kind"] == "question"
        assert item.decision["questions"][0]["options"] == [{"key": "a", "label": "链 A"}]
        assert "item.needs_you" in await _events(db, str(item.id))

        parent_run_id = str(run.id)
        enqueued: list[str] = []

        async def verify_committed_before_enqueue(run_id: str) -> None:
            async with env.factory() as verify_db:
                stored_item = await verify_db.get(BotItem, str(item.id))
                link_count = await verify_db.scalar(
                    select(func.count()).select_from(BotRunLink).where(BotRunLink.run_id == str(run_id))
                )
                decision = await verify_db.scalar(
                    select(BotDecision).where(
                        BotDecision.run_id == parent_run_id,
                        BotDecision.interaction_kind == "QUESTION",
                    )
                )
                assert stored_item.run_id == str(run_id)
                assert stored_item.status == "IN_PROGRESS"
                assert stored_item.answer is not None
                assert link_count == 1
                assert decision.status == "ACCEPTED"
            enqueued.append(str(run_id))

        monkeypatch.setattr(agent_run_service, "enqueue_agent_run", verify_committed_before_enqueue)
        answer_request_id = f"answer-{uuid.uuid4().hex[:16]}"
        answered = await bot_service.answer_item(
            db,
            user=user,
            item=item,
            request_id=answer_request_id,
            payload={"answers": {"q-1": "a"}},
        )
        assert answered.status == "IN_PROGRESS"
        assert answered.answer["payload"] == {"answers": {"q-1": "a"}}
        assert answered.run_id != run.id
        assert "item.answered" in await _events(db, str(item.id))
        assert str(answered.run_id) in enqueued

        async def ignore_resume_enqueue(run_id: str) -> None:
            return None

        monkeypatch.setattr(agent_run_service, "enqueue_agent_run", ignore_resume_enqueue)

        replay = await bot_service.answer_item(
            db,
            user=user,
            item=answered,
            request_id=answer_request_id,
            payload={"answers": {"q-1": "a"}},
        )
        assert str(replay.id) == str(answered.id)
        assert replay.run_id == answered.run_id

        # 同一决策不可重复回答。
        with pytest.raises(BotError) as excinfo:
            await bot_service.answer_item(
                db,
                user=user,
                item=answered,
                request_id=f"answer-{uuid.uuid4().hex[:16]}",
                payload={"answers": {"q-1": "a"}},
            )
        assert excinfo.value.code in ("bot_decision_already_answered", "bot_decision_expired")

        # 续跑后出现的新决策使用同一事项，但应可独立回答。
        resumed_run = await db.scalar(select(AgentRun).where(AgentRun.id == answered.run_id))
        resumed_run.status = "interrupted"
        await db.commit()
        await bot_run_service.notify_bot_run_interrupt(
            run_id=str(resumed_run.id),
            chunk={
                "status": "human_approval_required",
                "approval": {
                    "action_requests": [
                        {"name": "execute", "args": {"command": "cat a.json"}},
                        {"name": "execute", "args": {"command": "cat b.json"}},
                    ]
                },
            },
        )
        await db.refresh(answered)
        assert answered.status == "NEEDS_YOU"
        assert answered.answer is None
        assert answered.decision["action_request_count"] == 2
        assert answered.decision["tool"]["name"] == "execute ×2"

        second_answer = await bot_service.answer_item(
            db,
            user=user,
            item=answered,
            request_id=f"answer-{uuid.uuid4().hex[:16]}",
            payload={"approved": True},
        )
        assert second_answer.status == "IN_PROGRESS"
        assert second_answer.run_id != resumed_run.id
        assert second_answer.answer["payload"] == {"approved": True}
        second_resume = await db.scalar(select(AgentRun).where(AgentRun.id == second_answer.run_id))
        resume_input = await db.scalar(select(Message).where(Message.id == second_resume.input_message_id))
        assert len(__import__("json").loads(resume_input.content)["decisions"]) == 2

        # 过期决策：取消仍在等待的运行并关闭事项。
        second = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="会过期的巡检",
            request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
        )
        second_run = await db.scalar(select(AgentRun).where(AgentRun.id == second.run_id))
        second_run.status = "interrupted"
        await db.commit()
        await bot_run_service.notify_bot_run_interrupt(
            run_id=str(second_run.id),
            chunk={
                "status": "human_approval_required",
                "approval": {"action_requests": [{"name": "plane_x", "args": {}}]},
            },
        )
        await db.refresh(second)
        second.decision["expires_at"] = (utc_now_naive() - timedelta(hours=1)).isoformat() + "Z"
        grant_id = str(uuid.uuid4())
        workspace_id = str(uuid.uuid4())
        second_run.origin_metadata = {
            **(second_run.origin_metadata or {}),
            "bot": {
                **((second_run.origin_metadata or {}).get("bot") or {}),
                "grant": {"run_grant_id": grant_id},
                "plane_workspace_id": workspace_id,
            },
        }
        await db.commit()
        assert bot_service.decision_expired(second) is True

        await bot_service.expire_decision(db, item=second)
        await db.refresh(second)
        assert second.status == "CLOSED"
        assert second.closed_reason == "expired"
        refreshed_run = await db.scalar(select(AgentRun).where(AgentRun.id == second_run.id))
        assert refreshed_run.status == "cancelled"
        queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"settle:{grant_id}"))
        assert queued is not None
        assert queued.payload["status"] == "cancelled"
        assert queued.payload["item_id"] == str(second.id)


@pytest.mark.asyncio
async def test_decision_only_requester_can_answer_even_for_superadmin(env, monkeypatch):
    """团队可问资格不等于审批资格；超管也不能代批他人的运行。"""
    other_uid = f"bot-admin-{uuid.uuid4().hex[:12]}"

    async def fake_authorize(*args, **kwargs):
        return {
            "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {"changed_chains": []},
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
    try:
        async with env.factory() as db:
            other = User(username=other_uid, uid=other_uid, password_hash="test", role="superadmin")
            db.add(other)
            await db.commit()
            instance = await _create_team_instance(
                db,
                env,
                member_uids=[env.uid, other_uid],
                concurrency_limit=2,
            )
            user = await _user(db, env)
            item = await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="只能由发起人审批",
                request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
            )
            run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
            run.status = "interrupted"
            await db.commit()
            await bot_run_service.notify_bot_run_interrupt(
                run_id=str(run.id),
                chunk={
                    "status": "human_approval_required",
                    "approval": {"action_requests": [{"name": "plane_write", "args": {"secret": "private"}}]},
                },
            )
            await db.refresh(item)
            assert item.decision["required_actor_uid"] == env.uid
            original_run_id = item.run_id

            with pytest.raises(BotError) as excinfo:
                await bot_service.answer_item(
                    db,
                    user=other,
                    item=item,
                    request_id=f"answer-{uuid.uuid4().hex[:16]}",
                    payload={"approved": True},
                )
            assert excinfo.value.code == "bot_decision_forbidden"
            await db.refresh(item)
            assert item.status == "NEEDS_YOU"
            assert item.answer is None
            assert item.run_id == original_run_id
            assert "item.answered" not in await _events(db, str(item.id))

            run.uid = other_uid
            await db.commit()
            with pytest.raises(BotError) as mismatch:
                await bot_service.answer_item(
                    db,
                    user=user,
                    item=item,
                    request_id=f"answer-{uuid.uuid4().hex[:16]}",
                    payload={"approved": True},
                )
            assert mismatch.value.code == "bot_decision_forbidden"
            run.uid = env.uid
            await db.commit()

            answered = await bot_service.answer_item(
                db,
                user=user,
                item=item,
                request_id=f"answer-{uuid.uuid4().hex[:16]}",
                payload={"approved": True},
            )
            assert answered.status == "IN_PROGRESS"
            assert answered.answer["answered_by"]["uid"] == env.uid
            assert "item.answered" in await _events(db, str(answered.id))
    finally:
        async with env.factory() as db:
            await db.execute(delete(User).where(User.uid == other_uid))
            await db.commit()


@pytest.mark.asyncio
async def test_interrupted_projection_waits_for_decision_stream(env, monkeypatch):
    stream_rows: list[dict] = []

    async def _list_stream_events(*_args, **_kwargs):
        return stream_rows

    monkeypatch.setattr(bot_run_service, "list_run_stream_events", _list_stream_events)
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=4)
        user = await _user(db, env)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="审批后继续巡检",
            request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        run.status = "interrupted"
        run.error_type = "human_approval_required"
        run.finished_at = utc_now_naive()
        await db.commit()

        await bot_run_service.project_bot_run(db, item=item)
        await db.refresh(item)
        assert item.status == "IN_PROGRESS"
        assert item.closed_reason is None

        stream_rows.append(
            {
                "event_type": "interrupt",
                "payload": {
                    "payload": {
                        "chunk": {
                            "status": "human_approval_required",
                            "approval": {
                                "action_requests": [{"name": "execute", "args": {"command": "cat result.json"}}]
                            },
                        }
                    }
                },
            }
        )
        await bot_run_service.project_bot_run(db, item=item)
        await db.refresh(item)
        assert item.status == "NEEDS_YOU"
        assert item.decision["kind"] == "approval"
        assert item.decision["tool"]["name"] == "execute"

        stale = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="中断负载永久丢失",
            request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
        )
        stale_run = await db.scalar(select(AgentRun).where(AgentRun.id == stale.run_id))
        stale_run.status = "interrupted"
        stale_run.finished_at = utc_now_naive() - timedelta(seconds=bot_run_service.DECISION_STREAM_GRACE_SECONDS + 1)
        await db.commit()
        stream_rows.clear()

        await bot_run_service.project_bot_run(db, item=stale)
        await db.refresh(stale)
        assert stale.status == "CLOSED"
        assert stale.closed_reason == "failed"
        assert "bot_decision_unavailable" in stale.summary


@pytest.mark.asyncio
async def test_automation_schedule_claim_skip_and_run_now(env, monkeypatch):
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": "grant-schedule",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        user = await _user(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-{uuid.uuid4().hex[:16]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
                "enabled": True,
            },
        )
        assert automation.next_run_at is not None
        assert automation.params == {"lookback_days": 3}

        with pytest.raises(BotError) as excinfo:
            await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"auto-{uuid.uuid4().hex[:16]}",
                    "kind": "SCHEDULE",
                    "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                    "params": {"unknown": 1},
                },
            )
        assert excinfo.value.code == "bot_automation_invalid"

        # 到期领取：起一次无值守运行。
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)
        assert summary["started"] == 1
        await db.refresh(automation)
        assert automation.last_status == "started"
        assert automation.last_item_id is not None
        assert automation.next_run_at > utc_now_naive()

        # 已有无值守运行在跑：再次到期跳过，不排队。
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)
        assert summary["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "skipped"

        # 立即运行：并发已满时明确拒绝。
        with pytest.raises(BotError) as excinfo:
            await bot_service.run_automation_now(
                db,
                user=user,
                instance=instance,
                automation=automation,
                request_id=f"now-{uuid.uuid4().hex[:16]}",
            )
        assert excinfo.value.code == "bot_run_busy"


@pytest.mark.asyncio
async def test_run_automation_now_returns_failed_item_when_start_fails(env, monkeypatch):
    """自动化立即运行起跑失败：返回失败事项，自动化记录稳定错误码。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": "grant-start-fails",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-fail-{uuid.uuid4().hex[:16]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
                "enabled": True,
            },
        )

        async def _failing_start(*args, **kwargs):
            from fastapi import HTTPException

            raise HTTPException(
                status_code=422,
                detail={"code": "chat_model_not_found", "message": "未找到可用聊天模型"},
            )

        monkeypatch.setattr(bot_run_service, "start_bot_run", _failing_start)
        item = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=f"now-fail-{uuid.uuid4().hex[:16]}",
        )
        assert item.status == "CLOSED"
        assert item.start_error_code == "chat_model_not_found"
        await db.refresh(automation)
        assert automation.last_status == "chat_model_not_found"
        assert automation.last_item_id == str(item.id)


@pytest.mark.asyncio
async def test_run_automation_now_replays_without_reopening_completed_item(env, monkeypatch):
    """立即运行重放同一 request_id 时返回原事项，不重新起跑或回退终态。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": "grant-now-replay",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-replay-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
                "enabled": True,
            },
        )
        request_id = f"now-replay-{uuid.uuid4().hex[:12]}"
        item = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=request_id,
        )
        item.status = "CLOSED"
        item.closed_reason = "completed"
        await db.commit()
        before_events = await _events(db, str(item.id))

        replay = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=request_id,
        )
        await db.refresh(replay)
        assert str(replay.id) == str(item.id)
        assert replay.status == "CLOSED"
        assert replay.closed_reason == "completed"
        assert await _events(db, str(item.id)) == before_events


@pytest.mark.asyncio
async def test_memory_is_instance_scoped_and_owner_only(env):
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        written = await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="# 记忆\n- 只看回看窗口内的链",
            request_id=f"mem-{uuid.uuid4().hex[:16]}",
        )
        assert written["revision"] == 1

        replay = await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="# 记忆\n- 只看回看窗口内的链",
            request_id=written["revision"] and f"mem-replay-{uuid.uuid4().hex[:8]}",
        )
        assert replay["revision"] == 2

        read = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert read["revision"] == 2
        assert [row["revision"] for row in read["revisions"]] == [2, 1]
        revision = await bot_memory_service.read_memory_revision(db, instance=instance, user=user, revision=1)
        assert revision["content"] == "# 记忆\n- 只看回看窗口内的链"
        with pytest.raises(BotError) as missing_revision:
            await bot_memory_service.read_memory_revision(db, instance=instance, user=user, revision=999)
        assert missing_revision.value.code == "bot_invalid_request"

        restored = await bot_memory_service.restore_memory(
            db,
            instance=instance,
            user=user,
            revision=1,
            request_id=f"restore-{uuid.uuid4().hex[:16]}",
        )
        assert restored["revision"] == 3
        read = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert read["content"] == "# 记忆\n- 只看回看窗口内的链"

        other = User(username=f"{env.uid}-other", uid=f"{env.uid}-other", password_hash="test", role="user")
        db.add(other)
        await db.commit()
        with pytest.raises(BotError) as excinfo:
            await bot_memory_service.read_memory(db, instance=instance, user=other)
        assert excinfo.value.code == "bot_memory_forbidden"
        await db.execute(delete(User).where(User.uid == f"{env.uid}-other"))
        await db.commit()


@pytest.mark.asyncio
async def test_workspace_instance_events_dedup_and_subscriptions(env, monkeypatch):
    async def fake_admin(*args, **kwargs):
        return True

    async def unavailable_management(*args, **kwargs):
        raise BotError("plane_unavailable", "Plane 不可达")

    monkeypatch.setattr(bot_service, "_is_live_workspace_admin", fake_admin)
    monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", unavailable_management)
    async with env.factory() as db:
        user = await _user(db, env)
        chain_one = "11111111-1111-1111-1111-111111111111"
        chain_two = "22222222-2222-2222-2222-222222222222"
        workspace_id = str(uuid.uuid4())
        await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": workspace_id,
                    "workspace_slug": "lab",
                    "ask_scope": "members",
                },
            },
        )
        # 绑定失败时进入重试队列，实例保持 PENDING_BINDING，不假装已接入。
        assert instance.status == "PENDING_BINDING"
        queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
        assert queued is not None
        instance.status = "ACTIVE"
        await db.commit()

        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-{uuid.uuid4().hex[:16]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_one]}}],
            },
        )
        assert automation.kind == "EVENT"

        subscriptions = await bot_service.workspace_subscriptions(db, workspace_id=str(instance.plane_workspace_id))
        assert subscriptions == [
            {
                "instance_id": str(instance.id),
                "event_key": "research_chain.task_updated",
                "filters": {"chain_ids": [chain_one]},
            }
        ]

        matched = await bot_service.match_event_automations(
            db,
            workspace_id=str(instance.plane_workspace_id),
            event_key="research_chain.task_updated",
            payload={"chain_id": chain_one},
        )
        assert [str(item.id) for item, _automation in matched] == [str(instance.id)]
        assert (
            await bot_service.match_event_automations(
                db,
                workspace_id=str(instance.plane_workspace_id),
                event_key="research_chain.task_updated",
                payload={"chain_id": chain_two},
            )
            == []
        )

        # 事件触发：授权失败（Plane 未配置）时不运行，只记稳定错误码。
        result = await bot_scheduler.process_bot_trigger(
            db,
            trigger={
                "trigger_id": str(uuid.uuid4()),
                "plane_workspace_id": str(instance.plane_workspace_id),
                "event_key": "research_chain.task_updated",
                "target": {"type": "task", "id": "t1"},
                "occurred_at": utc_now_naive().isoformat(),
                "payload": {"chain_id": chain_one},
                "dedup_key": "research_chain.task_updated:task:t1:2026-12-25",
            },
        )
        assert result["matched"] == 1
        assert result["started"] == 0
        assert result["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "plane_unavailable"


@pytest.mark.asyncio
async def test_askability_and_pending_binding_block_dispatch(env):
    async with env.factory() as db:
        owner = await _user(db, env)
        stranger = User(
            username=f"{env.uid}-stranger",
            uid=f"{env.uid}-stranger",
            password_hash="test",
            role="user",
        )
        db.add(stranger)
        await db.commit()

        # 团队实例：不在名单里的用户不可问。
        team = await _create_team_instance(db, env, member_uids=[env.uid])
        with pytest.raises(BotError) as excinfo:
            await bot_service.dispatch(
                db,
                user=stranger,
                instance=team,
                intent="越权派发",
                request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
            )
        assert excinfo.value.code == "bot_not_askable"

        # 绑定确认前不可派发。
        workspace_id = str(uuid.uuid4())
        await _link_plane_workspace(db, owner, workspace_id)
        pending = await bot_service.create_instance(
            db,
            user=owner,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": workspace_id,
                    "workspace_slug": "lab",
                    "ask_scope": "members",
                },
            },
        )
        assert pending.status == "PENDING_BINDING"
        with pytest.raises(BotError) as excinfo:
            await bot_service.dispatch(
                db,
                user=owner,
                instance=pending,
                intent="未接入就派发",
                request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
            )
        assert excinfo.value.code == "bot_instance_pending_binding"

        # 失效实例给出稳定错误码与原因。
        pending.status = "INVALID"
        pending.invalid_reason = "binding_revoked"
        await db.commit()
        with pytest.raises(BotError) as excinfo:
            await bot_service.dispatch(
                db,
                user=owner,
                instance=pending,
                intent="失效实例",
                request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
            )
        assert excinfo.value.code == "bot_instance_invalid"

        await db.execute(delete(User).where(User.uid == f"{env.uid}-stranger"))
        await db.commit()


@pytest.mark.asyncio
async def test_event_dedup_window_and_memory_isolation(env):
    async with env.factory() as db:
        first = await _create_instance(db, env)
        second = await _create_instance(
            db,
            env,
            plane_workspace={
                "workspace_id": str(uuid.uuid4()),
                "workspace_slug": "lab",
                "ask_scope": "members",
            },
        )
        user = await _user(db, env)
        assert str(first.id) != str(second.id)

        item = await bot_service.create_item(
            db,
            instance=first,
            source="EVENT",
            title="事件触发",
            intent=None,
            requester={"kind": "event", "uid": None, "plane_user_id": None, "label": "event"},
            request_id=f"item-{uuid.uuid4().hex[:16]}",
            dedup_key="work_item.status_changed:issue:1:2026-12-25",
        )
        await db.commit()
        assert await bot_service.recent_dedup_exists(
            db, instance_id=str(first.id), dedup_key="work_item.status_changed:issue:1:2026-12-25"
        )
        assert not await bot_service.recent_dedup_exists(
            db, instance_id=str(second.id), dedup_key="work_item.status_changed:issue:1:2026-12-25"
        )
        assert not await bot_service.recent_dedup_exists(
            db, instance_id=str(first.id), dedup_key="work_item.status_changed:issue:2:2026-12-25"
        )
        del item

        await bot_memory_service.write_memory(
            db,
            instance=first,
            user=user,
            content="实例一的记忆",
            request_id=f"mem-{uuid.uuid4().hex[:16]}",
        )
        other = await bot_memory_service.read_memory(db, instance=second, user=user)
        assert other["content"] == ""
        assert other["revision"] == 0


@pytest.mark.asyncio
async def test_run_creation_failure_returns_failed_item(env, monkeypatch):
    """模型或会话创建失败：派发返回已关闭的失败事项，不停在计划中悬挂。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        request_id = f"dispatch-failed-{uuid.uuid4().hex[:16]}"

        async def _failing_start(*args, **kwargs):
            from fastapi import HTTPException

            raise HTTPException(status_code=422, detail="未找到可用聊天模型")

        monkeypatch.setattr(bot_run_service, "start_bot_run", _failing_start)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="会失败的派发",
            request_id=request_id,
        )
        assert item.status == "CLOSED"
        assert item.closed_reason == "failed"
        assert item.run_id is None
        assert item.start_error_code == "bot_invalid_request"
        assert "未找到可用聊天模型" in (item.summary or "")
        payload = bot_service.serialize_item(item)
        assert payload["start_failed"] is True
        assert payload["error_code"] == "bot_invalid_request"

        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)])
        assert len(items) == 1
        assert str(items[0].id) == str(item.id)

        replay = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="会失败的派发",
            request_id=request_id,
        )
        assert str(replay.id) == str(item.id)
        assert replay.start_error_code == "bot_invalid_request"


@pytest.mark.asyncio
async def test_run_creation_failure_preserves_model_error_code(env, monkeypatch):
    """模型错误带稳定 code 时原样透出，不再拍扁成 bot_invalid_request。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)

        async def _failing_start(*args, **kwargs):
            from fastapi import HTTPException

            raise HTTPException(
                status_code=422,
                detail={"code": "chat_model_not_found", "message": "未找到可用聊天模型: 'missing/model'"},
            )

        monkeypatch.setattr(bot_run_service, "start_bot_run", _failing_start)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="模型缺失的派发",
            request_id=f"dispatch-model-{uuid.uuid4().hex[:16]}",
        )
        assert item.start_error_code == "chat_model_not_found"
        assert item.status == "CLOSED"
        payload = bot_service.serialize_item(item)
        assert payload["start_failed"] is True
        assert payload["error_code"] == "chat_model_not_found"


@pytest.mark.asyncio
async def test_active_item_cancel_queues_grant_settlement(env):
    """人工关闭运行中的事项时也必须排队撤销 grant，不能等已关闭事项的终态投影。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="取消后核对授权结算",
            request_id=f"dispatch-cancel-{uuid.uuid4().hex[:16]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        assert run is not None
        grant_id = str(uuid.uuid4())
        workspace_id = str(uuid.uuid4())
        run.started_at = utc_now_naive()
        run.origin_metadata = {
            **(run.origin_metadata or {}),
            "bot": {
                **((run.origin_metadata or {}).get("bot") or {}),
                "grant": {"run_grant_id": grant_id},
                "plane_workspace_id": workspace_id,
            },
        }
        await db.commit()

        closed = await bot_service.close_item_action(
            db,
            user=user,
            item=item,
            request_id=f"cancel-active-{uuid.uuid4().hex[:12]}",
            reason="cancelled",
        )
        await db.refresh(run)
        assert closed.status == "CLOSED"
        assert closed.closed_reason == "cancelled"
        assert run.status == "cancel_requested"
        queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"settle:{grant_id}"))
        assert queued is not None
        assert queued.kind == "settle"
        assert queued.payload == {
            "uid": env.uid,
            "workspace_id": workspace_id,
            "run_grant_id": grant_id,
            "status": "cancelled",
            "item_id": str(item.id),
        }


@pytest.mark.asyncio
async def test_item_done_means_and_close_note_are_persisted_and_projected(env):
    """完成标准随创建写入，关闭说明随关闭事件投影，且序列化稳定返回。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="带完成标准的事项",
            intent="核对完成标准",
            requester={"kind": "user", "uid": env.uid, "plane_user_id": None, "label": env.uid},
            request_id=f"done-means-{uuid.uuid4().hex[:16]}",
            done_means="输出一份可核对的巡检摘要",
        )
        await db.commit()

        created = await BotRepository(db).list_item_events(str(item.id))
        assert created[0].type == "item.created"
        assert created[0].payload["done_means"] == "输出一份可核对的巡检摘要"
        assert item.done_means == "输出一份可核对的巡检摘要"

        closed = await bot_service.close_item_action(
            db,
            user=user,
            item=item,
            request_id=f"close-note-{uuid.uuid4().hex[:16]}",
            reason="cancelled",
            close_note="本周无新增事件，人工取消",
        )
        assert closed.status == "CLOSED"
        assert closed.close_note == "本周无新增事件，人工取消"
        events = await BotRepository(db).list_item_events(str(item.id))
        closed_event = next(row for row in events if row.type == "item.closed")
        assert closed_event.payload["close_note"] == "本周无新增事件，人工取消"
        payload = bot_service.serialize_item(closed)
        assert payload["done_means"] == "输出一份可核对的巡检摘要"
        assert payload["close_note"] == "本周无新增事件，人工取消"


@pytest.mark.asyncio
async def test_close_item_rejects_duplicate_close_and_keeps_first_note(env):
    """重复关闭：同一 request_id 重放返回原事项，新请求返回 409 且不覆盖关闭说明。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="重复关闭的事项",
            intent="核对重复关闭",
            requester={"kind": "user", "uid": env.uid, "plane_user_id": None, "label": env.uid},
            request_id=f"dup-close-{uuid.uuid4().hex[:16]}",
        )
        await db.commit()

        first = await bot_service.close_item_action(
            db,
            user=user,
            item=item,
            request_id="close-first",
            reason="cancelled",
            close_note="第一次说明",
        )
        assert first.close_note == "第一次说明"

        replay = await bot_service.close_item_action(
            db,
            user=user,
            item=item,
            request_id="close-first",
            reason="cancelled",
            close_note="第一次说明",
        )
        assert replay.close_note == "第一次说明"

        with pytest.raises(BotError) as excinfo:
            await bot_service.close_item_action(
                db,
                user=user,
                item=item,
                request_id="close-second",
                reason="cancelled",
                close_note="第二次说明",
            )
        assert excinfo.value.code == "bot_item_already_closed"
        assert excinfo.value.status_code == 409
        assert item.close_note == "第一次说明"

        with pytest.raises(BotError) as conflict:
            await bot_service.close_item_action(
                db,
                user=user,
                item=item,
                request_id="close-first",
                reason="dismissed",
            )
        assert conflict.value.code == "bot_request_conflict"


@pytest.mark.asyncio
async def test_outbox_bind_retry_exhaustion_keeps_pending_with_error(env, monkeypatch):
    """绑定重试耗尽后保留等待接入并记录失败，不伪装成绑定被撤销。"""
    async with env.factory() as db:
        user = await _user(db, env)
        workspace_id = str(uuid.uuid4())
        await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": workspace_id,
                    "workspace_slug": "lab",
                    "ask_scope": "members",
                },
            },
        )
        assert instance.status == "PENDING_BINDING"

        from yuxi.services import plane_bot_client

        async def _always_unavailable(*args, **kwargs):
            raise BotError("plane_unavailable", "Plane 不可达")

        monkeypatch.setattr(plane_bot_client, "bind_instance", _always_unavailable)

        for _ in range(10):
            call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
            assert call is not None
            call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
            await db.commit()
            await bot_scheduler.process_outbox_calls(limit=5)

        await db.refresh(instance)
        assert instance.status == "PENDING_BINDING"
        assert instance.binding_error == "binding_failed"
        assert instance.invalid_reason == ""
        remaining = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
        assert remaining is None


@pytest.mark.asyncio
async def test_outbox_bind_retry_exhaustion_records_missing_account_link(env, monkeypatch):
    """重试期间账号映射消失时保留未关联原因，而不是统一记为临时接入失败。"""
    from yuxi.services import plane_bot_client

    workspace_id = str(uuid.uuid4())

    async def unavailable(*args, **kwargs):
        raise BotError("plane_unavailable", "Plane 不可达")

    monkeypatch.setattr(plane_bot_client, "bind_instance", unavailable)
    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-unlinked-retry-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": workspace_id,
                    "workspace_slug": "lab",
                    "ask_scope": "members",
                },
            },
        )
        assert instance.status == "PENDING_BINDING"
        assert instance.binding_error == "binding_failed"

        link = await db.scalar(
            select(PlaneAccountLink).where(
                PlaneAccountLink.synlora_user_id == user.id,
                PlaneAccountLink.plane_workspace_id == workspace_id,
            )
        )
        assert link is not None
        await db.delete(link)
        await db.commit()

        async def missing_link(*args, **kwargs):
            raise BotError("plane_authorize_denied", "当前账号没有该 Plane 工作区的绑定")

        monkeypatch.setattr(plane_bot_client, "bind_instance", missing_link)
        for _ in range(10):
            call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
            assert call is not None
            call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
            await db.commit()
            await bot_scheduler.process_outbox_calls(limit=5)

        await db.refresh(instance)
        assert instance.status == "PENDING_BINDING"
        assert instance.binding_error == "plane_account_not_linked"
        assert instance.invalid_reason == ""


@pytest.mark.asyncio
async def test_stale_bind_outbox_does_not_rebind_personal_instance(env, monkeypatch):
    """实例退出工作区后，旧 bind 重试不能再把个人实例绑回旧工作区。"""
    async with env.factory() as db:
        await _user(db, env)
        instance = await _create_instance(db, env)
        workspace_id = str(uuid.uuid4())
        instance.visibility = "workspace"
        instance.plane_workspace_id = workspace_id
        instance.plane_workspace_key = workspace_id
        instance.plane_workspace_slug = "lab"
        instance.plane_ask_scope = "members"
        await db.commit()
        await BotRepository(db).enqueue_call(
            call_id=f"bind:{instance.id}",
            kind="bind",
            payload={
                "uid": str(instance.owner_uid),
                "workspace_id": workspace_id,
                "instance_id": str(instance.id),
            },
            next_attempt_at=utc_now_naive() - timedelta(seconds=1),
        )
        instance.visibility = "personal"
        instance.plane_workspace_id = None
        instance.plane_workspace_key = ""
        instance.status = "ACTIVE"
        await db.commit()

        from yuxi.services import plane_bot_client

        calls: list[str] = []

        async def record_bind(*args, **kwargs):
            calls.append(str(kwargs.get("workspace_id") or ""))

        monkeypatch.setattr(plane_bot_client, "bind_instance", record_bind)
        await bot_scheduler.process_outbox_calls(limit=10)
        assert calls == []

    async with env.factory() as db:
        stale = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
        assert stale is None


@pytest.mark.asyncio
async def test_bind_outbox_success_syncs_instance_subscriptions(env, monkeypatch):
    """延迟绑定成功后要补同步工作区订阅，避免已启用事件自动化永久漏订阅。"""
    from yuxi.services import plane_bot_client

    async def bind_success(*args, **kwargs):
        return None

    synced: list[tuple[str, str]] = []

    async def record_sync(db, *, instance):
        del db
        synced.append((str(instance.id), instance.status))

    monkeypatch.setattr(plane_bot_client, "bind_instance", bind_success)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", record_sync)
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        workspace_id = str(uuid.uuid4())
        instance.plane_workspace_id = workspace_id
        instance.plane_workspace_key = workspace_id
        instance.plane_workspace_slug = "public"
        instance.plane_ask_scope = "members"
        instance.status = "PENDING_BINDING"
        instance.pending_binding_since = utc_now_naive()
        await db.commit()
        await BotRepository(db).enqueue_call(
            call_id=f"bind:{instance.id}",
            kind="bind",
            payload={
                "uid": str(instance.owner_uid),
                "workspace_id": workspace_id,
                "instance_id": str(instance.id),
            },
            next_attempt_at=utc_now_naive() - timedelta(seconds=1),
        )
        await db.commit()

        summary = await bot_scheduler.process_outbox_calls(limit=5)
        assert summary["succeeded"] == 1
        assert synced == [(str(instance.id), "ACTIVE")]
        await db.refresh(instance)
        assert instance.status == "ACTIVE"


@pytest.mark.asyncio
async def test_workspace_bind_outbox_does_not_activate_pending_instance(env, monkeypatch):
    """工作区元数据同步不能替代两阶段上架命令，也不能提前把实例置为 ACTIVE。"""
    from yuxi.services import plane_bot_client

    uploaded: list[dict] = []

    async def bind_success(*args, **kwargs):
        uploaded.append(kwargs["payload"])

    monkeypatch.setattr(plane_bot_client, "bind_instance", bind_success)
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        instance.visibility = "workspace"
        workspace_id = str(uuid.uuid4())
        instance.plane_workspace_id = workspace_id
        instance.plane_workspace_key = workspace_id
        instance.status = "PENDING_BINDING"
        instance.pending_binding_since = utc_now_naive()
        await db.commit()
        await BotRepository(db).enqueue_call(
            call_id=f"bind:{instance.id}",
            kind="bind",
            payload={"uid": str(instance.owner_uid), "workspace_id": workspace_id, "instance_id": str(instance.id)},
            next_attempt_at=utc_now_naive() - timedelta(seconds=1),
        )
        await db.commit()

        summary = await bot_scheduler.process_outbox_calls(limit=5)
        assert summary["succeeded"] == 1
        await db.refresh(instance)
        assert instance.status == "PENDING_BINDING"
        assert uploaded
        assert "status" not in uploaded[-1]
        assert "ask_scope" not in uploaded[-1]
        assert "ask_user_ids" not in uploaded[-1]


@pytest.mark.asyncio
async def test_revoke_retry_exhaustion_preserves_local_state(env, monkeypatch):
    """撤绑重试耗尽后保留本地目标状态，不把临时故障伪装成绑定已撤销。"""
    from yuxi.services import plane_bot_client

    async def unavailable(*args, **kwargs):
        raise BotError("plane_unavailable", "Plane 不可达")

    async def noop_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(plane_bot_client, "bind_instance", unavailable)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop_sync)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        workspace_id = str(uuid.uuid4())
        instance.plane_workspace_id = workspace_id
        instance.plane_workspace_key = workspace_id
        instance.plane_workspace_slug = "lab"
        instance.plane_ask_scope = "members"
        await db.commit()

        updated = await bot_service.archive_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"archive-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
            },
        )
        assert updated.archived_at is not None
        assert updated.status == "PAUSED"
        call_id = f"revoke:{instance.id}:{workspace_id}"
        queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == call_id))
        assert queued is not None

        for _ in range(10):
            queued.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
            await db.commit()
            await bot_scheduler.process_outbox_calls(limit=5)
            queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == call_id))
            if queued is None:
                break

        await db.refresh(instance)
        assert instance.archived_at is not None
        assert instance.status == "PAUSED"
        assert instance.binding_error == "binding_failed"
        assert instance.invalid_reason == ""
        assert queued is None


@pytest.mark.asyncio
async def test_terminal_hook_closes_item_when_progress_projection_fails(env, monkeypatch):
    """Redis 进度投影失败不能阻断终态落库与事项关闭。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="巡检",
            request_id=f"dispatch-terminal-{uuid.uuid4().hex[:12]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        assert run is not None
        run.status = "failed"
        run.error_type = "test_failure"
        run.error_message = "模拟失败"
        run.finished_at = utc_now_naive()
        await db.commit()

        async def broken_progress(*args, **kwargs):
            raise RuntimeError("redis unavailable")

        monkeypatch.setattr(bot_run_service, "project_progress", broken_progress)
        await bot_run_service.notify_bot_run_terminal(run_id=str(run.id))

    async with env.factory() as db:
        refreshed = await db.scalar(select(BotItem).where(BotItem.id == str(item.id)))
        assert refreshed is not None
        assert refreshed.status == "CLOSED"
        assert refreshed.closed_reason == "failed"


class _FakeRedis:
    """草稿服务的 Redis 替身：只实现 set/get/delete。"""

    def __init__(self):
        self.store: dict[str, str] = {}

    async def set(self, key, value, ex=None):
        self.store[key] = value

    async def get(self, key):
        return self.store.get(key)

    async def delete(self, key):
        self.store.pop(key, None)


@pytest.mark.asyncio
async def test_conversation_draft_apply_creates_agent_and_instance(env, monkeypatch):
    """草稿确认后才创建自建 Agent 与个人实例；同名草稿在应用时返回冲突。"""
    redis = _FakeRedis()

    async def fake_redis():
        return redis

    monkeypatch.setattr(bot_draft_service, "get_redis_client", fake_redis)
    async with env.factory() as db:
        user = await _user(db, env)
        draft = await bot_draft_service.create_draft(
            user=user,
            db=db,
            payload={"name": "草稿巡检", "purpose": "巡检新风险", "category": "patrol"},
        )
        assert draft["trial"]["ok"] is True

        request_id = f"draft-apply-{uuid.uuid4().hex[:16]}"
        result = await bot_draft_service.apply_draft(
            db,
            user=user,
            draft_id=draft["draft_id"],
            payload={"request_id": request_id},
        )
        assert result["instance"]["visibility"] == "personal"
        assert result["instance"]["status"] == "ACTIVE"
        assert result["instance"]["approval_mode"] == "always_trust"
        assert result["instance"]["display"]["name"] == "草稿巡检"
        applied = json.loads(redis.store[f"bot:draft:{draft['draft_id']}"])
        assert applied["applied_request_id"] == request_id
        assert applied["applied_instance_id"] == result["instance"]["instance_id"]

        replay = await bot_draft_service.apply_draft(
            db,
            user=user,
            draft_id=draft["draft_id"],
            payload={"request_id": request_id},
        )
        assert replay["instance"]["instance_id"] == result["instance"]["instance_id"]

        with pytest.raises(BotError) as changed:
            await bot_draft_service.apply_draft(
                db,
                user=user,
                draft_id=draft["draft_id"],
                payload={"request_id": request_id, "name": "改名重放"},
            )
        assert changed.value.code == "bot_request_conflict"

        with pytest.raises(BotError) as context_changed:
            await bot_draft_service.apply_draft(
                db,
                user=user,
                draft_id=draft["draft_id"],
                payload={"request_id": request_id, "context": {"tools": []}},
            )
        assert context_changed.value.code == "bot_request_conflict"

        with pytest.raises(BotError) as restricted_replay:
            await bot_draft_service.apply_draft(
                db,
                user=user,
                draft_id=draft["draft_id"],
                payload={
                    "request_id": request_id,
                    "context": {"tool_approval_mode": "always_trust"},
                },
            )
        assert restricted_replay.value.code == "bot_forbidden"

        second = await bot_draft_service.create_draft(
            user=user,
            db=db,
            payload={"name": "草稿巡检", "purpose": "再建一个同名", "category": "patrol"},
        )
        assert second["trial"]["name_conflict"] is True
        with pytest.raises(BotError) as conflict:
            await bot_draft_service.apply_draft(
                db,
                user=user,
                draft_id=second["draft_id"],
                payload={"request_id": f"draft-conflict-{uuid.uuid4().hex[:16]}"},
            )
        assert conflict.value.code == "bot_name_conflict"


@pytest.mark.asyncio
async def test_template_draft_strips_reserved_roles_and_sets_expiry(env, monkeypatch):
    """模板基座派生草稿会剥离保留角色，并返回 30 分钟后的过期时间。"""
    redis = _FakeRedis()

    async def fake_redis():
        return redis

    monkeypatch.setattr(bot_draft_service, "get_redis_client", fake_redis)
    async with env.factory() as db:
        user = await _user(db, env)
        draft = await bot_draft_service.create_draft(
            user=user,
            db=db,
            payload={"name": "模板派生巡检", "purpose": "派生巡检", "template_slug": env.slug},
        )
        assert draft["template_slug"] == env.slug
        assert draft["declaration"]["capabilities"]["roles"] == []
        expires_at = datetime.fromisoformat(draft["expires_at"].replace("Z", "+00:00"))
        remaining = (expires_at - datetime.now(UTC)).total_seconds()
        assert 29 * 60 <= remaining <= 31 * 60

        result = await bot_draft_service.apply_draft(
            db,
            user=user,
            draft_id=draft["draft_id"],
            payload={"request_id": f"draft-template-{uuid.uuid4().hex[:12]}"},
        )
        assert result["instance"]["status"] == "ACTIVE"
        agent = await db.scalar(select(Agent).where(Agent.slug == result["agent"]["slug"]))
        assert agent is not None
        assert agent.config_json["bot"]["capabilities"]["roles"] == []


@pytest.mark.asyncio
async def test_draft_can_clone_existing_agent_without_modifying_source(env, monkeypatch):
    """从现有对话智能体创建会复制能力并一次保存 Bot 初始化配置。"""
    redis = _FakeRedis()
    monkeypatch.setattr(
        model_cache,
        "get_model_info",
        lambda _name: SimpleNamespace(model_type="chat", owner_uid=None),
    )

    async def fake_redis():
        return redis

    monkeypatch.setattr(bot_draft_service, "get_redis_client", fake_redis)
    async with env.factory() as db:
        user = await _user(db, env)
        source = Agent(
            slug=f"chat-source-{uuid.uuid4().hex[:8]}",
            backend_id="ChatbotAgent",
            name="普通对话助手",
            description="可导入的对话能力",
            config_json={"context": {"model": "source/model", "tools": ["ask_user_question"]}},
            share_config={
                "version": 2,
                "read_scope": {
                    "access_level": "user",
                    "department_ids": [],
                    "user_uids": [env.uid],
                },
                "manage_scope": None,
            },
            is_default=False,
            is_subagent=False,
            created_by=env.uid,
            updated_by=env.uid,
        )
        db.add(source)
        await db.commit()

        draft = await bot_draft_service.create_draft(
            user=user,
            db=db,
            payload={
                "name": "导入后的专用 Bot",
                "purpose": "复用已有对话能力",
                "source_agent_id": str(source.id),
                "capabilities": {
                    "roles": [],
                    "requires_tools": ["research.read"],
                    "result_kind": "report",
                },
            },
        )
        result = await bot_draft_service.apply_draft(
            db,
            user=user,
            draft_id=draft["draft_id"],
            payload={
                "request_id": f"draft-source-{uuid.uuid4().hex[:12]}",
                "approval_mode": "always_trust",
                "memory_enabled": True,
                "concurrency_limit": 3,
                "daily_unattended_limit": 7,
                "context": {"model": "bot/model"},
            },
        )

        imported = await db.scalar(select(Agent).where(Agent.slug == result["agent"]["slug"]))
        refreshed_source = await db.get(Agent, source.id)
        assert imported is not None
        assert refreshed_source is not None
        assert imported.backend_id == refreshed_source.backend_id
        assert imported.config_json["context"]["model"] == "bot/model"
        assert imported.config_json["context"]["tools"] == ["ask_user_question"]
        assert refreshed_source.config_json["context"]["model"] == "source/model"
        assert refreshed_source.config_json["context"]["tools"] == ["ask_user_question"]
        assert result["instance"]["approval_mode"] == "always_trust"
        assert result["instance"]["memory_enabled"] is True
        assert result["instance"]["concurrency_limit"] == 3
        assert result["instance"]["daily_unattended_limit"] == 7


@pytest.mark.asyncio
async def test_draft_rejects_source_that_already_has_bot_policy(env):
    """已有 Bot 声明的智能体必须走模板，不能绕过固定审批或自动化策略。"""
    async with env.factory() as db:
        user = await _user(db, env)
        source = await db.scalar(select(Agent).where(Agent.slug == env.slug))
        assert source is not None
        with pytest.raises(BotError) as failure:
            await bot_draft_service.create_draft(
                user=user,
                db=db,
                payload={
                    "name": "不得导入",
                    "purpose": "验证边界",
                    "source_agent_id": str(source.id),
                },
            )
    assert failure.value.code == "bot_not_found"


@pytest.mark.asyncio
async def test_draft_rejects_source_with_unpublished_bot_declaration(env):
    """Bot 声明未发布时也不能当成普通对话智能体导入。"""
    hidden_declaration = {
        **DECLARATION,
        "surfaces": ["automation"],
        "unattended_approved": False,
    }
    async with env.factory() as db:
        user = await _user(db, env)
        source = Agent(
            slug=f"hidden-bot-{uuid.uuid4().hex[:8]}",
            backend_id="ChatbotAgent",
            name="未发布 Bot",
            description="仍属于 Bot 声明",
            config_json={"context": {}, "bot": hidden_declaration},
            share_config={
                "version": 2,
                "read_scope": {
                    "access_level": "user",
                    "department_ids": [],
                    "user_uids": [env.uid],
                },
                "manage_scope": None,
            },
            is_default=False,
            is_subagent=False,
            created_by=env.uid,
            updated_by=env.uid,
        )
        db.add(source)
        await db.commit()

        with pytest.raises(BotError) as failure:
            await bot_draft_service.create_draft(
                user=user,
                db=db,
                payload={
                    "name": "不得导入",
                    "purpose": "验证未发布声明边界",
                    "source_agent_id": str(source.id),
                },
            )
    assert failure.value.code == "bot_not_found"


@pytest.mark.asyncio
async def test_draft_rejects_restricted_context_override(env, monkeypatch):
    """普通用户不能借草稿确认写入管理员专属运行参数。"""
    redis = _FakeRedis()

    async def fake_redis():
        return redis

    monkeypatch.setattr(bot_draft_service, "get_redis_client", fake_redis)
    async with env.factory() as db:
        user = await _user(db, env)
        draft = await bot_draft_service.create_draft(
            user=user,
            db=db,
            payload={
                "name": "权限边界检查",
                "purpose": "确认运行参数受角色限制",
            },
        )
        before = await db.scalar(select(func.count()).select_from(Agent))
        with pytest.raises(BotError) as failure:
            await bot_draft_service.apply_draft(
                db,
                user=user,
                draft_id=draft["draft_id"],
                payload={
                    "request_id": f"draft-restricted-{uuid.uuid4().hex[:12]}",
                    "context": {"tool_approval_mode": "always_trust"},
                },
            )
        after = await db.scalar(select(func.count()).select_from(Agent))
    assert failure.value.code == "bot_forbidden"
    assert after == before


@pytest.mark.asyncio
async def test_bot_definition_update_preserves_pending_automation_and_role_boundaries(env):
    """定义编辑保留待审批自动化；普通角色不能写管理员参数或无权模型。"""
    async with env.factory() as db:
        user = await _user(db, env)
        agent = await db.scalar(select(Agent).where(Agent.slug == env.slug))
        assert agent is not None
        agent.config_json = {
            "context": {"model": "", "max_execution_steps": 77},
            "bot": {
                **agent.config_json["bot"],
                "purpose": "原职责",
                "purpose_pending": True,
                "capabilities": {
                    **agent.config_json["bot"]["capabilities"],
                    "roles": [],
                },
                "unattended_approved": False,
            },
        }
        await db.commit()
        instance = await _create_instance(db, env)

        definition = await bot_service.get_bot_definition(db, user=user, instance=instance)
        assert definition["editable"] is True
        assert "automation" in definition["editable_bot"]["surfaces"]
        assert definition["context"] == {"model": ""}
        assert definition["automation_state"] == "pending_approval"
        user.role = "admin"
        admin_definition = await bot_service.get_bot_definition(db, user=user, instance=instance)
        user.role = "user"
        assert set(admin_definition["context"]) == {
            "model",
            "max_execution_steps",
            "summary_threshold",
            "summary_keep_messages",
            "tool_token_limit",
            "model_retry_times",
        }
        assert admin_definition["context"]["max_execution_steps"] == 77
        assert admin_definition["context"]["summary_threshold"] == 0

        with pytest.raises(BotError) as forbidden_context:
            await bot_service.update_bot_definition(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"definition-admin-{uuid.uuid4().hex[:12]}",
                    "revision": instance.revision,
                    "bot": {**definition["editable_bot"], "purpose": "不应写入"},
                    "context": {"max_execution_steps": 99},
                },
            )
        assert forbidden_context.value.code == "bot_forbidden"
        await db.refresh(agent)
        assert agent.config_json["bot"]["purpose"] == "原职责"
        assert agent.config_json["context"]["max_execution_steps"] == 77

        with pytest.raises(BotError) as forbidden_model:
            await bot_service.update_bot_definition(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"definition-model-{uuid.uuid4().hex[:12]}",
                    "revision": instance.revision,
                    "bot": {**definition["editable_bot"], "purpose": "不应写入"},
                    "context": {"model": "missing/private-model"},
                },
            )
        assert forbidden_model.value.code == "bot_invalid_request"
        await db.refresh(agent)
        assert agent.config_json["bot"]["purpose"] == "原职责"

        previous_revision = instance.revision
        updated = await bot_service.update_bot_definition(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"definition-ok-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "name": "新职责 Bot",
                "bot": {**definition["editable_bot"], "purpose": "新职责"},
                "context": {"model": ""},
            },
        )
        assert updated.revision == previous_revision + 1
        await db.refresh(agent)
        assert agent.name == "新职责 Bot"
        assert agent.config_json["bot"]["purpose"] == "新职责"
        assert agent.config_json["bot"].get("purpose_pending") is False
        assert "automation" in agent.config_json["bot"]["surfaces"]
        assert agent.config_json["bot"].get("unattended_approved") is not True


@pytest.mark.asyncio
async def test_shared_bot_definition_is_hidden_and_not_editable_by_instance_owner(env):
    """共享自建 Agent 的实例 owner 只能启用实例，不能改写或读取其运行模型配置。"""
    async with env.factory() as db:
        user = await _user(db, env)
        slug = f"shared-agent-{uuid.uuid4().hex[:8]}"
        shared = Agent(
            slug=slug,
            backend_id="ChatbotAgent",
            name="共享 Bot",
            description="共享定义",
            config_json={
                "context": {"model": "private/model"},
                "bot": {**DECLARATION, "purpose": "共享职责"},
            },
            share_config={
                "version": 2,
                "read_scope": {"access_level": "global", "department_ids": [], "user_uids": []},
                "manage_scope": None,
            },
            is_default=False,
            is_subagent=False,
            created_by="another-owner",
            updated_by="another-owner",
        )
        db.add(shared)
        await db.commit()
        try:
            instance = await bot_service.create_instance(
                db,
                user=user,
                payload={
                    "request_id": f"shared-{uuid.uuid4().hex[:16]}",
                    "bot_slug": slug,
                    "visibility": "personal",
                },
            )
            definition = await bot_service.get_bot_definition(db, user=user, instance=instance)
            assert definition["editable"] is False
            assert definition["editable_bot"] is None
            assert definition["context"] == {}

            with pytest.raises(BotError) as failure:
                await bot_service.update_bot_definition(
                    db,
                    user=user,
                    instance=instance,
                    payload={
                        "request_id": f"shared-edit-{uuid.uuid4().hex[:12]}",
                        "revision": instance.revision,
                        "bot": {**DECLARATION, "purpose": "被篡改"},
                    },
                )
            assert failure.value.code == "bot_forbidden"
        finally:
            await db.delete(shared)
            await db.commit()


@pytest.mark.asyncio
async def test_dispatch_only_definition_update_accepts_null_capabilities(env):
    """仅派发 Bot 保存定义时允许 capabilities 为空，不因显式 null 拒绝。"""
    async with env.factory() as db:
        user = await _user(db, env)
        slug = f"dispatch-only-{uuid.uuid4().hex[:8]}"
        agent = Agent(
            slug=slug,
            backend_id="ChatbotAgent",
            name="仅派发 Bot",
            description="只接收派发",
            config_json={
                "bot": {
                    "schema": "synlora-bot-manifest.v2",
                    "purpose": "只接收派发",
                    "avatar": {"kind": "builtin", "key": "general-bot"},
                    "category": "general",
                    "surfaces": ["dispatch"],
                }
            },
            share_config={
                "version": 2,
                "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid]},
                "manage_scope": None,
            },
            is_default=False,
            is_subagent=False,
            created_by=env.uid,
            updated_by=env.uid,
        )
        db.add(agent)
        await db.commit()
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"dispatch-only-{uuid.uuid4().hex[:16]}",
                "bot_slug": slug,
                "visibility": "personal",
            },
        )
        definition = await bot_service.get_bot_definition(db, user=user, instance=instance)
        updated = await bot_service.update_bot_definition(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"definition-null-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "bot": {**definition["editable_bot"], "purpose": "仍只接收派发", "capabilities": None},
            },
        )
        assert updated.manifest_snapshot["purpose"] == "仍只接收派发"
        assert "capabilities" not in updated.manifest_snapshot


@pytest.mark.asyncio
async def test_dispatch_only_bot_does_not_inherit_plane_workspace(env, monkeypatch):
    """通用仅派发 Bot 不依赖 Plane，不应因账号绑定工作区而被自动接入。"""

    async def unexpected(*args, **kwargs):
        raise AssertionError("通用 Bot 不应触发 Plane 绑定或授权")

    monkeypatch.setattr(bot_service, "resolve_default_plane_workspace", unexpected)
    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", unexpected)
    async with env.factory() as db:
        user = await _user(db, env)
        slug = f"plain-{uuid.uuid4().hex[:8]}"
        db.add(
            Agent(
                slug=slug,
                backend_id="ChatbotAgent",
                name="通用 Bot",
                description="不依赖 Plane",
                config_json={
                    "bot": {
                        "schema": "synlora-bot-manifest.v2",
                        "purpose": "通用问答",
                        "avatar": {"kind": "builtin", "key": "general-bot"},
                        "category": "general",
                        "surfaces": ["dispatch"],
                    }
                },
                share_config={
                    "version": 2,
                    "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid]},
                    "manage_scope": None,
                },
                is_default=False,
                is_subagent=False,
                created_by=env.uid,
                updated_by=env.uid,
            )
        )
        await db.commit()
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"plain-create-{uuid.uuid4().hex[:12]}",
                "bot_slug": slug,
                "visibility": "personal",
            },
            inherit_plane_workspace=True,
        )
        assert instance.plane_workspace_id is None
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="普通问答",
            request_id=f"plain-dispatch-{uuid.uuid4().hex[:12]}",
        )
        assert item.status in ("PLANNED", "IN_PROGRESS")


@pytest.mark.asyncio
async def test_team_member_reads_published_definition_read_only(env):
    """团队实例成员可读已发布定义，但不能编辑，也不返回运行配置。"""
    async with env.factory() as db:
        member = User(
            username=f"{env.uid}-member",
            uid=f"{env.uid}-member",
            password_hash="test",
            role="user",
        )
        db.add(member)
        await db.commit()
        try:
            instance = await _create_team_instance(db, env, member_uids=[env.uid, member.uid])
            visible = await bot_service.get_instance(db, user=member, instance_id=str(instance.id))
            definition = await bot_service.get_bot_definition(db, user=member, instance=visible)
            assert definition["editable"] is False
            assert definition["editable_bot"] is None
            assert definition["context"] == {}
            assert definition["bot"]["purpose"] == DECLARATION["purpose"]
        finally:
            await db.execute(delete(BotInstance).where(BotInstance.owner_uid == env.uid))
            await db.execute(delete(User).where(User.uid == member.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_cross_user_run_lookup_is_denied(env):
    """非发起者且看不到实例的用户不能按 run_id 读取事项与运行。"""
    async with env.factory() as db:
        owner = await _user(db, env)
        instance = await _create_instance(db, env)
        item = await bot_service.dispatch(
            db,
            user=owner,
            instance=instance,
            intent="跨用户查询",
            request_id=f"cross-run-{uuid.uuid4().hex[:16]}",
        )
        other = User(
            username=f"{env.uid}-other-run",
            uid=f"{env.uid}-other-run",
            password_hash="test",
            role="user",
        )
        db.add(other)
        await db.commit()
        try:
            with pytest.raises(BotError) as failure:
                await bot_service.get_item_for_run(db, user=other, run_id=item.run_id)
            assert failure.value.code == "bot_run_not_found"
        finally:
            await db.execute(delete(User).where(User.uid == other.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_same_scope_create_is_rejected_for_other_user(env):
    """同一工作区作用域已有他人实例时，不能返回或补绑该实例。"""
    workspace_id = str(uuid.uuid4())
    async with env.factory() as db:
        owner = await _user(db, env)
        await _link_plane_workspace(db, owner, workspace_id)
        first = await bot_service.create_instance(
            db,
            user=owner,
            payload={
                "request_id": f"scope-owner-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
            },
        )
        other = User(
            username=f"{env.uid}-scope-other",
            uid=f"{env.uid}-scope-other",
            password_hash="test",
            role="user",
        )
        db.add(other)
        agent = await db.scalar(select(Agent).where(Agent.slug == env.slug))
        agent.share_config = {
            "version": 2,
            "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid, other.uid]},
            "manage_scope": None,
        }
        await db.flush()
        await _link_plane_workspace(db, other, workspace_id)
        await db.commit()
        try:
            with pytest.raises(BotError) as failure:
                await bot_service.create_instance(
                    db,
                    user=other,
                    payload={
                        "request_id": f"scope-other-{uuid.uuid4().hex[:16]}",
                        "bot_slug": env.slug,
                        "visibility": "workspace",
                        "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
                    },
                )
            assert failure.value.code == "bot_request_conflict"
            assert str(first.owner_uid) == env.uid
        finally:
            await db.execute(delete(User).where(User.uid == other.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_invalid_scoped_instance_is_not_reused_by_other_user(env):
    """同团队作用域内他人失效实例不能被另一用户重新激活占用。"""
    async with env.factory() as db:
        other = User(
            username=f"{env.uid}-invalid-other",
            uid=f"{env.uid}-invalid-other",
            password_hash="test",
            role="user",
        )
        db.add(other)
        agent = await db.scalar(select(Agent).where(Agent.slug == env.slug))
        agent.share_config = {
            "version": 2,
            "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid, other.uid]},
            "manage_scope": None,
        }
        await db.commit()
        workspace_id = str(uuid.uuid4())
        unit_id = str(uuid.uuid4())
        try:
            first = await _create_team_instance(
                db,
                env,
                member_uids=[env.uid, other.uid],
                workspace_id=workspace_id,
                unit_id=unit_id,
            )
            first.status = "INVALID"
            first.invalid_reason = "binding_revoked"
            await db.commit()
            with pytest.raises(BotError) as failure:
                await _create_team_instance(
                    db,
                    env,
                    member_uids=[env.uid, other.uid],
                    user=other,
                    workspace_id=workspace_id,
                    unit_id=unit_id,
                )
            assert failure.value.code == "bot_request_conflict"
            await db.refresh(first)
            assert first.status == "INVALID"

            reactivated = await _create_team_instance(
                db,
                env,
                member_uids=[env.uid, other.uid],
                workspace_id=workspace_id,
                unit_id=unit_id,
            )
            assert str(reactivated.id) == str(first.id)
            assert reactivated.status == "ACTIVE"
            assert reactivated.owner_uid == env.uid
        finally:
            await db.execute(delete(User).where(User.uid == other.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_revoked_approval_skips_scheduled_automation(env):
    """无人值守批准撤销后，到期自动化只记录跳过，不再创建事项或运行。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-approval-{uuid.uuid4().hex[:16]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
            },
        )
        agent = await db.scalar(select(Agent).where(Agent.slug == env.slug))
        agent.config_json = {
            **agent.config_json,
            "bot": {**agent.config_json["bot"], "unattended_approved": False},
        }
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)
        assert summary["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "skipped"
        with pytest.raises(BotError) as denied:
            await bot_service.start_unattended_run(
                db,
                instance=instance,
                automation=automation,
                request_id=f"denied-{uuid.uuid4().hex[:16]}",
            )
        assert denied.value.code == "bot_unattended_not_approved"


@pytest.mark.asyncio
async def test_automation_update_enforces_approval_and_instance_boundary(env):
    """自动化在批准撤销或实例暂停后不能重新启用，但仍可安全暂停。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-boundary-{uuid.uuid4().hex[:16]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
                "enabled": True,
            },
        )
        disabled = await bot_service.update_automation(
            db,
            user=user,
            instance=instance,
            automation=automation,
            payload={
                "request_id": f"auto-disable-{uuid.uuid4().hex[:16]}",
                "revision": automation.revision,
                "enabled": False,
            },
        )
        assert disabled.enabled is False

        agent = await db.scalar(select(Agent).where(Agent.slug == env.slug))
        agent.config_json = {
            **agent.config_json,
            "bot": {**agent.config_json["bot"], "unattended_approved": False},
        }
        await db.commit()
        with pytest.raises(BotError) as unapproved:
            await bot_service.update_automation(
                db,
                user=user,
                instance=instance,
                automation=automation,
                payload={
                    "request_id": f"auto-enable-unapproved-{uuid.uuid4().hex[:16]}",
                    "revision": automation.revision,
                    "enabled": True,
                },
            )
        assert unapproved.value.code == "bot_unattended_not_approved"
        await db.refresh(automation)
        assert automation.enabled is False

        agent.config_json = {
            **agent.config_json,
            "bot": {**agent.config_json["bot"], "unattended_approved": True},
        }
        await db.commit()
        paused = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"pause-instance-{uuid.uuid4().hex[:16]}",
                "revision": instance.revision,
                "status": "PAUSED",
            },
        )
        assert paused.status == "PAUSED"
        with pytest.raises(BotError) as inactive:
            await bot_service.update_automation(
                db,
                user=user,
                instance=paused,
                automation=automation,
                payload={
                    "request_id": f"auto-enable-paused-{uuid.uuid4().hex[:16]}",
                    "revision": automation.revision,
                    "enabled": True,
                },
            )
        assert inactive.value.code == "bot_instance_invalid"
        await db.refresh(automation)
        assert automation.enabled is False

        still_paused = await bot_service.update_automation(
            db,
            user=user,
            instance=paused,
            automation=automation,
            payload={
                "request_id": f"auto-stay-paused-{uuid.uuid4().hex[:16]}",
                "revision": automation.revision,
                "enabled": False,
            },
        )
        assert still_paused.enabled is False


@pytest.mark.asyncio
async def test_legacy_look_around_cannot_be_enabled_without_toggle(env):
    """存量四处看看在实例开关关闭时不能重新启用；暂停始终允许。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = _attach_test_workspace(await _create_instance(db, env))
        await db.commit()
        automation = await _legacy_automation(db, instance, kind="LOOK_AROUND")
        await bot_service.update_automation(
            db,
            user=user,
            instance=instance,
            automation=automation,
            payload={
                "request_id": f"look-pause-{uuid.uuid4().hex[:16]}",
                "revision": automation.revision,
                "enabled": False,
            },
        )
        await db.refresh(automation)
        with pytest.raises(BotError) as refused:
            await bot_service.update_automation(
                db,
                user=user,
                instance=instance,
                automation=automation,
                payload={
                    "request_id": f"look-reenable-{uuid.uuid4().hex[:16]}",
                    "revision": automation.revision,
                    "enabled": True,
                },
            )
        assert refused.value.code == "bot_automation_invalid"


@pytest.mark.asyncio
async def test_revoke_retry_uses_owner_identity_and_ignores_stale_workspace(env, monkeypatch):
    """撤绑以 owner 身份入队；旧工作区撤绑耗尽不误标新绑定实例。"""
    from yuxi.services import plane_bot_client

    captured: list[str] = []

    async def capture_bind(_db, *, user, workspace_id, payload):
        captured.append(str(user.uid))

    async def noop_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(plane_bot_client, "bind_instance", capture_bind)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop_sync)
    async with env.factory() as db:
        owner = await _user(db, env)
        workspace_one = str(uuid.uuid4())
        workspace_two = str(uuid.uuid4())
        await _link_plane_workspace(db, owner, workspace_one)
        instance = await _create_instance(db, env)
        instance.plane_workspace_id = workspace_one
        instance.plane_workspace_key = workspace_one
        instance.plane_workspace_slug = "one"
        await db.commit()
        captured.clear()
        await bot_service.archive_instance(
            db,
            user=owner,
            instance=instance,
            payload={
                "request_id": f"revoke-owner-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
            },
        )
        assert captured == [env.uid]

        instance.archived_at = None
        instance.plane_workspace_id = workspace_two
        instance.plane_workspace_key = workspace_two
        instance.status = "ACTIVE"
        instance.binding_error = ""
        await db.commit()
        stale_call = SimpleNamespace(
            kind="revoke_binding",
            payload={"instance_id": str(instance.id), "workspace_id": workspace_one},
        )
        await bot_scheduler._fail_call(db, stale_call)
        await db.refresh(instance)
        assert instance.status == "ACTIVE"
        assert instance.binding_error == ""
        await db.execute(delete(BotOutboxCall))
        await db.commit()


@pytest.mark.asyncio
async def test_plane_workspace_admin_can_manage_non_owned_instance(env, monkeypatch):
    """同工作区的 Plane 管理员可管理他人实例；其它工作区管理员仍被拒绝。"""
    workspace_id = str(uuid.uuid4())
    expected_workspace_id = workspace_id
    other_workspace = str(uuid.uuid4())
    admin_is_live = True
    instance_ref: dict[str, BotInstance] = {}

    async def fake_management(_db, *, user, workspace_id, instance_id=None):
        del instance_id
        if not admin_is_live or str(workspace_id) != expected_workspace_id:
            raise BotError("bot_forbidden", "只有实时工作区管理员可以管理", status_code=403)
        return _management_view(
            expected_workspace_id,
            str(instance_ref["instance"].id),
            can_manage=True,
        )

    async def noop_bind(*args, **kwargs):
        return True

    monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop_bind)
    async with env.factory() as db:
        owner = await _user(db, env)
        await _link_plane_workspace(db, owner, workspace_id)
        admin = User(
            username=f"{env.uid}-plane-admin",
            uid=f"{env.uid}-plane-admin",
            password_hash="test",
            role="user",
        )
        db.add(admin)
        await db.commit()
        try:
            instance = await bot_service.create_instance(
                db,
                user=owner,
                payload={
                    "request_id": f"admin-manage-{uuid.uuid4().hex[:16]}",
                    "bot_slug": env.slug,
                    "visibility": "workspace",
                    "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
                },
            )
            instance_ref["instance"] = instance
            instance.status = "ACTIVE"
            personal = await bot_service.create_instance(
                db,
                user=owner,
                payload={
                    "request_id": f"admin-personal-{uuid.uuid4().hex[:16]}",
                    "bot_slug": env.slug,
                    "visibility": "personal",
                    "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
                },
            )
            personal.status = "ACTIVE"
            await db.commit()
            admin.plane_admin_workspace_id = workspace_id
            visible, _cursor = await bot_service.list_visible_instances(db, user=admin, plane_workspace_id=workspace_id)
            assert str(instance.id) in {item["instance_id"] for item in visible}
            assert str(personal.id) not in {item["instance_id"] for item in visible}
            with pytest.raises(BotError) as personal_forbidden:
                await bot_service.get_instance(db, user=admin, instance_id=str(personal.id), for_manage=True)
            assert personal_forbidden.value.code == "bot_forbidden"
            managed = await bot_service.get_instance(db, user=admin, instance_id=str(instance.id), for_manage=True)
            updated = await bot_service.update_instance(
                db,
                user=admin,
                instance=managed,
                payload={
                    "request_id": f"admin-update-{uuid.uuid4().hex[:12]}",
                    "revision": managed.revision,
                    "memory_enabled": False,
                },
            )
            assert updated.memory_enabled is False
            written = await bot_memory_service.write_memory(
                db,
                instance=updated,
                user=admin,
                content="管理员记忆",
                request_id=f"admin-memory-{uuid.uuid4().hex[:12]}",
            )
            assert written["revision"] == 1
            definition = await bot_service.get_bot_definition(db, user=admin, instance=updated)
            assert definition["editable"] is False

            admin_is_live = False
            admin.plane_admin_workspace_id = other_workspace
            with pytest.raises(BotError) as forbidden:
                await bot_service.get_instance(db, user=admin, instance_id=str(instance.id), for_manage=True)
            assert forbidden.value.code == "bot_forbidden"
        finally:
            await db.execute(delete(BotOutboxCall))
            await db.execute(delete(User).where(User.uid == admin.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_draft_apply_rolls_back_agent_when_instance_validation_fails(env, monkeypatch):
    """实例校验失败时，先建的 Agent 与草稿必须一起回滚，不能留下孤儿。"""
    redis = _FakeRedis()

    async def fake_redis():
        return redis

    monkeypatch.setattr(bot_draft_service, "get_redis_client", fake_redis)
    async with env.factory() as db:
        user = await _user(db, env)
        draft = await bot_draft_service.create_draft(
            user=user,
            db=db,
            payload={
                "name": "原子草稿",
                "purpose": "验证失败回滚",
                "category": "patrol",
                "visibility": "team",
            },
        )
        with pytest.raises(BotError) as failure:
            await bot_draft_service.apply_draft(
                db,
                user=user,
                draft_id=draft["draft_id"],
                payload={"request_id": f"draft-rollback-{uuid.uuid4().hex[:12]}"},
            )
        assert failure.value.code == "bot_scope_invalid"
        assert await db.scalar(select(Agent.id).where(Agent.name == "原子草稿")) is None
        assert await db.scalar(select(BotInstance.id).where(BotInstance.display_name == "原子草稿")) is None


@pytest.mark.asyncio
async def test_update_instance_visibility_rebinds_and_revokes(env, monkeypatch):
    """个人/团队仍可互转；工作区可见性只能通过专用上下架命令。"""

    async def noop(*args, **kwargs):
        return None

    async def live_admin(*args, **kwargs):
        return True

    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "_is_live_workspace_admin", live_admin)

    async with env.factory() as db:
        user = await _user(db, env)
        team_workspace_id, unit_id = await _scope_unit(db, env, member_uids=[env.uid])
        instance = await _create_instance(
            db,
            env,
            plane_workspace={
                "workspace_id": team_workspace_id,
                "workspace_slug": "test-ws",
                "ask_scope": "members",
            },
        )
        team = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"visibility-team-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "visibility": "team",
                "scope": {"org_unit_ids": [unit_id]},
            },
        )
        assert team.visibility == "team"
        assert team.scope_key.startswith("team:")

        workspace_id = str(uuid.uuid4())
        await _link_plane_workspace(db, user, workspace_id)
        with pytest.raises(BotError) as to_workspace:
            await bot_service.update_instance(
                db,
                user=user,
                instance=team,
                payload={
                    "request_id": f"visibility-workspace-{uuid.uuid4().hex[:12]}",
                    "revision": team.revision,
                    "visibility": "workspace",
                    "plane_workspace": {
                        "workspace_id": workspace_id,
                        "workspace_slug": "test-ws",
                        "ask_scope": "members",
                    },
                },
            )
        assert to_workspace.value.code == "bot_binding_command_required"

        workspace = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"workspace-fixture-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "test-ws"},
            },
        )
        workspace.status = "ACTIVE"
        await db.commit()
        with pytest.raises(BotError) as to_personal:
            await bot_service.update_instance(
                db,
                user=user,
                instance=workspace,
                payload={
                    "request_id": f"visibility-personal-{uuid.uuid4().hex[:12]}",
                    "revision": workspace.revision,
                    "visibility": "personal",
                },
            )
        assert to_personal.value.code == "bot_binding_command_required"


@pytest.mark.asyncio
async def test_memory_toggle_creates_one_maintenance_plan(env, monkeypatch):
    """开启夜间记忆整理时补建维护计划；重复开启不重复创建。"""

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        rows = await BotRepository(db).list_automations(str(instance.id))
        assert [row.kind for row in rows] == ["MEMORY_UPKEEP"]
        plan = rows[0]
        assert plan.schedule == {
            "every": "daily",
            "at": "03:00",
            "timezone": "Asia/Shanghai",
        }
        assert plan.params == {"lookback_days": 7}
        assert plan.enabled is True

        disabled = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"upkeep-off-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "memory_upkeep_enabled": False,
            },
        )
        await bot_service.update_instance(
            db,
            user=user,
            instance=disabled,
            payload={
                "request_id": f"upkeep-on-{uuid.uuid4().hex[:12]}",
                "revision": disabled.revision,
                "memory_upkeep_enabled": True,
            },
        )
        assert len(await BotRepository(db).list_automations(str(instance.id))) == 1


@pytest.mark.asyncio
async def test_single_user_concurrency_limit_blocks_dispatch_and_automation(env, monkeypatch):
    """单用户最多同时运行 5 个 Bot；并发请求不能绕过，定时任务也记录跳过。"""

    async def fake_authorize(*args, **kwargs):
        return {
            "run_grant_id": "grant-concurrency",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {"changed_chains": []},
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=10)
        _attach_test_workspace(instance)
        team_instance = await _create_team_instance(db, env, member_uids=[env.uid], concurrency_limit=10)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"user-limit-auto-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
            },
        )
        for index, target in enumerate([instance, instance, instance, team_instance, team_instance]):
            await bot_service.dispatch(
                db,
                user=user,
                instance=target,
                intent=f"并发任务 {index}",
                request_id=f"user-limit-dispatch-{uuid.uuid4().hex[:12]}",
            )
        assert await BotRepository(db).count_active_runs_for_user(str(user.uid)) == 5

        with pytest.raises(BotError) as blocked:
            await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="第六个并发任务",
                request_id=f"user-limit-dispatch-{uuid.uuid4().hex[:12]}",
            )
        assert blocked.value.code == "bot_run_busy"

        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)
        assert summary["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "skipped"


@pytest.mark.asyncio
async def test_concurrent_dispatches_cannot_bypass_single_user_limit(env):
    """并发请求经同一用户事务锁串行检查，只有 5 个能创建运行。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=10)
        instance_id = str(instance.id)
        await db.commit()

    async def _dispatch(index: int) -> bool | str:
        async with env.factory() as db:
            user = await _user(db, env)
            instance = await BotRepository(db).get_instance(instance_id)
            assert user is not None and instance is not None
            try:
                await bot_service.dispatch(
                    db,
                    user=user,
                    instance=instance,
                    intent=f"并发派发 {index}",
                    request_id=f"concurrent-dispatch-{uuid.uuid4().hex[:12]}",
                )
            except BotError as exc:
                return exc.code
            return True

    results = await asyncio.gather(*(_dispatch(index) for index in range(8)))
    assert results.count(True) == 5
    assert results.count("bot_run_busy") == 3


@pytest.mark.asyncio
async def test_memory_review_roundtrip_and_owner_edit_clears_pending(env):
    """记忆整理只生成待审修订，确认后才生效；所有者新写入会取代待审建议。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"upkeep-item-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="旧记忆",
            request_id=f"mem-owner-{uuid.uuid4().hex[:12]}",
        )
        with pytest.raises(BotError) as non_upkeep:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=instance,
                user=user,
                revision=1,
                request_id=f"review-owner-{uuid.uuid4().hex[:12]}",
            )
        assert non_upkeep.value.code == "bot_invalid_request"
        await bot_memory_service.apply_upkeep_output(db, item=item, text="新记忆")
        await db.commit()
        # 同一整理事项重放不会追加第二版或第二条 memory.updated 事件。
        await bot_memory_service.apply_upkeep_output(db, item=item, text="新记忆（重放）")
        await db.commit()

        pending = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert pending["pending_review_revision"] == 2
        assert pending["revision"] == 1
        assert pending["content"] == "旧记忆"
        assert pending["revisions"][0]["pending"] is True
        pending_detail = await bot_memory_service.read_memory_revision(db, instance=instance, user=user, revision=2)
        assert pending_detail["pending"] is True
        assert pending_detail["previous_revision"] == 1
        assert pending_detail["previous_content"] == "旧记忆"
        assert pending_detail["content"] == "新记忆"
        assert "旧记忆" in await bot_memory_service.build_upkeep_prompt(db, instance=instance, candidates=[])
        updated_events = [
            event for event in await BotRepository(db).list_item_events(str(item.id)) if event.type == "memory.updated"
        ]
        assert updated_events[-1].payload["author_kind"] == "upkeep"
        assert updated_events[-1].payload["pending"] is True
        assert sum(1 for event in updated_events if event.payload.get("revision") == 2) == 1

        reviewed = await bot_memory_service.acknowledge_memory_review(
            db,
            instance=instance,
            user=user,
            revision=2,
            request_id=f"review-{uuid.uuid4().hex[:12]}",
        )
        assert reviewed["reviewed"] is True
        applied = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert applied["pending_review_revision"] == 0
        assert applied["revision"] == 2
        assert applied["content"] == "新记忆"
        assert "memory.reviewed" in await _events(db, str(item.id))

        second_item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理 2",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"upkeep-item-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_memory_service.apply_upkeep_output(db, item=second_item, text="再次整理")
        await db.commit()
        second_pending = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert second_pending["pending_review_revision"] == 3
        assert second_pending["revision"] == 2
        assert second_pending["content"] == "新记忆"
        second_detail = await bot_memory_service.read_memory_revision(db, instance=instance, user=user, revision=3)
        assert second_detail["previous_revision"] == 2
        assert second_detail["previous_content"] == "新记忆"
        with pytest.raises(BotError) as stale:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=instance,
                user=user,
                revision=2,
                request_id=f"review-stale-{uuid.uuid4().hex[:12]}",
            )
        assert stale.value.code == "bot_revision_conflict"
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="所有者修订",
            request_id=f"mem-owner-{uuid.uuid4().hex[:12]}",
        )
        superseded = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert superseded["pending_review_revision"] == 0
        assert superseded["revision"] == 4
        assert superseded["content"] == "所有者修订"
        second_events = await BotRepository(db).list_item_events(str(second_item.id))
        assert second_events[-1].type == "memory.updated"
        assert second_events[-1].payload["author_kind"] == "owner"


@pytest.mark.asyncio
async def test_memory_review_reject_keeps_active_memory_and_cannot_reapply(env):
    """退回整理建议保留当前生效正文，且同一修订之后不能再次应用。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="当前生效记忆",
            request_id=f"reject-active-{uuid.uuid4().hex[:12]}",
        )
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"reject-upkeep-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_memory_service.apply_upkeep_output(db, item=item, text="建议内容")
        await db.commit()
        with pytest.raises(BotError) as invalid:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=instance,
                user=user,
                revision=2,
                request_id=f"reject-invalid-{uuid.uuid4().hex[:12]}",
                accepted="false",
            )
        assert invalid.value.code == "bot_invalid_request"

        rejected = await bot_memory_service.acknowledge_memory_review(
            db,
            instance=instance,
            user=user,
            revision=2,
            request_id=f"reject-{uuid.uuid4().hex[:12]}",
            accepted=False,
        )
        assert rejected["accepted"] is False
        state = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert state["content"] == "当前生效记忆"
        assert state["revision"] == 1
        assert state["pending_review_revision"] == 0
        assert state["revisions"][0]["pending"] is False
        events = await BotRepository(db).list_item_events(str(item.id))
        reviewed = [event for event in events if event.type == "memory.reviewed"]
        assert reviewed[-1].payload == {"revision": 2, "accepted": False}

        with pytest.raises(BotError) as reapply:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=instance,
                user=user,
                revision=2,
                request_id=f"reapply-{uuid.uuid4().hex[:12]}",
                accepted=True,
            )
        assert reapply.value.code == "bot_revision_conflict"
        with pytest.raises(BotError) as rereject:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=instance,
                user=user,
                revision=2,
                request_id=f"rereject-{uuid.uuid4().hex[:12]}",
                accepted=False,
            )
        assert rereject.value.code == "bot_revision_conflict"
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="新的当前记忆",
            request_id=f"reject-owner-{uuid.uuid4().hex[:12]}",
        )
        updated = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert updated["revision"] == 3
        assert updated["content"] == "新的当前记忆"


@pytest.mark.asyncio
async def test_legacy_applied_upkeep_memory_only_allows_confirmation(env):
    """升级前已写入生效正文的整理修订可确认收敛，但不能退回。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="旧记忆",
            request_id=f"legacy-active-{uuid.uuid4().hex[:12]}",
        )
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"legacy-upkeep-item-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        legacy_revision = await bot_memory_service._append_revision(
            db,
            instance_id=str(instance.id),
            content="已应用的整理",
            author_kind="upkeep",
            author_uid=env.uid,
            request_id=f"legacy-upkeep-{uuid.uuid4().hex[:12]}",
            activate=True,
        )
        await bot_service.append_item_event(
            db,
            item=item,
            event_type="memory.updated",
            payload={
                "revision": legacy_revision,
                "diff_summary": "升级前直接生效的整理",
                "author_kind": "upkeep",
            },
            source_key=f"memory-updated:{item.id}:{legacy_revision}",
        )
        await db.commit()

        state = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert state["revision"] == legacy_revision
        assert state["content"] == "已应用的整理"
        assert state["pending_review_revision"] == legacy_revision
        detail = await bot_memory_service.read_memory_revision(
            db,
            instance=instance,
            user=user,
            revision=legacy_revision,
        )
        assert detail["pending"] is True
        assert detail["previous_revision"] == legacy_revision
        assert detail["previous_content"] == "已应用的整理"

        with pytest.raises(BotError) as rejected:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=instance,
                user=user,
                revision=legacy_revision,
                request_id=f"legacy-reject-{uuid.uuid4().hex[:12]}",
                accepted=False,
            )
        assert rejected.value.code == "bot_revision_conflict"

        confirmed = await bot_memory_service.acknowledge_memory_review(
            db,
            instance=instance,
            user=user,
            revision=legacy_revision,
            request_id=f"legacy-confirm-{uuid.uuid4().hex[:12]}",
            accepted=True,
        )
        assert confirmed["accepted"] is True
        converged = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert converged["pending_review_revision"] == 0
        assert converged["content"] == "已应用的整理"
        assert converged["revision"] == legacy_revision


@pytest.mark.asyncio
async def test_look_around_deduplicates_findings_and_drops_empty_results(env):
    """四处看看相同发现 24 小时内只留一条只读发现；没有发现不创建结果。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        envelope = {
            "schema": "plane-agent-result.v1",
            "task": "research.topic_patrol",
            "run_id": "bot:test",
            "summary": "建议检查阶段材料",
            "findings": [{"title": "材料缺失", "evidence_refs": ["stage:1"], "confidence": 0.9}],
        }

        async def _look_item(label: str) -> BotItem:
            item = await bot_service.create_item(
                db,
                instance=instance,
                source="LOOK_AROUND",
                title=label,
                intent=None,
                requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
                request_id=f"look-{uuid.uuid4().hex[:12]}",
            )
            return item

        first = await _look_item("四处看看 1")
        await bot_service.complete_item(
            db,
            item=first,
            run=SimpleNamespace(status="completed", id="run-look-1"),
            envelope=envelope,
            summary="建议检查阶段材料",
        )
        await db.commit()
        assert first.status == "CLOSED"
        assert first.closed_reason == "completed"
        assert first.result["kind"] == "finding"
        assert "item.result" in await _events(db, str(first.id))
        # 长运行超过 24 小时才完成时，去重仍按完成时间生效。
        first.created_at = utc_now_naive() - timedelta(hours=25)
        await db.commit()

        duplicate = await _look_item("四处看看 2")
        await bot_service.complete_item(
            db,
            item=duplicate,
            run=SimpleNamespace(status="completed", id="run-look-2"),
            envelope={
                **envelope,
                "run_id": "bot:other",
                "findings": [{"title": "材料缺失", "evidence_refs": ["stage:1"], "confidence": 0.7}],
            },
            summary="建议检查阶段材料",
        )
        await db.commit()
        assert duplicate.status == "CLOSED"
        assert duplicate.closed_reason == "superseded"
        assert "item.result" not in await _events(db, str(duplicate.id))

        quiet = await _look_item("四处看看 3")
        await bot_service.complete_item(
            db,
            item=quiet,
            run=SimpleNamespace(status="completed", id="run-look-3"),
            envelope={**envelope, "findings": [], "summary": "没有风险"},
            summary="没有风险",
        )
        await db.commit()
        assert quiet.status == "CLOSED"
        assert quiet.closed_reason == "completed"
        assert "item.result" not in await _events(db, str(quiet.id))

        missing = await _look_item("四处看看 4")
        await bot_service.complete_item(
            db,
            item=missing,
            run=SimpleNamespace(status="completed", id="run-look-4"),
            envelope=None,
            summary="模型未返回结构化结果",
        )
        await db.commit()
        assert missing.status == "CLOSED"
        assert missing.closed_reason == "completed"
        assert "item.result" not in await _events(db, str(missing.id))

        invalid = await _look_item("四处看看 5")
        await bot_service.complete_item(
            db,
            item=invalid,
            run=SimpleNamespace(status="completed", id="run-look-5"),
            envelope={**envelope, "findings": "not-a-list"},
            summary="findings 结构异常",
        )
        await db.commit()
        assert invalid.status == "CLOSED"
        assert invalid.closed_reason == "completed"
        assert "item.result" not in await _events(db, str(invalid.id))


@pytest.mark.asyncio
async def test_legacy_suggestion_is_migrated_to_read_only_finding(env):
    """升级 SQL 把历史待接受建议收敛成只读发现，同时保留原结果和证据。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        legacy = await bot_service.create_item(
            db,
            instance=instance,
            source="LOOK_AROUND",
            status="SUGGESTED",
            title="历史建议",
            intent=None,
            requester={"kind": "bot", "uid": env.uid},
            request_id=f"legacy-finding-{uuid.uuid4().hex[:12]}",
        )
        legacy.result = {
            "envelope": {
                "summary": "原建议",
                "findings": [{"title": "材料缺失", "evidence_refs": ["stage:1"]}],
            }
        }
        await db.commit()
        legacy_id = str(legacy.id)

        await db.execute(text(BOT_FINDINGS_MIGRATION_SQL))
        await db.commit()

    async with env.factory() as db:
        migrated = await BotRepository(db).get_item(legacy_id)
        assert migrated is not None
        assert migrated.status == "CLOSED"
        assert migrated.closed_reason == "completed"
        assert migrated.result["kind"] == "finding"
        assert migrated.result["envelope"]["findings"][0]["title"] == "材料缺失"
        assert "item.closed" in await _events(db, legacy_id)


@pytest.mark.asyncio
async def test_concurrent_event_triggers_dedup_and_quota_skip(env, monkeypatch):
    """事件风暴并发投递只起一条；24 小时去重后继续触发受每日配额约束。"""
    async with env.factory() as db:
        user = await _user(db, env)
        workspace_id = str(uuid.uuid4())

        async def noop_subscriptions(*args, **kwargs):
            return None

        async def fake_bind(*args, **kwargs):
            return False

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": "grant-event",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        async def fake_admin(*args, **kwargs):
            return True

        async def fake_management(_db, *, user, workspace_id, instance_id=None):
            del user
            return _management_view(workspace_id, instance_id or "", can_manage=False)

        monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop_subscriptions)
        monkeypatch.setattr(bot_service, "bind_instance_now", fake_bind)
        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        monkeypatch.setattr(bot_service, "_is_live_workspace_admin", fake_admin)
        monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", fake_management)
        instance = await _create_instance(
            db,
            env,
            visibility="workspace",
            plane_workspace={
                "workspace_id": workspace_id,
                "workspace_slug": "event-storm",
                "ask_scope": "members",
            },
            concurrency_limit=4,
            daily_unattended_limit=20,
        )
        instance.status = "ACTIVE"
        await db.commit()
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"event-storm-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "work_item.status_changed", "filters": {}}],
            },
        )
        trigger = {
            "trigger_id": str(uuid.uuid4()),
            "plane_workspace_id": workspace_id,
            "event_key": "work_item.status_changed",
            "target": {"type": "issue", "id": str(uuid.uuid4())},
            "occurred_at": utc_now_naive().isoformat(),
            "payload": {"status": "Done"},
            "dedup_key": f"work_item.status_changed:issue:storm:{uuid.uuid4().hex}",
        }

        async def _deliver():
            async with env.factory() as db_session:
                return await bot_scheduler.process_bot_trigger(db_session, trigger=trigger)

        first_result, second_result = await asyncio.gather(_deliver(), _deliver())
        assert first_result["started"] + second_result["started"] == 1
        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], status=None, limit=50)
        event_items = [row for row in items if row.source == "EVENT"]
        assert len(event_items) == 1

        # 关闭首条事件事项后，另一条不同 dedup_key 的事件继续受每日配额约束。
        event_items[0].status = "CLOSED"
        event_items[0].closed_at = utc_now_naive()
        instance.daily_unattended_limit = 1
        await db.commit()
        db.expire_all()
        next_trigger = {**trigger, "trigger_id": str(uuid.uuid4()), "dedup_key": f"storm-next:{uuid.uuid4().hex}"}
        quota_result = await bot_scheduler.process_bot_trigger(db, trigger=next_trigger)
        assert quota_result["started"] == 0
        assert quota_result["skipped"] == 1
        all_items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], status=None, limit=50)
        assert len([row for row in all_items if row.source == "EVENT"]) == 1
        await db.refresh(automation)
        assert automation.last_status == "skipped"


@pytest.mark.asyncio
async def test_memory_maintenance_retries_after_busy_at_concurrency_limit(env):
    """实例并发为 1 且有运行在跑时，记忆维护仍按 10 分钟重试而不是跳过期。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(
            db,
            env,
            concurrency_limit=1,
            memory_enabled=True,
            memory_upkeep_enabled=True,
        )
        await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="占用实例并发",
            request_id=f"busy-dispatch-{uuid.uuid4().hex[:12]}",
        )
        automation = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        before = utc_now_naive()
        automation.next_run_at = before - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "skipped"
        assert automation.last_run_at is None
        assert automation.next_run_at is not None
        assert before + timedelta(minutes=9) <= automation.next_run_at <= before + timedelta(minutes=11)


@pytest.mark.asyncio
async def test_memory_upkeep_retries_when_user_concurrency_is_full(env, monkeypatch):
    """实例空闲但用户其他 Bot 占满 5 并发时，夜间整理仍按 10 分钟重试。"""
    other_member_uid = f"{env.uid}-other-member"

    async def fake_authorize(*args, **kwargs):
        return {
            "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {"changed_chains": []},
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        db.add(User(username=other_member_uid, uid=other_member_uid, password_hash="test", role="user"))
        await db.commit()
        try:
            busy = await _create_instance(db, env, concurrency_limit=10)
            busy_team = await _create_team_instance(db, env, member_uids=[env.uid], concurrency_limit=10)
            idle = await _create_team_instance(
                db,
                env,
                member_uids=[env.uid, other_member_uid],
                concurrency_limit=10,
                memory_enabled=True,
                memory_upkeep_enabled=True,
            )
            for index, target in enumerate([busy, busy, busy, busy_team, busy_team]):
                await bot_service.dispatch(
                    db,
                    user=user,
                    instance=target,
                    intent=f"占满用户并发 {index}",
                    request_id=f"user-full-{uuid.uuid4().hex[:12]}",
                )
            automation = next(
                row for row in await BotRepository(db).list_automations(str(idle.id)) if row.kind == "MEMORY_UPKEEP"
            )
            before = utc_now_naive()
            automation.next_run_at = before - timedelta(minutes=1)
            await db.commit()

            summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
            assert summary["skipped"] == 1
            await db.refresh(automation)
            assert automation.last_status == "skipped"
            assert automation.last_run_at is None
            assert automation.next_run_at is not None
            assert before + timedelta(minutes=9) <= automation.next_run_at <= before + timedelta(minutes=11)
        finally:
            await db.execute(delete(User).where(User.uid == other_member_uid))
            await db.commit()


@pytest.mark.asyncio
async def test_legacy_look_around_and_invalid_instance_never_start(env, monkeypatch):
    """存量四处看看在开关关闭或实例失效时，即使周期到期也不创建事项或运行。"""

    async def noop(*args, **kwargs):
        return None

    async def live_admin(*args, **kwargs):
        return True

    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service, "_is_live_workspace_admin", live_admin)
    async with env.factory() as db:
        instance = await _create_instance(
            db,
            env,
            visibility="workspace",
            plane_workspace={
                "workspace_id": str(uuid.uuid4()),
                "workspace_slug": "look-around",
                "ask_scope": "members",
            },
        )
        instance.status = "ACTIVE"
        instance.pending_binding_since = None
        automation = await _legacy_automation(db, instance, kind="LOOK_AROUND")
        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)
        assert summary["skipped"] == 1
        assert await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50) == []

        instance.status = "INVALID"
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)
        assert summary["due"] == 0
        assert await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50) == []


@pytest.mark.asyncio
async def test_plane_role_automation_requires_workspace(env):
    """没有 Plane 工作区的内置巡检角色不能新建或调度自动化。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        for kind, extra in (
            ("SCHEDULE", {"schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"}}),
            ("EVENT", {"events": [{"event_key": "research_chain.task_updated", "filters": {}}]}),
        ):
            with pytest.raises(BotError) as automation_refused:
                await bot_service.create_automation(
                    db,
                    user=user,
                    instance=instance,
                    payload={"request_id": f"unbound-{uuid.uuid4().hex[:12]}", "kind": kind, **extra},
                )
            assert automation_refused.value.code == "bot_plane_binding_required"

        reason = await bot_scheduler._skip_reason(
            db,
            instance=instance,
            automation=SimpleNamespace(kind="LOOK_AROUND"),
            now=utc_now_naive(),
        )
        assert reason == "plane_binding_required"


@pytest.mark.asyncio
async def test_plane_role_can_inherit_workspace_without_fixed_automations(env, monkeypatch):
    """模板启用可先继承唯一 Plane 工作区；不再补建固定种类自动化。"""
    workspace_id = str(uuid.uuid4())

    async def noop(*args, **kwargs):
        return None

    async def default_workspace(*args, **kwargs):
        return {
            "workspace_id": workspace_id,
            "workspace_slug": "public",
            "ask_scope": "members",
            "ask_user_ids": [],
        }

    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service, "resolve_default_plane_workspace", default_workspace)
    async with env.factory() as db:
        instance = await bot_service.create_instance(
            db,
            user=await _user(db, env),
            payload={
                "request_id": f"inherit-patrol-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "personal",
            },
            inherit_plane_workspace=True,
        )
        assert instance.plane_workspace_id == workspace_id
        assert await BotRepository(db).list_automations(str(instance.id)) == []


@pytest.mark.asyncio
async def test_inherited_plane_workspace_reuses_unbound_instance(env, monkeypatch):
    """自动继承工作区时复用同作用域的存量未接入实例，避免产生重复实例。"""
    workspace_id = str(uuid.uuid4())

    async def noop(*args, **kwargs):
        return None

    async def default_workspace(*args, **kwargs):
        return {
            "workspace_id": workspace_id,
            "workspace_slug": "public",
            "ask_scope": "members",
            "ask_user_ids": [],
        }

    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service, "resolve_default_plane_workspace", default_workspace)
    async with env.factory() as db:
        user = await _user(db, env)
        existing = await _create_instance(db, env)
        created = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"reuse-unbound-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "personal",
            },
            inherit_plane_workspace=True,
        )
        assert created.id == existing.id
        assert created.plane_workspace_id == workspace_id
        assert created.plane_workspace_key == workspace_id


@pytest.mark.asyncio
async def test_inherited_workspace_reuse_stays_pending_when_bind_fails(env, monkeypatch):
    """复用未接入实例时先进入 PENDING_BINDING，绑定失败不能伪装成 ACTIVE。"""
    workspace_id = str(uuid.uuid4())
    from yuxi.services import plane_bot_client

    async def default_workspace(*args, **kwargs):
        return {
            "workspace_id": workspace_id,
            "workspace_slug": "public",
            "ask_scope": "members",
            "ask_user_ids": [],
        }

    async def unavailable(*args, **kwargs):
        raise BotError("plane_unavailable", "Plane 不可达")

    monkeypatch.setattr(bot_service, "resolve_default_plane_workspace", default_workspace)
    monkeypatch.setattr(plane_bot_client, "bind_instance", unavailable)
    async with env.factory() as db:
        user = await _user(db, env)
        existing = await _create_instance(db, env)
        created = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"reuse-pending-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "personal",
            },
            inherit_plane_workspace=True,
        )
        assert created.id == existing.id
        assert created.plane_workspace_id == workspace_id
        assert created.status == "PENDING_BINDING"
        queued = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{created.id}"))
        assert queued is not None


@pytest.mark.asyncio
async def test_topic_patrol_missing_plane_scope_fails_before_model(env, monkeypatch):
    """已绑定运行缺少 changed_chains 时收敛为失败，不能把空回复当成无变化。"""

    async def noop(*args, **kwargs):
        return None

    async def fake_authorize(*args, **kwargs):
        return {
            "run_grant_id": "grant-missing-scope",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {},
        }

    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
    monkeypatch.setattr(bot_service, "require_askable", noop)
    async with env.factory() as db:
        user = await _user(db, env)
        workspace_id = str(uuid.uuid4())
        await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"bound-patrol-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": workspace_id,
                    "workspace_slug": "patrol",
                    "ask_scope": "members",
                },
            },
        )
        instance.status = "ACTIVE"
        await db.commit()
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="检查最近变化的科研链",
            request_id=f"missing-scope-{uuid.uuid4().hex[:12]}",
        )
        assert item.status == "CLOSED"
        assert item.closed_reason == "failed"
        assert item.start_error_code == "bot_plane_context_missing"
        assert await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id)) is None


@pytest.mark.asyncio
async def test_bot_execution_thread_is_not_a_regular_history_item(env):
    """Bot 执行线程不进入普通历史和搜索，也不被误判成旧会话归档。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="普通派发",
            request_id=f"history-{uuid.uuid4().hex[:12]}",
        )
        assert item.thread_id

        threads = await conversation_service.list_threads_view(
            agent_slug=None,
            db=db,
            current_uid=str(user.uid),
        )
        assert all((thread.get("metadata") or {}).get("source") != "bot" for thread in threads)

        conversation = await db.scalar(select(Conversation).where(Conversation.thread_id == item.thread_id))
        assert conversation is not None
        assert conversation_service.is_conversation_archived(conversation) is False


@pytest.mark.asyncio
async def test_unbound_plane_look_around_cannot_be_rerun(env):
    """未接入工作区的内置角色不能通过重跑绕开自动化绑定守卫。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        now = utc_now_naive()
        item = BotItem(
            id=str(uuid.uuid4()),
            instance_id=str(instance.id),
            status="CLOSED",
            source="LOOK_AROUND",
            title="四处看看",
            intent="四处看看",
            requester={"kind": "bot", "uid": str(instance.owner_uid)},
            creation_request_id=f"closed-{uuid.uuid4().hex[:12]}",
            closed_reason="completed",
            closed_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(item)
        await db.commit()

        with pytest.raises(BotError) as refused:
            await bot_service.rerun_item(
                db,
                user=user,
                item=item,
                request_id=f"rerun-{uuid.uuid4().hex[:12]}",
                intent="四处看看",
            )
        assert refused.value.code == "bot_plane_binding_required"
        assert len(await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=10)) == 1


@pytest.mark.asyncio
async def test_dispatch_rejects_another_users_reused_request_id(env, monkeypatch):
    """幂等键不能把其他成员的派发事项返回给当前用户。"""
    other_uid = f"bot-other-{uuid.uuid4().hex[:12]}"

    async def fake_authorize(*args, **kwargs):
        return {
            "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {"changed_chains": []},
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        db.add(User(username=other_uid, uid=other_uid, password_hash="test", role="user"))
        await db.commit()
        try:
            user = await _user(db, env)
            other = await db.scalar(select(User).where(User.uid == other_uid))
            instance = await _create_team_instance(db, env, member_uids=[env.uid, other_uid])
            request_id = f"shared-request-{uuid.uuid4().hex[:12]}"
            owner_item = await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="检查本周变化",
                request_id=request_id,
            )

            with pytest.raises(BotError) as conflict:
                await bot_service.dispatch(
                    db,
                    user=other,
                    instance=instance,
                    intent="检查本周变化",
                    request_id=request_id,
                )
            assert conflict.value.code == "bot_request_conflict"
            assert str(owner_item.requester["uid"]) == str(user.uid)
        finally:
            await db.execute(delete(User).where(User.uid == other_uid))
            await db.commit()


@pytest.mark.asyncio
async def test_accept_suggestion_rejects_read_only_finding(env):
    """发现没有领域操作，不能借旧接受入口再次启动模型。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=2)
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="LOOK_AROUND",
            status="SUGGESTED",
            title="补充巡检",
            intent="补充巡检",
            requester={"kind": "user", "uid": str(user.uid), "label": user.username},
            request_id=f"suggestion-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()

        with pytest.raises(BotError) as rejected:
            await bot_service.accept_suggestion(
                db,
                user=user,
                item=item,
                request_id=f"accept-{uuid.uuid4().hex[:12]}",
            )
        assert rejected.value.code == "bot_invalid_request"
        assert item.status == "SUGGESTED"
        assert item.run_id is None


@pytest.mark.asyncio
async def test_concurrent_close_requests_only_close_once(env, monkeypatch):
    """两个并发关闭请求只能有一个成功，另一个必须看到已关闭事实。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="待关闭事项",
            intent="待关闭事项",
            requester={"kind": "user", "uid": str(user.uid), "label": user.username},
            request_id=f"closable-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        item_id = str(item.id)

    async with env.factory() as lock_db:
        locked = await BotRepository(lock_db).get_item(item_id, lock=True)
        assert locked is not None
        original_close = bot_service.close_item_action
        arrived = 0
        both_ready = asyncio.Event()

        async def gated_close(*args, **kwargs):
            nonlocal arrived
            arrived += 1
            if arrived == 2:
                both_ready.set()
            await asyncio.wait_for(both_ready.wait(), 2)
            return await original_close(*args, **kwargs)

        monkeypatch.setattr(bot_service, "close_item_action", gated_close)

        async def close_once() -> BotItem:
            async with env.factory() as db:
                user = await _user(db, env)
                visible = await bot_service.get_item_for_user(db, user=user, item_id=item_id)
                return await bot_service.close_item_action(
                    db,
                    user=user,
                    item=visible,
                    request_id=f"close-{uuid.uuid4().hex[:12]}",
                    reason="cancelled",
                )

        tasks = [asyncio.create_task(close_once()) for _ in range(2)]
        await asyncio.wait_for(both_ready.wait(), 2)
        await lock_db.rollback()
        results = await asyncio.gather(*tasks, return_exceptions=True)

    assert sum(isinstance(result, BotItem) for result in results) == 1
    failures = [result for result in results if isinstance(result, BotError)]
    assert len(failures) == 1
    assert failures[0].code == "bot_item_already_closed"

    async with env.factory() as db:
        events = await BotRepository(db).list_item_events(item_id)
        assert sum(event.type == "item.closed" for event in events) == 1


@pytest.mark.asyncio
async def test_rerun_respects_instance_concurrency(env):
    """重跑不能绕过实例正在运行的并发上限。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=1)
        await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="占用唯一并发",
            request_id=f"busy-{uuid.uuid4().hex[:12]}",
        )
        closed = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            status="CLOSED",
            title="等待重跑",
            intent="等待重跑",
            requester={"kind": "user", "uid": str(user.uid), "label": user.username},
            request_id=f"closed-{uuid.uuid4().hex[:12]}",
        )
        closed.closed_reason = "completed"
        await db.commit()

        with pytest.raises(BotError) as rerun_busy:
            await bot_service.rerun_item(
                db,
                user=user,
                item=closed,
                request_id=f"rerun-{uuid.uuid4().hex[:12]}",
            )
        assert rerun_busy.value.code == "bot_run_busy"


@pytest.mark.asyncio
async def test_dispatch_queues_when_grant_in_flight_and_resumes_once(env, monkeypatch):
    """派发遇到并发授权超限时保留排队事项，worker 恢复后只启动一次。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        request_id = f"dispatch-{uuid.uuid4().hex[:12]}"
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="巡检本课题",
            request_id=request_id,
        )
        assert queued.status == "PLANNED"
        assert queued.run_id is None
        queued_id = str(queued.id)
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued.id}"))
        assert call is not None
        assert call.kind == "start_run"
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    async def grant_authorize(*args, **kwargs):
        return {
            "run_grant_id": "grant-queued",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {"changed_chains": []},
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", grant_authorize)
    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1

    async with env.factory() as db:
        resumed = await BotRepository(db).get_item(queued_id)
        assert resumed is not None
        assert resumed.status == "IN_PROGRESS"
        assert resumed.run_id is not None
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}")) is None
        runs = list((await db.execute(select(AgentRun).where(AgentRun.id == resumed.run_id))).scalars())
        assert len(runs) == 1


@pytest.mark.asyncio
async def test_internal_grant_conflict_stays_queued_without_user_failure(env, monkeypatch):
    """Plane 内部请求冲突只在后台重试，不把排队事项显示成权限失败。"""

    async def conflict_authorize(*args, **kwargs):
        raise BotError("bot_request_conflict", "Plane 授权请求与已有授权冲突")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", conflict_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="巡检本课题",
            request_id=f"conflict-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued.id}"))
        assert call is not None
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["failed"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "PLANNED"
        assert stored.closed_reason is None
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}"))
        assert call is not None
        assert call.last_error == "bot_request_conflict"
        assert call.attempts == 1


@pytest.mark.asyncio
async def test_internal_request_conflict_retries_are_bounded(env, monkeypatch):
    """失效的幂等冲突不能无限排队，耗尽恢复次数后以通用系统失败关闭。"""

    async def conflict_authorize(*args, **kwargs):
        raise BotError("bot_request_conflict", "Plane 授权请求与已有授权冲突")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", conflict_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="恢复失效授权请求",
            request_id=f"bounded-conflict-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued.id}"))
        assert call is not None
        call.attempts = OUTBOX_MAX_ATTEMPTS - 1
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["failed"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "CLOSED"
        assert stored.closed_reason == "failed"
        assert stored.start_error_code == "bot_run_start_failed"
        assert stored.summary == "系统多次恢复仍未完成运行启动，请重新发起"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}")) is None


@pytest.mark.asyncio
async def test_grant_capacity_conflict_does_not_exhaust_queue(env, monkeypatch):
    """并发授权容量不足可跨普通外呼重试上限继续等待，不关闭事项。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="等待授权容量",
            request_id=f"capacity-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued.id}"))
        assert call is not None
        call.attempts = OUTBOX_MAX_ATTEMPTS - 1
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["failed"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "PLANNED"
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}"))
        assert call is not None
        assert call.attempts == OUTBOX_MAX_ATTEMPTS
        assert call.next_attempt_at > utc_now_naive()


@pytest.mark.asyncio
async def test_queued_run_with_missing_definition_finishes_failed(env, monkeypatch):
    """恢复时 Bot 定义已不可用属于终态失败，不能留下永久排队事项。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="恢复时定义已删除",
            request_id=f"missing-definition-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued.id}"))
        assert call is not None
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    async def missing_definition(*args, **kwargs):
        raise BotError("bot_not_found", "Bot 定义已不存在")

    monkeypatch.setattr(bot_service, "resolve_bot", missing_definition)
    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "CLOSED"
        assert stored.closed_reason == "failed"
        assert stored.start_error_code == "bot_not_found"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}")) is None


@pytest.mark.asyncio
async def test_cancelling_queued_run_removes_start_retry(env, monkeypatch):
    """用户取消排队事项后，后台不能继续启动已经取消的运行。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="取消排队任务",
            request_id=f"cancel-queue-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        closed = await bot_service.close_item_action(
            db,
            user=user,
            item=queued,
            request_id=f"close-{uuid.uuid4().hex[:12]}",
            reason="cancelled",
        )
        assert closed.status == "CLOSED"
        assert closed.closed_reason == "cancelled"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}")) is None


@pytest.mark.asyncio
async def test_terminal_authorize_failure_still_closes_dispatch_item(env, monkeypatch):
    """终态授权失败仍把事项收敛为 failed 并留下关闭事件，不回滚。"""

    async def denied_authorize(*args, **kwargs):
        raise BotError("plane_authorize_denied", "Plane 拒绝了本次运行授权", details={"reason": "not_member"})

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", denied_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        request_id = f"dispatch-{uuid.uuid4().hex[:12]}"
        with pytest.raises(BotError) as failure:
            await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="巡检本课题",
                request_id=request_id,
            )
        assert failure.value.code == "plane_authorize_denied"

    async with env.factory() as db:
        item = await BotRepository(db).get_item_by_creation_request(request_id)
        assert item is not None
        assert item.status == "CLOSED"
        assert item.closed_reason == "failed"
        assert "授权失败" in (item.summary or "")
        assert "item.closed" in await _events(db, str(item.id))


@pytest.mark.asyncio
async def test_trigger_continues_after_retryable_grant_conflict(env, monkeypatch):
    """同一事件触发里首个实例排队后，其他实例仍能立即起跑并各自记账。"""
    async with env.factory() as db:
        user = await _user(db, env)
        workspace_id = str(uuid.uuid4())
        second_slug = f"bot-agent-{uuid.uuid4().hex[:8]}"

        async def noop_subscriptions(*args, **kwargs):
            return None

        async def fake_bind(*args, **kwargs):
            return False

        async def fake_admin(*args, **kwargs):
            return True

        async def fake_management(_db, *, user, workspace_id, instance_id=None):
            del user
            return _management_view(workspace_id, instance_id or "", can_manage=False)

        calls = {"count": 0}

        async def flaky_authorize(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")
            return {
                "run_grant_id": f"grant-{calls['count']}",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop_subscriptions)
        monkeypatch.setattr(bot_service, "bind_instance_now", fake_bind)
        monkeypatch.setattr(bot_service, "_is_live_workspace_admin", fake_admin)
        monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", fake_management)
        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", flaky_authorize)
        db.add(
            Agent(
                slug=second_slug,
                backend_id="ChatbotAgent",
                name="巡检 Bot 2",
                description="测试用 Bot",
                config_json={"context": {}, "bot": DECLARATION},
                share_config={
                    "version": 2,
                    "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid]},
                    "manage_scope": None,
                },
                is_default=False,
                is_subagent=False,
                created_by=env.uid,
                updated_by=env.uid,
            )
        )
        await db.commit()

        instance_ids: list[str] = []
        for bot_slug in (env.slug, second_slug):
            instance = await _create_instance(
                db,
                env,
                bot_slug=bot_slug,
                visibility="workspace",
                plane_workspace={
                    "workspace_id": workspace_id,
                    "workspace_slug": "grant-retry",
                    "ask_scope": "members",
                },
                concurrency_limit=2,
                daily_unattended_limit=20,
            )
            instance.status = "ACTIVE"
            await db.commit()
            await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"trigger-auto-{uuid.uuid4().hex[:12]}",
                    "kind": "EVENT",
                    "events": [{"event_key": "work_item.status_changed", "filters": {}}],
                },
            )
            instance_ids.append(str(instance.id))
        await db.commit()

        trigger = {
            "trigger_id": str(uuid.uuid4()),
            "plane_workspace_id": workspace_id,
            "event_key": "work_item.status_changed",
            "target": {"type": "issue", "id": str(uuid.uuid4())},
            "occurred_at": utc_now_naive().isoformat(),
            "payload": {"status": "Done"},
            "dedup_key": f"work_item.status_changed:issue:grant-retry:{uuid.uuid4().hex}",
        }
        result = await bot_scheduler.process_bot_trigger(db, trigger=trigger)
        assert result["matched"] == 2
        assert result["started"] == 2
        assert result["skipped"] == 0

    async with env.factory() as db:
        outcomes = []
        for instance_id in instance_ids:
            items = await BotRepository(db).list_items(instance_ids=[instance_id], limit=50)
            automation = (await BotRepository(db).list_automations(instance_id))[0]
            outcomes.append((len(items), automation.last_status))
        assert sorted(outcomes) == [(1, "queued"), (1, "started")]


@pytest.mark.asyncio
async def test_trigger_skips_vanished_automations_without_aborting_batch(env, monkeypatch):
    """当前迭代与未处理匹配的自动化行都被并发删除时，整批触发只跳过、不中断。"""
    async with env.factory() as db:
        user = await _user(db, env)
        workspace_id = str(uuid.uuid4())
        second_slug = f"bot-agent-{uuid.uuid4().hex[:8]}"

        async def noop_subscriptions(*args, **kwargs):
            return None

        async def fake_bind(*args, **kwargs):
            return False

        async def fake_admin(*args, **kwargs):
            return True

        async def fake_management(_db, *, user, workspace_id, instance_id=None):
            del user
            return _management_view(workspace_id, instance_id or "", can_manage=False)

        calls = {"count": 0}
        automation_ids: list[str] = []

        async def vanishing_authorize(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                # 模拟并发删除：当前与尚未处理的自动化行都已消失。
                async with env.factory() as other:
                    await other.execute(delete(BotAutomation).where(BotAutomation.id.in_(automation_ids)))
                    await other.commit()
                raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")
            return {
                "run_grant_id": f"grant-{calls['count']}",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop_subscriptions)
        monkeypatch.setattr(bot_service, "bind_instance_now", fake_bind)
        monkeypatch.setattr(bot_service, "_is_live_workspace_admin", fake_admin)
        monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", fake_management)
        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", vanishing_authorize)
        db.add(
            Agent(
                slug=second_slug,
                backend_id="ChatbotAgent",
                name="巡检 Bot 2",
                description="测试用 Bot",
                config_json={"context": {}, "bot": DECLARATION},
                share_config={
                    "version": 2,
                    "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid]},
                    "manage_scope": None,
                },
                is_default=False,
                is_subagent=False,
                created_by=env.uid,
                updated_by=env.uid,
            )
        )
        await db.commit()

        instance_ids: list[str] = []
        for bot_slug in (env.slug, second_slug):
            instance = await _create_instance(
                db,
                env,
                bot_slug=bot_slug,
                visibility="workspace",
                plane_workspace={
                    "workspace_id": workspace_id,
                    "workspace_slug": "grant-retry",
                    "ask_scope": "members",
                },
                concurrency_limit=2,
                daily_unattended_limit=20,
            )
            instance.status = "ACTIVE"
            await db.commit()
            automation = await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"vanish-auto-{uuid.uuid4().hex[:12]}",
                    "kind": "EVENT",
                    "events": [{"event_key": "work_item.status_changed", "filters": {}}],
                },
            )
            automation_ids.append(str(automation.id))
            instance_ids.append(str(instance.id))
        await db.commit()

        trigger = {
            "trigger_id": str(uuid.uuid4()),
            "plane_workspace_id": workspace_id,
            "event_key": "work_item.status_changed",
            "target": {"type": "issue", "id": str(uuid.uuid4())},
            "occurred_at": utc_now_naive().isoformat(),
            "payload": {"status": "Done"},
            "dedup_key": f"work_item.status_changed:issue:vanish:{uuid.uuid4().hex}",
        }
        result = await bot_scheduler.process_bot_trigger(db, trigger=trigger)

    assert result["matched"] == 2
    assert result["started"] == 0
    assert result["skipped"] == 2
    async with env.factory() as db:
        for instance_id in instance_ids:
            assert await BotRepository(db).list_items(instance_ids=[instance_id], limit=50) == []


@pytest.mark.asyncio
async def test_queued_run_permission_denial_finishes_without_retry(env, monkeypatch):
    """排队后的永久权限拒绝关闭原事项，不继续占用 outbox 重试。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=2)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="巡检本课题",
            request_id=f"dispatch-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued.id}"))
        assert call is not None
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    async def denied_authorize(*args, **kwargs):
        raise BotError("plane_authorize_denied", "Plane 拒绝了本次运行授权", details={"reason": "not_member"})

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", denied_authorize)
    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1

    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "CLOSED"
        assert stored.closed_reason == "failed"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}")) is None


@pytest.mark.asyncio
async def test_due_automation_queues_when_grant_in_flight(env, monkeypatch):
    """到期领取遇到并发授权超限时保留排队事项和持久启动重试。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=2, daily_unattended_limit=20)
        _attach_test_workspace(instance)
        instance.status = "ACTIVE"
        await db.commit()
        instance_id = str(instance.id)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"due-auto-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
            },
        )
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        automation_id = str(automation.id)

        summary = await bot_scheduler.claim_and_run_due_automations(limit=5)

    assert summary["started"] == 1
    assert summary["failed"] == 0
    async with env.factory() as db:
        items = await BotRepository(db).list_items(instance_ids=[instance_id], limit=50)
        assert len(items) == 1
        assert items[0].status == "PLANNED"
        stored = await BotRepository(db).get_automation(automation_id)
        assert stored is not None
        assert stored.last_status == "queued"
        assert stored.last_item_id == str(items[0].id)


@pytest.mark.asyncio
async def test_rerun_queues_when_grant_in_flight(env, monkeypatch):
    """重跑遇到并发授权超限时保留新排队事项，原已关闭事项保持不变。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=2)
        _attach_test_workspace(instance)
        await db.commit()
        instance_id = str(instance.id)
        closed = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            status="CLOSED",
            title="等待重跑",
            intent="等待重跑",
            requester={"kind": "user", "uid": str(user.uid), "label": user.username},
            request_id=f"closed-{uuid.uuid4().hex[:12]}",
        )
        closed.closed_reason = "completed"
        await db.commit()
        closed_id = str(closed.id)
        rerun_request_id = f"rerun-{uuid.uuid4().hex[:12]}"

        queued = await bot_service.rerun_item(
            db,
            user=user,
            item=closed,
            request_id=rerun_request_id,
        )
        assert queued.status == "PLANNED"
        assert queued.run_id is None
        await db.commit()

    async with env.factory() as db:
        retried = await BotRepository(db).get_item_by_creation_request(rerun_request_id)
        assert retried is not None
        assert retried.status == "PLANNED"
        stored = await BotRepository(db).get_item(closed_id)
        assert stored is not None
        assert stored.status == "CLOSED"
        assert stored.closed_reason == "completed"
        assert instance_id


@pytest.mark.asyncio
async def test_plane_enable_requires_account_link_before_creating_instance(env):
    """Plane 工作区启用前必须已有账号映射，不能先留下一个注定失败的空实例。"""
    workspace_id = str(uuid.uuid4())
    async with env.factory() as db:
        user = await _user(db, env)
        with pytest.raises(BotError) as failure:
            await bot_service.create_instance(
                db,
                user=user,
                payload={
                    "request_id": f"unlinked-{uuid.uuid4().hex[:12]}",
                    "bot_slug": env.slug,
                    "visibility": "workspace",
                    "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
                },
            )
        assert failure.value.code == "plane_account_not_linked"
        rows = list((await db.execute(select(BotInstance).where(BotInstance.owner_uid == env.uid))).scalars())
        assert rows == []


@pytest.mark.asyncio
async def test_platform_admin_cannot_see_or_manage_other_personal_instances(env):
    """平台管理员身份不能越过个人实例只对 owner 可见的产品边界。"""
    async with env.factory() as db:
        await _user(db, env)
        personal = await _create_instance(db, env)
        invalid = await _create_instance(db, env)
        invalid.status = "INVALID"
        invalid.invalid_reason = "binding_revoked"
        team = await _create_team_instance(db, env, member_uids=[env.uid])
        admin = User(
            username=f"{env.uid}-platform-admin",
            uid=f"{env.uid}-platform-admin",
            password_hash="test",
            role="admin",
        )
        db.add(admin)
        await db.commit()
        try:
            visible, _cursor = await bot_service.list_visible_instances(db, user=admin)
            visible_ids = {item["instance_id"] for item in visible}
            assert str(personal.id) not in visible_ids
            assert str(invalid.id) not in visible_ids
            assert str(team.id) not in visible_ids
            with pytest.raises(BotError) as failure:
                await bot_service.get_instance(db, user=admin, instance_id=str(personal.id), for_manage=True)
            assert failure.value.code == "bot_forbidden"
            with pytest.raises(BotError) as archive_failure:
                await bot_service.archive_instance(
                    db,
                    user=admin,
                    instance=personal,
                    payload={"request_id": "archive-admin", "revision": personal.revision},
                )
            assert archive_failure.value.code == "bot_forbidden"
        finally:
            await db.execute(delete(User).where(User.uid == admin.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_archive_hides_instance_and_reactivate_reuses_history(env):
    """移除只归档实例；默认列表隐藏，重新启用复用原实例而不是制造副本。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        closed = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            status="CLOSED",
            title="移除前关闭",
            intent="移除前关闭",
            requester={"kind": "user", "uid": str(user.uid)},
            request_id=f"archive-closed-{uuid.uuid4().hex[:12]}",
        )
        closed.closed_reason = "completed"
        suggestion = await bot_service.create_item(
            db,
            instance=instance,
            source="LOOK_AROUND",
            status="SUGGESTED",
            title="移除前建议",
            intent="移除前建议",
            requester={"kind": "bot", "uid": str(user.uid)},
            request_id=f"archive-suggestion-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        original_revision = instance.revision
        archived = await bot_service.archive_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"archive-{uuid.uuid4().hex[:12]}",
                "revision": original_revision,
            },
        )
        assert archived.archived_at is not None
        assert archived.status == "PAUSED"
        archived_revision = archived.revision
        with pytest.raises(BotError) as rerun_blocked:
            await bot_service.rerun_item(
                db,
                user=user,
                item=closed,
                request_id=f"rerun-archived-{uuid.uuid4().hex[:12]}",
            )
        assert rerun_blocked.value.code == "bot_instance_archived"
        with pytest.raises(BotError) as accept_blocked:
            await bot_service.accept_suggestion(
                db,
                user=user,
                item=suggestion,
                request_id=f"accept-archived-{uuid.uuid4().hex[:12]}",
            )
        assert accept_blocked.value.code == "bot_instance_archived"

        replay = await bot_service.archive_instance(
            db,
            user=user,
            instance=archived,
            payload={
                "request_id": archived.last_request_id,
                "revision": original_revision,
            },
        )
        assert replay.revision == archived_revision

        default_rows, _cursor = await bot_service.list_visible_instances(db, user=user)
        archived_rows, _cursor = await bot_service.list_visible_instances(
            db,
            user=user,
            archived="only",
        )
        assert str(instance.id) not in {item["instance_id"] for item in default_rows}
        assert str(instance.id) in {item["instance_id"] for item in archived_rows}

        restored = await bot_service.reactivate_instance(
            db,
            user=user,
            instance=archived,
            payload={
                "request_id": f"reactivate-{uuid.uuid4().hex[:12]}",
                "revision": archived.revision,
            },
        )
        assert str(restored.id) == str(instance.id)
        assert restored.archived_at is None
        assert restored.status == "ACTIVE"

        repeated = await _create_instance(db, env)
        assert str(repeated.id) == str(instance.id)
        rows = list(
            (
                await db.execute(
                    select(BotInstance).where(
                        BotInstance.owner_uid == env.uid,
                        BotInstance.bot_slug == env.slug,
                        BotInstance.archived_at.is_(None),
                    )
                )
            ).scalars()
        )
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_archived_instance_is_read_only_and_cannot_restart(env):
    """归档实例保留可读历史，但定义、记忆、自动化与运行入口都不能继续写入或复活。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_enabled=True)
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="已生效记忆",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        upkeep_item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            status="CLOSED",
            title="已完成的记忆整理",
            intent="整理记忆",
            requester={"kind": "bot", "uid": str(user.uid)},
            request_id=f"upkeep-{uuid.uuid4().hex[:12]}",
        )
        await bot_memory_service.apply_upkeep_output(db, item=upkeep_item, text="待审记忆")
        definition = await bot_service.get_bot_definition(db, user=user, instance=instance)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"automation-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 3},
                "enabled": False,
            },
        )
        archive_revision = instance.revision
        archived = await bot_service.archive_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"archive-readonly-{uuid.uuid4().hex[:12]}",
                "revision": archive_revision,
            },
        )

        with pytest.raises(BotError) as stale_archive:
            await bot_service.archive_instance(
                db,
                user=user,
                instance=archived,
                payload={
                    "request_id": f"archive-stale-{uuid.uuid4().hex[:12]}",
                    "revision": archive_revision,
                },
            )
        assert stale_archive.value.code == "bot_revision_conflict"

        archived_definition = await bot_service.get_bot_definition(db, user=user, instance=archived)
        assert archived_definition["editable"] is False

        with pytest.raises(BotError) as definition_failure:
            await bot_service.update_bot_definition(
                db,
                user=user,
                instance=archived,
                payload={
                    "request_id": f"definition-{uuid.uuid4().hex[:12]}",
                    "revision": archived.revision,
                    "bot": {**definition["editable_bot"], "purpose": "不应写入"},
                },
            )
        assert definition_failure.value.code == "bot_instance_archived"

        with pytest.raises(BotError) as memory_write_failure:
            await bot_memory_service.write_memory(
                db,
                instance=archived,
                user=user,
                content="不应写入",
                request_id=f"memory-write-{uuid.uuid4().hex[:12]}",
            )
        assert memory_write_failure.value.code == "bot_instance_archived"

        with pytest.raises(BotError) as memory_restore_failure:
            await bot_memory_service.restore_memory(
                db,
                instance=archived,
                user=user,
                revision=1,
                request_id=f"memory-restore-{uuid.uuid4().hex[:12]}",
            )
        assert memory_restore_failure.value.code == "bot_instance_archived"

        with pytest.raises(BotError) as memory_review_failure:
            await bot_memory_service.acknowledge_memory_review(
                db,
                instance=archived,
                user=user,
                revision=2,
                request_id=f"memory-review-{uuid.uuid4().hex[:12]}",
                accepted=True,
            )
        assert memory_review_failure.value.code == "bot_instance_archived"

        revisions = await BotRepository(db).list_memory_revisions(str(instance.id))
        revision_count = len(revisions)
        skipped_item = await bot_service.create_item(
            db,
            instance=archived,
            source="MEMORY_UPKEEP",
            status="CLOSED",
            title="归档后完成的整理",
            intent="不应写入",
            requester={"kind": "bot", "uid": str(user.uid)},
            request_id=f"upkeep-skip-{uuid.uuid4().hex[:12]}",
        )
        await bot_memory_service.apply_upkeep_output(db, item=skipped_item, text="不应写入")
        revisions = await BotRepository(db).list_memory_revisions(str(instance.id))
        assert len(revisions) == revision_count

        with pytest.raises(BotError) as automation_update_failure:
            await bot_service.update_automation(
                db,
                user=user,
                instance=archived,
                automation=automation,
                payload={
                    "request_id": f"automation-update-{uuid.uuid4().hex[:12]}",
                    "revision": automation.revision,
                    "enabled": False,
                },
            )
        assert automation_update_failure.value.code == "bot_instance_archived"

        with pytest.raises(BotError) as automation_delete_failure:
            await bot_service.delete_automation(
                db,
                user=user,
                instance=archived,
                automation=automation,
            )
        assert automation_delete_failure.value.code == "bot_instance_archived"

        with pytest.raises(BotError) as unattended_failure:
            await bot_service.start_unattended_run(
                db,
                instance=archived,
                automation=automation,
                request_id=f"unattended-{uuid.uuid4().hex[:12]}",
            )
        assert unattended_failure.value.code == "bot_instance_archived"

        with pytest.raises(BotError) as dispatch_failure:
            await bot_service.dispatch(
                db,
                user=user,
                instance=archived,
                intent="不应派发",
                request_id=f"dispatch-{uuid.uuid4().hex[:12]}",
            )
        assert dispatch_failure.value.code == "bot_instance_archived"

        readable = await bot_memory_service.read_memory(db, instance=archived, user=user)
        assert readable["revision"] == 1


@pytest.mark.asyncio
async def test_archive_revoke_failure_keeps_archived_state_and_retries(env, monkeypatch):
    """归档后撤绑失败仍保持已移除，后续重试真实发送 REVOKED，不再翻成失效。"""
    from yuxi.services import plane_bot_client

    async def activate_now(_db, *, instance):
        instance.status = "ACTIVE"
        return True

    monkeypatch.setattr(bot_service, "bind_instance_now", activate_now)
    workspace_id = str(uuid.uuid4())
    captured: list[dict] = []

    async def unavailable(*args, **kwargs):
        raise BotError("plane_unavailable", "Plane 不可达")

    monkeypatch.setattr(plane_bot_client, "bind_instance", unavailable)
    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"archive-bound-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "personal",
                "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
            },
        )
        archived = await bot_service.archive_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"archive-bound-now-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
            },
        )
        assert archived.archived_at is not None
        assert archived.status == "PAUSED"
        assert archived.invalid_reason == ""
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"revoke:{instance.id}:{workspace_id}"))
        assert call is not None

        async def capture(_db, *, user, workspace_id, payload):
            del user, workspace_id
            captured.append(payload)

        monkeypatch.setattr(plane_bot_client, "bind_instance", capture)
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()
        await bot_scheduler.process_outbox_calls(limit=5)

        await db.refresh(archived)
        assert archived.status == "PAUSED"
        assert archived.archived_at is not None
        assert captured[-1]["status"] == "REVOKED"


@pytest.mark.asyncio
async def test_reactivate_requires_plane_link_without_losing_archive(env, monkeypatch):
    """账号映射失效时重新启用会明确失败，原归档状态保持不变。"""

    async def activate_now(_db, *, instance):
        instance.status = "ACTIVE"
        return True

    monkeypatch.setattr(bot_service, "bind_instance_now", activate_now)
    workspace_id = str(uuid.uuid4())
    async with env.factory() as db:
        user = await _user(db, env)
        link = await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"reactivate-linked-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "personal",
                "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
            },
        )
        archived = await bot_service.archive_instance(
            db,
            user=user,
            instance=instance,
            payload={"request_id": f"archive-{uuid.uuid4().hex[:12]}", "revision": instance.revision},
        )
        await db.delete(link)
        await db.commit()

        with pytest.raises(BotError) as failure:
            await bot_service.reactivate_instance(
                db,
                user=user,
                instance=archived,
                payload={"request_id": f"reactivate-{uuid.uuid4().hex[:12]}", "revision": archived.revision},
            )
        assert failure.value.code == "plane_account_not_linked"
        await db.refresh(archived)
        assert archived.archived_at is not None
        assert archived.status == "PAUSED"

        with pytest.raises(BotError) as create_failure:
            await bot_service.create_instance(
                db,
                user=user,
                payload={
                    "request_id": f"create-archived-{uuid.uuid4().hex[:12]}",
                    "bot_slug": env.slug,
                    "visibility": "personal",
                },
            )
        assert create_failure.value.code == "plane_account_not_linked"
        await db.refresh(archived)
        assert archived.archived_at is not None
        assert archived.status == "PAUSED"


@pytest.mark.asyncio
async def test_workspace_publish_unpublish_uses_two_phase_commands(env, monkeypatch):
    """工作区上架与下架按 Plane 绑定阶段推进，实例历史复用。"""
    workspace_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}
    commands: list[tuple[str, int]] = []

    async def fake_management(_db, *, user, workspace_id):
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": str(env.user_id), "display_name": "Owner"}],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        action = str(payload["action"])
        expected = int(payload["expected_revision"])
        commands.append((action, expected))
        binding = binding_state["binding"]
        if action == "publish":
            if expected != 0:
                raise BotError("bot_binding_revision_conflict", "stale")
            binding_state["binding"] = {
                "instance_id": str(payload["instance_id"]),
                "status": "PENDING",
                "revision": 1,
                "ask_scope": payload.get("ask_scope", "members"),
                "ask_user_ids": list(payload.get("ask_user_ids") or []),
            }
        elif action == "activate":
            assert binding["status"] == "PENDING" and expected == 1
            binding["status"] = "ACTIVE"
            binding["revision"] = 2
        elif action == "unpublish_begin":
            assert binding["status"] == "ACTIVE" and expected == 2
            binding["status"] = "REVOKING"
            binding["revision"] = 3
        elif action == "unpublish_finish":
            assert binding["status"] == "REVOKING" and expected == 3
            binding["status"] = "REVOKED"
            binding["revision"] = 4
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def no_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", no_sync)

    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        request_id = f"publish-{uuid.uuid4().hex[:16]}"
        try:
            published = await bot_workspace_service.publish_workspace_bot(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "request_id": request_id,
                    "expected_revision": 0,
                    "bot_slug": env.slug,
                    "ask_scope": "members",
                    "ask_user_ids": [],
                },
            )
            assert published["effective_status"] == "active"
            assert published["instance"]["status"] == "ACTIVE"
            assert commands == [("publish", 0), ("activate", 1)]
            operation = await BotRepository(db).get_workspace_operation(request_id)
            assert operation.phase == "completed"
            instance_id = str(published["instance"]["instance_id"])

            unpublished = await bot_workspace_service.unpublish_workspace_bot(
                db,
                user=user,
                instance_id=instance_id,
                payload={
                    "request_id": f"unpublish-{uuid.uuid4().hex[:16]}",
                    "expected_revision": 2,
                },
            )
            assert unpublished["effective_status"] == "revoked"
            assert unpublished["instance"]["status"] == "PAUSED"
            assert commands[-2:] == [("unpublish_begin", 2), ("unpublish_finish", 3)]
            replay = await bot_workspace_service.publish_workspace_bot(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "request_id": request_id,
                    "expected_revision": 0,
                    "bot_slug": env.slug,
                    "ask_scope": "members",
                    "ask_user_ids": [],
                },
            )
            assert replay["instance"]["instance_id"] == instance_id
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.commit()


@pytest.mark.asyncio
async def test_workspace_publish_resume_uses_original_request_without_template_fields(env, monkeypatch):
    """模板中断后从设置页继续时，仍能复用原编号而不受已发现实例和展示字段影响。"""
    workspace_id = str(uuid.uuid4())
    plane_member_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}
    calls: list[tuple[str, str]] = []
    fail_first = True

    async def fake_management(_db, *, user, workspace_id):
        del user
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": plane_member_id, "display_name": "Owner"}],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        nonlocal fail_first
        del user, workspace_id
        action = str(payload["action"])
        calls.append((action, str(payload["request_id"])))
        if action == "publish" and fail_first:
            fail_first = False
            raise BotError("plane_unavailable", "响应丢失")
        binding = binding_state["binding"]
        if action == "publish":
            binding_state["binding"] = {
                "instance_id": str(payload["instance_id"]),
                "status": "PENDING",
                "revision": 1,
                "ask_scope": payload["ask_scope"],
                "ask_user_ids": list(payload.get("ask_user_ids") or []),
            }
        elif action == "activate":
            assert binding["status"] == "PENDING"
            binding["status"] = "ACTIVE"
            binding["revision"] = 2
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def no_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", no_sync)

    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        request_id = f"publish-resume-{uuid.uuid4().hex[:12]}"
        try:
            with pytest.raises(BotError) as failure:
                await bot_workspace_service.publish_workspace_bot(
                    db,
                    user=user,
                    workspace_id=workspace_id,
                    payload={
                        "request_id": request_id,
                        "expected_revision": 0,
                        "bot_slug": env.slug,
                        "visibility": "workspace",
                        "ask_scope": "users",
                        "ask_user_ids": [plane_member_id],
                        "memory_enabled": True,
                    },
                )
            assert failure.value.code == "plane_unavailable"
            operation = await BotRepository(db).get_workspace_operation(request_id)
            assert operation is not None and operation.instance_id
            with pytest.raises(BotError) as in_progress:
                await bot_workspace_service.publish_workspace_bot(
                    db,
                    user=user,
                    workspace_id=workspace_id,
                    payload={
                        "request_id": f"publish-new-{uuid.uuid4().hex[:12]}",
                        "expected_revision": 0,
                        "instance_id": operation.instance_id,
                        "bot_slug": env.slug,
                        "visibility": "workspace",
                        "ask_scope": "users",
                        "ask_user_ids": [plane_member_id],
                    },
                )
            assert in_progress.value.code == "bot_workspace_operation_in_progress"

            resumed = await bot_workspace_service.publish_workspace_bot(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "request_id": request_id,
                    "expected_revision": 0,
                    "instance_id": operation.instance_id,
                    "bot_slug": env.slug,
                    "visibility": "workspace",
                    "ask_scope": "users",
                    "ask_user_ids": [plane_member_id],
                },
            )
            assert resumed["effective_status"] == "active"
            assert resumed["instance"]["status"] == "ACTIVE"
            assert calls[-2:] == [("publish", request_id), ("activate", request_id)]
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.commit()


@pytest.mark.asyncio
async def test_workspace_unpublish_incomplete_operation_can_be_finished_by_another_admin(env, monkeypatch):
    """原管理员离开后，另一位实时管理员仍可沿用操作编号完成下架。"""
    workspace_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}
    fail_begin_once = True

    async def fake_management(_db, *, user, workspace_id):
        if user.uid == "not-an-admin":
            raise BotError("bot_forbidden", "只有实时工作区管理员可以管理", status_code=403)
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": str(env.user_id), "display_name": "Owner"}],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        nonlocal fail_begin_once
        del user, workspace_id
        action = str(payload["action"])
        binding = binding_state["binding"]
        if action == "publish":
            binding_state["binding"] = {
                "instance_id": str(payload["instance_id"]),
                "status": "PENDING",
                "revision": 1,
                "ask_scope": payload["ask_scope"],
                "ask_user_ids": list(payload.get("ask_user_ids") or []),
            }
        elif action == "activate":
            assert binding["status"] == "PENDING"
            binding["status"] = "ACTIVE"
            binding["revision"] = 2
        elif action == "unpublish_begin":
            if binding["status"] != "REVOKING":
                binding["status"] = "REVOKING"
                binding["revision"] = 3
            if fail_begin_once:
                fail_begin_once = False
                raise BotError("plane_unavailable", "响应丢失")
        elif action == "unpublish_finish":
            assert binding["status"] == "REVOKING"
            binding["status"] = "REVOKED"
            binding["revision"] = 4
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def no_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", no_sync)

    async with env.factory() as db:
        first_admin = await _user(db, env)
        await _link_plane_workspace(db, first_admin, workspace_id)
        second_uid = f"bot-admin-{uuid.uuid4().hex[:12]}"
        second_admin = User(username=second_uid, uid=second_uid, password_hash="test", role="admin")
        db.add(second_admin)
        await db.commit()
        publish_request = f"publish-owner-{uuid.uuid4().hex[:12]}"
        unpublish_request = f"unpublish-owner-{uuid.uuid4().hex[:12]}"
        try:
            published = await bot_workspace_service.publish_workspace_bot(
                db,
                user=first_admin,
                workspace_id=workspace_id,
                payload={
                    "request_id": publish_request,
                    "expected_revision": 0,
                    "bot_slug": env.slug,
                    "ask_scope": "members",
                    "ask_user_ids": [],
                },
            )
            instance_id = str(published["instance"]["instance_id"])
            with pytest.raises(BotError) as failure:
                await bot_workspace_service.unpublish_workspace_bot(
                    db,
                    user=first_admin,
                    instance_id=instance_id,
                    payload={"request_id": unpublish_request, "expected_revision": 2},
                )
            assert failure.value.details.get("blocking") is True

            finished = await bot_workspace_service.unpublish_workspace_bot(
                db,
                user=second_admin,
                instance_id=instance_id,
                payload={"request_id": unpublish_request, "expected_revision": 2},
            )
            assert finished["effective_status"] == "revoked"
            assert finished["instance"]["status"] == "PAUSED"
            assert binding_state["binding"]["revision"] == 4
            denied = SimpleNamespace(uid="not-an-admin")
            with pytest.raises(BotError) as denied_replay:
                await bot_workspace_service.unpublish_workspace_bot(
                    db,
                    user=denied,
                    instance_id=instance_id,
                    payload={"request_id": unpublish_request, "expected_revision": 2},
                )
            assert denied_replay.value.code == "bot_forbidden"
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.execute(delete(User).where(User.id == second_admin.id))
            await db.commit()


@pytest.mark.asyncio
async def test_workspace_management_read_only_view_never_exposes_actions_or_members(env, monkeypatch):
    """失去管理员身份的所有者只能读取自己的绑定，不能得到成员或写操作。"""
    workspace_id = str(uuid.uuid4())
    instance_id = str(uuid.uuid4())

    async def fake_management(_db, *, user, workspace_id, instance_id):
        del user, workspace_id
        assert instance_id
        return {
            "workspace": {
                "workspace_id": instance_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": False,
            "members": [],
            "bindings": [
                {
                    "instance_id": instance_id,
                    "bot_slug": env.slug,
                    "visibility": "workspace",
                    "status": "REVOKED",
                    "revision": 4,
                    "ask_scope": "users",
                    "ask_user_ids": [str(uuid.uuid4())],
                    "allowed_actions": [],
                }
            ],
        }

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    async with env.factory() as db:
        view = await bot_workspace_service.get_workspace_management(
            db,
            user=await _user(db, env),
            workspace_id=workspace_id,
            instance_id=instance_id,
        )
    assert view["can_manage"] is False
    assert view["members"] == []
    assert view["bots"][0]["allowed_actions"] == []


@pytest.mark.asyncio
async def test_workspace_scope_resume_exposes_original_request_before_plane_apply(env, monkeypatch):
    """范围请求尚未到 Plane 就中断时，管理视图仍能恢复原范围并安全续传。"""
    workspace_id = str(uuid.uuid4())
    member_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}
    fail_scope_once = True

    async def fake_management(_db, *, user, workspace_id, instance_id=None):
        del user, instance_id
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": member_id, "display_name": "Member"}],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        nonlocal fail_scope_once
        del user, workspace_id
        action = str(payload["action"])
        binding = binding_state["binding"]
        if action == "publish":
            binding_state["binding"] = {
                "instance_id": str(payload["instance_id"]),
                "status": "PENDING",
                "revision": 1,
                "ask_scope": payload["ask_scope"],
                "ask_user_ids": list(payload.get("ask_user_ids") or []),
            }
        elif action == "activate":
            binding["status"] = "ACTIVE"
            binding["revision"] = 2
        elif action == "set_scope":
            if fail_scope_once:
                fail_scope_once = False
                raise BotError("plane_unavailable", "响应丢失")
            binding["ask_scope"] = payload["ask_scope"]
            binding["ask_user_ids"] = list(payload.get("ask_user_ids") or [])
            binding["revision"] = 3
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def no_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", no_sync)

    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        publish_request = f"scope-publish-{uuid.uuid4().hex[:12]}"
        scope_request = f"scope-change-{uuid.uuid4().hex[:12]}"
        try:
            published = await bot_workspace_service.publish_workspace_bot(
                db,
                user=user,
                workspace_id=workspace_id,
                payload={
                    "request_id": publish_request,
                    "expected_revision": 0,
                    "bot_slug": env.slug,
                    "ask_scope": "members",
                    "ask_user_ids": [],
                },
            )
            instance_id = str(published["instance"]["instance_id"])
            with pytest.raises(BotError) as failure:
                await bot_workspace_service.set_workspace_scope(
                    db,
                    user=user,
                    instance_id=instance_id,
                    payload={
                        "request_id": scope_request,
                        "expected_revision": 2,
                        "ask_scope": "users",
                        "ask_user_ids": [member_id],
                    },
                )
            assert failure.value.code == "plane_unavailable"

            view = await bot_workspace_service.get_workspace_management(
                db,
                user=user,
                workspace_id=workspace_id,
                instance_id=instance_id,
            )
            assert view["bots"][0]["operation"]["request"] == {
                "ask_scope": "users",
                "ask_user_ids": [member_id],
            }
            resumed = await bot_workspace_service.set_workspace_scope(
                db,
                user=user,
                instance_id=instance_id,
                payload={
                    "request_id": scope_request,
                    "expected_revision": 2,
                    "ask_scope": "users",
                    "ask_user_ids": [member_id],
                },
            )
            assert resumed["binding"]["ask_scope"] == "users"
            assert resumed["binding"]["revision"] == 3
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.commit()


@pytest.mark.parametrize("action", ["publish", "set_scope", "pause", "resume", "unpublish"])
def test_incomplete_workspace_operation_is_the_only_retry_action(action):
    """跨服务阶段未收口时只能继续原操作，不能先发起另一项状态迁移。"""
    operation = SimpleNamespace(action=action, phase="started")
    assert bot_workspace_service._allowed_actions(
        binding={"status": "ACTIVE"},
        instance=SimpleNamespace(status="ACTIVE"),
        feature_enabled=True,
        operation=operation,
    ) == [action]


@pytest.mark.asyncio
async def test_workspace_publish_cross_admin_preserves_owner_and_notification(env, monkeypatch):
    """上架中断后由另一管理员接续，绑定仍归原实例所有者并同步通知快照。"""
    workspace_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}
    publish_calls: list[dict] = []
    fail_first = True

    async def fake_management(_db, *, user, workspace_id, instance_id=None):
        del user, instance_id
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        nonlocal fail_first
        del user, workspace_id
        action = str(payload["action"])
        if action == "publish":
            publish_calls.append(dict(payload))
            if fail_first:
                fail_first = False
                raise BotError("plane_unavailable", "响应丢失")
            binding_state["binding"] = {
                "instance_id": str(payload["instance_id"]),
                "status": "PENDING",
                "revision": 1,
                "ask_scope": payload["ask_scope"],
                "ask_user_ids": list(payload.get("ask_user_ids") or []),
                "owner_id": payload["owner_user_id"],
                "notification": payload.get("notification"),
            }
        elif action == "activate":
            binding = binding_state["binding"]
            assert binding["status"] == "PENDING"
            binding["status"] = "ACTIVE"
            binding["revision"] = 2
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", noop)

    async with env.factory() as db:
        owner = await _user(db, env)
        owner_link = await _link_plane_workspace(db, owner, workspace_id)
        other_admin = User(
            username=f"{env.uid}-other-admin",
            uid=f"{env.uid}-other-admin",
            password_hash="test",
            role="admin",
        )
        db.add(other_admin)
        await db.flush()
        await _link_plane_workspace(db, other_admin, workspace_id)
        await db.commit()
        request_id = f"publish-cross-admin-{uuid.uuid4().hex[:12]}"
        notification = {"limits": {"daily_cap": 7}}
        try:
            with pytest.raises(BotError) as failure:
                await bot_workspace_service.publish_workspace_bot(
                    db,
                    user=owner,
                    workspace_id=workspace_id,
                    payload={
                        "request_id": request_id,
                        "expected_revision": 0,
                        "bot_slug": env.slug,
                        "ask_scope": "members",
                        "ask_user_ids": [],
                        "notification": notification,
                    },
                )
            assert failure.value.code == "plane_unavailable"
            operation = await BotRepository(db).get_workspace_operation(request_id)
            assert operation is not None and operation.instance_id

            resumed = await bot_workspace_service.publish_workspace_bot(
                db,
                user=other_admin,
                workspace_id=workspace_id,
                payload={
                    "request_id": request_id,
                    "expected_revision": 0,
                    "instance_id": operation.instance_id,
                    "bot_slug": env.slug,
                    "ask_scope": "members",
                    "ask_user_ids": [],
                    "notification": notification,
                },
            )
            assert resumed["effective_status"] == "active"
            assert publish_calls[-1]["owner_user_id"] == str(owner_link.plane_user_id)
            assert publish_calls[-1]["notification"] == notification
            assert binding_state["binding"]["owner_id"] == str(owner_link.plane_user_id)
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.execute(delete(BotOutboxCall))
            await db.execute(delete(User).where(User.uid == other_admin.uid))
            await db.commit()


@pytest.mark.asyncio
async def test_lost_admin_owner_gets_readonly_binding_and_write_is_forbidden(env, monkeypatch):
    """失去管理员身份的所有者只能读取单条绑定，不能修改配置、定义或记忆。"""
    workspace_id = str(uuid.uuid4())

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"lost-admin-{uuid.uuid4().hex[:12]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {"workspace_id": workspace_id, "workspace_slug": "lab"},
            },
        )
        instance.status = "ACTIVE"
        await db.commit()

        async def readonly_management(_db, *, user, workspace_id, instance_id=None):
            del user, instance_id
            return _management_view(
                workspace_id,
                str(instance.id),
                status="ACTIVE",
                revision=2,
                can_manage=False,
            )

        monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", readonly_management)
        viewed = await bot_service.get_instance(
            db,
            user=user,
            instance_id=str(instance.id),
            for_manage=True,
        )
        assert viewed.id == instance.id
        assert bot_service.can_manage_instance(viewed, user) is False
        with pytest.raises(BotError) as update_denied:
            await bot_service.update_instance(
                db,
                user=user,
                instance=viewed,
                payload={
                    "request_id": f"lost-admin-update-{uuid.uuid4().hex[:12]}",
                    "revision": viewed.revision,
                    "memory_enabled": True,
                },
            )
        assert update_denied.value.code == "bot_forbidden"
        with pytest.raises(BotError) as definition_denied:
            await bot_service.upgrade_instance_definition(
                db,
                user=user,
                instance=viewed,
                payload={
                    "request_id": f"lost-admin-definition-{uuid.uuid4().hex[:12]}",
                    "target_revision": "a" * 64,
                },
            )
        assert definition_denied.value.code == "bot_forbidden"
        with pytest.raises(BotError) as memory_denied:
            await bot_memory_service.write_memory(
                db,
                instance=viewed,
                user=user,
                content="不应写入",
                request_id=f"lost-admin-memory-{uuid.uuid4().hex[:12]}",
            )
        assert memory_denied.value.code == "bot_memory_forbidden"
        view = await bot_workspace_service.get_workspace_management(
            db,
            user=user,
            workspace_id=workspace_id,
            instance_id=str(instance.id),
        )
        assert view["can_manage"] is False
        assert view["members"] == []
        assert view["bots"][0]["can_manage"] is False
        assert view["bots"][0]["allowed_actions"] == []
        await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
        await db.commit()


@pytest.mark.asyncio
async def test_workspace_revoking_blocks_rerun_and_memory_upkeep(env, monkeypatch):
    """Plane 已阻断或下架操作未完成时，不得先创建新事项或运行。"""
    workspace_id = str(uuid.uuid4())

    async def noop(*args, **kwargs):
        return None

    async def live_admin(*args, **kwargs):
        return True

    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service, "_is_live_workspace_admin", live_admin)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(
            db,
            env,
            visibility="workspace",
            plane_workspace={
                "workspace_id": workspace_id,
                "workspace_slug": "revoking",
                "ask_scope": "members",
            },
            memory_enabled=True,
            memory_upkeep_enabled=True,
        )
        instance.status = "ACTIVE"
        await db.commit()
        closed = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="已关闭",
            intent="已关闭",
            requester={"kind": "user", "uid": env.uid},
            request_id=f"closed-{uuid.uuid4().hex[:12]}",
            status="CLOSED",
        )
        operation = BotWorkspaceOperation(
            request_id=f"unpublish-{uuid.uuid4().hex[:12]}",
            workspace_id=workspace_id,
            instance_id=str(instance.id),
            action="unpublish",
            actor_uid=str(user.uid),
            expected_revision=2,
            request_hash="blocking",
            phase="plane_blocked",
            last_error="",
            result={},
            created_at=utc_now_naive(),
            updated_at=utc_now_naive(),
        )
        db.add(operation)
        await db.commit()
        items_before = {
            str(row.id) for row in await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        }
        with pytest.raises(BotError) as rerun_denied:
            await bot_service.rerun_item(
                db,
                user=user,
                item=closed,
                request_id=f"rerun-{uuid.uuid4().hex[:12]}",
            )
        assert rerun_denied.value.code == "bot_not_askable"
        automation = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        user.plane_admin_workspace_id = workspace_id
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="偏好：先给结论",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "skipped"
        items_after = {
            str(row.id) for row in await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        }
        assert items_after == items_before

        await db.delete(operation)
        await db.commit()

        async def revoking_management(_db, *, user, workspace_id, instance_id=None):
            del user
            return _management_view(
                workspace_id,
                instance_id or str(instance.id),
                status="REVOKING",
                revision=3,
                can_manage=False,
            )

        monkeypatch.setattr(bot_service.plane_bot_client, "workspace_management", revoking_management)
        automation.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["failed"] == 1
        await db.refresh(automation)
        assert automation.last_status == "bot_not_askable"
        assert {
            str(row.id) for row in await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        } == items_after


@pytest.mark.asyncio
async def test_workspace_state_conflict_unlocks_operation(env, monkeypatch):
    """Plane 明确拒绝状态迁移时收敛为冲突，刷新后可用新编号重新开始。"""
    workspace_id = str(uuid.uuid4())
    member_id = str(uuid.uuid4())
    binding_state: dict[str, dict] = {
        "binding": {"status": "ACTIVE", "revision": 2, "ask_scope": "members", "ask_user_ids": []}
    }
    conflict_once = True

    async def noop(*args, **kwargs):
        return None

    async def fake_management(_db, *, user, workspace_id, instance_id=None):
        del user, instance_id
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": member_id, "display_name": "Member"}],
            "bindings": [binding_state["binding"]],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        nonlocal conflict_once
        del user, workspace_id
        if conflict_once:
            conflict_once = False
            raise BotError("bot_binding_state_conflict", "当前状态不允许修改范围", status_code=409)
        binding_state["binding"] = {
            **binding_state["binding"],
            "ask_scope": payload["ask_scope"],
            "ask_user_ids": list(payload.get("ask_user_ids") or []),
            "revision": 3,
        }
        return {"binding": binding_state["binding"]}

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop)

    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        instance = await _create_instance(
            db,
            env,
            visibility="workspace",
            plane_workspace={"workspace_id": workspace_id, "workspace_slug": "lab", "ask_scope": "members"},
        )
        instance.status = "ACTIVE"
        await db.commit()
        binding_state["binding"]["instance_id"] = str(instance.id)
        first_request = f"scope-conflict-{uuid.uuid4().hex[:12]}"
        try:
            with pytest.raises(BotError) as conflict:
                await bot_workspace_service.set_workspace_scope(
                    db,
                    user=user,
                    instance_id=str(instance.id),
                    payload={
                        "request_id": first_request,
                        "expected_revision": 2,
                        "ask_scope": "users",
                        "ask_user_ids": [member_id],
                    },
                )
            assert conflict.value.code == "bot_binding_state_conflict"
            operation = await BotRepository(db).get_workspace_operation(first_request)
            assert operation is not None and operation.phase == "conflict"
            with pytest.raises(BotError) as replay:
                await bot_workspace_service.set_workspace_scope(
                    db,
                    user=user,
                    instance_id=str(instance.id),
                    payload={
                        "request_id": first_request,
                        "expected_revision": 2,
                        "ask_scope": "users",
                        "ask_user_ids": [member_id],
                    },
                )
            assert replay.value.code == "bot_binding_revision_conflict"

            result = await bot_workspace_service.set_workspace_scope(
                db,
                user=user,
                instance_id=str(instance.id),
                payload={
                    "request_id": f"scope-retry-{uuid.uuid4().hex[:12]}",
                    "expected_revision": 2,
                    "ask_scope": "users",
                    "ask_user_ids": [member_id],
                },
            )
            assert result["binding"]["ask_scope"] == "users"
            assert result["binding"]["revision"] == 3
        finally:
            await db.execute(delete(BotWorkspaceOperation).where(BotWorkspaceOperation.workspace_id == workspace_id))
            await db.execute(delete(BotInstance).where(BotInstance.plane_workspace_id == workspace_id))
            await db.commit()


@pytest.mark.asyncio
async def test_dispatch_uses_query_task_and_inherits_schedule_params(env, monkeypatch):
    """派发到声明 administrative.query 的巡检实例：任务用查询角色，意图结构化回显，参数继承 SCHEDULE 自动化。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        _attach_test_workspace(instance)
        snapshot = dict(instance.manifest_snapshot or {})
        snapshot["capabilities"] = {
            "roles": ["administrative.gfz_patrol", "administrative.query"],
            "requires_tools": ["administrative.read"],
            "result_kind": "findings",
        }
        instance.manifest_snapshot = snapshot
        await db.commit()
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": "grant-query-task",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-query-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 14},
                "enabled": True,
            },
        )
        scheduled = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=f"now-query-{uuid.uuid4().hex[:12]}",
        )
        scheduled_run = await db.scalar(select(AgentRun).where(AgentRun.id == scheduled.run_id))
        scheduled_message = await db.scalar(select(Message).where(Message.id == scheduled_run.input_message_id))
        scheduled_envelope = json.loads(scheduled_message.content)
        assert scheduled_envelope["task"] == "administrative.gfz_patrol"
        assert scheduled_envelope["params"] == {"lookback_days": 14}

        intent = "查询林知远最近 7 天的审批评论"
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent=intent,
            request_id=f"dispatch-query-{uuid.uuid4().hex[:12]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        message = await db.scalar(select(Message).where(Message.id == run.input_message_id))
        head, _, tail = message.content.partition("\n\n用户意图（本次运行）：\n")
        envelope = json.loads(head)
        assert envelope["task"] == "administrative.query"
        assert envelope["context"]["intent"] == intent
        assert envelope["params"] == {"lookback_days": 14}
        assert tail == intent


@pytest.mark.asyncio
async def test_findings_envelope_is_normalized_or_fails_closed(env, monkeypatch):
    """findings 信封的文字置信度被归一后照常完成；缺信封、无证据或身份不符时按 bot_result_invalid 失败。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=4)
        _attach_test_workspace(instance)
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)

        def envelope_for(item: BotItem) -> dict:
            return {
                "schema": "plane-agent-result.v1",
                "task": "research.topic_patrol",
                "run_id": f"bot:{item.id}",
                "summary": "巡检了 1 条链。",
                "findings": [{"title": "阶段停滞", "evidence_refs": ["stage:2"], "confidence": "high"}],
            }

        async def completed_item(build_content) -> BotItem:
            item = await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="巡检本课题",
                request_id=f"normalize-{uuid.uuid4().hex[:12]}",
            )
            run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
            assert run is not None, (item.status, item.summary, getattr(item, "start_error_code", None))
            content = build_content(item)
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            message = Message(
                conversation_id=run.conversation_id,
                role="assistant",
                content=text,
                message_type="text",
                run_id=run.id,
            )
            db.add(message)
            await db.flush()
            run.status = "completed"
            run.output_message_id = message.id
            run.finished_at = utc_now_naive()
            await db.commit()
            await bot_run_service.project_bot_run(db, item=item)
            await db.refresh(item)
            return item

        normalized = await completed_item(envelope_for)
        # 文字置信度已归一成数字，信封其余内容原样保留。
        assert normalized.status == "CLOSED" and normalized.closed_reason == "completed"
        assert normalized.result["envelope"]["findings"][0]["confidence"] == 0.9

        invalid_cases = (
            (
                "no_evidence",
                lambda item: {
                    **envelope_for(item),
                    "findings": [{"title": "没有证据", "evidence_refs": [], "confidence": 0.8}],
                },
            ),
            ("plain_text", lambda item: "模型只回了自然语言，没有结果信封"),
            (
                "missing_schema",
                lambda item: {
                    "task": "research.topic_patrol",
                    "run_id": f"bot:{item.id}",
                    "summary": "缺 schema。",
                    "findings": [],
                },
            ),
            ("wrong_run_id", lambda item: {**envelope_for(item), "run_id": "bot:other"}),
            ("wrong_task", lambda item: {**envelope_for(item), "task": "research.weekly_report"}),
        )
        for label, build_content in invalid_cases:
            invalid = await completed_item(build_content)
            assert invalid.status == "CLOSED" and invalid.closed_reason == "failed", label
            assert "bot_result_invalid" in invalid.summary, label
            run = await db.scalar(select(AgentRun).where(AgentRun.id == invalid.run_id))
            grant = (run.origin_metadata or {}).get("bot", {}).get("grant") or {}
            queued = await db.scalar(
                select(BotOutboxCall).where(BotOutboxCall.id == f"settle:{grant.get('run_grant_id')}")
            )
            assert queued is not None and queued.payload["status"] == "failed", label


@pytest.mark.asyncio
async def test_rerun_keeps_patrol_task_and_params(env, monkeypatch):
    """重跑按原事项来源取任务键并继承实例参数。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=4)
        _attach_test_workspace(instance)
        snapshot = dict(instance.manifest_snapshot or {})
        snapshot["capabilities"] = {
            "roles": ["administrative.gfz_patrol", "administrative.query"],
            "requires_tools": ["administrative.read"],
            "result_kind": "findings",
        }
        instance.manifest_snapshot = snapshot
        await db.commit()
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-rerun-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 14},
                "enabled": True,
            },
        )

        async def read_envelope(item: BotItem) -> dict:
            run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
            message = await db.scalar(select(Message).where(Message.id == run.input_message_id))
            head, _, _tail = message.content.partition("\n\n用户意图（本次运行）：\n")
            return json.loads(head)

        dispatched = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="查询林知远最近 7 天的审批评论",
            request_id=f"rerun-source-{uuid.uuid4().hex[:12]}",
        )
        dispatched.status = "CLOSED"
        dispatched.closed_reason = "completed"
        await db.commit()

        rerun = await bot_service.rerun_item(
            db, user=user, item=dispatched, request_id=f"rerun-{uuid.uuid4().hex[:12]}"
        )
        rerun_envelope = await read_envelope(rerun)
        assert rerun_envelope["task"] == "administrative.query"
        assert rerun_envelope["context"]["intent"] == "查询林知远最近 7 天的审批评论"


@pytest.mark.asyncio
async def test_accept_suggestion_rejects_finding_before_loading_automation_params(env, monkeypatch):
    """只读发现不能因自动化参数变化而变成可执行操作。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        _attach_test_workspace(instance)
        await db.commit()
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-bad-params-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 7},
                "enabled": True,
            },
        )
        automation.params = {"lookback_days": "不是整数"}
        await db.commit()
        suggestion = await bot_service.create_item(
            db,
            instance=instance,
            source="LOOK_AROUND",
            title="复核设备采购合同续签",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": instance.display_name},
            request_id=f"suggestion-bad-{uuid.uuid4().hex[:12]}",
            status="SUGGESTED",
        )
        await db.commit()

        with pytest.raises(BotError) as failure:
            await bot_service.accept_suggestion(
                db, user=user, item=suggestion, request_id=f"accept-bad-{uuid.uuid4().hex[:12]}"
            )

        assert failure.value.code == "bot_invalid_request"
        await db.refresh(suggestion)
        assert suggestion.status == "SUGGESTED"


@pytest.mark.asyncio
async def test_dispatch_replay_survives_automation_param_change(env, monkeypatch):
    """派发后改了实例自动化参数，同一 request_id 重放仍返回原事项，不因服务端配置变化报冲突。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        _attach_test_workspace(instance)
        await db.commit()
        user = await _user(db, env)

        async def fake_authorize(*args, **kwargs):
            return {
                "run_grant_id": f"grant-{uuid.uuid4().hex[:8]}",
                "expires_at": utc_now_naive() + timedelta(minutes=5),
                "context": {"changed_chains": []},
            }

        monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", fake_authorize)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"auto-replay-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "09:00", "timezone": "Asia/Shanghai"},
                "params": {"lookback_days": 14},
                "enabled": True,
            },
        )
        request_id = f"replay-{uuid.uuid4().hex[:12]}"
        first = await bot_service.dispatch(db, user=user, instance=instance, intent="巡检本课题", request_id=request_id)
        assert first.run_id, (first.status, first.summary)
        await bot_service.update_automation(
            db,
            user=user,
            instance=instance,
            automation=automation,
            payload={
                "request_id": f"auto-change-{uuid.uuid4().hex[:12]}",
                "revision": automation.revision,
                "params": {"lookback_days": 21},
                "enabled": True,
            },
        )

        replay = await bot_service.dispatch(
            db, user=user, instance=instance, intent="巡检本课题", request_id=request_id
        )

        assert replay.id == first.id


@pytest.mark.asyncio
async def test_dispatch_rejects_non_object_params(env):
    """params 不是对象时按参数错误拒绝，不能变成 500 或被当成空对象。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env, concurrency_limit=2)
        user = await _user(db, env)

        for bad_params in (["lookback_days"], "lookback_days", 1):
            with pytest.raises(BotError) as failure:
                await bot_service.dispatch(
                    db,
                    user=user,
                    instance=instance,
                    intent="巡检本课题",
                    request_id=f"bad-params-{uuid.uuid4().hex[:12]}",
                    params=bad_params,
                )
            assert failure.value.code == "bot_automation_invalid"


async def _queue_look_around(env, monkeypatch, *, daily_limit=5, concurrency_limit=2):
    """在授权容量冲突下排队一条四处看看，返回实例、事项与自动化标识。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        instance = await _create_instance(
            db,
            env,
            concurrency_limit=concurrency_limit,
            daily_unattended_limit=daily_limit,
        )
        _attach_test_workspace(instance)
        instance.look_around_enabled = True
        await db.commit()
        automation = await _legacy_automation(db, instance, kind="LOOK_AROUND")
        queued = await bot_service.start_unattended_run(
            db,
            instance=instance,
            automation=automation,
            request_id=f"look-queue-{uuid.uuid4().hex[:12]}",
        )
        assert queued.status == "PLANNED"
        assert queued.run_id is None
        return str(instance.id), str(queued.id), str(automation.id)


def _grant_authorize(label: str):
    async def grant(*args, **kwargs):
        return {
            "run_grant_id": f"grant-{label}",
            "expires_at": utc_now_naive() + timedelta(minutes=5),
            "context": {"changed_chains": []},
        }

    return grant


async def _make_call_due(env, item_id: str) -> None:
    async with env.factory() as db:
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item_id}"))
        assert call is not None
        call.next_attempt_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()


@pytest.mark.asyncio
async def test_queued_dispatch_resume_rechecks_instance_capacity(env, monkeypatch):
    """排队恢复不能绕过实例并发上限；容量释放后同一事项继续启动。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, concurrency_limit=1)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="等待实例容量",
            request_id=f"capacity-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        blocker = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="占用并发",
            intent="占用并发",
            requester={"kind": "user", "uid": env.uid, "plane_user_id": None, "label": env.uid},
            request_id=f"blocker-{uuid.uuid4().hex[:12]}",
        )
        blocker_run = await _create_pending_run(db, env)
        blocker.run_id = blocker_run.id
        blocker.status = "IN_PROGRESS"
        blocker_id = blocker.id
        await db.commit()
    await _make_call_due(env, queued_id)

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", _grant_authorize("capacity"))
    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["failed"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "PLANNED"
        assert stored.run_id is None
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}"))
        assert call is not None
        assert call.last_error == "bot_run_busy"
        blocker = await BotRepository(db).get_item(blocker_id)
        blocker.run_id = None
        blocker.status = "CLOSED"
        blocker.closed_reason = "completed"
        await db.commit()
    await _make_call_due(env, queued_id)

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(queued_id)
        assert stored is not None
        assert stored.status == "IN_PROGRESS"
        assert stored.run_id is not None
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_id}")) is None


@pytest.mark.asyncio
async def test_queued_unattended_resume_honors_instance_switch(env, monkeypatch):
    """关闭四处看看后，已排队事项必须取消，不能继续恢复运行。"""
    instance_id, item_id, _automation_id = await _queue_look_around(env, monkeypatch)
    async with env.factory() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        instance.look_around_enabled = False
        await db.commit()
    await _make_call_due(env, item_id)
    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", _grant_authorize("switch"))

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(item_id)
        assert stored is not None
        assert stored.status == "CLOSED"
        assert stored.closed_reason == "cancelled"
        assert stored.summary == "排队期间四处看看已关闭"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item_id}")) is None


@pytest.mark.asyncio
async def test_queued_unattended_resume_fails_when_daily_quota_is_used(env, monkeypatch):
    """排队期间当日额度用尽后，恢复必须以稳定失败关闭，不无限等待。"""
    instance_id, item_id, _automation_id = await _queue_look_around(env, monkeypatch, daily_limit=1)
    async with env.factory() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        history = await bot_service.create_item(
            db,
            instance=instance,
            source="LOOK_AROUND",
            title="已消耗额度",
            intent="已消耗额度",
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "巡检 Bot"},
            request_id=f"quota-history-{uuid.uuid4().hex[:12]}",
        )
        history.run_id = str(uuid.uuid4())
        history.status = "CLOSED"
        history.closed_reason = "completed"
        await db.commit()
    await _make_call_due(env, item_id)
    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", _grant_authorize("quota"))

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(item_id)
        assert stored is not None
        assert stored.status == "CLOSED"
        assert stored.closed_reason == "failed"
        assert stored.start_error_code == "bot_quota_exceeded"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item_id}")) is None


@pytest.mark.asyncio
async def test_queued_unattended_resume_waits_for_active_unattended_slot(env, monkeypatch):
    """已有无值守运行在跑时，排队项继续等待，不并发突破实例单跑约束。"""
    instance_id, item_id, _automation_id = await _queue_look_around(env, monkeypatch, concurrency_limit=2)
    async with env.factory() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        active = await bot_service.create_item(
            db,
            instance=instance,
            source="LOOK_AROUND",
            title="正在运行",
            intent="正在运行",
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "巡检 Bot"},
            request_id=f"active-unattended-{uuid.uuid4().hex[:12]}",
        )
        active_run = await _create_pending_run(db, env)
        active.run_id = active_run.id
        active.status = "IN_PROGRESS"
        active_id = active.id
        await db.commit()
    await _make_call_due(env, item_id)
    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", _grant_authorize("unattended"))

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["failed"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(item_id)
        assert stored is not None
        assert stored.status == "PLANNED"
        call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{item_id}"))
        assert call is not None
        assert call.last_error == "bot_run_busy"
        active = await BotRepository(db).get_item(active_id)
        active.run_id = None
        active.status = "CLOSED"
        active.closed_reason = "completed"
        await db.commit()
    await _make_call_due(env, item_id)

    summary = await bot_scheduler.process_outbox_calls(limit=10)
    assert summary["succeeded"] == 1
    async with env.factory() as db:
        stored = await BotRepository(db).get_item(item_id)
        assert stored is not None
        assert stored.status == "IN_PROGRESS"


@pytest.mark.asyncio
async def test_cancel_and_outbox_worker_share_call_then_item_lock_order(env, monkeypatch):
    """取消排队事项与 worker 恢复使用相同 call -> item 锁序，避免互相等待。"""

    async def busy_authorize(*args, **kwargs):
        raise BotError("bot_grant_in_flight", "该实例的并发授权已达上限，请稍后再试")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", busy_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        await db.commit()
        queued = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="锁序验证",
            request_id=f"lock-order-{uuid.uuid4().hex[:12]}",
        )
        queued_id = str(queued.id)
        call_id = f"runstart:{queued_id}"
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == call_id)) is not None

    worker_locked = asyncio.Event()
    cancel_started = asyncio.Event()

    async def worker():
        async with env.factory() as db:
            assert await BotRepository(db).lock_call(call_id) is not None
            worker_locked.set()
            await cancel_started.wait()
            # 若取消方先锁事项再等外呼行，这里会阻塞；固定 order 下应立刻拿到事项锁。
            item = await asyncio.wait_for(BotRepository(db).get_item(queued_id, lock=True), timeout=5)
            assert item is not None
            await db.rollback()

    async def cancel():
        async with env.factory() as db:
            user = await _user(db, env)
            item = await BotRepository(db).get_item(queued_id)
            return await bot_service.close_item_action(
                db,
                user=user,
                item=item,
                request_id=f"cancel-lock-{uuid.uuid4().hex[:12]}",
                reason="cancelled",
            )

    worker_task = asyncio.create_task(worker())
    await worker_locked.wait()
    cancel_task = asyncio.create_task(cancel())
    await asyncio.sleep(0.15)
    cancel_started.set()
    await asyncio.wait_for(worker_task, timeout=6)
    closed = await asyncio.wait_for(cancel_task, timeout=6)
    assert closed.status == "CLOSED"
    async with env.factory() as db:
        assert await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == call_id)) is None


async def _incremental_instance(db, env, *, concurrency_limit: int = 5):
    """创建不依赖 Plane 目录授权细节的事件自动化实例。"""
    instance = await _create_instance(db, env, concurrency_limit=concurrency_limit)
    snapshot = dict(instance.manifest_snapshot or {})
    capabilities = dict(snapshot.get("capabilities") or {})
    capabilities["roles"] = ["test.incremental"]
    snapshot["capabilities"] = capabilities
    instance.manifest_snapshot = snapshot
    instance.plane_workspace_id = str(uuid.uuid4())
    await db.commit()
    return instance


def _incremental_response(instance_id: str, events: list[dict], next_cursor: str) -> dict:
    """构造 Plane 增量解析响应。"""
    return {
        "schema_version": "plane-bot-incremental-resolution.v1",
        "resolver_version": "plane-bot-events.v1",
        "provider": "plane",
        "instance_id": str(instance_id),
        "scope_revision": "scope-test",
        "events": events,
        "next_cursor": next_cursor,
        "truncated": False,
        "resolved_at": "2027-01-01T00:00:00Z",
    }


def _incremental_event(dedup_key: str, cursor: str) -> dict:
    return {
        "trigger_id": str(uuid.uuid4()),
        "event_key": "research_chain.task_updated",
        "dedup_key": dedup_key,
        "occurred_at": "2027-01-01T00:00:00Z",
        "target": {"type": "task", "id": "task-1"},
        "actor_user_id": None,
        "payload": {"chain_id": str(uuid.uuid4()), "status": "ASSIGNED"},
        "snapshot_digest": "a" * 64,
        "cursor": cursor,
    }


@pytest.mark.asyncio
async def test_incremental_poll_skips_empty_run_and_backfills_missed_event(env, monkeypatch):
    """补查无变化只推进检查点；发现遗漏事件时才创建唯一运行。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    responses = []
    calls = []

    async def fake_resolve_incremental(db, *, user, workspace_id, payload):
        calls.append(dict(payload))
        return responses.pop(0)

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        fake_resolve_incremental,
    )
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        chain_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        automation_request_id = f"incremental-{uuid.uuid4().hex[:12]}"
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": automation_request_id,
                "kind": "EVENT",
                "events": [
                    {"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_ids[0]]}},
                    {"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_ids[1]]}},
                ],
                "collaboration": None,
            },
        )
        replay = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": automation_request_id,
                "kind": "EVENT",
                "events": [
                    {"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_ids[0]]}},
                    {"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_ids[1]]}},
                ],
                "collaboration": None,
            },
        )
        assert str(replay.id) == str(automation.id)
        assert automation.task_brief["delivery"]["kind"] == "THREAD_ARTIFACT"
        assert automation.bot_thread_id
        automation_thread_id = str(automation.bot_thread_id)
        instance_id = str(instance.id)
        automation_id = str(automation.id)

    responses.append(_incremental_response(instance_id, [], "cursor-1"))
    async with env.factory() as db:
        result = await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
        assert result["noop"] is True
        assert calls[0]["cursor"] is None
        assert calls[0]["initialize"] is True
        assert calls[0]["subscriptions"] == [
            {"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_ids[0]]}},
            {"event_key": "research_chain.task_updated", "filters": {"chain_ids": [chain_ids[1]]}},
        ]
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert checkpoint.cursor == "cursor-1"
        assert checkpoint.initialized is True
        assert await db.scalar(select(func.count(BotItem.id)).where(BotItem.instance_id == instance_id)) == 0

    responses.append(
        _incremental_response(
            instance_id,
            [_incremental_event("missed-event", "cursor-2")],
            "cursor-2",
        )
    )
    async with env.factory() as db:
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.next_poll_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()
    async with env.factory() as db:
        result = await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
        assert result["snapshots"] == 1
        assert calls[1]["cursor"] == "cursor-1"
        snapshot = await db.scalar(select(BotEventSnapshot).where(BotEventSnapshot.instance_id == instance_id))
        assert snapshot is not None
        assert snapshot.dedup_key == "missed-event"

    started = await bot_scheduler.claim_and_run_event_work(limit=5)
    assert started["started"] == 1
    async with env.factory() as db:
        item = await db.scalar(select(BotItem).where(BotItem.instance_id == instance_id))
        work = await db.scalar(select(BotAutomationEvent).where(BotAutomationEvent.automation_id == automation_id))
        assert item is not None and item.source == "EVENT"
        assert item.run_id is not None
        assert work is not None and work.run_id == item.run_id
        link = await db.scalar(select(BotRunLink).where(BotRunLink.run_id == item.run_id))
        assert link is not None and link.thread_id == automation_thread_id


@pytest.mark.asyncio
async def test_duplicate_event_snapshot_never_creates_second_run(env, monkeypatch):
    """稳定去重键永久复用同一快照与工作项，重复推送不重复起跑。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"dedup-auto-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {}}],
            },
        )
        trigger = {
            "trigger_id": str(uuid.uuid4()),
            "plane_workspace_id": str(instance.plane_workspace_id),
            "event_key": "research_chain.task_updated",
            "target": {"type": "task", "id": "task-1"},
            "occurred_at": "2027-01-01T00:00:00Z",
            "payload": {"chain_id": str(uuid.uuid4()), "status": "ASSIGNED"},
            "dedup_key": "stable-event-key",
        }
        instance_id = str(instance.id)
        automation_id = str(automation.id)
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.initialized = True
        checkpoint.cursor = "cursor-0"
        await db.commit()
        original_chain_id = trigger["payload"]["chain_id"]

    async with env.factory() as db:
        first = await bot_scheduler.process_bot_trigger(db, trigger=trigger)
        second = await bot_scheduler.process_bot_trigger(db, trigger=trigger)
        changed = await bot_scheduler.process_bot_trigger(
            db,
            trigger={**trigger, "payload": {"chain_id": str(uuid.uuid4()), "status": "DONE"}},
        )
        assert first["started"] == 1
        assert second["started"] == 0
        assert second["skipped"] == 1
        assert changed["started"] == 0
        assert changed["skipped"] == 1

    async with env.factory() as db:
        assert await db.scalar(select(func.count(BotItem.id)).where(BotItem.instance_id == instance_id)) == 1
        snapshots = list(
            (await db.execute(select(BotEventSnapshot).where(BotEventSnapshot.instance_id == instance_id))).scalars()
        )
        assert len(snapshots) == 1
        assert snapshots[0].payload["chain_id"] == original_chain_id
        assert (
            await db.scalar(
                select(func.count(BotAutomationEvent.id)).where(BotAutomationEvent.automation_id == automation_id)
            )
            == 1
        )
    async with env.factory() as db:
        with pytest.raises(DBAPIError):
            await db.execute(
                text("UPDATE bot_event_snapshots SET payload = '{}'::jsonb WHERE id = :snapshot_id"),
                {"snapshot_id": snapshots[0].id},
            )
        await db.rollback()


@pytest.mark.asyncio
async def test_invalid_incremental_cursor_reinitializes_watermark(env, monkeypatch):
    """签名游标失效后回到初始化水位，不能从历史起点重放。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"cursor-reset-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {}}],
            },
        )
        automation_id = str(automation.id)
        instance_id = str(instance.id)
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.initialized = True
        checkpoint.cursor = "stale-cursor"
        checkpoint.next_poll_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()

    async def invalid_cursor(*args, **kwargs):
        raise BotError("bot_collaboration_invalid_cursor", "游标失效")

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        invalid_cursor,
    )
    async with env.factory() as db:
        failed = await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
        assert failed["failed"] == 1
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert checkpoint.initialized is False
        assert checkpoint.cursor is None
        assert checkpoint.scan_cursor is None

    calls = []

    async def initialize(*_args, **kwargs):
        calls.append(kwargs["payload"])
        return _incremental_response(instance_id, [], "fresh-cursor")

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        initialize,
    )
    async with env.factory() as db:
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.next_poll_at = utc_now_naive() - timedelta(seconds=1)
        await db.commit()
    async with env.factory() as db:
        result = await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert result["noop"] is True
        assert calls[0]["initialize"] is True
        assert calls[0]["cursor"] is None
        assert checkpoint.initialized is True
        assert checkpoint.cursor == "fresh-cursor"


@pytest.mark.asyncio
async def test_partial_success_keeps_checkpoint_before_failed_event(env, monkeypatch):
    """部分成功只推进连续成功前缀，后续事件失败时检查点不越过。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"partial-auto-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {}}],
            },
        )
        instance_id = str(instance.id)
        automation_id = str(automation.id)
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.initialized = True
        checkpoint.cursor = "cursor-0"
        await db.commit()

    async def fake_resolve_incremental(db, *, user, workspace_id, payload):
        return _incremental_response(
            instance_id,
            [
                _incremental_event("event-1", "cursor-1"),
                _incremental_event("event-2", "cursor-2"),
            ],
            "cursor-2",
        )

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        fake_resolve_incremental,
    )
    async with env.factory() as db:
        result = await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
        assert result["snapshots"] == 2

    started = await bot_scheduler.claim_and_run_event_work(limit=5)
    assert started["started"] == 2
    async with env.factory() as db:
        works = list(
            (
                await db.execute(
                    select(BotAutomationEvent)
                    .where(BotAutomationEvent.automation_id == automation_id)
                    .order_by(BotAutomationEvent.scan_sequence.asc())
                )
            ).scalars()
        )
        assert len(works) == 2
        first_run, first_item = str(works[0].run_id), str(works[0].item_id)
        second_run, second_item = str(works[1].run_id), str(works[1].item_id)

    async with env.factory() as db:
        await bot_automation_service.settle_automation_run(
            db,
            run_id=first_run,
            item_id=first_item,
            outcome="completed",
            now=utc_now_naive(),
        )
        await db.commit()
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert checkpoint.cursor == "cursor-1"
        assert checkpoint.scan_cursor == "cursor-2"

    async with env.factory() as db:
        await bot_automation_service.settle_automation_run(
            db,
            run_id=second_run,
            item_id=second_item,
            outcome="failed",
            now=utc_now_naive(),
        )
        await db.commit()
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        second = await db.get(BotAutomationEvent, str(works[1].id))
        assert second.status == "RETRYABLE"
        assert checkpoint.cursor == "cursor-1"
        assert checkpoint.scan_cursor == "cursor-2"

    async with env.factory() as db:
        await bot_automation_service.settle_automation_run(
            db,
            run_id=second_run,
            item_id=second_item,
            outcome="completed",
            now=utc_now_naive(),
        )
        await db.commit()
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert checkpoint.cursor == "cursor-2"
        assert checkpoint.scan_cursor is None


@pytest.mark.asyncio
async def test_closing_event_item_settles_automation_work(env, monkeypatch):
    """人工关闭运行中事件事项后，自动化工作收敛为失败并保持检查点不越过。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"close-event-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {}}],
            },
        )
        instance_id = str(instance.id)
        automation_id = str(automation.id)
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.initialized = True
        checkpoint.cursor = "cursor-0"
        await db.commit()

    async def fake_resolve_incremental(db, *, user, workspace_id, payload):
        return _incremental_response(
            instance_id,
            [_incremental_event("close-event", "cursor-1")],
            "cursor-1",
        )

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        fake_resolve_incremental,
    )
    async with env.factory() as db:
        await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
    started = await bot_scheduler.claim_and_run_event_work(limit=5)
    assert started["started"] == 1
    async with env.factory() as db:
        item = await db.scalar(select(BotItem).where(BotItem.instance_id == instance_id))
        user = await _user(db, env)
        closed = await bot_service.close_item_action(
            db,
            user=user,
            item=item,
            request_id=f"close-event-item-{uuid.uuid4().hex[:12]}",
            reason="cancelled",
        )
        assert closed.status == "CLOSED"

    async with env.factory() as db:
        work = await db.scalar(select(BotAutomationEvent).where(BotAutomationEvent.automation_id == automation_id))
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert work.status == "FAILED"
        assert work.last_error == "run_cancelled"
        assert checkpoint.cursor == "cursor-0"
        assert checkpoint.scan_cursor == "cursor-1"


@pytest.mark.asyncio
async def test_invalid_event_result_settles_automation_work(env, monkeypatch):
    """事件运行产出非法结果时，事项失败与自动化工作结算处于同一终态路径。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"invalid-result-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {}}],
            },
        )
        automation_id = str(automation.id)
        instance_id = str(instance.id)
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.initialized = True
        checkpoint.cursor = "cursor-0"
        await db.commit()

    async def fake_resolve_incremental(db, *, user, workspace_id, payload):
        return _incremental_response(
            instance_id,
            [_incremental_event("invalid-result", "cursor-1")],
            "cursor-1",
        )

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        fake_resolve_incremental,
    )
    async with env.factory() as db:
        await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
    await bot_scheduler.claim_and_run_event_work(limit=5)

    async with env.factory() as db:
        item = await db.scalar(select(BotItem).where(BotItem.instance_id == instance_id))
        run = await db.get(AgentRun, str(item.run_id))
        message = Message(
            conversation_id=run.conversation_id,
            role="assistant",
            content="不是结果信封",
            message_type="text",
            run_id=run.id,
            extra_metadata={},
        )
        db.add(message)
        await db.flush()
        run.output_message_id = message.id
        run.status = "completed"
        await db.flush()
        await bot_run_service.project_bot_run(db, item=item)
        await db.refresh(item)
        assert item.status == "CLOSED"
        assert item.closed_reason == "failed"

    async with env.factory() as db:
        work = await db.scalar(select(BotAutomationEvent).where(BotAutomationEvent.automation_id == automation_id))
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert work.status == "RETRYABLE"
        assert checkpoint.cursor == "cursor-0"
        assert checkpoint.scan_cursor == "cursor-1"


@pytest.mark.asyncio
async def test_expired_event_decision_settles_automation_work(env, monkeypatch):
    """决策过期关闭事项时同步取消事件运行工作，不留下无租约 RUNNING。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"expired-work-{uuid.uuid4().hex[:12]}",
                "kind": "EVENT",
                "events": [{"event_key": "research_chain.task_updated", "filters": {}}],
            },
        )
        automation_id = str(automation.id)
        instance_id = str(instance.id)
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        checkpoint.initialized = True
        checkpoint.cursor = "cursor-0"
        await db.commit()

    async def fake_resolve_incremental(db, *, user, workspace_id, payload):
        return _incremental_response(
            instance_id,
            [_incremental_event("expired-work", "cursor-1")],
            "cursor-1",
        )

    monkeypatch.setattr(
        bot_automation_service.bot_collaboration_client,
        "resolve_incremental",
        fake_resolve_incremental,
    )
    async with env.factory() as db:
        await bot_automation_service.poll_incremental_automation(
            db,
            automation_id=automation_id,
            now=utc_now_naive(),
        )
        await db.commit()
    await bot_scheduler.claim_and_run_event_work(limit=5)

    async with env.factory() as db:
        item = await db.scalar(select(BotItem).where(BotItem.instance_id == instance_id))
        item.status = "NEEDS_YOU"
        item.decision = {
            "kind": "question",
            "expires_at": format_utc_datetime(utc_now_naive() - timedelta(minutes=1)),
        }
        await db.commit()
    async with env.factory() as db:
        item = await db.scalar(select(BotItem).where(BotItem.instance_id == instance_id))
        await bot_service.expire_decision(db, item=item)
        await db.refresh(item)
        assert item.status == "CLOSED"
        assert item.closed_reason == "expired"

    async with env.factory() as db:
        work = await db.scalar(select(BotAutomationEvent).where(BotAutomationEvent.automation_id == automation_id))
        checkpoint = await db.get(BotAutomationCheckpoint, automation_id)
        assert work.status == "FAILED"
        assert checkpoint.cursor == "cursor-0"
        assert checkpoint.scan_cursor == "cursor-1"


@pytest.mark.asyncio
async def test_automation_preset_prebinds_delivery_for_every_run(env, monkeypatch):
    """自动运行写入的 TaskBrief 交付绑定原样进入运行契约，不在运行时猜测。"""

    async def fake_authorize(*args, **kwargs):
        return {}

    monkeypatch.setattr(plane_bot_client, "authorize_run", fake_authorize)
    from yuxi.services import bot_run_contract_service

    captured: dict[str, object] = {}

    async def fake_prepare(db, *, instance, user, run_id, intent, collaboration):
        del db, user, run_id, intent
        captured["collaboration"] = collaboration
        return SimpleNamespace(
            workspace_id=str(instance.plane_workspace_id),
            contract=SimpleNamespace(revision=1),
        )

    async def fake_persist(db, *, prepared, instance, item_id):
        del db, prepared, instance, item_id
        return None

    monkeypatch.setattr(bot_run_contract_service, "prepare_collaboration_contract", fake_prepare)
    monkeypatch.setattr(bot_run_contract_service, "persist_prepared_contract", fake_persist)
    monkeypatch.setattr(
        bot_service,
        "_mark_run_collaboration_required",
        lambda run, prepared: None,
    )

    async def fake_catalog(*_args, **_kwargs):
        return None, "catalog_unavailable"

    monkeypatch.setattr(bot_service, "_task_brief_catalog", fake_catalog)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        target_id = str(uuid.uuid4())
        delivery = {
            "provider": "plane",
            "kind": "DOMAIN_OBJECT",
            "object_id": target_id,
            "version": "v1",
        }
        target = {
            "provider": "plane",
            "kind": "periodic_report",
            "object_id": target_id,
            "version": "v1",
        }

        async def fake_resolve_form(*_args, payload, **_kwargs):
            return {
                "can_submit": True,
                "selection": {
                    "scope": payload.get("scope") or {},
                    "target": payload.get("target"),
                    "delivery": payload.get("delivery"),
                    "declared_capabilities": payload.get("declared_capabilities") or [],
                    "params": payload.get("params") or {},
                },
                "target": {"selected": target},
                "delivery": {"resolved": {"delivery": delivery}},
                "errors": [],
            }

        monkeypatch.setattr(bot_task_brief_service, "resolve_task_brief_form", fake_resolve_form)
        with pytest.raises(BotError) as missing_delivery:
            await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"missing-delivery-{uuid.uuid4().hex[:12]}",
                    "kind": "SCHEDULE",
                    "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                    "collaboration": {
                        "intent": "缺少交付",
                        "target": target,
                        "declared_capabilities": [],
                    },
                },
            )
        assert missing_delivery.value.code == "bot_collaboration_invalid_request"
        with pytest.raises(BotError) as unsupported_scope:
            await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"unsupported-scope-{uuid.uuid4().hex[:12]}",
                    "kind": "SCHEDULE",
                    "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                    "collaboration": {
                        "intent": "不能丢失显式对象范围",
                        "scope": {"object_ids": [target_id]},
                        "target": target,
                        "delivery": delivery,
                    },
                },
            )
        assert unsupported_scope.value.code == "bot_collaboration_invalid_request"
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"preset-auto-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "collaboration": {
                    "intent": "按预绑定位置生成报告",
                    "scope": {"relation_modes": ["responsible"]},
                    "target": target,
                    "delivery": delivery,
                    "declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}],
                    "unattended": True,
                },
                "task_brief_selection": {
                    "scope": {"relation_modes": ["responsible"]},
                    "target": target,
                    "delivery": {"kind": "DOMAIN_OBJECT"},
                    "declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}],
                    "params": {},
                },
            },
        )
        assert automation.task_brief["delivery"] == delivery
        assert automation.bot_thread_id is not None
        with pytest.raises(BotError) as clear_delivery:
            await bot_service.update_automation(
                db,
                user=user,
                instance=instance,
                automation=automation,
                payload={
                    "request_id": f"clear-preset-{uuid.uuid4().hex[:12]}",
                    "revision": automation.revision,
                    "collaboration": None,
                },
            )
        assert clear_delivery.value.code == "bot_collaboration_invalid_request"
        item = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=f"run-preset-{uuid.uuid4().hex[:12]}",
        )
        assert item.run_id is not None

    collaboration = captured["collaboration"]
    assert isinstance(collaboration, dict)
    assert collaboration["intent"] == "按预绑定位置生成报告"
    assert collaboration["delivery"] == delivery
    assert collaboration["target"] == target
    assert collaboration["declared_capabilities"] == [{"capability_id": "plane.report.save_draft", "version": "1"}]
    assert collaboration["unattended"] is True


@pytest.mark.asyncio
async def test_automation_plane_delivery_requires_resolved_form_selection(env, monkeypatch):
    """自动化写入口不接受客户端自报的 Plane 交付引用，也不复用旧目标上的项目文件引用。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _incremental_instance(db, env)
        target = {
            "provider": "plane",
            "kind": "periodic_report",
            "object_id": str(uuid.uuid4()),
            "version": "report-v1",
        }
        forged_delivery = {
            "provider": "plane",
            "kind": "PROJECT_FILE",
            "object_id": "forged-file",
            "version": "commit-1",
        }
        thread_delivery = {
            "provider": "synlora",
            "kind": "THREAD_ARTIFACT",
            "object_id": "other-thread",
            "version": "1",
        }
        with pytest.raises(BotError) as created:
            await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"forged-project-{uuid.uuid4().hex[:12]}",
                    "kind": "SCHEDULE",
                    "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                    "collaboration": {
                        "intent": "伪造交付",
                        "target": target,
                        "delivery": forged_delivery,
                        "unattended": True,
                    },
                },
            )
        assert created.value.code == "bot_collaboration_delivery_unverified"

        with pytest.raises(BotError) as thread_with_plane:
            await bot_service.create_automation(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"thread-plane-{uuid.uuid4().hex[:12]}",
                    "kind": "SCHEDULE",
                    "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                    "collaboration": {
                        "intent": "伪造范围",
                        "scope": {"relation_modes": ["responsible"]},
                        "target": target,
                        "delivery": thread_delivery,
                        "declared_capabilities": [{"capability_id": "plane.report.save_draft", "version": "1"}],
                        "unattended": True,
                    },
                },
            )
        assert thread_with_plane.value.code == "bot_collaboration_delivery_unverified"

        automation = await _legacy_automation(db, instance, kind="SCHEDULE")
        automation.task_brief = {
            "intent": "已有绑定",
            "scope": {"provider": "plane", "relation_modes": ["responsible"]},
            "target": target,
            "delivery": forged_delivery,
        }
        await db.commit()
        changed_target = {**target, "version": "report-v2"}
        with pytest.raises(BotError) as updated:
            await bot_service.update_automation(
                db,
                user=user,
                instance=instance,
                automation=automation,
                payload={
                    "request_id": f"stale-project-{uuid.uuid4().hex[:12]}",
                    "revision": automation.revision,
                    "collaboration": {
                        "intent": "目标已变化",
                        "target": changed_target,
                        "delivery": forged_delivery,
                        "unattended": True,
                    },
                },
            )
        assert updated.value.code == "bot_collaboration_delivery_unverified"

        async def fake_catalog(*_args, **_kwargs):
            return None, "catalog_unavailable"

        captured: dict[str, object] = {}

        async def fake_resolve_form(*_args, payload, saved_task_brief=None, **_kwargs):
            captured["payload"] = payload
            captured["saved_task_brief"] = saved_task_brief
            return {
                "can_submit": False,
                "errors": [
                    {
                        "section": "delivery",
                        "reason_code": "delivery_path_required",
                        "reason": "旧项目文件引用不能跨目标沿用。",
                    }
                ],
            }

        monkeypatch.setattr(bot_service, "_task_brief_catalog", fake_catalog)
        monkeypatch.setattr(bot_task_brief_service, "resolve_task_brief_form", fake_resolve_form)
        with pytest.raises(BotError) as selected:
            await bot_service.update_automation(
                db,
                user=user,
                instance=instance,
                automation=automation,
                payload={
                    "request_id": f"stale-selection-{uuid.uuid4().hex[:12]}",
                    "revision": automation.revision,
                    "collaboration": {
                        "intent": "目标已变化",
                        "target": changed_target,
                        "delivery": forged_delivery,
                        "unattended": True,
                    },
                    "task_brief_selection": {
                        "target": changed_target,
                        "delivery": {
                            "kind": "PROJECT_FILE",
                            "delivery_ref": forged_delivery,
                        },
                    },
                },
            )
        assert selected.value.code == "delivery_path_required"
        assert captured["saved_task_brief"] == automation.task_brief


@pytest.mark.asyncio
async def test_thread_only_automation_without_plane_binds_thread_and_keeps_intent(env):
    """非 Plane 的原生 Thread 自动化无需运行契约，仍绑定专属 Thread 并保留任务意图。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        instance.plane_workspace_id = None
        instance.plane_workspace_key = ""
        instance.plane_workspace_slug = ""
        instance.plane_ask_scope = ""
        instance.manifest_snapshot = {
            **instance.manifest_snapshot,
            "capabilities": {"roles": [], "requires_tools": []},
        }
        automation = await bot_service.create_automation(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"thread-only-{uuid.uuid4().hex[:12]}",
                "kind": "SCHEDULE",
                "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                "collaboration": {
                    "intent": "生成本周研究摘要",
                    "delivery": {
                        "provider": "synlora",
                        "kind": "THREAD_ARTIFACT",
                        "object_id": "current",
                        "version": "1",
                    },
                    "unattended": True,
                },
            },
        )
        assert automation.bot_thread_id
        assert automation.task_brief["delivery"] == {
            "provider": "synlora",
            "kind": "THREAD_ARTIFACT",
            "object_id": str(automation.bot_thread_id),
            "version": "1",
        }
        item = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=f"thread-only-run-{uuid.uuid4().hex[:12]}",
        )
        assert item.intent == "生成本周研究摘要"
        assert item.run_id is not None
        assert (
            await db.scalar(
                select(func.count())
                .select_from(BotRunContractRevision)
                .where(BotRunContractRevision.run_id == item.run_id)
            )
            == 0
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        message = await db.scalar(select(Message).where(Message.id == run.input_message_id))
        assert "生成本周研究摘要" in message.content


@pytest.mark.asyncio
async def test_dispatch_binds_non_current_thread_artifact_to_current_turn(env, monkeypatch):
    """人工派发携带的 Thread 引用必须落到当前真实 Thread，并进入 Turn 简报。"""
    captured: dict[str, object] = {}

    async def fake_start(_db, **kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr(bot_service, "_start_run_for_item", fake_start)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env)
        item = await bot_service.dispatch(
            db,
            user=user,
            instance=instance,
            intent="绑定当前对话产物",
            request_id=f"thread-dispatch-{uuid.uuid4().hex[:12]}",
            collaboration={
                "delivery": {
                    "provider": "synlora",
                    "kind": "THREAD_ARTIFACT",
                    "object_id": "other-thread",
                    "version": "1",
                }
            },
        )
        await db.commit()
        thread_id = str(captured["bot_thread_id"])
        assert captured["collaboration"]["delivery"]["object_id"] == thread_id
        brief = await db.scalar(select(BotTaskBrief).where(BotTaskBrief.turn_id == captured["bot_turn_id"]))
        assert brief is not None
        assert brief.payload["delivery"]["object_id"] == thread_id
        assert item.bot_thread_id == thread_id


@pytest.mark.asyncio
async def test_legacy_look_around_task_brief_keeps_read_only_constraint(env, monkeypatch):
    """存量四处看看带任务简报时仍保留只读安全约束，并附带具体任务意图。"""
    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", _grant_authorize("legacy-look"))
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        _attach_test_workspace(instance)
        instance.look_around_enabled = True
        await db.commit()
        automation = await _legacy_automation(db, instance, kind="LOOK_AROUND")
        thread_id = await bot_automation_service.ensure_automation_thread(
            db,
            automation=automation,
            instance=instance,
        )
        automation.task_brief = bot_automation_service.default_automation_brief(
            instance=instance,
            title="生成摘要",
            thread_id=thread_id,
        ).model_dump(mode="json", by_alias=True)
        await db.commit()
        user = await _user(db, env)
        item = await bot_service.run_automation_now(
            db,
            user=user,
            instance=instance,
            automation=automation,
            request_id=f"legacy-look-{uuid.uuid4().hex[:12]}",
        )
        run = await db.scalar(select(AgentRun).where(AgentRun.id == item.run_id))
        message = await db.scalar(select(Message).where(Message.id == run.input_message_id))
        assert "只读检查授权范围内的数据" in message.content
        assert "不要执行修改" in message.content
        assert "任务简报：生成摘要" in message.content


@pytest.mark.asyncio
async def test_retired_automation_kinds_and_look_around_toggle_are_rejected(env):
    """固定种类与四处看看开关不能再新建；关闭值按存量事实忽略。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = _attach_test_workspace(await _create_instance(db, env))
        await db.commit()
        for kind in ("LOOK_AROUND", "MEMORY_UPKEEP"):
            with pytest.raises(BotError) as retired:
                await bot_service.create_automation(
                    db,
                    user=user,
                    instance=instance,
                    payload={
                        "request_id": f"retired-{uuid.uuid4().hex[:12]}",
                        "kind": kind,
                        "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
                    },
                )
            assert retired.value.code == "bot_automation_kind_retired"

        with pytest.raises(BotError) as toggle:
            await bot_service.update_instance(
                db,
                user=user,
                instance=instance,
                payload={
                    "request_id": f"look-on-{uuid.uuid4().hex[:12]}",
                    "revision": instance.revision,
                    "look_around_enabled": True,
                },
            )
        assert toggle.value.code == "bot_setting_retired"

        with pytest.raises(BotError) as created:
            await _create_instance(db, env, look_around_enabled=True)
        assert created.value.code == "bot_setting_retired"

        instance.look_around_enabled = True
        await db.commit()
        ignored = await bot_service.update_instance(
            db,
            user=user,
            instance=instance,
            payload={
                "request_id": f"look-off-{uuid.uuid4().hex[:12]}",
                "revision": instance.revision,
                "look_around_enabled": False,
            },
        )
        assert ignored.look_around_enabled is True
        assert await BotRepository(db).list_automations(str(instance.id)) == []


@pytest.mark.asyncio
async def test_memory_maintenance_runs_only_with_confirmed_candidates(env, monkeypatch):
    """没有新增已确认候选时不创建事项或运行；有候选时零工具起跑并生成待审修订。"""
    calls: list[str] = []

    async def unexpected_authorize(*args, **kwargs):
        calls.append("authorize_run")
        raise AssertionError("memory maintenance must not request a Plane grant")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_run", unexpected_authorize)
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 0
        assert summary["skipped"] == 1
        await db.refresh(plan)
        assert plan.last_status == "no_candidates"
        assert plan.last_run_at is not None
        assert await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50) == []

        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="偏好：先给结论再给依据",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        assert calls == []
        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        assert [(item.source, item.status) for item in items] == [("MEMORY_UPKEEP", "IN_PROGRESS")]
        run = await db.scalar(select(AgentRun).where(AgentRun.id == items[0].run_id))
        assert run is not None and run.run_type == "bot"
        created = await bot_service.created_item_payload(db, item=items[0])
        checked_through = coerce_any_to_utc_datetime(created["maintenance"]["checked_through"])
        assert checked_through is not None

        candidates, _watermark = await bot_memory_service.list_maintenance_candidates(
            db, instance_id=str(instance.id), since=plan.created_at, until=utc_now_naive()
        )
        assert [candidate["kind"] for candidate in candidates] == ["memory_revision"]
        prompt = await bot_memory_service.build_upkeep_prompt(db, instance=instance, candidates=candidates)
        assert "偏好：先给结论再给依据" in prompt
        assert "启用者写入记忆修订" in prompt

        run.status = "completed"
        run.finished_at = utc_now_naive()
        await db.commit()
        await bot_service.complete_item(
            db,
            item=items[0],
            run=run,
            envelope=None,
            summary="偏好：先给结论再给依据\n- 约定：周报周五发出",
        )
        await db.commit()
        state = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert state["content"] == "偏好：先给结论再给依据"
        assert state["pending_review_revision"] == 2
        await db.refresh(plan)
        assert plan.last_run_at == checked_through.replace(tzinfo=None)

        # 待审修订没有确认前不再产出新修订，避免覆盖用户正在审阅的差异。
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 0
        await db.refresh(plan)
        assert plan.last_status == "review_pending"
        assert len(await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)) == 1

        await bot_memory_service.acknowledge_memory_review(
            db,
            instance=instance,
            user=user,
            revision=2,
            request_id=f"review-{uuid.uuid4().hex[:12]}",
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        assert len(await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)) == 2
        candidates, _watermark = await bot_memory_service.list_maintenance_candidates(
            db, instance_id=str(instance.id), since=checked_through.replace(tzinfo=None), until=utc_now_naive()
        )
        assert [candidate["kind"] for candidate in candidates] == ["memory_review"]
        prompt = await bot_memory_service.build_upkeep_prompt(db, instance=instance, candidates=candidates)
        assert "记忆修订 2 审阅：接受" in prompt


@pytest.mark.asyncio
async def test_memory_maintenance_keeps_candidates_until_run_succeeds(env):
    """维护运行失败时水位不推进，同一候选留到下次检查。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="偏好：先给结论",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        run = await db.scalar(select(AgentRun).where(AgentRun.id == items[0].run_id))
        run.status = "failed"
        run.finished_at = utc_now_naive()
        await db.commit()
        await bot_service.fail_item(
            db,
            item=items[0],
            run=run,
            error_code="run_failed",
            error_message="模型不可用",
        )
        await db.commit()
        await db.refresh(plan)
        assert plan.last_run_at is None
        assert plan.last_status == "failed"

        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        assert len(await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)) == 2


@pytest.mark.asyncio
async def test_memory_maintenance_identical_output_creates_no_revision(env):
    """整理产出与当前生效记忆一致时不创建待审修订，水位照常推进。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="当前记忆",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        run = await db.scalar(select(AgentRun).where(AgentRun.id == items[0].run_id))
        run.status = "completed"
        run.finished_at = utc_now_naive()
        await db.commit()
        await bot_service.complete_item(db, item=items[0], run=run, envelope=None, summary="当前记忆")
        await db.commit()

        revisions = await BotRepository(db).list_memory_revisions(str(instance.id))
        assert [row.author_kind for row in revisions] == ["owner"]
        state = await bot_memory_service.read_memory(db, instance=instance, user=user)
        assert state["pending_review_revision"] == 0
        await db.refresh(plan)
        assert plan.last_run_at is not None


@pytest.mark.asyncio
async def test_memory_maintenance_plan_is_hidden_and_read_only(env):
    """维护计划不出现在业务自动化列表，也不能通过自动化接口修改、删除或立即运行。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = _attach_test_workspace(await _create_instance(db, env, memory_upkeep_enabled=True))
        await db.commit()
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        assert await bot_service.list_automations(db, instance=instance) == []

        for call in (
            bot_service.update_automation(
                db,
                user=user,
                instance=instance,
                automation=plan,
                payload={"request_id": f"plan-update-{uuid.uuid4().hex[:12]}", "enabled": False},
            ),
            bot_service.delete_automation(db, user=user, instance=instance, automation=plan),
            bot_service.run_automation_now(
                db,
                user=user,
                instance=instance,
                automation=plan,
                request_id=f"plan-run-{uuid.uuid4().hex[:12]}",
            ),
        ):
            with pytest.raises(BotError) as refused:
                await call
            assert refused.value.code == "bot_automation_kind_retired"
        assert await BotRepository(db).get_automation(str(plan.id)) is not None
        assert await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50) == []


@pytest.mark.asyncio
async def test_incremental_discovery_merges_recent_findings_and_drops_empty_results(env):
    """事件自动化在发现实例上只保留只读发现：空结果不写结果事件，近期重复发现合并。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        envelope = {
            "schema": "plane-agent-result.v1",
            "task": "research.topic_patrol",
            "run_id": "bot:test",
            "summary": "建议检查阶段材料",
            "findings": [{"title": "材料缺失", "evidence_refs": ["stage:1"], "confidence": 0.9}],
        }

        async def _event_item(owner: BotInstance, label: str) -> tuple[BotItem, AgentRun]:
            item = await bot_service.create_item(
                db,
                instance=owner,
                source="EVENT",
                title=label,
                intent=None,
                requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
                request_id=f"event-{uuid.uuid4().hex[:12]}",
            )
            return item, await _create_pending_run(db, env)

        first, first_run = await _event_item(instance, "增量发现 1")
        await bot_service.complete_item(
            db,
            item=first,
            run=first_run,
            envelope=envelope,
            summary="建议检查阶段材料",
        )
        await db.commit()
        assert first.closed_reason == "completed"
        assert first.result["kind"] == "finding"
        assert "item.result" in await _events(db, str(first.id))

        duplicate, duplicate_run = await _event_item(instance, "增量发现 2")
        await bot_service.complete_item(
            db,
            item=duplicate,
            run=duplicate_run,
            envelope={**envelope, "run_id": "bot:other"},
            summary="建议检查阶段材料",
        )
        await db.commit()
        assert duplicate.closed_reason == "superseded"
        assert "item.result" not in await _events(db, str(duplicate.id))

        quiet, quiet_run = await _event_item(instance, "增量发现 3")
        await bot_service.complete_item(
            db,
            item=quiet,
            run=quiet_run,
            envelope={**envelope, "findings": [], "summary": "没有风险"},
            summary="没有风险",
        )
        await db.commit()
        assert quiet.closed_reason == "completed"
        assert quiet.summary == "未发现需要处理的问题"
        assert quiet.result.get("kind") is None
        assert "item.result" not in await _events(db, str(quiet.id))

        fresh, fresh_run = await _event_item(instance, "增量发现 4")
        await bot_service.complete_item(
            db,
            item=fresh,
            run=fresh_run,
            envelope={
                **envelope,
                "run_id": "bot:fresh",
                "findings": [{"title": "阶段逾期", "evidence_refs": ["stage:2"], "confidence": 0.8}],
            },
            summary="阶段逾期",
        )
        await db.commit()
        assert fresh.closed_reason == "completed"
        assert "item.result" in await _events(db, str(fresh.id))

        # 人工派发按用户请求给出结果，不受发现去重影响。
        dispatched = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="人工检查",
            intent="人工检查",
            requester={"kind": "user", "uid": env.uid, "label": "用户"},
            request_id=f"dispatch-{uuid.uuid4().hex[:12]}",
        )
        await bot_service.complete_item(
            db,
            item=dispatched,
            run=await _create_pending_run(db, env),
            envelope={**envelope, "run_id": "bot:dispatch", "findings": []},
            summary="没有风险",
        )
        await db.commit()
        assert dispatched.closed_reason == "completed"
        assert "item.result" in await _events(db, str(dispatched.id))

        # 不声明发现结果的实例仍按普通事件运行写结果。
        report_instance = await _create_team_instance(db, env, member_uids=[env.uid])
        snapshot = dict(report_instance.manifest_snapshot or {})
        capabilities = dict(snapshot.get("capabilities") or {})
        capabilities["result_kind"] = "report"
        report_instance.manifest_snapshot = {**snapshot, "capabilities": capabilities}
        await db.commit()
        report_item, report_run = await _event_item(report_instance, "事件运行")
        await bot_service.complete_item(
            db,
            item=report_item,
            run=report_run,
            envelope={**envelope, "run_id": "bot:report", "findings": []},
            summary="没有风险",
        )
        await db.commit()
        assert report_item.closed_reason == "completed"
        assert report_item.result.get("kind") is None
        assert "item.result" in await _events(db, str(report_item.id))


@pytest.mark.asyncio
async def test_memory_maintenance_item_cannot_be_rerun(env):
    """维护事项不能重跑：重跑会绕过候选门槛、覆盖待审修订并回退水位。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"upkeep-{uuid.uuid4().hex[:12]}",
            status="CLOSED",
        )
        item.closed_reason = "completed"
        item.closed_at = utc_now_naive()
        await db.commit()

        with pytest.raises(BotError) as refused:
            await bot_service.rerun_item(
                db,
                user=user,
                item=item,
                request_id=f"rerun-{uuid.uuid4().hex[:12]}",
            )
        assert refused.value.code == "bot_automation_kind_retired"
        assert len(await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)) == 1
        assert await BotRepository(db).list_memory_revisions(str(instance.id)) == []

        # 没有维护检查记录的存量在途事项完成时不推进水位，候选留到下次检查。
        await bot_memory_service.apply_upkeep_output(db, item=item, text="整理后的记忆")
        await db.commit()
        await db.refresh(plan)
        assert plan.last_run_at is None
        assert [row.author_kind for row in await BotRepository(db).list_memory_revisions(str(instance.id))] == [
            "upkeep"
        ]


@pytest.mark.asyncio
async def test_paused_legacy_maintenance_plan_resumes_under_instance_toggle(env):
    """升级前被暂停的维护计划在实例开关开启时恢复领取；开关关闭时保持停用。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="偏好：先给结论",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        plan.enabled = False
        plan.next_run_at = None
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 0
        await db.refresh(plan)
        assert plan.enabled is True
        assert plan.next_run_at is not None

        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1

        off = await _create_team_instance(db, env, member_uids=[env.uid], memory_upkeep_enabled=True)
        off.memory_upkeep_enabled = False
        paused = next(
            row for row in await BotRepository(db).list_automations(str(off.id)) if row.kind == "MEMORY_UPKEEP"
        )
        paused.enabled = False
        paused.next_run_at = None
        await db.commit()
        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 0
        await db.refresh(paused)
        assert paused.enabled is False
        assert paused.next_run_at is None


@pytest.mark.asyncio
async def test_workspace_publish_ignores_retired_look_around_field(env, monkeypatch):
    """旧 Plane 客户端上架时仍带四处看看字段：整单成功，实例不再开启四处看看。"""
    workspace_id = str(uuid.uuid4())
    binding_state: dict[str, object] = {"binding": None}

    async def fake_management(_db, *, user, workspace_id, instance_id=None):
        binding = binding_state["binding"]
        return {
            "workspace": {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "workspace_name": "Lab",
                "feature_enabled": True,
            },
            "can_manage": True,
            "members": [{"id": str(env.user_id), "display_name": "Owner"}],
            "bindings": [binding] if binding else [],
        }

    async def fake_command(_db, *, user, workspace_id, payload):
        action = str(payload["action"])
        if action == "publish":
            binding_state["binding"] = {
                "instance_id": str(payload["instance_id"]),
                "status": "PENDING",
                "revision": 1,
                "ask_scope": payload.get("ask_scope", "members"),
                "ask_user_ids": list(payload.get("ask_user_ids") or []),
            }
        elif action == "activate":
            binding_state["binding"]["status"] = "ACTIVE"
            binding_state["binding"]["revision"] = 2
        else:
            raise AssertionError(action)
        return {"binding": binding_state["binding"]}

    async def no_sync(*args, **kwargs):
        return None

    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "workspace_management", fake_management)
    monkeypatch.setattr(bot_workspace_service.plane_bot_client, "execute_workspace_command", fake_command)
    monkeypatch.setattr(bot_workspace_service.bot_service, "sync_instance_subscriptions", no_sync)
    async with env.factory() as db:
        user = await _user(db, env)
        await _link_plane_workspace(db, user, workspace_id)
        published = await bot_workspace_service.publish_workspace_bot(
            db,
            user=user,
            workspace_id=workspace_id,
            payload={
                "request_id": f"publish-{uuid.uuid4().hex[:16]}",
                "expected_revision": 0,
                "bot_slug": env.slug,
                "ask_scope": "members",
                "ask_user_ids": [],
                "look_around_enabled": True,
            },
        )
        instance_id = str(published["instance"]["instance_id"])
        instance = await BotRepository(db).get_instance(instance_id)
        assert instance is not None and instance.look_around_enabled is False
        assert await BotRepository(db).list_automations(instance_id) == []


@pytest.mark.asyncio
async def test_memory_maintenance_candidates_carry_confirmed_feedback_and_skip_auto_execution(env):
    """候选带上被退回内容与抽检事项标题；无人值守自动执行的提案不算用户确认。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        since = utc_now_naive()
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="当前记忆",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理",
            intent=None,
            requester={"kind": "bot", "uid": env.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"upkeep-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_memory_service.apply_upkeep_output(db, item=item, text="建议删除全部内容")
        await db.commit()
        await bot_memory_service.acknowledge_memory_review(
            db,
            instance=instance,
            user=user,
            revision=2,
            request_id=f"review-{uuid.uuid4().hex[:12]}",
            accepted=False,
        )
        dispatched = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="检查本周变化",
            intent="检查本周变化",
            requester={"kind": "user", "uid": env.uid, "label": "用户"},
            request_id=f"dispatch-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_observability_service.record_dispatch_sample(
            db,
            user=user,
            item_id=str(dispatched.id),
            payload={
                "request_id": f"sample-{uuid.uuid4().hex[:12]}",
                "label": "inaccurate",
                "reason_code": "wrong_scope",
            },
        )
        now = utc_now_naive()
        attempt_ids: dict[str, str] = {}
        for accept_request_id in ("auto-accept:proposal-1", "accept-1"):
            proposal_id = f"proposal-{uuid.uuid4().hex[:12]}"
            attempt_ids[accept_request_id] = proposal_id
            db.add(
                BotExecutionAttempt(
                    id=str(uuid.uuid4()),
                    workspace_id=str(uuid.uuid4()),
                    instance_id=str(instance.id),
                    item_id=str(dispatched.id),
                    run_id=str(uuid.uuid4()),
                    proposal_row_id=str(uuid.uuid4()),
                    proposal_id=proposal_id,
                    operation_id=f"op-{uuid.uuid4().hex[:12]}",
                    operation_fingerprint="f" * 64,
                    accept_request_id=accept_request_id,
                    status="COMMITTED",
                    attempts=1,
                    next_attempt_at=now,
                    last_error="",
                    created_at=now,
                    updated_at=now,
                )
            )
        await db.commit()

        candidates, _watermark = await bot_memory_service.list_maintenance_candidates(
            db, instance_id=str(instance.id), since=since, until=utc_now_naive()
        )
        by_kind: dict[str, list[dict]] = {}
        for candidate in candidates:
            by_kind.setdefault(candidate["kind"], []).append(candidate)
        assert [candidate["revision"] for candidate in by_kind["memory_review"]] == [2]
        assert by_kind["memory_review"][0]["accepted"] is False
        assert "建议删除全部内容" in by_kind["memory_review"][0]["rejected_excerpt"]
        assert by_kind["dispatch_sample"][0]["title"] == "检查本周变化"
        assert [candidate["proposal_id"] for candidate in by_kind["execution_result"]] == [attempt_ids["accept-1"]]
        prompt = await bot_memory_service.build_upkeep_prompt(db, instance=instance, candidates=candidates)
        assert "被退回的内容：建议删除全部内容" in prompt
        assert "事项「检查本周变化」" in prompt
        # 抽检样本对事项是 RESTRICT 外键，执行尝试不随实例级联删除；用例结束前清掉自己创建的行。
        await db.execute(delete(BotExecutionAttempt).where(BotExecutionAttempt.instance_id == str(instance.id)))
        await db.execute(delete(BotDispatchSample).where(BotDispatchSample.item_id == str(dispatched.id)))
        await db.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "full_text",
    [
        "整理后的记忆：" + "甲" * 3000,
        json.dumps(
            {
                "schema": "plane-agent-result.v1",
                "task": "research.topic_patrol",
                "run_id": "bot:1",
                "summary": "短摘要",
                "findings": [],
                "report": {"markdown": "乙" * 3000},
            },
            ensure_ascii=False,
        ),
    ],
    ids=["plain", "envelope"],
)
async def test_memory_maintenance_revision_keeps_full_output_beyond_summary_limit(env, full_text):
    """维护产出的待审修订保留完整正文，不受事项摘要长度限制。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="当前记忆",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        run = await db.scalar(select(AgentRun).where(AgentRun.id == items[0].run_id))
        message = Message(
            conversation_id=run.conversation_id,
            role="assistant",
            content=full_text,
            run_id=str(run.id),
        )
        db.add(message)
        await db.flush()
        run.output_message_id = message.id
        run.status = "completed"
        run.finished_at = utc_now_naive()
        await db.commit()

        await bot_run_service.project_bot_run(db, item=items[0])
        await db.commit()

        revisions = await BotRepository(db).list_memory_revisions(str(instance.id))
        assert revisions[0].author_kind == "upkeep"
        assert revisions[0].content == full_text
        assert len(items[0].summary or "") <= 2000


@pytest.mark.asyncio
async def test_memory_maintenance_on_weekly_report_role_writes_pending_revision(env):
    """周报角色实例的记忆维护不经过周报信封校验，整理产出直接成为待审修订。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await _create_instance(db, env, memory_upkeep_enabled=True)
        snapshot = dict(instance.manifest_snapshot or {})
        capabilities = dict(snapshot.get("capabilities") or {})
        capabilities["roles"] = ["research.weekly_report"]
        instance.manifest_snapshot = {**snapshot, "capabilities": capabilities}
        plan = next(
            row for row in await BotRepository(db).list_automations(str(instance.id)) if row.kind == "MEMORY_UPKEEP"
        )
        await bot_memory_service.write_memory(
            db,
            instance=instance,
            user=user,
            content="当前记忆",
            request_id=f"memory-{uuid.uuid4().hex[:12]}",
        )
        plan.next_run_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

        summary = await bot_scheduler.claim_and_run_memory_maintenance(limit=5)
        assert summary["started"] == 1
        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)], limit=50)
        run = await db.scalar(select(AgentRun).where(AgentRun.id == items[0].run_id))
        message = Message(
            conversation_id=run.conversation_id,
            role="assistant",
            content="整理后的记忆",
            run_id=str(run.id),
        )
        db.add(message)
        await db.flush()
        run.output_message_id = message.id
        run.status = "completed"
        run.finished_at = utc_now_naive()
        await db.commit()

        await bot_run_service.project_bot_run(db, item=items[0])
        await db.commit()

        assert items[0].status == "CLOSED"
        assert items[0].closed_reason == "completed"
        revisions = await BotRepository(db).list_memory_revisions(str(instance.id))
        assert revisions[0].author_kind == "upkeep"
        assert revisions[0].content == "整理后的记忆"
