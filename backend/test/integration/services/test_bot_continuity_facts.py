"""持续协作事实层的真实 PostgreSQL 语义。"""

from __future__ import annotations

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_collaboration_service, bot_continuity_service, bot_service
from yuxi.services import bot_run_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.manager import PostgresManager
from yuxi.storage.postgres.models_business import (
    AgentRun,
    Base,
    BotActivity,
    BotCollaborationProposal,
    BotDecision,
    BotExecutionAttempt,
    BotInstance,
    BotItem,
    BotOutboxCall,
    BotThread,
    Conversation,
    Message,
    Project,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


class _SessionManager:
    """为 worker 钩子提供测试会话工厂。"""

    def __init__(self, factory):
        self.factory = factory

    @asynccontextmanager
    async def get_async_session_context(self):
        async with self.factory() as db:
            yield db


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用独立 Schema，不依赖运行中的 API。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """隔离 Schema 测试没有 HTTP 资源需要清理。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """隔离 Schema 测试没有 Sandbox 资源需要清理。"""


def _manager(engine) -> PostgresManager:
    """创建只操作测试 engine 的 manager。"""
    manager = object.__new__(PostgresManager)
    PostgresManager.__init__(manager)
    manager.async_engine = engine
    manager._initialized = True
    return manager


async def _create_run(
    db,
    *,
    env,
    status: str,
    execution_thread: str | None = None,
    conversation_id: int | None = None,
) -> AgentRun:
    """写入一个满足 Run shape 约束的测试运行。"""
    run_id = str(uuid.uuid4())
    thread_id = execution_thread or str(uuid.uuid4())
    run = AgentRun(
        id=run_id,
        conversation_thread_id=thread_id,
        runtime_scope_id=thread_id,
        agent_slug=env.bot_slug,
        uid=env.uid,
        status=status,
        request_id=f"run-{uuid.uuid4().hex}",
        source="bot",
        channel="web",
        origin_metadata={},
        conversation_id=conversation_id,
        run_type="bot",
        input_payload={},
        token_usage={},
    )
    db.add(run)
    await db.flush()
    return run


async def _create_item(db, *, env, run_id: str | None = None, status: str = "IN_PROGRESS") -> BotItem:
    """写入一个旧账本事项，供兼容投影与容量边界测试。"""
    item = BotItem(
        id=str(uuid.uuid4()),
        instance_id=str(env.instance_id),
        status=status,
        source="DISPATCH",
        title="持续协作事项",
        intent="检查当前事实",
        requester={"kind": "user", "uid": env.uid},
        run_id=run_id,
        evidence_refs=[],
        creation_request_id=f"item-{uuid.uuid4().hex}",
    )
    db.add(item)
    await db.flush()
    return item


def _proposal_row(
    *,
    env,
    proposal_id: str,
    run_id: str,
    expires_at: datetime,
) -> BotCollaborationProposal:
    """写入只用于入口守卫测试的提案引用。"""
    item_id = str(uuid.uuid4())
    return BotCollaborationProposal(
        id=str(uuid.uuid4()),
        workspace_id="workspace-test",
        instance_id=str(env.instance_id),
        item_id=item_id,
        run_id=run_id,
        contract_revision_id=str(uuid.uuid4()),
        contract_revision=1,
        proposal_id=proposal_id,
        proposal_version=1,
        capability_id="test.write",
        capability_version="1",
        action_key="write",
        target={},
        delivery={},
        input_digest="a" * 64,
        policy_revision="policy-test",
        catalog_revision="catalog-test",
        rule_version="rule-test",
        required_rules=[],
        actor_uid=env.uid,
        diff={},
        risk="low",
        reversible=True,
        status="PROPOSED",
        confirmation_digest="b" * 64,
        expires_at=expires_at,
    )


@pytest_asyncio.fixture
async def env():
    """真实 PostgreSQL 中创建独立 Schema 与最小 Bot 身份。"""
    schema = f"pytest_bot_facts_{uuid.uuid4().hex[:16]}"
    admin_engine = create_async_engine(os.environ["POSTGRES_URL"], pool_pre_ping=True)
    async with admin_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(
        os.environ["POSTGRES_URL"],
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    manager = _manager(engine)
    await manager.create_schema_version_table()
    await manager.record_schema_version("business", 27)
    await manager.upgrade_bot_continuity_schema()
    await manager.upgrade_bot_automation_schema()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    uid = f"fact-user-{uuid.uuid4().hex[:10]}"
    instance_id = str(uuid.uuid4())
    bot_slug = f"fact-bot-{uuid.uuid4().hex[:8]}"
    async with factory() as db:
        db.add(User(username=uid, uid=uid, password_hash="unused", role="user"))
        await db.flush()
        db.add(
            BotInstance(
                id=instance_id,
                bot_slug=bot_slug,
                manifest_revision="rev",
                manifest_snapshot={},
                visibility="personal",
                scope_key=f"user:{uid}",
                owner_uid=uid,
                status="ACTIVE",
                creation_request_id=f"instance-{uuid.uuid4().hex}",
                creation_intent_hash="intent",
            )
        )
        await db.commit()
    namespace = SimpleNamespace(
        factory=factory,
        engine=engine,
        schema=schema,
        uid=uid,
        instance_id=instance_id,
        bot_slug=bot_slug,
    )
    try:
        yield namespace
    finally:
        await engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


async def test_same_thread_multiple_turns_runs_and_wait_does_not_block(env) -> None:
    """等待 Run 不占容量，同一 Thread 可继续追加 Turn 与独立执行线程。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-main",
            title="持续协作",
        )
        turn1, _ = await bot_continuity_service.append_user_turn(
            db,
            thread=thread,
            actor_uid=env.uid,
            request_id="turn-1",
            intent="先分析当前事项",
        )
        turn2, brief2 = await bot_continuity_service.append_user_turn(
            db,
            thread=thread,
            actor_uid=env.uid,
            request_id="turn-2",
            intent="等待期间继续下一项",
        )
        assert brief2.digest
        waiting_run = await _create_run(db, env=env, status="interrupted")
        waiting_item = await _create_item(db, env=env, run_id=waiting_run.id, status="NEEDS_YOU")
        active_run = await _create_run(db, env=env, status="pending")
        active_item = await _create_item(db, env=env, run_id=active_run.id, status="IN_PROGRESS")
        await bot_continuity_service.link_run(
            db,
            run_id=waiting_run.id,
            thread=thread,
            trigger_source="USER_TURN",
            turn_id=turn1.id,
            task_id=waiting_item.id,
        )
        await bot_continuity_service.link_run(
            db,
            run_id=active_run.id,
            thread=thread,
            trigger_source="USER_TURN",
            turn_id=turn2.id,
            task_id=active_item.id,
        )
        assert await BotRepository(db).count_active_runs(env.instance_id) == 1
        background_run = await _create_run(db, env=env, status="completed")
        with pytest.raises(BotError, match="后台结果不能关联用户 Turn"):
            await bot_continuity_service.link_run(
                db,
                run_id=background_run.id,
                thread=thread,
                trigger_source="AUTOMATION",
                turn_id=turn2.id,
            )
        await bot_continuity_service.link_run(
            db,
            run_id=background_run.id,
            thread=thread,
            trigger_source="AUTOMATION",
            trigger_ref="schedule-1",
        )
        projection = await bot_continuity_service.get_thread_projection(
            db,
            thread=thread,
            viewer_uid=env.uid,
        )
        assert len(projection["turns"]) == 2
        assert projection["turns"][0]["turn_ref"]["brief"]["intent"] == "先分析当前事项"
        run_states = {row["run_id"]: row["status"] for row in projection["runs"]}
        assert run_states[waiting_run.id] == "interrupted"
        assert run_states[active_run.id] == "pending"
        assert run_states[background_run.id] == "completed"
        background_link = [row for row in projection["runs"] if row["run_id"] == background_run.id][0]
        assert background_link["turn_id"] is None
        await db.commit()

    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        with pytest.raises(IntegrityError):
            duplicate = AgentRun(
                id=str(uuid.uuid4()),
                conversation_thread_id=active_run.conversation_thread_id,
                runtime_scope_id=active_run.conversation_thread_id,
                agent_slug=instance.bot_slug,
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
            db.add(duplicate)
            await db.flush()
        await db.rollback()


async def test_duplicate_activity_and_immutable_finding(env) -> None:
    """活动按去重键只追加一次，发现必须有证据且数据库拒绝原地修改。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-activity",
        )
        first = await bot_continuity_service.record_activity(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            activity_type="run.linked",
            ref_kind="RUN",
            ref_id="run-1",
            dedup_key="event-1",
        )
        second = await bot_continuity_service.record_activity(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            activity_type="run.linked",
            ref_kind="RUN",
            ref_id="run-1",
            dedup_key="event-1",
        )
        assert first.seq == second.seq
        assert (
            await db.scalar(select(func.count(BotActivity.seq)).where(BotActivity.instance_id == env.instance_id)) == 1
        )
        with pytest.raises(BotError) as missing_evidence:
            await bot_continuity_service.record_finding(
                db,
                instance_id=env.instance_id,
                idempotency_key="finding-empty",
                evidence_refs=[],
                title="无证据发现",
                thread_id=thread.id,
            )
        assert missing_evidence.value.code == "bot_finding_evidence_required"
        finding = await bot_continuity_service.record_finding(
            db,
            instance_id=env.instance_id,
            idempotency_key="finding-1",
            evidence_refs=["chain:1"],
            title="任务已逾期",
            description="读取事实后得到的只读发现",
            subject={
                "provider": "plane",
                "kind": "chain",
                "object_id": "chain-1",
                "version": "v1",
            },
            thread_id=thread.id,
        )
        serialized = bot_continuity_service.serialize_finding(finding)
        assert serialized["finding_ref"]["finding_id"] == finding.id
        assert serialized["finding_ref"]["evidence_refs"] == ["chain:1"]
        columns = set(
            (
                await db.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = 'bot_findings'"
                    )
                )
            ).scalars()
        )
        assert {"command", "commands", "actions"}.isdisjoint(columns)
        await db.commit()

    async with env.factory() as db:
        with pytest.raises(DBAPIError):
            await db.execute(
                text("UPDATE bot_findings SET title = 'changed' WHERE id = :finding_id"),
                {"finding_id": finding.id},
            )
        await db.rollback()


async def test_concurrent_decision_only_one_success(env) -> None:
    """同一决定并发提交时行锁保证只成功一次，活动也只追加一次。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-decision",
        )
        decision = await bot_continuity_service.create_business_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            interaction_kind="TARGET",
            subject_kind="TARGET",
            subject_id="target-1",
            payload={"target_id": "target-1"},
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            request_id="decision-create",
            required_actor_uid=env.uid,
        )
        await db.commit()

    async def submit(request_id: str) -> str:
        async with env.factory() as db:
            try:
                await bot_continuity_service.resolve_business_decision(
                    db,
                    decision_id=decision.id,
                    actor_uid=env.uid,
                    expected_revision=1,
                    request_id=request_id,
                    action="ACCEPT",
                    resolution={"target_id": "target-1"},
                )
                return "ok"
            except BotError as exc:
                return exc.code

    results = await asyncio.gather(submit("submit-a"), submit("submit-b"))
    assert sorted(results) == ["bot_decision_already_resolved", "ok"]
    async with env.factory() as db:
        stored = await db.get(BotDecision, decision.id)
        assert stored.status == "ACCEPTED"
        assert stored.revision == 2
        assert stored.resolution_request_id in {"submit-a", "submit-b"}
        resolved_count = await db.scalar(
            select(func.count(BotActivity.seq)).where(
                BotActivity.instance_id == env.instance_id,
                BotActivity.activity_type == "decision.accepted",
                BotActivity.ref_id == decision.id,
            )
        )
        assert resolved_count == 1


