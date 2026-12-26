"""常驻 Bot M5：声明回填、旧计划导入与观测的真实 PostgreSQL 语义。"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from loguru import logger as loguru_logger
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from yuxi.services import bot_observability_service, bot_scheduler, bot_service
from yuxi.services.bot_backfill import run_backfill
from yuxi.services.bot_errors import BotError
from yuxi.repositories.bot_import_repository import BotImportRepository
from yuxi.storage.postgres.manager import pg_manager
from yuxi.storage.postgres.models_business import (
    Agent,
    AgentRun,
    BotAlertState,
    BotAutomation,
    BotDispatchSample,
    BotInstance,
    BotItem,
    BotItemEvent,
    BotOutboxCall,
    BotPlanImport,
    BotPlanImportRequest,
    PlaneAccountLink,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件直接创建隔离 Schema，不依赖运行中的 API。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建沙盒。"""


class _SessionManager:
    """让后台观测循环使用测试引擎，避免跨事件循环复用连接池。"""

    def __init__(self, factory):
        self.factory = factory

    @asynccontextmanager
    async def get_async_session_context(self):
        async with self.factory() as db:
            yield db


def _declaration() -> dict:
    return {
        "schema": "synlora-bot-manifest.v2",
        "purpose": "巡检回看窗口内有事件的研究链。",
        "avatar": {"kind": "builtin", "key": "patrol-owl"},
        "category": "patrol",
        "surfaces": ["dispatch", "automation"],
        "capabilities": {"requires_tools": ["research.read"], "result_kind": "report"},
        "automation_defaults": {
            "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
            "params_schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "lookback_days": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 30,
                        "default": 7,
                    }
                },
            },
        },
        "unattended_approved": True,
    }


