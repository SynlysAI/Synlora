"""常驻 Bot 账本的真实 PostgreSQL 语义：实例、事项状态机、运行、自动化、记忆与重试队列。"""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import agent_run_service, bot_memory_service, bot_run_service, bot_scheduler, bot_service
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    Agent,
    AgentRun,
    BotInstance,
    BotItem,
    BotOutboxCall,
    Conversation,
    ConversationStats,
    Message,
    PlaneAccountLink,
    Project,
    ToolCall,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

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

    try:
        yield SimpleNamespace(factory=factory, uid=uid, slug=slug, user_id=user_id)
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
            await db.execute(delete(Agent).where(Agent.slug == slug))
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
    return await bot_service.create_instance(db, user=user, payload=payload)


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
async def test_visible_instances_include_linked_workspaces_and_isolate_dock_scope(env):
    async with env.factory() as db:
        user = await _user(db, env)
        personal = await _create_instance(db, env)
        workspace_one_id = str(uuid.uuid4())
        workspace_two_id = str(uuid.uuid4())
        workspace_owned_id = str(uuid.uuid4())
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
        assert str(owned_without_link.id) in native_ids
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
        assert [event["seq"] for event in latest] == [
            event["seq"] for event in persisted[-2:]
        ]

        # 重复投影不产生重复事件。
        before = await _events(db, str(item.id))
        await bot_run_service.project_bot_run(db, item=item)
        assert await _events(db, str(item.id)) == before

        counts = await BotRepository(db).counts_for_instances([str(instance.id)])
        assert counts[str(instance.id)] == {"needs_you": 0, "in_progress": 0, "suggested": 0, "planned": 0}


@pytest.mark.asyncio
async def test_decision_interrupt_answer_and_expiry(env):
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

        answered = await bot_service.answer_item(
            db,
            user=user,
            item=item,
            request_id=f"answer-{uuid.uuid4().hex[:16]}",
            payload={"answers": {"q-1": "a"}},
        )
        assert answered.status == "IN_PROGRESS"
        assert answered.answer["payload"] == {"answers": {"q-1": "a"}}
        assert answered.run_id != run.id
        assert "item.answered" in await _events(db, str(item.id))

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
        await db.commit()
        assert bot_service.decision_expired(second) is True

        await bot_service.expire_decision(db, item=second)
        await db.refresh(second)
        assert second.status == "CLOSED"
        assert second.closed_reason == "expired"
        refreshed_run = await db.scalar(select(AgentRun).where(AgentRun.id == second_run.id))
        assert refreshed_run.status == "cancelled"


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
async def test_automation_schedule_claim_skip_and_run_now(env):
    async with env.factory() as db:
        instance = await _create_instance(db, env)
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
async def test_workspace_instance_events_dedup_and_subscriptions(env):
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": str(uuid.uuid4()),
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
                "events": [{"event_key": "research_chain.task_updated", "filters": {"chain_ids": ["c1"]}}],
            },
        )
        assert automation.kind == "EVENT"

        subscriptions = await bot_service.workspace_subscriptions(
            db, workspace_id=str(instance.plane_workspace_id)
        )
        assert subscriptions == [
            {
                "instance_id": str(instance.id),
                "event_key": "research_chain.task_updated",
                "filters": {"chain_ids": ["c1"]},
            }
        ]

        matched = await bot_service.match_event_automations(
            db,
            workspace_id=str(instance.plane_workspace_id),
            event_key="research_chain.task_updated",
            payload={"chain_id": "c1"},
        )
        assert [str(item.id) for item, _automation in matched] == [str(instance.id)]
        assert (
            await bot_service.match_event_automations(
                db,
                workspace_id=str(instance.plane_workspace_id),
                event_key="research_chain.task_updated",
                payload={"chain_id": "c2"},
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
                "payload": {"chain_id": "c1"},
                "dedup_key": "research_chain.task_updated:task:t1:2026-12-25",
            },
        )
        assert result["matched"] == 1
        assert result["started"] == 0
        assert result["skipped"] == 1
        await db.refresh(automation)
        assert automation.last_status == "plane_authorize_denied"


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
        team = await bot_service.create_instance(
            db,
            user=owner,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "team",
                "team": {"department_ids": [], "user_uids": [env.uid]},
            },
        )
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
        pending = await bot_service.create_instance(
            db,
            user=owner,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": str(uuid.uuid4()),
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
async def test_run_creation_failure_closes_item(env, monkeypatch):
    """模型或会话创建失败：事项立即关闭为失败，不停在计划中悬挂。"""
    async with env.factory() as db:
        instance = await _create_instance(db, env)
        user = await _user(db, env)

        async def _failing_start(*args, **kwargs):
            from fastapi import HTTPException

            raise HTTPException(status_code=422, detail="未找到可用聊天模型")

        monkeypatch.setattr(bot_run_service, "start_bot_run", _failing_start)
        with pytest.raises(BotError) as excinfo:
            await bot_service.dispatch(
                db,
                user=user,
                instance=instance,
                intent="会失败的派发",
                request_id=f"dispatch-{uuid.uuid4().hex[:16]}",
            )
        assert excinfo.value.code == "bot_invalid_request"

        items = await BotRepository(db).list_items(instance_ids=[str(instance.id)])
        assert len(items) == 1
        assert items[0].status == "CLOSED"
        assert items[0].closed_reason == "failed"
        assert items[0].run_id is None
        assert "未找到可用聊天模型" in (items[0].summary or "")


@pytest.mark.asyncio
async def test_outbox_bind_retry_exhaustion_marks_instance_invalid(env, monkeypatch):
    """绑定重试耗尽后实例标为失效，不再假装已接入。"""
    async with env.factory() as db:
        user = await _user(db, env)
        instance = await bot_service.create_instance(
            db,
            user=user,
            payload={
                "request_id": f"create-{uuid.uuid4().hex[:16]}",
                "bot_slug": env.slug,
                "visibility": "workspace",
                "plane_workspace": {
                    "workspace_id": str(uuid.uuid4()),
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
        assert instance.status == "INVALID"
        assert instance.invalid_reason == "binding_revoked"
        remaining = await db.scalar(select(BotOutboxCall).where(BotOutboxCall.id == f"bind:{instance.id}"))
        assert remaining is None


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