@pytest.mark.parametrize("case", ["closed_run", "expired_decision"])
async def test_proposal_entry_rejects_without_attempt_or_outbox(env, case: str) -> None:
    """Run 关闭或决定过期时，接受入口不创建执行尝试或 outbox call。"""
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id=f"thread-proposal-{case}",
        )
        run = await _create_run(
            db,
            env=env,
            status="cancelled" if case == "closed_run" else "completed",
        )
        proposal_id = str(uuid.uuid4())
        proposal = _proposal_row(
            env=env,
            proposal_id=proposal_id,
            run_id=run.id,
            expires_at=utc_now_naive() + timedelta(hours=1),
        )
        db.add(proposal)
        await db.flush()
        decision = await bot_continuity_service.create_business_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            run_id=run.id,
            interaction_kind="PROPOSAL",
            subject_kind="PROPOSAL",
            subject_id=proposal.id,
            payload={"proposal_id": proposal_id, "proposal_version": 1},
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            request_id=f"proposal-decision-{case}",
            required_actor_uid=env.uid,
        )
        if case == "expired_decision":
            decision.expires_at = utc_now_naive() - timedelta(minutes=1)
        await db.commit()

    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        with pytest.raises(BotError) as rejected:
            await bot_collaboration_service.accept_proposal(
                db,
                user=user,
                proposal_id=proposal_id,
                request_id=f"accept-{case}",
                proposal_version=1,
                confirmation_digest="b" * 64,
                expected_revision=1,
            )
        expected = (
            "bot_collaboration_proposal_not_executable"
            if case == "closed_run"
            else "bot_collaboration_proposal_expired"
        )
        assert rejected.value.code == expected

    async with env.factory() as db:
        assert await db.scalar(select(func.count(BotExecutionAttempt.id))) == 0
        assert await db.scalar(select(func.count(BotOutboxCall.id))) == 0
        stored = await db.get(BotDecision, decision.id)
        assert stored.status in {"CANCELLED", "EXPIRED"}