@pytest_asyncio.fixture
async def env(monkeypatch):
    """独立用户、账户绑定和已批准 Bot；所有新增表走真实 PostgreSQL。"""
    monkeypatch.setenv("SYNLORA_BOTS_ENABLED", "true")
    engine = create_async_engine(os.environ["POSTGRES_URL"], poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    manager = _SessionManager(factory)
    monkeypatch.setattr(pg_manager, "get_async_session_context", manager.get_async_session_context)
    suffix = uuid.uuid4().hex[:10]
    uid1 = f"m5-user-a-{suffix}"
    uid2 = f"m5-user-b-{suffix}"
    slug = f"m5-bot-{suffix}"
    workspace_id = str(uuid.uuid4())
    plane_user_1 = str(uuid.uuid4())
    plane_user_2 = str(uuid.uuid4())

    async with factory() as db:
        user1 = User(username=uid1, uid=uid1, password_hash="test", role="user")
        user2 = User(username=uid2, uid=uid2, password_hash="test", role="user")
        db.add_all([user1, user2])
        await db.flush()
        bot = Agent(
            slug=slug,
            backend_id="ChatbotAgent",
            name="迁移测试 Bot",
            description="测试用 Bot。",
            config_json={"context": {}, "bot": _declaration()},
            share_config={
                "version": 2,
                "read_scope": {
                    "access_level": "user",
                    "department_ids": [],
                    "user_uids": [uid1, uid2],
                },
                "manage_scope": None,
            },
            is_default=False,
            is_subagent=False,
            created_by=uid1,
            updated_by=uid1,
        )
        db.add(bot)
        db.add(
            PlaneAccountLink(
                account_link_id=f"link-{suffix}",
                plane_workspace_id=workspace_id,
                plane_user_id=plane_user_1,
                synlora_user_id=user1.id,
                synlora_username=uid1,
            )
        )
        await db.commit()
        user1_id, user2_id = user1.id, user2.id

    try:
        yield SimpleNamespace(
            factory=factory,
            uid1=uid1,
            uid2=uid2,
            user1_id=user1_id,
            user2_id=user2_id,
            slug=slug,
            workspace_id=workspace_id,
            plane_user_1=plane_user_1,
            plane_user_2=plane_user_2,
        )
    finally:
        async with factory() as db:
            await db.execute(delete(BotDispatchSample))
            await db.execute(delete(BotItemEvent))
            await db.execute(delete(BotItem).where(BotItem.instance_id.in_(select(BotInstance.id))))
            await db.execute(delete(BotPlanImport))
            await db.execute(delete(BotAutomation))
            await db.execute(delete(BotInstance).where(BotInstance.owner_uid.in_([uid1, uid2])))
            await db.execute(delete(AgentRun).where(AgentRun.uid.in_([uid1, uid2])))
            await db.execute(delete(BotOutboxCall))
            await db.execute(delete(BotPlanImportRequest))
            await db.execute(delete(BotAlertState))
            await db.execute(delete(PlaneAccountLink).where(PlaneAccountLink.plane_workspace_id == workspace_id))
            await db.execute(delete(Agent).where(Agent.slug == slug))
            await db.execute(delete(User).where(User.uid.in_([uid1, uid2])))
            await db.commit()
        await engine.dispose()


def _plan(env, *, creator: str, params: dict | None = None, plan_id: str | None = None) -> dict:
    """构造与 Plane 导出完全同构的旧计划载荷。"""
    payload = {
        "schema": "bot-plan-import.v1",
        "plan_id": plan_id or str(uuid.uuid4()),
        "idempotency_key": "",
        "plane_workspace_id": env.workspace_id,
        "workspace_slug": "m5-lab",
        "creator_plane_user_id": creator,
        "bot_slug": env.slug,
        "schedule": {"every": "daily", "at": "08:00", "timezone": "Asia/Shanghai"},
        "params": params if params is not None else {"lookback_days": 7},
        "enabled": True,
    }
    payload["idempotency_key"] = f"legacy-plan-{payload['plan_id']}"
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    payload["source_digest"] = hashlib.sha256(encoded).hexdigest()
    return payload


def _with_digest(payload: dict) -> dict:
    """按修改后的载荷重算稳定摘要，避免把输入错误当成业务冲突。"""
    body = {key: value for key, value in payload.items() if key != "source_digest"}
    payload["source_digest"] = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return payload


async def _user(db, uid: str) -> User:
    return await db.scalar(select(User).where(User.uid == uid))


async def _count(db, model, *criteria) -> int:
    statement = select(func.count(model.id))
    if criteria:
        statement = statement.where(*criteria)
    return int(await db.scalar(statement) or 0)


@pytest.mark.asyncio
async def test_backfill_dry_run_apply_and_idempotent_replay(env):
    """dry-run 不写，apply 只补缺失项，重复执行保持声明不变。"""
    suffix = uuid.uuid4().hex[:8]
    async with env.factory() as db:
        owner = await _user(db, env.uid1)
        agent = Agent(
            slug=f"legacy-backfill-{suffix}",
            backend_id="ChatbotAgent",
            name="回填测试",
            description="",
            icon=None,
            config_json={"context": {}, "installed_from": "old-template"},
            share_config={
                "version": 2,
                "read_scope": {"access_level": "user", "department_ids": [], "user_uids": [env.uid1]},
                "manage_scope": None,
            },
            is_default=False,
            is_subagent=False,
            created_by=env.uid1,
            updated_by=env.uid1,
        )
        db.add(agent)
        await db.commit()

        dry = await run_backfill(db, dry_run=True, limit=200)
        item = next(row for row in dry["items"] if row["agent_id"] == agent.slug)
        assert item["action"] == "would_update"
        await db.refresh(agent)
        assert "bot" not in agent.config_json

        applied = await run_backfill(db, dry_run=False, limit=200)
        item = next(row for row in applied["items"] if row["agent_id"] == agent.slug)
        assert item["action"] == "updated"
        await db.refresh(agent)
        declaration = agent.config_json["bot"]
        assert declaration["purpose"] == "回填测试"
        assert declaration["purpose_pending"] is True
        assert declaration["surfaces"] == ["dispatch"]
        assert "template" not in declaration
        assert agent.config_json["installed_from"] == "old-template"

        replay = await run_backfill(db, dry_run=False, limit=200)
        item = next(row for row in replay["items"] if row["agent_id"] == agent.slug)
        assert item["action"] == "unchanged"
        await db.execute(delete(Agent).where(Agent.id == agent.id))
        await db.commit()
        del owner


@pytest.mark.asyncio
async def test_import_partial_retry_and_no_duplicate_instances(env):
    """批次内可部分成功；补绑定后重试只补失败项，重复请求不新增实例或自动化。"""
    async with env.factory() as db:
        plan_ok = _plan(env, creator=env.plane_user_1)
        plan_wait = _plan(env, creator=env.plane_user_2)
        first = await bot_service.import_plans(
            db,
            request_id="m5-import-batch-0001",
            plans=[plan_ok, plan_wait],
        )
        by_id = {item["plan_id"]: item for item in first["results"]}
        assert by_id[plan_ok["plan_id"]]["status"] == "imported", by_id[plan_ok["plan_id"]]
        assert by_id[plan_wait["plan_id"]] == {
            **by_id[plan_wait["plan_id"]],
            "status": "needs_attention",
            "reason_code": "creator_unresolved",
        }
        assert await _count(db, BotInstance) == 1
        assert await _count(db, BotAutomation) == 1
        assert await _count(db, BotPlanImport) == 1
        assert await _count(db, AgentRun) == 0
        assert await _count(db, BotItem) == 0
        first_instance_id = by_id[plan_ok["plan_id"]]["instance_id"]

        user2 = await _user(db, env.uid2)
        db.add(
            PlaneAccountLink(
                account_link_id=f"link-{uuid.uuid4().hex}",
                plane_workspace_id=env.workspace_id,
                plane_user_id=env.plane_user_2,
                synlora_user_id=user2.id,
                synlora_username=user2.uid,
            )
        )
        await db.commit()

        retry = await bot_service.import_plans(
            db,
            request_id="m5-import-batch-0002",
            plans=[plan_wait],
        )
        assert retry["results"][0]["status"] == "imported"
        assert await _count(db, BotInstance) == 2
        assert await _count(db, BotAutomation) == 2
        assert await _count(db, BotPlanImport) == 2

        duplicate = await bot_service.import_plans(
            db,
            request_id="m5-import-batch-0003",
            plans=[plan_wait],
        )
        assert duplicate["results"][0]["status"] == "imported"
        assert duplicate["results"][0]["created"] is False
        assert await _count(db, BotInstance) == 2
        assert await _count(db, BotAutomation) == 2

        replay = await bot_service.import_plans(
            db,
            request_id="m5-import-batch-0002",
            plans=[plan_wait],
        )
        assert replay == retry
        assert first_instance_id


@pytest.mark.asyncio
async def test_import_conflicts_are_stable_and_atomic(env):
    """幂等键冲突、作用域冲突与参数失败都不留下半成品。"""
    async with env.factory() as db:
        plan = _plan(env, creator=env.plane_user_1)
        imported = await bot_service.import_plans(
            db,
            request_id="m5-import-conflict-0001",
            plans=[plan],
        )
        assert imported["results"][0]["status"] == "imported", imported["results"][0]

        conflicting = {**plan, "plan_id": str(uuid.uuid4()), "params": {"lookback_days": 8}}
        conflicting["idempotency_key"] = f"legacy-plan-{conflicting['plan_id']}"
        _with_digest(conflicting)
        duplicate_key = await bot_service.import_plans(
            db,
            request_id="m5-import-conflict-0002",
            plans=[_with_digest({**conflicting, "idempotency_key": plan["idempotency_key"]})],
        )
        assert duplicate_key["results"][0]["status"] == "conflict"
        assert duplicate_key["results"][0]["reason_code"] == "idempotency_conflict"

        async with env.factory() as other_db:
            owner2 = await _user(other_db, env.uid2)
            other_db.add(
                PlaneAccountLink(
                    account_link_id=f"link-{uuid.uuid4().hex}",
                    plane_workspace_id=env.workspace_id,
                    plane_user_id=env.plane_user_2,
                    synlora_user_id=owner2.id,
                    synlora_username=owner2.uid,
                )
            )
            await other_db.commit()
            other_plan = _plan(env, creator=env.plane_user_2, params={"unknown": 1})
            before_instances = await _count(other_db, BotInstance)
            invalid = await bot_service.import_plans(
                other_db,
                request_id="m5-import-conflict-0003",
                plans=[other_plan],
            )
            assert invalid["results"][0]["status"] == "needs_attention"
            assert invalid["results"][0]["reason_code"] == "bot_automation_invalid"
            assert await _count(other_db, BotInstance) == before_instances
            assert await _count(other_db, BotAutomation) == 1
            del owner2

        mismatch = await bot_service.import_plans(
            db,
            request_id="m5-import-conflict-0004",
            plans=[_with_digest({**plan, "params": {"lookback_days": 9}})],
        )
        assert mismatch["results"][0]["status"] == "conflict"
        assert mismatch["results"][0]["reason_code"] == "source_changed_after_import"

        with pytest.raises(BotError) as exc:
            await bot_service.import_plans(
                db,
                request_id="m5-import-conflict-0001",
                plans=[_plan(env, creator=env.plane_user_1)],
            )
        assert exc.value.code == "bot_request_conflict"


@pytest.mark.asyncio
async def test_import_integrity_error_is_isolated_and_leaves_no_half_product(env, monkeypatch):
    """单项持久化冲突只返回该项，不撤销既有成功项或留下半成品。"""
    async with env.factory() as db:
        first = _plan(env, creator=env.plane_user_1)
        user2 = await _user(db, env.uid2)
        db.add(
            PlaneAccountLink(
                account_link_id=f"link-{uuid.uuid4().hex}",
                plane_workspace_id=env.workspace_id,
                plane_user_id=env.plane_user_2,
                synlora_user_id=user2.id,
                synlora_username=user2.uid,
            )
        )
        await db.commit()
        second = _plan(env, creator=env.plane_user_2)
        original_add_import = BotImportRepository.add_import

        async def add_import(self, record):
            if record.plan_id == second["plan_id"]:
                raise IntegrityError("insert", {}, Exception("duplicate mapping"))
            return await original_add_import(self, record)

        monkeypatch.setattr(BotImportRepository, "add_import", add_import)
        result = await bot_service.import_plans(
            db,
            request_id="m5-import-conflict-0005",
            plans=[first, second],
        )

        by_id = {item["plan_id"]: item for item in result["results"]}
        assert by_id[first["plan_id"]]["status"] == "imported"
        assert by_id[second["plan_id"]]["status"] == "conflict"
        assert by_id[second["plan_id"]]["reason_code"] == "concurrent_conflict"
        assert await _count(db, BotInstance) == 1
        assert await _count(db, BotAutomation) == 1
        assert await _count(db, BotPlanImport) == 1


@pytest.mark.asyncio
async def test_rollback_and_reapply_preserve_mapping_and_history(env, monkeypatch):
    """回滚只暂停实例并禁用自动化；重试恢复复用同一实例和自动化。"""
    async with env.factory() as db:
        plan = _plan(env, creator=env.plane_user_1)
        imported = await bot_service.import_plans(
            db,
            request_id="m5-import-rollback-0001",
            plans=[plan],
        )
        result = imported["results"][0]
        mapping = await db.scalar(select(BotPlanImport).where(BotPlanImport.plan_id == plan["plan_id"]))
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == result["instance_id"]))
        automation = await db.scalar(select(BotAutomation).where(BotAutomation.id == result["automation_id"]))

        rolled = await bot_service.rollback_plans(
            db,
            request_id="m5-rollback-0001",
            plans=[
                {
                    "plan_id": plan["plan_id"],
                    "idempotency_key": plan["idempotency_key"],
                    "source_digest": plan["source_digest"],
                }
            ],
        )
        assert rolled["results"][0]["status"] == "rolled_back"
        await db.refresh(mapping)
        await db.refresh(instance)
        await db.refresh(automation)
        assert mapping.status == "ROLLED_BACK"
        assert instance.status == "PAUSED"
        assert automation.enabled is False and automation.next_run_at is None
        assert await _count(db, BotInstance) == 1
        assert await _count(db, BotAutomation) == 1

        bind_call = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
        bind_call.attempts = 9
        await db.commit()

        async def fail_bind(*_args, **_kwargs):
            raise BotError("plane_unavailable", "down")

        monkeypatch.setattr(bot_scheduler, "_execute_call", fail_bind)
        await bot_scheduler.process_outbox_calls(limit=100)
        await db.refresh(instance)
        assert instance.status == "PAUSED"
        db.expunge(bind_call)

        restored = await bot_service.import_plans(
            db,
            request_id="m5-import-rollback-0002",
            plans=[plan],
        )
        assert restored["results"][0]["status"] == "imported"
        assert restored["results"][0]["restored"] is True
        assert restored["results"][0]["instance_id"] == result["instance_id"]
        assert restored["results"][0]["automation_id"] == result["automation_id"]
        await db.refresh(mapping)
        await db.refresh(instance)
        await db.refresh(automation)
        assert mapping.status == "IMPORTED"
        assert instance.status == "PENDING_BINDING"
        assert automation.enabled is True and automation.next_run_at is not None
        assert await _count(db, BotPlanImport) == 1


