"""通过真实 HTTP、PostgreSQL 与 Redis 验证 Plane v1 事件投影的顺序与失败标记。"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import Header
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from server.main import app
from server.utils.auth_middleware import get_current_user, get_db, get_plane_runtime_user
from yuxi.storage.postgres.manager import PostgresManager
from yuxi.storage.redis import close_async_redis_client
import yuxi.services.plane_session_compat_service as compat_service

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

HEADERS = {"Authorization": "Bearer test"}
TEST_USER = SimpleNamespace(id=1, uid="plane:it-user", username="plane_it", role="user")
PLANE_FAILURE = '{"ok": false, "error": "Plane MCP 工具 plane_list_tasks 执行失败: invalid_arguments"}'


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


@pytest.fixture(autouse=True)
async def isolated_redis_client():
    """确保共享 Redis 客户端只在当前测试的事件循环内使用。"""
    await close_async_redis_client()
    yield
    await close_async_redis_client()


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


@asynccontextmanager
async def _isolated_plane_api(monkeypatch):
    """独立 Schema 承载数据库依赖，Redis 使用真实实例。"""
    schema = f"pytest_plane_events_{uuid.uuid4().hex[:16]}"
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

    async def provide_user(authorization: str | None = Header(None)):
        return TEST_USER if authorization else None

    await manager.create_business_tables()
    await _seed(session_factory)
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = provide_db
    app.dependency_overrides[get_current_user] = provide_user
    app.dependency_overrides[get_plane_runtime_user] = provide_user
    try:
        yield session_factory
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await scoped_engine.dispose()
        await admin_engine.dispose()


async def _create_session(client: httpx.AsyncClient, session_factory, title: str):
    """创建 v1 会话并回读其 conversation id。"""
    created = await client.post("/api/v1/sessions", json={"title": title}, headers=HEADERS)
    assert created.status_code == 201, created.text
    thread_id = created.json()["_id"]
    async with session_factory() as session:
        conversation_id = (
            await session.execute(
                text("SELECT id FROM conversations WHERE thread_id = :thread_id"), {"thread_id": thread_id}
            )
        ).scalar_one()
    return thread_id, conversation_id


async def _seed_internal_run(session_factory, *, thread_id, conversation_id, run_id):
    """落一条已完成的内部 AgentRun，供运行映射与工具消息外键引用。"""
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO agent_runs (id, conversation_id, conversation_thread_id, runtime_scope_id, agent_slug,"
                " uid, status, request_id, source, channel, origin_metadata, run_type, input_payload, token_usage)"
                " VALUES (:run_id, :conversation_id, :thread_id, :run_id, 'default-chatbot', :uid, 'completed',"
                " :run_id, 'plane', 'plane', '{}'::json, 'chat', '{}'::json, '{}'::jsonb)"
            ),
            {"run_id": run_id, "conversation_id": conversation_id, "thread_id": thread_id, "uid": TEST_USER.uid},
        )
        await session.commit()


async def _seed_tool_message(
    session_factory, *, conversation_id, run_id, call_id, content, execution_status="completed"
):
    """按 tool 审计行的形状落一条工具结果消息。"""
    metadata = {"tool_name": "plane_list_tasks", "tool_call_id": call_id}
    if execution_status == "failed":
        metadata["error_message"] = "exit code 1"
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO messages (conversation_id, role, content, message_type, extra_metadata, run_id,"
                " delivery_status, execution_status)"
                " VALUES (:conversation_id, 'tool', :content, 'tool_result', CAST(:metadata AS json), :run_id,"
                " 'complete', :execution_status)"
            ),
            {
                "conversation_id": conversation_id,
                "content": content,
                "metadata": json.dumps(metadata),
                "run_id": run_id,
                "execution_status": execution_status,
            },
        )
        await session.commit()


async def _finish_tool_message(session_factory, *, run_id, call_id, content):
    """把运行中的工具消息置为完成态并写入结果，对应 ToolMessage 审计的 finish。"""
    async with session_factory() as session:
        await session.execute(
            text(
                "UPDATE messages SET content = :content, execution_status = 'completed', finished_at = now()"
                " WHERE run_id = :run_id AND extra_metadata::jsonb->>'tool_call_id' = :call_id"
            ),
            {"content": content, "run_id": run_id, "call_id": call_id},
        )
        await session.commit()


def _tool_call_chunk(thread_id: str, call_id: str, name: str = "plane_list_tasks") -> str:
    """worker 写入 run 事件流的 tool_call 信标（单块 JSON 形式）。"""
    return json.dumps(
        {
            "request_id": "r",
            "response": "",
            "thread_id": thread_id,
            "status": "loading",
            "stream_event": {
                "type": "tool_call",
                "message_id": "m1",
                "tool_call_id": call_id,
                "name": name,
                "args": {"parent": {"id": "stage-1"}},
                "index": 0,
            },
        }
    )


ASK_QUESTIONS = [
    {
        "question_id": "q-1",
        "question": "是哪条科研链下的实验？",
        "options": [{"label": "当前这条", "value": "current"}],
    },
    {"question_id": "q-2", "question": "希望我做什么？", "options": [], "multi_select": False, "allow_other": False},
]


async def _seed_interrupted_question_run(
    session_factory, *, thread_id, conversation_id, run_id, call_id, error_type="ask_user_question_required"
):
    """落一条停在中断的内部 run（提问时附带 ask_user_question 工具行），即 worker 写入 interrupt 信标后的状态。"""
    async with session_factory() as session:
        await session.execute(
            text(
                "INSERT INTO agent_runs (id, conversation_id, conversation_thread_id, runtime_scope_id, agent_slug,"
                " uid, status, request_id, source, channel, origin_metadata, run_type, input_payload, token_usage,"
                " error_type, error_message, finished_at)"
                " VALUES (:run_id, :conversation_id, :thread_id, :run_id, 'default-chatbot', :uid, 'interrupted',"
                " :run_id, 'plane', 'plane', '{}'::json, 'chat', :input_payload, '{}'::jsonb,"
                " :error_type, '等待用户处理', now())"
            ),
            {
                "run_id": run_id,
                "conversation_id": conversation_id,
                "thread_id": thread_id,
                "uid": TEST_USER.uid,
                "input_payload": json.dumps({"model_spec": "default", "tool_approval_mode": "default"}),
                "error_type": error_type,
            },
        )
        if error_type != "ask_user_question_required":
            await session.commit()
            return
        await session.execute(
            text(
                "INSERT INTO messages (conversation_id, role, content, message_type, extra_metadata, run_id,"
                " delivery_status, execution_status)"
                " VALUES (:conversation_id, 'tool', '', 'tool_result', CAST(:metadata AS json), :run_id,"
                " 'complete', 'interrupted')"
            ),
            {
                "conversation_id": conversation_id,
                "metadata": json.dumps({"tool_name": "ask_user_question", "tool_call_id": call_id}),
                "run_id": run_id,
            },
        )
        await session.commit()


async def _read_resume_run(session_factory, *, parent_run_id):
    """读取某内部 run 的恢复 run 及其持久化的 resume 输入。"""
    async with session_factory() as session:
        resume_id = (
            await session.execute(
                text("SELECT id FROM agent_runs WHERE created_by_run_id = :parent AND run_type = 'resume'"),
                {"parent": parent_run_id},
            )
        ).scalar_one()
        content = (
            await session.execute(
                text("SELECT content FROM messages WHERE run_id = :run_id AND message_type = 'resume'"),
                {"run_id": resume_id},
            )
        ).scalar_one()
        current_run_id = (
            await session.execute(
                text("SELECT current_run_id FROM plane_compat_runs WHERE current_run_id = :run_id"),
                {"run_id": resume_id},
            )
        ).scalar_one()
    return json.loads(content), current_run_id


async def _read_events(client: httpx.AsyncClient, thread_id: str, after_seq: int = -1):
    """HTTP 回放 durable 事件，顺带触发懒投影。"""
    response = await client.get(
        f"/api/v1/sessions/{thread_id}/events", params={"after_seq": after_seq}, headers=HEADERS
    )
    assert response.status_code == 200, response.text
    return response.json()


def _delta_chunk(text: str) -> str:
    """worker 写入 run 事件流的单条文本增量信标。"""
    return json.dumps({"status": "loading", "stream_event": {"type": "message_delta", "content": text}})


async def test_plane_events_keep_tool_call_before_its_result(monkeypatch):
    """tool/call 先于 tool/result；调用未投影或仍在执行的结果被扣住，就绪后补投影；失败结果标记 ok=false。"""
    import yuxi.services.plane_session_compat_service as compat_service
    from yuxi.services.run_queue_service import append_run_stream_event
    from yuxi.storage.redis import get_async_redis_client

    async with _isolated_plane_api(monkeypatch) as session_factory:
        run_id = f"pytest-plane-{uuid.uuid4().hex}"

        async def fake_submit(*, request_input, current_user, db):
            return {"run_id": run_id, "status": "dispatched"}

        monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
        redis = await get_async_redis_client()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                thread_id, conversation_id = await _create_session(
                    client, session_factory, "YUXI_TEST_CONVERSATION_plane-events"
                )
                submitted = await client.post(
                    f"/api/v1/sessions/{thread_id}/runs",
                    json={"text": "你好", "external_run_id": f"ext-{run_id}"},
                    headers=HEADERS,
                )
                assert submitted.status_code == 202, submitted.text
                await _seed_internal_run(
                    session_factory, thread_id=thread_id, conversation_id=conversation_id, run_id=run_id
                )
                await _seed_tool_message(
                    session_factory,
                    conversation_id=conversation_id,
                    run_id=run_id,
                    call_id="call-pending",
                    content=PLANE_FAILURE,
                )
                await _seed_tool_message(
                    session_factory,
                    conversation_id=conversation_id,
                    run_id=run_id,
                    call_id="call-failed",
                    content="Error: exit 1",
                    execution_status="failed",
                )
                await _seed_tool_message(
                    session_factory,
                    conversation_id=conversation_id,
                    run_id=run_id,
                    call_id="call-running",
                    content="",
                    execution_status="running",
                )
                # 调用信标与工具结果在同一轮投影前同时可见，且晚到的调用尚未写入事件流
                await append_run_stream_event(
                    run_id,
                    "messages",
                    {
                        "items": [
                            _tool_call_chunk(thread_id, "call-pending"),
                            _tool_call_chunk(thread_id, "call-failed"),
                            _tool_call_chunk(thread_id, "call-running"),
                        ]
                    },
                    thread_id=thread_id,
                )
                await _seed_tool_message(
                    session_factory,
                    conversation_id=conversation_id,
                    run_id=run_id,
                    call_id="call-late",
                    content="晚到的结果",
                )

                events = await _read_events(client, thread_id)

                assert [event["type"] for event in events] == [
                    "turn/start",
                    "user/message",
                    "tool/call",
                    "tool/call",
                    "tool/call",
                    "tool/result",
                    "tool/result",
                ]
                assert [event["payload"]["tool_call"]["id"] for event in events if event["type"] == "tool/call"] == [
                    "call-pending",
                    "call-failed",
                    "call-running",
                ]
                results = {
                    event["payload"]["tool_call_id"]: event["payload"]
                    for event in events
                    if event["type"] == "tool/result"
                }
                assert results["call-pending"]["ok"] is False
                assert results["call-pending"]["error"] == "Plane MCP 工具 plane_list_tasks 执行失败: invalid_arguments"
                assert results["call-failed"]["ok"] is False
                assert results["call-failed"]["error"] == "exit code 1"

                # 慢工具执行完、晚到的调用信标写入事件流：调用先落库，两份结果按消息顺序跟上
                await _finish_tool_message(session_factory, run_id=run_id, call_id="call-running", content="慢工具输出")
                await append_run_stream_event(
                    run_id, "messages", {"items": [_tool_call_chunk(thread_id, "call-late")]}, thread_id=thread_id
                )
                late_events = await _read_events(client, thread_id, after_seq=events[-1]["seq"])

                assert [event["type"] for event in late_events] == ["tool/call", "tool/result", "tool/result"]
                assert late_events[0]["payload"]["tool_call"]["id"] == "call-late"
                assert [
                    event["payload"]["tool_call_id"] for event in late_events if event["type"] == "tool/result"
                ] == [
                    "call-running",
                    "call-late",
                ]
                assert late_events[1]["payload"]["content"] == "慢工具输出"
                assert late_events[1]["payload"]["ok"] is True
                assert late_events[-1]["payload"]["content"] == "晚到的结果"
        finally:
            await redis.delete(f"run:events:{run_id}", f"plane:proj:{run_id}", f"plane:proj:tools:{run_id}")


async def test_plane_question_projects_with_tool_call_id_and_accepts_structured_answers(monkeypatch):
    """提问中断投影为带 tool_call_id 的 ask/user；结构化回答创建恢复 run，全部跳过不以空对象恢复。"""
    import yuxi.services.agent_run_service as agent_run_service
    from yuxi.services.run_queue_service import append_run_stream_event
    from yuxi.storage.redis import get_async_redis_client

    cases = [
        ({"q-1": "current", "q-2": ["汇总"]}, {"q-1": "current", "q-2": ["汇总"]}),
        # 全部跳过：空对象会被运行时当成未回答而再次中断，恢复输入应为明确的跳过说明
        ({}, {"answers": [{"answer": agent_run_service.ALL_QUESTIONS_SKIPPED_ANSWER}]}),
    ]
    run_ids = [f"pytest-plane-{uuid.uuid4().hex}" for _ in cases]
    submissions = iter(run_ids)
    enqueued: list[str] = []

    async def fake_submit(*, request_input, current_user, db):
        return {"run_id": next(submissions), "status": "dispatched"}

    async def fake_enqueue(run_id: str):
        enqueued.append(run_id)

    async with _isolated_plane_api(monkeypatch) as session_factory:
        monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
        # 恢复 run 只验证落库与映射，不向真实队列投递
        monkeypatch.setattr(agent_run_service, "enqueue_agent_run", fake_enqueue)
        async with session_factory() as session:
            # 创建恢复 run 会解析智能体后端，种子里的占位后端名需要换成真实后端
            await session.execute(text("UPDATE agents SET backend_id = 'ChatbotAgent' WHERE slug = 'default-chatbot'"))
            await session.commit()
        redis = await get_async_redis_client()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for index, (answers, expected_resume) in enumerate(cases):
                    thread_id, conversation_id = await _create_session(
                        client, session_factory, f"YUXI_TEST_CONVERSATION_plane-question-{index}"
                    )
                    run_id = run_ids[index]
                    submitted = await client.post(
                        f"/api/v1/sessions/{thread_id}/runs",
                        json={"text": "请向我提问", "external_run_id": f"ext-{run_id}"},
                        headers=HEADERS,
                    )
                    assert submitted.status_code == 202, submitted.text
                    v1_run_id = submitted.json()["run_id"]
                    await _seed_interrupted_question_run(
                        session_factory,
                        thread_id=thread_id,
                        conversation_id=conversation_id,
                        run_id=run_id,
                        call_id="call-ask",
                    )
                    await append_run_stream_event(
                        run_id,
                        "messages",
                        {"items": [_tool_call_chunk(thread_id, "call-ask", name="ask_user_question")]},
                        thread_id=thread_id,
                    )
                    await append_run_stream_event(
                        run_id,
                        "interrupt",
                        {
                            "reason": "ask_user_question_required",
                            "chunk": {
                                "status": "ask_user_question_required",
                                "questions": ASK_QUESTIONS,
                                "source": "ask_user_question",
                                "thread_id": thread_id,
                            },
                        },
                        thread_id=thread_id,
                    )
                    await append_run_stream_event(
                        run_id, "end", {"status": "interrupted", "chunk": {"status": "ask_user_question_required"}}
                    )

                    events = await _read_events(client, thread_id)

                    assert [event["type"] for event in events] == [
                        "turn/start",
                        "user/message",
                        "tool/call",
                        "ask/user",
                    ]
                    assert events[-1]["payload"] == {
                        "kind": "question",
                        "questions": ASK_QUESTIONS,
                        "run_id": v1_run_id,
                        "tool_call_id": "call-ask",
                    }

                    answer_path = f"/api/v1/runs/{v1_run_id}/answer"
                    assert (await client.post(answer_path, json={"text": "  "}, headers=HEADERS)).status_code == 422
                    assert (
                        await client.post(answer_path, json={"answers": {"q-1": "x" * 4001}}, headers=HEADERS)
                    ).status_code == 422
                    answered = await client.post(
                        answer_path, json={"text": "回答摘要", "answers": answers}, headers=HEADERS
                    )
                    assert answered.status_code == 200, answered.text

                    resume, mapped_run_id = await _read_resume_run(session_factory, parent_run_id=run_id)
                    assert resume == expected_resume
                    # 映射随恢复 run 更新，v1 run id 对外不变
                    assert mapped_run_id != run_id
                    assert enqueued[-1] == mapped_run_id

                    # 恢复 run 已创建：同一 v1 run 再次回答没有等待中的提问
                    assert (await client.post(answer_path, json={"text": "允许"}, headers=HEADERS)).status_code == 409
        finally:
            for run_id in run_ids:
                await redis.delete(f"run:events:{run_id}", f"plane:proj:{run_id}", f"plane:proj:tools:{run_id}")


@pytest.mark.parametrize(
    ("error_type", "interrupt_chunk", "expected_ask_kind"),
    [
        ("ask_user_question_required", {"questions": ASK_QUESTIONS, "source": "ask_user_question"}, "question"),
        (
            "human_approval_required",
            {"approval": {"action_requests": [{"name": "execute", "id": "tc-approve", "args": {"cmd": "ls"}}]}},
            "approval",
        ),
    ],
)
async def test_plane_cancel_on_interrupted_run_converges_to_cancelled(
    monkeypatch, error_type, interrupt_chunk, expected_ask_kind
):
    """提问与审批中断经 v1 cancel 都收敛为 cancelled：不创建 resume run，投影 turn/aborted 供 Plane 对账。"""
    from yuxi.services.run_queue_service import append_run_stream_event
    from yuxi.storage.redis import get_async_redis_client

    run_id = f"pytest-plane-{uuid.uuid4().hex}"

    async def fake_submit(*, request_input, current_user, db):
        return {"run_id": run_id, "status": "dispatched"}

    async with _isolated_plane_api(monkeypatch) as session_factory:
        monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
        redis = await get_async_redis_client()
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                thread_id, conversation_id = await _create_session(
                    client, session_factory, f"YUXI_TEST_CONVERSATION_plane-cancel-{error_type}"
                )
                submitted = await client.post(
                    f"/api/v1/sessions/{thread_id}/runs",
                    json={"text": "判定", "external_run_id": f"automation:{run_id}"},
                    headers=HEADERS,
                )
                assert submitted.status_code == 202, submitted.text
                v1_run_id = submitted.json()["run_id"]
                await _seed_interrupted_question_run(
                    session_factory,
                    thread_id=thread_id,
                    conversation_id=conversation_id,
                    run_id=run_id,
                    call_id="call-ask",
                    error_type=error_type,
                )
                await append_run_stream_event(
                    run_id,
                    "interrupt",
                    {"reason": error_type, "chunk": {"status": error_type, **interrupt_chunk}},
                    thread_id=thread_id,
                )
                await append_run_stream_event(run_id, "end", {"status": "interrupted"}, thread_id=thread_id)
                before = await _read_events(client, thread_id)
                assert before[-1]["type"] == "ask/user" and before[-1]["payload"]["kind"] == expected_ask_kind

                cancelled = await client.post(f"/api/v1/runs/{v1_run_id}/cancel", headers=HEADERS)
                assert cancelled.status_code == 200, cancelled.text
                assert cancelled.json() == {"ok": True}

                async with session_factory() as session:
                    row = (
                        await session.execute(
                            text(
                                "SELECT status, error_type, finished_at, worker_id FROM agent_runs WHERE id = :run_id"
                            ),
                            {"run_id": run_id},
                        )
                    ).one()
                    resume_count = (
                        await session.execute(
                            text("SELECT count(*) FROM agent_runs WHERE created_by_run_id = :run_id"),
                            {"run_id": run_id},
                        )
                    ).scalar_one()
                    current_run_id = (
                        await session.execute(
                            text("SELECT current_run_id FROM plane_compat_runs WHERE v1_run_id = :v1"),
                            {"v1": v1_run_id},
                        )
                    ).scalar_one()
                assert row.status == "cancelled" and row.error_type == "cancelled"
                assert row.finished_at is not None and row.worker_id is None
                assert resume_count == 0 and current_run_id == run_id

                after = await _read_events(client, thread_id)
                assert after[-1]["type"] == "turn/aborted"
                assert after[-1]["payload"] == {"reason": "cancelled", "run_id": v1_run_id}
                runs = await client.get(f"/api/v1/sessions/{thread_id}/runs", headers=HEADERS)
                assert runs.json()[0]["status"] == "aborted"
                # 已是终态：再次取消不再改变事实
                assert (await client.post(f"/api/v1/runs/{v1_run_id}/cancel", headers=HEADERS)).json() == {"ok": False}
        finally:
            await redis.delete(f"run:events:{run_id}", f"plane:proj:{run_id}", f"plane:proj:tools:{run_id}")


class _SseConnection:
    """按 ASGI 协议直接驱动应用读取常驻 SSE。

    httpx 的 ASGITransport 要等应用跑完整个响应才返回，读不了不结束的事件流；
    这里像真实服务器一样边收边转发，并在 close 时下发 http.disconnect。
    """

    def __init__(self, path: str, query: str):
        self.frames: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        self.status: int | None = None
        self._disconnected = asyncio.Event()
        self._request_delivered = False
        self._buffer = ""
        self.task = asyncio.create_task(app(self._scope(path, query), self._receive, self._send))

    @staticmethod
    def _scope(path: str, query: str) -> dict:
        return {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "headers": [(b"authorization", b"Bearer test")],
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "server": ("test", 80),
            "client": ("127.0.0.1", 1),
            "root_path": "",
        }

    async def _receive(self) -> dict:
        if not self._request_delivered:
            self._request_delivered = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await self._disconnected.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: dict) -> None:
        if message["type"] == "http.response.start":
            self.status = message["status"]
            return
        self._buffer += message.get("body", b"").decode()
        while "\n\n" in self._buffer:
            frame, self._buffer = self._buffer.split("\n\n", 1)
            event = ""
            data_lines: list[str] = []
            for line in frame.splitlines():
                if line.startswith("event:"):
                    event = line[len("event:") :].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[len("data:") :].strip())
            if data_lines:
                await self.frames.put((event, json.loads("\n".join(data_lines))))

    async def close(self) -> None:
        """模拟客户端断开并等请求收尾，释放它持有的数据库会话。"""
        self._disconnected.set()
        await asyncio.wait_for(self.task, 5)


async def test_plane_event_stream_forwards_live_deltas_between_postgres_polls(monkeypatch):
    """run 事件流新写入的增量由 Redis 快轮询转发，不等待下一次 PostgreSQL 轮询。"""
    import server.routers.plane_compat_router as router_mod
    from yuxi.services.run_queue_service import append_run_stream_event
    from yuxi.storage.redis import get_async_redis_client

    async with _isolated_plane_api(monkeypatch) as session_factory:
        run_id = f"pytest-plane-{uuid.uuid4().hex}"

        async def fake_submit(*, request_input, current_user, db):
            return {"run_id": run_id, "status": "dispatched"}

        @asynccontextmanager
        async def stream_session():
            # 事件流循环自己从全局 pg_manager 取会话，指向隔离 Schema
            async with session_factory() as session:
                yield session

        postgres_polls: list[int] = []
        real_events_after = compat_service.PlaneSessionCompatService.events_after

        async def counting_events_after(self, thread_id, user, after_seq):
            postgres_polls.append(after_seq)
            return await real_events_after(self, thread_id, user, after_seq)

        monkeypatch.setattr(compat_service, "submit_agent_request", fake_submit)
        monkeypatch.setattr(
            "yuxi.storage.postgres.manager.pg_manager",
            SimpleNamespace(get_async_session_context=stream_session),
        )
        monkeypatch.setattr(compat_service.PlaneSessionCompatService, "events_after", counting_events_after)
        # PostgreSQL 只在首轮回放，之后 30 秒内不再轮询：增量只能靠 Redis 快轮询送达
        monkeypatch.setattr(router_mod, "SSE_LIVE_POLL_SECONDS", 30.0)
        redis = await get_async_redis_client()
        stream: _SseConnection | None = None
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                thread_id, _conversation_id = await _create_session(
                    client, session_factory, "YUXI_TEST_CONVERSATION_plane-stream"
                )
                submitted = await client.post(
                    f"/api/v1/sessions/{thread_id}/runs",
                    json={"text": "你好", "external_run_id": f"ext-{run_id}"},
                    headers=HEADERS,
                )
                assert submitted.status_code == 202, submitted.text
                v1_run_id = submitted.json()["run_id"]

                stream = _SseConnection(f"/api/v1/sessions/{thread_id}/events/stream", "after_seq=-1")
                replayed = [(await asyncio.wait_for(stream.frames.get(), 5))[0] for _ in range(2)]
                assert replayed == ["turn/start", "user/message"]
                assert stream.status == 200
                # 等循环记下事件流末尾后再写入，避免被"从流末尾开始"的规则跳过
                await asyncio.sleep(0.5)

                for text in ("你好", "，世界", "！"):
                    await append_run_stream_event(
                        run_id, "messages", {"items": [_delta_chunk(text)]}, thread_id=thread_id
                    )
                    event, data = await asyncio.wait_for(stream.frames.get(), 5)
                    assert (event, data["type"], data["payload"]["text"]) == ("llm/delta", "llm/delta", text)
                    assert data["payload"]["run_id"] == v1_run_id
                    assert data["seq"] == 0  # 瞬态增量不占 durable 序号

                assert postgres_polls == [-1]
        finally:
            if stream is not None:
                await stream.close()
            await redis.delete(f"run:events:{run_id}", f"plane:proj:{run_id}", f"plane:proj:tools:{run_id}")