async def test_v1_run_projection_uses_agent_run_status(env) -> None:
    """旧事项运行状态只作兼容投影，查询和 v1 输出以 AgentRun 为准。"""
    async with env.factory() as db:
        run = await _create_run(db, env=env, status="cancelled")
        item = await _create_item(db, env=env, run_id=run.id, status="IN_PROGRESS")
        item.run_status = "interrupted"
        await db.commit()
        projection = bot_service.serialize_run(item, run=run)
        assert projection["status"] == "cancelled"
        assert (
            await BotRepository(db).list_runs(
                instance_ids=[env.instance_id],
                status="interrupted",
            )
            == []
        )
        rows = await BotRepository(db).list_runs(
            instance_ids=[env.instance_id],
            status="cancelled",
        )
        assert [row.id for row in rows] == [item.id]
        assert await BotRepository(db).count_active_runs(env.instance_id) == 0


async def test_thread_history_reads_turn_brief_and_same_run_output(env) -> None:
    """上下文从 Thread 的 Turn 关联和该 Run 的权威输出消息组装。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-history",
        )
        turn, _ = await bot_continuity_service.append_user_turn(
            db,
            thread=thread,
            actor_uid=env.uid,
            request_id="turn-history",
            intent="总结上次检查",
        )
        project = Project(
            id=str(uuid.uuid4()),
            uid=env.uid,
            selection_status="implicit",
            workdir_path=f"projects/fact-{uuid.uuid4().hex[:8]}",
            directory_mode="managed",
            status="active",
        )
        db.add(project)
        await db.flush()
        conversation = Conversation(
            thread_id=f"history-exec-{uuid.uuid4().hex}",
            uid=env.uid,
            agent_id=env.bot_slug,
            title="history",
            status="active",
            project_id=project.id,
        )
        db.add(conversation)
        await db.flush()
        run = await _create_run(
            db,
            env=env,
            status="completed",
            execution_thread=conversation.thread_id,
            conversation_id=conversation.id,
        )
        output = Message(
            conversation_id=conversation.id,
            role="assistant",
            content="上次检查结果",
            message_type="text",
            run_id=run.id,
            delivery_status="complete",
        )
        db.add(output)
        await db.flush()
        run.output_message_id = output.id
        await db.flush()
        await bot_continuity_service.link_run(
            db,
            run_id=run.id,
            thread=thread,
            trigger_source="USER_TURN",
            turn_id=turn.id,
        )
        history = await bot_continuity_service.build_thread_history(db, thread_id=thread.id)
        assert history == [
            {"role": "user", "content": "总结上次检查"},
            {"role": "assistant", "content": "上次检查结果"},
        ]
        await db.commit()


async def test_tool_confirmation_and_question_have_single_distinct_owners(env, monkeypatch) -> None:
    """工具确认记录在 AgentRun，问题记录在业务决定，两边不复制等待状态。"""
    monkeypatch.setattr(bot_run_service, "pg_manager", _SessionManager(env.factory))
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-owners",
        )
        turn, _ = await bot_continuity_service.append_user_turn(
            db,
            thread=thread,
            actor_uid=env.uid,
            request_id="turn-owners",
            intent="检查交互归属",
        )
        approval_run = await _create_run(db, env=env, status="interrupted")
        approval_item = await _create_item(db, env=env, run_id=approval_run.id, status="IN_PROGRESS")
        await bot_continuity_service.link_run(
            db,
            run_id=approval_run.id,
            thread=thread,
            trigger_source="USER_TURN",
            turn_id=turn.id,
            task_id=approval_item.id,
        )
        question_run = await _create_run(db, env=env, status="interrupted")
        question_item = await _create_item(db, env=env, run_id=question_run.id, status="IN_PROGRESS")
        await bot_continuity_service.link_run(
            db,
            run_id=question_run.id,
            thread=thread,
            trigger_source="USER_TURN",
            turn_id=turn.id,
            task_id=question_item.id,
        )
        approval_run_id = approval_run.id
        approval_item_id = approval_item.id
        question_run_id = question_run.id
        question_item_id = question_item.id
        thread_id = thread.id
        await db.commit()

    await bot_run_service.notify_bot_run_interrupt(
        run_id=approval_run_id,
        chunk={
            "status": "human_approval_required",
            "approval": {"action_requests": [{"name": "plane_write", "args": {}}]},
        },
    )
    async with env.factory() as db:
        run = await db.get(AgentRun, approval_run_id)
        item = await db.get(BotItem, approval_item_id)
        assert run.bot_interaction_kind == "TOOL_CONFIRMATION"
        assert run.bot_interaction_revision == 1
        assert run.bot_interaction_expires_at is not None
        assert run.bot_interaction_idempotency_key
        assert item.status == "NEEDS_YOU"
        assert item.decision["kind"] == "approval"
        assert await db.scalar(select(func.count(BotDecision.id)).where(BotDecision.run_id == approval_run_id)) == 0

    await bot_run_service.notify_bot_run_interrupt(
        run_id=question_run_id,
        chunk={
            "status": "ask_user_question_required",
            "questions": [
                {
                    "question_id": "q-1",
                    "question": "选用哪个目标？",
                    "options": [{"key": "a", "label": "目标 A"}],
                    "multi_select": False,
                    "allow_other": True,
                }
            ],
        },
    )
    async with env.factory() as db:
        run = await db.get(AgentRun, question_run_id)
        item = await db.get(BotItem, question_item_id)
        decision = await db.scalar(select(BotDecision).where(BotDecision.run_id == question_run_id))
        assert run.bot_interaction_kind is None
        assert item.status == "NEEDS_YOU"
        assert item.decision["kind"] == "question"
        assert decision is not None
        assert decision.interaction_kind == "QUESTION"
        assert decision.status == "PENDING"
        assert decision.revision == 1
        assert decision.required_actor_uid == env.uid
        projection = await bot_continuity_service.get_thread_projection(
            db,
            thread=await db.get(BotThread, thread_id),
            viewer_uid=env.uid,
        )
        approval_projection = next(row for row in projection["runs"] if row["run_id"] == approval_run_id)
        assert approval_projection["interaction"]["interaction_ref"]["owner_type"] == "AGENT_RUN"
        assert approval_projection["interaction"]["idempotency_key"]
        question_projection = next(row for row in projection["decisions"] if row["run_id"] == question_run_id)
        assert question_projection["interaction_ref"]["owner_type"] == "BOT_ITEM_DECISION"
        assert question_projection["idempotency_key"]


async def test_proposal_decision_is_unique_and_stores_only_references(env) -> None:
    """提案接受/拒绝只建立一个决定，载荷仅保存提案引用而非可提交正文。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-proposal-owner",
        )
        run = await _create_run(db, env=env, status="completed")
        proposal_row_id = str(uuid.uuid4())
        deadline = datetime.now(UTC) + timedelta(hours=1)
        first = await bot_continuity_service.ensure_proposal_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            run_id=run.id,
            turn_id=None,
            proposal_row_id=proposal_row_id,
            proposal_id="proposal-1",
            proposal_version=1,
            actor_uid=env.uid,
            expires_at=deadline,
        )
        second = await bot_continuity_service.ensure_proposal_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            run_id=run.id,
            turn_id=None,
            proposal_row_id=proposal_row_id,
            proposal_id="proposal-1",
            proposal_version=1,
            actor_uid=env.uid,
            expires_at=deadline,
        )
        assert first.id == second.id
        assert first.interaction_kind == "PROPOSAL"
        assert first.payload == {"proposal_id": "proposal-1", "proposal_version": 1}
        assert (
            await db.scalar(
                select(func.count(BotDecision.id)).where(
                    BotDecision.subject_kind == "PROPOSAL",
                    BotDecision.subject_id == proposal_row_id,
                )
            )
            == 1
        )
        await db.commit()