def _instance(
    env,
    *,
    status: str,
    created_at,
    name: str = "测试实例",
    workspace_id: str | None = None,
) -> BotInstance:
    suffix = uuid.uuid4().hex
    workspace_id = workspace_id or env.workspace_id
    return BotInstance(
        id=str(uuid.uuid4()),
        bot_slug=env.slug,
        manifest_revision="a" * 64,
        manifest_snapshot=_declaration(),
        visibility="personal",
        scope_key=f"user:{env.uid1}",
        owner_uid=env.uid1,
        team_department_ids=[],
        team_user_uids=[],
        plane_workspace_id=workspace_id,
        plane_workspace_key=workspace_id,
        plane_workspace_slug="m5-lab",
        plane_ask_scope="members",
        plane_ask_user_ids=[],
        status=status,
        pending_binding_since=created_at if status == "PENDING_BINDING" else None,
        invalid_reason="",
        memory_enabled=True,
        look_around_enabled=False,
        memory_upkeep_enabled=False,
        concurrency_limit=2,
        daily_unattended_limit=20,
        display_name=name,
        display_avatar={"kind": "builtin", "key": "patrol-owl"},
        notification_config={},
        revision=1,
        creation_request_id=f"manual-{suffix}",
        creation_intent_hash="hash",
        created_at=created_at,
        updated_at=created_at,
    )