async def test_closing_planned_item_does_not_cancel_other_thread_decisions(env) -> None:
    """关闭没有 Run 的排队事项时，不把同 Thread 其他运行的等待一并取消。"""
    async with env.factory() as db:
        user = await db.scalar(select(User).where(User.uid == env.uid))
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-close-isolation",
        )
        decisions = []
        for index in range(2):
            run = await _create_run(db, env=env, status="interrupted")
            decision = await bot_continuity_service.create_business_decision(
                db,
                instance_id=env.instance_id,
                thread_id=thread.id,
                run_id=run.id,
                interaction_kind="QUESTION",
                subject_kind="RUN_INTERRUPT",
                subject_id=run.id,
                payload={"kind": "question", "question": f"问题 {index}"},
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                request_id=f"thread-close-decision-{index}",
                required_actor_uid=env.uid,
            )
            decisions.append(decision)
        planned = await _create_item(db, env=env, status="PLANNED")
        planned.bot_thread_id = str(thread.id)
        await db.commit()
        planned_id = str(planned.id)
        decision_ids = [str(item.id) for item in decisions]

    async with env.factory() as db:
        stored_item = await db.get(BotItem, planned_id)
        user = await db.scalar(select(User).where(User.uid == env.uid))
        closed = await bot_service.close_item_action(
            db,
            user=user,
            item=stored_item,
            request_id="close-planned-isolated",
            reason="cancelled",
        )
        assert closed.status == "CLOSED"

    async with env.factory() as db:
        stored = [await db.get(BotDecision, decision_id) for decision_id in decision_ids]
        assert [row.status for row in stored] == ["PENDING", "PENDING"]


async def test_thread_projection_denies_action_for_expired_or_closed_interactions(env) -> None:
    """投影按真实 Run 与期限关闭可操作状态，不把失效等待显示为可提交。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-projection-state",
        )
        closed_run = await _create_run(db, env=env, status="cancelled")
        closed_decision = await bot_continuity_service.create_business_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            run_id=closed_run.id,
            interaction_kind="QUESTION",
            subject_kind="RUN_INTERRUPT",
            subject_id=closed_run.id,
            payload={"kind": "question", "question": "已关闭运行"},
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            request_id="closed-run-decision",
            required_actor_uid=env.uid,
        )
        active_run = await _create_run(db, env=env, status="interrupted")
        live_decision = await bot_continuity_service.create_business_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            run_id=active_run.id,
            interaction_kind="QUESTION",
            subject_kind="RUN_INTERRUPT",
            subject_id=active_run.id,
            payload={"kind": "question", "question": "仍可回答"},
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            request_id="live-run-decision",
            required_actor_uid=env.uid,
        )
        await bot_continuity_service.link_run(
            db,
            run_id=active_run.id,
            thread=thread,
            trigger_source="AUTOMATION",
        )
        expiry_run = await _create_run(db, env=env, status="interrupted")
        expiry_run.bot_interaction_kind = "TOOL_CONFIRMATION"
        expiry_run.bot_interaction_revision = 1
        expiry_run.bot_interaction_expires_at = utc_now_naive() - timedelta(minutes=1)
        expiry_run.bot_interaction_idempotency_key = "expired-tool-confirmation"
        expiry_run.bot_interaction_payload = {"kind": "approval"}
        await db.flush()
        await bot_continuity_service.link_run(
            db,
            run_id=expiry_run.id,
            thread=thread,
            trigger_source="AUTOMATION",
        )
        await db.commit()
        thread_id = str(thread.id)
        identifiers = {
            "closed": str(closed_decision.id),
            "live": str(live_decision.id),
            "expiry_run": str(expiry_run.id),
        }

    async with env.factory() as db:
        projection = await bot_continuity_service.get_thread_projection(
            db,
            thread=await db.get(BotThread, thread_id),
            viewer_uid=env.uid,
        )
        by_id = {row["decision_id"]: row for row in projection["decisions"]}
        assert by_id[identifiers["closed"]]["status"] == "CANCELLED"
        assert by_id[identifiers["closed"]]["can_act"] is False
        assert by_id[identifiers["live"]]["status"] == "PENDING"
        assert by_id[identifiers["live"]]["can_act"] is True
        run_row = next(row for row in projection["runs"] if row["run_id"] == identifiers["expiry_run"])
        assert run_row["interaction"]["status"] == "EXPIRED"
        assert run_row["interaction"]["can_act"] is False


async def test_concurrent_idempotency_conflicts_reject_different_payloads(env) -> None:
    """同一幂等键并发复用于不同 Turn、决定或 Run 关联时必须显式冲突。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-idempotency",
        )
        run = await _create_run(db, env=env, status="completed")
        thread_id = str(thread.id)
        run_id = str(run.id)
        await db.commit()

    async def append_turn(actor_uid: str):
        async with env.factory() as db:
            try:
                await bot_continuity_service.append_user_turn(
                    db,
                    thread=await db.get(BotThread, thread_id),
                    actor_uid=actor_uid,
                    request_id="same-turn-request",
                    intent=f"意图 {actor_uid}",
                )
                await db.commit()
                return "ok"
            except BotError as exc:
                await db.rollback()
                return exc.code

    turn_results = await asyncio.gather(append_turn(env.uid), append_turn("other-user"))
    assert sorted(turn_results) == ["bot_request_conflict", "ok"]

    async def create_decision(subject_id: str):
        async with env.factory() as db:
            try:
                await bot_continuity_service.create_business_decision(
                    db,
                    instance_id=env.instance_id,
                    thread_id=thread_id,
                    interaction_kind="TARGET",
                    subject_kind="TARGET",
                    subject_id=subject_id,
                    payload={"target": subject_id},
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                    request_id="same-decision-request",
                    required_actor_uid=env.uid,
                )
                await db.commit()
                return "ok"
            except BotError as exc:
                await db.rollback()
                return exc.code

    decision_results = await asyncio.gather(create_decision("target-a"), create_decision("target-b"))
    assert sorted(decision_results) == ["bot_request_conflict", "ok"]

    other_thread = None
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        other_thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-idempotency-other",
        )
        await db.commit()
        other_thread_id = str(other_thread.id)

    async def link(thread_identifier: str):
        async with env.factory() as db:
            try:
                await bot_continuity_service.link_run(
                    db,
                    run_id=run_id,
                    thread=await db.get(BotThread, thread_identifier),
                    trigger_source="AUTOMATION",
                    trigger_ref="same-link-request",
                )
                await db.commit()
                return "ok"
            except BotError as exc:
                await db.rollback()
                return exc.code

    link_results = await asyncio.gather(link(thread_id), link(other_thread_id))
    assert sorted(link_results) == ["bot_run_link_conflict", "ok"]