@pytest.mark.asyncio
async def test_metrics_and_pending_binding_alert_trigger_then_recover(env):
    """指标按实例/来源/无值守分类，告警触发与恢复只在状态变化时记录安全日志。"""
    now = utc_now_naive()
    async with env.factory() as db:
        pending = _instance(
            env,
            status="PENDING_BINDING",
            created_at=now - timedelta(hours=2),
            name="不得写入日志的实例名称",
        )
        active = _instance(
            env,
            status="ACTIVE",
            created_at=now - timedelta(days=1),
            name="运行实例",
            workspace_id=str(uuid.uuid4()),
        )
        db.add_all([pending, active])
        await db.flush()
        pending.updated_at = now - timedelta(minutes=1)

        run_ok = AgentRun(
            id=str(uuid.uuid4()),
            conversation_thread_id=str(uuid.uuid4()),
            runtime_scope_id="",
            agent_slug=env.slug,
            uid=env.uid1,
            status="completed",
            request_id=f"run-ok-{uuid.uuid4().hex}",
            run_type="bot",
            token_usage={
                "available": True,
                "total": {"input_tokens": 60, "output_tokens": 40, "total_tokens": 100},
            },
            finished_at=now - timedelta(minutes=5),
            created_at=now - timedelta(minutes=6),
        )
        run_ok.runtime_scope_id = run_ok.conversation_thread_id
        run_failed = AgentRun(
            id=str(uuid.uuid4()),
            conversation_thread_id=str(uuid.uuid4()),
            runtime_scope_id="",
            agent_slug=env.slug,
            uid=env.uid1,
            status="failed",
            request_id=f"run-failed-{uuid.uuid4().hex}",
            run_type="bot",
            token_usage={
                "available": True,
                "total": {"input_tokens": 30, "output_tokens": 20, "total_tokens": 50},
            },
            finished_at=now - timedelta(minutes=3),
            created_at=now - timedelta(minutes=4),
        )
        run_failed.runtime_scope_id = run_failed.conversation_thread_id
        db.add_all([run_ok, run_failed])
        await db.flush()

        items = [
            BotItem(
                id=str(uuid.uuid4()),
                instance_id=pending.id,
                status="NEEDS_YOU",
                source="DISPATCH",
                title="需要抽检",
                intent="不得进入日志的正文",
                requester={"kind": "user", "uid": env.uid1, "plane_user_id": None, "label": "用户"},
                run_id=run_ok.id,
                run_status="completed",
                evidence_refs=[],
                creation_request_id=f"item-{uuid.uuid4().hex}",
                created_at=now - timedelta(minutes=1),
                updated_at=now - timedelta(minutes=1),
            ),
            BotItem(
                id=str(uuid.uuid4()),
                instance_id=active.id,
                status="CLOSED",
                source="SCHEDULE",
                title="定时期运行",
                intent="定时任务",
                requester={"kind": "automation", "uid": env.uid1, "plane_user_id": None, "label": "定时"},
                run_id=run_failed.id,
                run_status="failed",
                evidence_refs=[],
                creation_request_id=f"item-{uuid.uuid4().hex}",
                created_at=now - timedelta(minutes=3),
                updated_at=now - timedelta(minutes=3),
            ),
        ]
        db.add_all(items)
        await db.flush()
        db.add_all(
            [
                BotItemEvent(
                    item_id=items[0].id,
                    instance_id=items[0].instance_id,
                    type="item.needs_you",
                    payload={},
                    created_at=now - timedelta(seconds=40),
                ),
                BotItemEvent(
                    item_id=items[0].id,
                    instance_id=items[0].instance_id,
                    type="item.answered",
                    payload={},
                    created_at=now - timedelta(seconds=10),
                ),
            ]
        )
        await db.commit()

        owner = await _user(db, env.uid1)
        sample = await bot_observability_service.record_dispatch_sample(
            db,
            user=owner,
            item_id=items[0].id,
            payload={
                "request_id": "m5-dispatch-sample-0001",
                "label": "accurate",
                "reason_code": "correct_bot",
            },
        )
        assert sample["item_id"] == items[0].id

        report = await bot_observability_service.collect_metrics(
            db,
            now=now,
            pending_threshold_seconds=3600,
        )
        assert report["metrics"]["item_status"]["NEEDS_YOU"] == 1
        assert report["metrics"]["run_failure_rate"] == 0.5
        assert report["metrics"]["decision_response"]["average_seconds"] == 30.0
        assert report["metrics"]["dispatch_accuracy"]["accuracy_rate"] == 1.0
        assert report["alerts"][0]["status"] == "FIRING"
        usage = {(row["instance_id"], row["source"]): row for row in report["metrics"]["model_usage"]}
        assert usage[(pending.id, "DISPATCH")]["unattended"] is False
        assert usage[(active.id, "SCHEDULE")]["unattended"] is True
        assert usage[(active.id, "SCHEDULE")]["total_tokens"] == 50

        messages: list[str] = []
        sink_id = loguru_logger.add(messages.append, format="{message}", level="INFO")
        try:
            await bot_observability_service.observe_once(now=now)
        finally:
            loguru_logger.remove(sink_id)
        state = await db.scalar(select(BotAlertState).where(BotAlertState.code == "bot_instance_pending_binding"))
        assert state.status == "FIRING"
        output = "\n".join(messages)
        assert "bot.alert.triggered" in output
        assert pending.id in output
        assert "不得写入日志的实例名称" not in output
        assert "不得进入日志的正文" not in output

        pending.status = "PAUSED"
        await db.commit()
        messages.clear()
        sink_id = loguru_logger.add(messages.append, format="{message}", level="INFO")
        try:
            await bot_observability_service.observe_once(now=now + timedelta(minutes=1))
        finally:
            loguru_logger.remove(sink_id)
        await db.refresh(state)
        assert state.status == "OK"
        assert "bot.alert.recovered" in "\n".join(messages)