async def test_fact_triggers_only_release_references_and_reject_empty_evidence(env) -> None:
    """发现/活动只允许外键置空，不允许重绑定；证据元素必须是有效字符串。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        first_thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-trigger-first",
        )
        second_thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-trigger-second",
        )
        first_run = await _create_run(db, env=env, status="completed")
        second_run = await _create_run(db, env=env, status="completed")
        finding = await bot_continuity_service.record_finding(
            db,
            instance_id=env.instance_id,
            idempotency_key="trigger-finding",
            evidence_refs=["chain:1"],
            title="不可变发现",
            thread_id=first_thread.id,
            run_id=first_run.id,
        )
        activity = await bot_continuity_service.record_activity(
            db,
            instance_id=env.instance_id,
            thread_id=first_thread.id,
            run_id=first_run.id,
            activity_type="run.completed",
            ref_kind="RUN",
            ref_id=first_run.id,
            dedup_key="trigger-activity",
        )
        await db.commit()
        identifiers = {
            "finding": str(finding.id),
            "activity": int(activity.seq),
            "instance": env.instance_id,
            "second_thread": str(second_thread.id),
            "second_run": str(second_run.id),
        }

    for statement, params in (
        (
            "UPDATE bot_findings SET thread_id = :second_thread WHERE id = :finding",
            {"finding": identifiers["finding"], "second_thread": identifiers["second_thread"]},
        ),
        (
            "UPDATE bot_findings SET run_id = :second_run WHERE id = :finding",
            {"finding": identifiers["finding"], "second_run": identifiers["second_run"]},
        ),
        (
            "UPDATE bot_activities SET run_id = :second_run WHERE seq = :activity",
            {"activity": identifiers["activity"], "second_run": identifiers["second_run"]},
        ),
    ):
        async with env.factory() as db:
            with pytest.raises(DBAPIError):
                await db.execute(text(statement), params)
            await db.rollback()

    async with env.factory() as db:
        with pytest.raises(DBAPIError):
            await db.execute(
                text(
                    "INSERT INTO bot_findings "
                    "(id, instance_id, idempotency_key, evidence_refs, title, description, category, created_at) "
                    "VALUES (:id, :instance, 'empty-evidence', '[\"\"]'::jsonb, '', '', '', NOW())"
                ),
                {"id": str(uuid.uuid4()), "instance": identifiers["instance"]},
            )
        await db.rollback()


async def test_thread_projection_rechecks_instance_visibility(env) -> None:
    """Thread 所有者失去实例可见资格后，不能凭 thread_id 继续读取历史投影。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-permission-revoked",
        )
        db.add(
            User(
                username="another-owner",
                uid="another-owner",
                password_hash="unused",
                role="user",
            )
        )
        await db.flush()
        instance.owner_uid = "another-owner"
        instance.visibility = "team"
        instance.team_org_unit_ids = []
        instance.team_all_workspace = False
        instance.team_member_uids = []
        instance.team_department_ids = []
        instance.team_user_uids = []
        await db.commit()
        thread_id = str(thread.id)

    async with env.factory() as db:
        with pytest.raises(BotError) as denied:
            await bot_continuity_service.get_thread_projection_for_user(
                db,
                thread_id=thread_id,
                user_uid=env.uid,
            )
        assert denied.value.code == "bot_thread_not_found"


async def test_generic_payload_rejects_absolute_host_paths(env) -> None:
    """决定和事件共用载荷校验，不能把任意绝对路径带入通用对象。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-host-path",
        )
        for index, note in enumerate(
            ("路径/root/secret", "路径/data/secret", "路径C:\\Users\\x", "路径\\\\server\\share")
        ):
            with pytest.raises(BotError) as rejected:
                await bot_continuity_service.create_business_decision(
                    db,
                    instance_id=env.instance_id,
                    thread_id=thread.id,
                    interaction_kind="TARGET",
                    subject_kind="TARGET",
                    subject_id=f"target-path-{index}",
                    payload={"note": note},
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                    request_id=f"decision-host-path-{index}",
                    required_actor_uid=env.uid,
                )
            assert rejected.value.code == "bot_invalid_request"


async def test_decision_idempotency_binds_expiry_revision_and_instance_scope(env) -> None:
    """决定请求指纹绑定期限与修订，提交幂等键只在所属实例内唯一。"""
    async with env.factory() as db:
        instance = await db.get(BotInstance, env.instance_id)
        thread = await bot_continuity_service.create_thread(
            db,
            instance=instance,
            owner_uid=env.uid,
            request_id="thread-decision-fingerprint",
        )
        deadline = datetime.now(UTC) + timedelta(hours=1)
        first = await bot_continuity_service.create_business_decision(
            db,
            instance_id=env.instance_id,
            thread_id=thread.id,
            interaction_kind="TARGET",
            subject_kind="TARGET",
            subject_id="target-idempotent",
            payload={"target_id": "target-idempotent"},
            expires_at=deadline,
            request_id="decision-fingerprint",
            required_actor_uid=env.uid,
        )
        with pytest.raises(BotError) as revision_changed:
            await bot_continuity_service.create_business_decision(
                db,
                instance_id=env.instance_id,
                thread_id=thread.id,
                interaction_kind="TARGET",
                subject_kind="TARGET",
                subject_id="target-idempotent",
                payload={"target_id": "target-idempotent"},
                expires_at=deadline,
                request_id="decision-fingerprint",
                required_actor_uid=env.uid,
                revision=2,
            )
        assert revision_changed.value.code == "bot_request_conflict"
        with pytest.raises(BotError) as expiry_changed:
            await bot_continuity_service.create_business_decision(
                db,
                instance_id=env.instance_id,
                thread_id=thread.id,
                interaction_kind="TARGET",
                subject_kind="TARGET",
                subject_id="target-idempotent",
                payload={"target_id": "target-idempotent"},
                expires_at=datetime.now(UTC) + timedelta(hours=2),
                request_id="decision-fingerprint",
                required_actor_uid=env.uid,
            )
        assert expiry_changed.value.code == "bot_request_conflict"

        second_instance = BotInstance(
            id=str(uuid.uuid4()),
            bot_slug=f"other-fingerprint-{uuid.uuid4().hex[:8]}",
            manifest_revision="rev",
            manifest_snapshot={},
            visibility="personal",
            scope_key=f"user:{env.uid}:fingerprint",
            owner_uid=env.uid,
            status="ACTIVE",
            creation_request_id=f"instance-{uuid.uuid4().hex}",
            creation_intent_hash="intent",
        )
        db.add(second_instance)
        await db.flush()
        second_thread = await bot_continuity_service.create_thread(
            db,
            instance=second_instance,
            owner_uid=env.uid,
            request_id="thread-decision-fingerprint-second",
        )
        second = await bot_continuity_service.create_business_decision(
            db,
            instance_id=str(second_instance.id),
            thread_id=second_thread.id,
            interaction_kind="TARGET",
            subject_kind="TARGET",
            subject_id="target-second",
            payload={"target_id": "target-second"},
            expires_at=deadline,
            request_id="decision-fingerprint-second",
            required_actor_uid=env.uid,
        )
        await bot_continuity_service.resolve_business_decision(
            db,
            decision_id=str(first.id),
            actor_uid=env.uid,
            expected_revision=1,
            request_id="shared-resolution-key",
            action="ACCEPT",
        )
        await bot_continuity_service.resolve_business_decision(
            db,
            decision_id=str(second.id),
            actor_uid=env.uid,
            expected_revision=1,
            request_id="shared-resolution-key",
            action="ACCEPT",
        )
        await db.refresh(first)
        await db.refresh(second)
        assert first.status == "ACCEPTED"
        assert second.status == "ACCEPTED"
