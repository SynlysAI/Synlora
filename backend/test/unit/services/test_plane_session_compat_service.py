from __future__ import annotations

import importlib
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

service = importlib.import_module("yuxi.services.plane_session_compat_service")
context_service = importlib.import_module("yuxi.services.plane_context_service")
from yuxi.services.plane_context_service import (  # noqa: E402
    PlaneMcpRuntime,
    ResearchContextError,
    ResearchContextMetadata,
)
from yuxi.services.plane_auth_service import PlaneConfig  # noqa: E402

USER = SimpleNamespace(id=7, uid="plane:p1", username="alice", role="user")


class _Scalars(list):
    def all(self):
        return list(self)


class FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value

    def scalars(self):
        return _Scalars(self._value if isinstance(self._value, list) else [])


class FakeDb:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.commits = 0

    async def execute(self, _query):
        value = self.results.pop(0) if self.results else None
        return FakeResult(value)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


class FakeEvents:
    def __init__(self):
        self.rows = []
        self._next_seq = -1

    async def max_seq(self, _thread_id):
        return self._next_seq

    async def append(self, *, thread_id, seq, event_type, run_id, payload, source_key=None):
        self._next_seq = seq
        row = SimpleNamespace(
            thread_id=thread_id,
            seq=seq,
            event_type=event_type,
            run_id=run_id,
            payload=payload,
            source_key=source_key,
        )
        self.rows.append(row)
        return row

    async def source_exists(self, _thread_id, source_key):
        return any(row.source_key == source_key for row in self.rows)

    async def projected_tool_call_ids(self, _thread_id, _run_id):
        return {row.payload["tool_call"]["id"] for row in self.rows if row.event_type == "tool/call"}

    async def events_after(self, _thread_id, after_seq, limit=500):
        return [row for row in self.rows if row.seq > after_seq][:limit]

    async def event_counts(self, _thread_id):
        return {}


class FakeRuns:
    def __init__(self, rows):
        self.rows = rows
        self.updated = None

    async def list_for_thread(self, _thread_id):
        return self.rows

    async def get_by_external_run_id(self, _external):
        return None

    async def get_by_v1_run_id(self, v1):
        return next((row for row in self.rows if row.v1_run_id == v1), None)

    async def set_current_run_id(self, row, run_id):
        self.updated = (row.v1_run_id, run_id)


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value


def _mapping(v1="v1-run", thread="t1", current="run-internal"):
    return SimpleNamespace(
        v1_run_id=v1,
        thread_id=thread,
        uid=USER.uid,
        external_run_id="ext-1",
        current_run_id=current,
        label="hi",
        created_at=None,
        updated_at=None,
    )


def _conversation(thread="t1", *, agent_id="default-chatbot", extra_metadata=None):
    return SimpleNamespace(
        thread_id=thread,
        uid=USER.uid,
        agent_id=agent_id,
        status="active",
        extra_metadata=extra_metadata if extra_metadata is not None else {},
    )


def _completed_run(output_message_id=11):
    """completed 内部 run 的最小投影形状（含 ORM 行上的时间与 manifest 字段）。"""
    return SimpleNamespace(
        status="completed",
        output_message_id=output_message_id,
        agent_slug="default-chatbot",
        created_at=None,
        finished_at=None,
        manifest=None,
    )


def _envelope(event, payload):
    return {"seq": f"1-{event}", "event_type": event, "payload": {"schema_version": 1, "payload": payload}, "ts": 1}


def _make_service(db, mappings):
    svc = service.PlaneSessionCompatService(db)
    svc.runs = FakeRuns(mappings)
    svc.events = FakeEvents()
    return svc


# ---------------------------------------------------------------------------
# 事件投影转换矩阵
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_projection_converts_full_lifecycle(monkeypatch):
    db = FakeDb(
        results=[
            "run-internal",
            _completed_run(),
            SimpleNamespace(id=9, content="最终回复"),
        ]
    )
    db.results.append(
        [
            SimpleNamespace(
                id=88,
                content="工具输出",
                execution_status="completed",
                extra_metadata={"tool_name": "web_search", "tool_call_id": "tc1"},
            )
        ]
    )
    svc = _make_service(db, [_mapping()])
    redis = FakeRedis()
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))
    events = [
        # turn/start 在提交时落库，metadata 信标不再投影（避免 resume 后重复 turn）
        _envelope("metadata", {"request_id": "v1-run"}),
        _envelope("end", {"status": "completed"}),
    ]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    types = [row.event_type for row in svc.events.rows]
    assert types == ["assistant/message", "tool/result", "turn/end"]
    assert svc.events.rows[0].payload["content"] == "最终回复"
    assert svc.events.rows[1].payload["name"] == "web_search"
    assert svc.events.rows[1].payload["ok"] is True
    assert redis.store["plane:proj:run-internal"] == "1-end"


@pytest.mark.asyncio
async def test_projection_is_idempotent_via_cursor(monkeypatch):
    db = FakeDb(results=["run-internal", []])
    svc = _make_service(db, [_mapping()])
    redis = FakeRedis()
    redis.store["plane:proj:run-internal"] = "1-end"
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))

    async def read_after_cursor(_run_id, *, after_seq, limit=500):
        assert after_seq == "1-end"
        return []

    monkeypatch.setattr(service, "list_run_stream_events", read_after_cursor)
    await svc.project_pending_events("t1")
    assert svc.events.rows == []


@pytest.mark.asyncio
async def test_projection_replay_deduplicates_by_source_key(monkeypatch):
    """游标丢失（如 Redis 重启）整批重放时，源键幂等保证不产生重复事件。"""
    db = FakeDb(
        results=[
            "run-internal",
            _completed_run(),
            SimpleNamespace(id=9, content="回复"),
        ]
    )
    db.results.append([])
    svc = _make_service(db, [_mapping()])
    redis = FakeRedis()
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))
    events = [_envelope("error", {"chunk": {"error_type": "x", "error_message": "m"}})]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    redis.store.pop("plane:proj:run-internal")  # 模拟游标丢失
    db2 = FakeDb(results=["run-internal", []])
    svc2 = _make_service(db2, [_mapping()])
    svc2.events = svc.events  # 两次投影共享同一 durable 存储（真实场景为同表）
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))
    await svc2.project_pending_events("t1")
    assert len(svc.events.rows) == 1  # 源键已存在，重放零新增


@pytest.mark.asyncio
async def test_projection_maps_interrupt_and_aborted(monkeypatch):
    # 每个终态信标先读取内部 run 供结构化日志，再补齐工具结果
    db = FakeDb(results=["run-internal", None, [], None, []])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    events = [
        _envelope(
            "interrupt",
            {
                "reason": "human_approval",
                "chunk": {"approval": {"action_requests": [{"name": "execute", "id": "tc9", "args": {"cmd": "ls"}}]}},
            },
        ),
        _envelope("end", {"status": "interrupted"}),
        _envelope("error", {"chunk": {"error_type": "model_error", "error_message": "失败"}}),
        _envelope("end", {"status": "cancelled"}),
    ]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    types = [row.event_type for row in svc.events.rows]
    # interrupted 不收尾 turn；error→error；cancelled→turn/aborted
    assert types == ["ask/user", "error", "turn/aborted"]
    ask = svc.events.rows[0].payload
    assert ask["kind"] == "approval" and ask["tool"] == "execute"
    assert svc.events.rows[2].payload["reason"] == "cancelled"


@pytest.mark.asyncio
async def test_projection_preserves_max_steps_error_code(monkeypatch):
    """recursion limit 以 max_steps 稳定码投影，Plane 可复用“继续作答”。"""
    db = FakeDb(results=["run-internal", None, [], None, []])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    events = [_envelope("error", {"chunk": {"error_type": "max_steps", "error_message": "达到步数上限"}})]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    error_rows = [row for row in svc.events.rows if row.event_type == "error"]
    assert error_rows[0].payload["code"] == "max_steps"


def _question_interrupt_envelope():
    return _envelope("interrupt", {"chunk": {"questions": [{"question_id": "q1", "question": "继续？"}]}})


def _ask_tool_message(message_id: int, tool_name: str = "ask_user_question"):
    return SimpleNamespace(
        id=message_id,
        content="",
        execution_status="interrupted",
        extra_metadata={"tool_name": tool_name, "tool_call_id": f"tc-{message_id}"},
    )


@pytest.mark.asyncio
async def test_projection_maps_question_interrupt_with_tool_call_id(monkeypatch):
    """提问事件带 ask_user_question 的调用 id，Plane 用它把卡片与随后的工具结果对应。"""
    # 同一 run 里排在后面的其他工具消息不能被误认成提问调用
    db = FakeDb(results=["run-internal", [_ask_tool_message(91, "ls"), _ask_tool_message(77)]])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    events = [_question_interrupt_envelope()]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    assert svc.events.rows[0].event_type == "ask/user"
    assert svc.events.rows[0].payload == {
        "kind": "question",
        "questions": [{"question_id": "q1", "question": "继续？"}],
        "run_id": "v1-run",
        "tool_call_id": "tc-77",
    }


@pytest.mark.asyncio
async def test_projection_omits_tool_call_id_without_ask_tool_message(monkeypatch):
    """找不到 ask_user_question 工具消息时提问事件仍然投影，只是不带 tool_call_id。"""
    db = FakeDb(results=["run-internal", [_tool_message(55, "tc-55")]])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    events = [_question_interrupt_envelope()]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    assert svc.events.rows[0].event_type == "ask/user"
    assert svc.events.rows[0].payload["kind"] == "question"
    assert "tool_call_id" not in svc.events.rows[0].payload


def _async(value):
    return _AsyncWrap(value)


class _AsyncWrap:
    def __init__(self, value):
        self._value = value

    def __await__(self):
        if False:
            yield
        return self._value


def _async_return(value):
    return _AsyncWrap(value)


# ---------------------------------------------------------------------------
# 审批桥与取消
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_answer_allows_and_rejects_approval(monkeypatch):
    for text, expected in (("允许", "approve"), ("拒绝", "reject"), ("随便", "reject")):
        db = FakeDb(
            results=[
                _conversation(),
                "run-internal",
                SimpleNamespace(
                    status="interrupted", error_type="human_approval_required", agent_slug="default-chatbot"
                ),
            ]
        )
        svc = _make_service(db, [_mapping()])
        calls = {}

        async def fake_resume(**kwargs):
            calls.update(kwargs)
            return {"run_id": "run-resumed"}

        monkeypatch.setattr(service, "create_resume_run_view", fake_resume)
        result = await svc.answer_run("v1-run", USER, text)
        assert result == {"ok": True}
        assert calls["resume"] == {"decisions": [{"type": expected}]}
        assert svc.runs.updated == ("v1-run", "run-resumed")


@pytest.mark.asyncio
async def test_answer_rejects_when_not_interrupted():
    db = FakeDb(
        results=[
            _conversation(),
            "run-internal",
            SimpleNamespace(status="completed", error_type=None, agent_slug="default-chatbot"),
        ]
    )
    svc = _make_service(db, [_mapping()])
    with pytest.raises(HTTPException) as exc:
        await svc.answer_run("v1-run", USER, "允许")
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_answer_passes_structured_question_answers(monkeypatch):
    """结构化回答原样作为 resume（与 Synlora 网页端同形），全部跳过即空对象。"""
    for answers in ({"q-1": "current_chain", "q-2": ["a", "b"]}, {}):
        db = FakeDb(
            results=[
                _conversation(),
                "run-internal",
                SimpleNamespace(
                    status="interrupted", error_type="ask_user_question_required", agent_slug="default-chatbot"
                ),
            ]
        )
        svc = _make_service(db, [_mapping()])
        calls = {}

        async def fake_resume(**kwargs):
            calls.update(kwargs)
            return {"run_id": "run-resumed"}

        monkeypatch.setattr(service, "create_resume_run_view", fake_resume)
        assert await svc.answer_run("v1-run", USER, "", answers=answers) == {"ok": True}
        assert calls["resume"] == answers
        assert svc.runs.updated == ("v1-run", "run-resumed")


@pytest.mark.asyncio
async def test_answer_keeps_legacy_text_shape_without_structured_answers(monkeypatch):
    """未带结构化回答时沿用纯文本形状，审批桥不受影响。"""
    interrupted = SimpleNamespace(
        status="interrupted", error_type="ask_user_question_required", agent_slug="default-chatbot"
    )
    svc = _make_service(FakeDb(results=[_conversation(), "run-internal", interrupted]), [_mapping()])
    calls = {}

    async def fake_resume(**kwargs):
        calls.update(kwargs)
        return {"run_id": "run-resumed"}

    monkeypatch.setattr(service, "create_resume_run_view", fake_resume)
    await svc.answer_run("v1-run", USER, "当前这条")
    assert calls["resume"] == {"answers": [{"answer": "当前这条"}]}


@pytest.mark.asyncio
async def test_cancel_on_running_requests_cancel(monkeypatch):
    db = FakeDb(
        results=[
            _conversation(),
            "run-internal",
            SimpleNamespace(status="running", error_type=None, agent_slug="default-chatbot"),
        ]
    )
    svc = _make_service(db, [_mapping()])
    cancelled = {}

    async def fake_cancel(**kwargs):
        cancelled.update(kwargs)
        return SimpleNamespace(status="cancel_requested")

    monkeypatch.setattr(service, "request_cancel_agent_run", fake_cancel)
    assert await svc.cancel_run("v1-run", USER) == {"ok": True}
    assert cancelled["run_id"] == "run-internal"
    assert cancelled["cascade_children"] is True


@pytest.mark.asyncio
async def test_cancel_follows_resume_committed_while_waiting_for_parent_lock(monkeypatch):
    """恢复先提交时，取消操作同一恢复链的新 Run，而不是已被恢复的父 Run。"""
    db = FakeDb(
        results=[
            _conversation(),
            "parent-run",
            SimpleNamespace(status="interrupted"),
            "resume-run",
            SimpleNamespace(status="pending"),
        ]
    )
    svc = _make_service(db, [_mapping(current="parent-run")])

    async def fake_cancel(*, run_id, **kwargs):
        assert run_id == "resume-run"

    monkeypatch.setattr(service, "request_cancel_agent_run", fake_cancel)
    assert await svc.cancel_run("v1-run", USER) == {"ok": True}


@pytest.mark.asyncio
async def test_cancel_on_terminal_returns_not_ok():
    db = FakeDb(
        results=[
            _conversation(),
            "run-internal",
            SimpleNamespace(status="completed", error_type=None, agent_slug="default-chatbot"),
        ]
    )
    svc = _make_service(db, [_mapping()])
    assert await svc.cancel_run("v1-run", USER) == {"ok": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("error_type", ["ask_user_question_required", "human_approval_required"])
async def test_cancel_on_interrupted_run_transitions_to_cancelled(monkeypatch, error_type):
    """提问与审批中断统一收敛为 cancelled：不创建拒绝 resume run，发布后代停止信号与 end 信标。"""
    db = FakeDb(
        results=[
            _conversation(),
            "run-internal",
            SimpleNamespace(status="interrupted", error_type=error_type, agent_slug="default-chatbot"),
            "run-internal",
        ]
    )
    svc = _make_service(db, [_mapping()])
    cancelled = SimpleNamespace(status="interrupted", error_type=error_type, agent_slug="default-chatbot")
    transitions, signals, envelopes = [], [], []

    async def fake_transition(_repo, *, run_id, uid):
        transitions.append((run_id, uid))
        return cancelled, True, [("child-1", "t1")]

    async def fake_resume(**kwargs):
        raise AssertionError("interrupted 取消不应创建 resume run")

    async def fake_signals(run_ids):
        signals.extend(run_ids)

    async def fake_append(run_id, event_type, payload, *, thread_id=None):
        envelopes.append((run_id, event_type, payload, thread_id))

    monkeypatch.setattr(service.AgentRunRepository, "cancel_interrupted_run", fake_transition)
    monkeypatch.setattr(service, "create_resume_run_view", fake_resume)
    monkeypatch.setattr(service, "publish_cancel_signals", fake_signals)
    monkeypatch.setattr(service, "append_run_stream_event", fake_append)
    assert await svc.cancel_run("v1-run", USER) == {"ok": True}
    assert transitions == [("run-internal", USER.uid)]
    assert db.commits == 1
    assert signals == ["child-1"]
    assert envelopes == [
        (
            "run-internal",
            "end",
            {"status": "cancelled", "chunk": {"status": "interrupted", "message": "对话已取消"}},
            "t1",
        )
    ]
    assert svc.runs.updated is None  # 映射仍指向原 run，未换 resume run


@pytest.mark.asyncio
async def test_cancel_on_interrupted_run_lost_race_returns_not_ok(monkeypatch):
    """取消与回答竞争时未转换：不提交、不发信号、不发终态事件。"""
    db = FakeDb(
        results=[
            _conversation(),
            "run-internal",
            SimpleNamespace(status="interrupted", error_type="ask_user_question_required", agent_slug="a"),
            "run-internal",
        ]
    )
    svc = _make_service(db, [_mapping()])
    published = []

    async def fake_transition(_repo, *, run_id, uid):
        return None, False, []

    async def fail_publish(*args, **kwargs):
        published.append((args, kwargs))

    monkeypatch.setattr(service.AgentRunRepository, "cancel_interrupted_run", fake_transition)
    monkeypatch.setattr(service, "publish_cancel_signals", fail_publish)
    monkeypatch.setattr(service, "append_run_stream_event", fail_publish)
    assert await svc.cancel_run("v1-run", USER) == {"ok": False}
    assert db.commits == 0 and published == []


def test_run_origin_and_terminal_log_fields():
    """自动化来源按对账键前缀识别；终态日志带 run、对账键、来源、智能体、模型、状态与耗时。"""
    assert service.run_origin("automation:7f1c") == "automation"
    assert service.run_origin("agent-dock-run") == "plane"
    assert service.run_origin(None) == "plane"
    run = SimpleNamespace(
        agent_slug="plane-alert-judge",
        created_at=datetime(2026, 12, 3, 9, 0, 0),
        finished_at=datetime(2026, 12, 3, 9, 0, 1, 500000),
        manifest={"model": {"spec": "ci-replay:deterministic-chat"}},
    )
    captured = []
    sink_id = service.logger.add(lambda message: captured.append(str(message)), level="INFO")
    try:
        service._log_run_event(
            "finished", v1_run_id="v1-run", external_run_id="automation:7f1c", run=run, status="cancelled"
        )
    finally:
        service.logger.remove(sink_id)
    assert any(
        "plane.run.finished run_id=v1-run external_run_id=automation:7f1c origin=automation" in line
        and "agent=plane-alert-judge model=ci-replay:deterministic-chat status=cancelled duration_ms=1500" in line
        for line in captured
    )


# ---------------------------------------------------------------------------
# 会话智能体绑定
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_session_binds_configured_agent(monkeypatch):
    """新建会话的智能体：请求体 → 部署配置 → 默认智能助手。"""
    cases = [
        (PlaneConfig(plane_agent_slug="agent-openeva"), {}, "agent-openeva"),
        (PlaneConfig(), {}, "default-chatbot"),
        (PlaneConfig(plane_agent_slug="agent-openeva"), {"assistant_id": "agent-explicit"}, "agent-explicit"),
    ]

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return SimpleNamespace(
                thread_id="thread-1",
                agent_id="default-chatbot",
                uid=USER.uid,
                title="",
                status="active",
                project_id=None,
                extra_metadata={"source": "plane", "plane": {}},
                created_at=None,
                updated_at=None,
            )

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    for config, body, expected in cases:
        bound = []

        async def fake_thread_view(**kwargs):
            bound.append(kwargs["agent_slug"])
            return {"id": "thread-1"}

        monkeypatch.setattr(service, "plane_config", config)
        monkeypatch.setattr(service, "create_thread_view", fake_thread_view)
        await service.PlaneSessionCompatService(FakeDb()).create_session(user=USER, body={"title": "t", **body})
        assert bound == [expected]


@pytest.mark.asyncio
async def test_create_session_passes_no_shared_project_for_plane_sessions(monkeypatch):
    """Plane 会话不再绑定共享的 Plane 工作区项目，由原生链路按会话创建 implicit Project。"""
    plane_meta = {"workspace": {"id": "ws-1", "slug": "ws", "name": "研发工作区"}, "target": {"type": "WORKSPACE"}}
    captured: list[str | None] = []

    async def fake_thread_view(**kwargs):
        captured.append(kwargs["project_id"])
        return {"id": "thread-1"}

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return SimpleNamespace(
                thread_id="thread-1",
                agent_id="default-chatbot",
                uid=USER.uid,
                title="",
                status="active",
                project_id="implicit-project",
                extra_metadata={"source": "plane", "plane": {"plane_meta": plane_meta}},
                created_at=None,
                updated_at=None,
            )

    class RecordingDb(FakeDb):
        def __init__(self):
            super().__init__()
            self.execute_calls = 0

        async def execute(self, _query):
            self.execute_calls += 1
            return await super().execute(_query)

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "create_thread_view", fake_thread_view)
    db = RecordingDb()
    compat = service.PlaneSessionCompatService(db)

    first = await compat.create_session(user=USER, body={"title": "节点 A", "plane_meta": plane_meta})
    second = await compat.create_session(user=USER, body={"title": "节点 B", "plane_meta": plane_meta})

    assert captured == [None, None]
    assert first["project_id"] == second["project_id"] == "implicit-project"
    assert db.execute_calls == 0  # 没有查询或创建共享项目
    assert db.commits == 0

    await compat.create_session(user=USER, body={"title": "t", "project_id": "proj-explicit"})
    assert captured[-1] == "proj-explicit"


@pytest.mark.asyncio
async def test_create_session_records_surface_and_checks_schedule_agent(monkeypatch):
    """surface 落进会话 metadata；schedule 会话只接受当前发布 schedule 入口的智能体。"""
    stored_metadata: list[dict] = []
    checked: list[str] = []
    published = {"surfaces": ["chat"]}

    class FakeAgentRepository:
        def __init__(self, _db):
            pass

        async def get_visible_by_slug(self, *, slug, user, **_kwargs):
            checked.append(slug)
            return SimpleNamespace(slug=slug)

    async def fake_thread_view(**kwargs):
        stored_metadata.append(kwargs["metadata"])
        return {"id": "thread-1"}

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return SimpleNamespace(
                thread_id="thread-1",
                agent_id="default-chatbot",
                uid=USER.uid,
                title="",
                status="active",
                project_id=None,
                extra_metadata={"source": "plane", "plane": {}},
                created_at=None,
                updated_at=None,
            )

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "create_thread_view", fake_thread_view)
    monkeypatch.setattr(service, "AgentRepository", FakeAgentRepository)
    monkeypatch.setattr(service, "published_manifest", lambda _agent: SimpleNamespace(surfaces=published["surfaces"]))
    compat = service.PlaneSessionCompatService(FakeDb())

    await compat.create_session(user=USER, body={"title": "对话"})
    assert stored_metadata[-1]["plane"]["surface"] == "chat"
    assert checked == []

    with pytest.raises(HTTPException) as rejected:
        await compat.create_session(user=USER, body={"title": "定时", "surface": "schedule"})
    assert rejected.value.status_code == 403
    assert stored_metadata[-1]["plane"]["surface"] == "chat"  # 拒绝的请求没有创建会话

    published["surfaces"] = ["chat", "schedule"]
    await compat.create_session(user=USER, body={"title": "定时", "surface": "schedule", "assistant_id": "patrol"})
    assert stored_metadata[-1]["plane"]["surface"] == "schedule"
    assert checked == ["default-chatbot", "patrol"]

    with pytest.raises(HTTPException) as invalid:
        await compat.create_session(user=USER, body={"title": "t", "surface": "other"})
    assert invalid.value.status_code == 422


@pytest.mark.asyncio
async def test_submit_run_keeps_session_project_without_rebinding_shared_workspace(monkeypatch):
    """提交运行不再把会话重绑到 Plane 共享工作区项目，历史文件不进入新 Run 的 Workdir。"""
    conversation = SimpleNamespace(
        thread_id="thread-1",
        agent_id="default-chatbot",
        uid=USER.uid,
        title="",
        status="active",
        project_id="implicit-project",
        extra_metadata={"source": "plane", "plane": {}},
        created_at=None,
        updated_at=None,
    )

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return conversation

    class FakeRunRepository:
        async def create(self, _values):
            return None

    class RecordingDb(FakeDb):
        def __init__(self):
            super().__init__()
            self.execute_calls = 0

        async def execute(self, _query):
            self.execute_calls += 1
            return await super().execute(_query)

    async def noop(self, *_args, **_kwargs):
        return None

    async def fake_validate(*, token, expected):
        return None

    async def fake_submit(*, request_input, current_user, db):
        return {"status": "queued", "run_id": "run-1"}

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "validate_research_context", fake_validate)
    monkeypatch.setattr(service, "submit_agent_request", fake_submit)
    for name in ("_append_turn_start", "_append_user_message_event", "_maybe_set_title"):
        monkeypatch.setattr(service.PlaneSessionCompatService, name, noop)
    db = RecordingDb()
    compat = service.PlaneSessionCompatService(db)
    compat.runs = FakeRunRepository()

    await compat.submit_run(
        thread_id="thread-1",
        user=USER,
        text="继续",
        research_context=_context(target={"type": "WORKSPACE", "workspace_id": "ws-1", "workspace_slug": "ws"}),
        plane_meta={"workspace": {"id": "ws-1", "slug": "ws", "name": "研发工作区"}, "target": {"type": "WORKSPACE"}},
    )

    assert conversation.project_id == "implicit-project"
    assert db.execute_calls == 0  # 未查询/创建共享项目
    assert db.commits == 1  # 只有 run 映射落库，没有重绑提交


@pytest.mark.asyncio
async def test_submit_run_records_plane_user_in_origin_metadata(monkeypatch):
    """提交运行时把 Plane 传入的当前用户随运行保存（worker 据此渲染提示词）；未传则为 None。"""
    conversation = SimpleNamespace(
        thread_id="thread-1",
        agent_id="default-chatbot",
        uid=USER.uid,
        title="",
        status="active",
        project_id=None,
        extra_metadata={"source": "plane", "plane": {}},
        created_at=None,
        updated_at=None,
    )

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return conversation

    class FakeRunRepository:
        async def create(self, _values):
            return None

    async def noop(self, *_args, **_kwargs):
        return None

    saved = []

    async def fake_submit(*, request_input, current_user, db):
        saved.append(request_input.origin.metadata["plane"]["plane_user"])
        return {"status": "queued", "run_id": "run-1"}

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "submit_agent_request", fake_submit)
    for name in ("_append_turn_start", "_append_user_message_event", "_maybe_set_title"):
        monkeypatch.setattr(service.PlaneSessionCompatService, name, noop)
    compat = service.PlaneSessionCompatService(FakeDb())
    compat.runs = FakeRunRepository()

    plane_user = {"id": "1bf6587e-a3d6-49a6-882a-4dc14740a2b4", "display_name": "肖旭"}
    await compat.submit_run(thread_id="thread-1", user=USER, text="我有哪些待办", plane_user=plane_user)
    await compat.submit_run(thread_id="thread-1", user=USER, text="你好")
    assert saved == [plane_user, None]


@pytest.mark.asyncio
async def test_submit_run_validates_and_stores_interactive_weekly_report(monkeypatch):
    """交互式周报块校验后入运行元数据，令牌只写 Redis；非法形状与缺凭证被拒绝。"""
    conversation = SimpleNamespace(
        thread_id="thread-1",
        agent_id="default-chatbot",
        uid=USER.uid,
        title="",
        status="active",
        project_id=None,
        extra_metadata={"source": "plane", "plane": {}},
        created_at=None,
        updated_at=None,
    )

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return conversation

    class FakeRunRepository:
        async def create(self, _values):
            return None

    async def noop(self, *_args, **_kwargs):
        return None

    async def fake_validate(*, token, expected):
        return None

    saved: list = []
    stored: list = []
    submit_status = {"value": "queued"}

    async def fake_submit(*, request_input, current_user, db, before_enqueue=None):
        saved.append(request_input.origin.metadata["plane"].get("weekly_report"))
        if submit_status["value"] == "queued" and before_enqueue is not None:
            await before_enqueue()
        return {"status": submit_status["value"], "run_id": "run-1"}

    async def fake_store(thread_id, token):
        stored.append((thread_id, token))

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "validate_research_context", fake_validate)
    monkeypatch.setattr(service, "submit_agent_request", fake_submit)
    monkeypatch.setattr(service, "store_plane_weekly_report_token", fake_store)
    for name in ("_append_turn_start", "_append_user_message_event", "_maybe_set_title"):
        monkeypatch.setattr(service.PlaneSessionCompatService, name, noop)
    compat = service.PlaneSessionCompatService(FakeDb())
    compat.runs = FakeRunRepository()

    weekly_token = "pwr_" + "a" * 40
    weekly_report = {
        "url": "http://plane.test/api/research/workspaces/ws-slug/weekly-report-agent/mcp/",
        "grant_id": "g-1",
        "allowed_actions": ["read_reports", "save_draft"],
        "allowed_tools": ["get_weekly_report_context", "execute_weekly_report_operation"],
        "expires_at": "2026-12-29T10:00:00+00:00",
    }
    await compat.submit_run(
        thread_id="thread-1",
        user=USER,
        text="查看当前周报",
        research_context=_context(),
        weekly_report=weekly_report,
        weekly_report_token=weekly_token,
    )

    assert stored == [("thread-1", weekly_token)]
    assert saved == [weekly_report]
    assert weekly_token not in json.dumps(saved[0])

    with pytest.raises(HTTPException) as missing_token:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            research_context=_context(),
            weekly_report=weekly_report,
            weekly_report_token="",
        )
    assert missing_token.value.status_code == 401

    with pytest.raises(HTTPException) as bad_tool:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            research_context=_context(),
            weekly_report={**weekly_report, "allowed_tools": ["get_weekly_report_context", "arbitrary_tool"]},
            weekly_report_token=weekly_token,
        )
    assert bad_tool.value.status_code == 422

    with pytest.raises(HTTPException) as missing_context:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            weekly_report=weekly_report,
            weekly_report_token=weekly_token,
        )
    assert missing_context.value.status_code == 403

    with pytest.raises(HTTPException) as wrong_issuer:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            research_context=_context(),
            weekly_report={**weekly_report, "url": "http://127.0.0.1:8000/weekly-report-agent/mcp/"},
            weekly_report_token=weekly_token,
        )
    assert wrong_issuer.value.status_code == 403

    submit_status["value"] = "rejected"
    with pytest.raises(HTTPException) as rejected:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            research_context=_context(),
            weekly_report=weekly_report,
            weekly_report_token=weekly_token,
        )
    assert rejected.value.status_code == 429
    assert stored == [("thread-1", weekly_token)]  # 被拒绝的请求不覆盖线程令牌

    submit_status["value"] = "queued"
    conversation.extra_metadata["plane"]["surface"] = "schedule"
    with pytest.raises(HTTPException) as scheduled:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            research_context=_context(),
            weekly_report=weekly_report,
            weekly_report_token=weekly_token,
        )
    assert scheduled.value.status_code == 403
    conversation.extra_metadata["plane"]["surface"] = "chat"

    async def noop_runtime(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "validate_system_runtime", noop_runtime)
    automation_context = _context(subject={"plane_user_id": "p1", "scope_kind": "SYSTEM_AUTOMATION"})
    conversation.extra_metadata["plane"]["research_context"] = automation_context.model_dump(mode="json")
    with pytest.raises(HTTPException) as automated:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="查看当前周报",
            research_context=automation_context,
            external_run_id="automation:auto-1",
            weekly_report=weekly_report,
            weekly_report_token=weekly_token,
        )
    assert automated.value.status_code == 403
    assert "系统自动化" in automated.value.detail


@pytest.mark.asyncio
async def test_submit_run_normalizes_workflow_contract_metadata(monkeypatch):
    """版本化工作流契约随运行保存；缺关键版本字段时拒绝提交。"""
    conversation = SimpleNamespace(
        thread_id="thread-1",
        agent_id="default-chatbot",
        uid=USER.uid,
        title="",
        status="active",
        project_id=None,
        extra_metadata={"source": "plane", "plane": {}},
        created_at=None,
        updated_at=None,
    )

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return conversation

    class FakeRunRepository:
        async def create(self, _values):
            return None

    async def noop(self, *_args, **_kwargs):
        return None

    saved: list = []

    async def fake_submit(*, request_input, current_user, db):
        saved.append(request_input.origin.metadata["plane"].get("workflow"))
        return {"status": "queued", "run_id": "run-1"}

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "submit_agent_request", fake_submit)
    for name in ("_append_turn_start", "_append_user_message_event", "_maybe_set_title"):
        monkeypatch.setattr(service.PlaneSessionCompatService, name, noop)
    compat = service.PlaneSessionCompatService(FakeDb())
    compat.runs = FakeRunRepository()

    workflow = {
        "workflow_key": "stage_evaluation",
        "workflow_version": "stage-evaluation.v2",
        "input_version": "input-hash",
        "output_contract_version": "stage-evaluation-output.v2",
    }
    await compat.submit_run(thread_id="thread-1", user=USER, text="开始评估", workflow=workflow)

    assert saved == [workflow]

    with pytest.raises(HTTPException) as invalid:
        await compat.submit_run(
            thread_id="thread-1",
            user=USER,
            text="开始评估",
            workflow={"workflow_key": "stage_evaluation"},
        )
    assert invalid.value.status_code == 422


@pytest.mark.asyncio
async def test_submit_run_carries_surface_and_rechecks_schedule_agent(monkeypatch):
    """定时会话提交时 surface 随运行保存；智能体不再发布 schedule 入口时拒绝提交。"""
    conversation = SimpleNamespace(
        thread_id="thread-1",
        agent_id="patrol",
        uid=USER.uid,
        title="",
        status="active",
        project_id=None,
        extra_metadata={"source": "plane", "plane": {"surface": "schedule"}, "agent_chat_active": True},
        created_at=None,
        updated_at=None,
    )
    published = {"surfaces": ["chat", "schedule"]}
    surfaces_seen: list = []

    class FakeConversationRepository:
        def __init__(self, _db):
            pass

        async def get_conversation_by_thread_id(self, _thread_id):
            return conversation

    class FakeAgentRepository:
        def __init__(self, _db):
            pass

        async def get_visible_by_slug(self, *, slug, user, **_kwargs):
            return SimpleNamespace(slug=slug)

    class FakeRunRepository:
        async def create(self, _values):
            return None

    async def noop(self, *_args, **_kwargs):
        return None

    async def fake_submit(*, request_input, current_user, db):
        surfaces_seen.append(request_input.origin.metadata["plane"]["surface"])
        return {"status": "queued", "run_id": "run-1"}

    monkeypatch.setattr(service, "ConversationRepository", FakeConversationRepository)
    monkeypatch.setattr(service, "AgentRepository", FakeAgentRepository)
    monkeypatch.setattr(service, "published_manifest", lambda _agent: SimpleNamespace(surfaces=published["surfaces"]))
    monkeypatch.setattr(service, "submit_agent_request", fake_submit)
    for name in ("_append_turn_start", "_append_user_message_event", "_maybe_set_title"):
        monkeypatch.setattr(service.PlaneSessionCompatService, name, noop)
    compat = service.PlaneSessionCompatService(FakeDb())
    compat.runs = FakeRunRepository()

    await compat.submit_run(thread_id="thread-1", user=USER, text="信封")
    assert surfaces_seen == ["schedule"]

    conversation.extra_metadata["plane"]["surface"] = "chat"
    await compat.submit_run(thread_id="thread-1", user=USER, text="你好")
    assert surfaces_seen == ["schedule", "chat"]

    conversation.extra_metadata["plane"]["surface"] = "schedule"
    published["surfaces"] = ["chat"]
    with pytest.raises(HTTPException) as rejected:
        await compat.submit_run(thread_id="thread-1", user=USER, text="信封")
    assert rejected.value.status_code == 403
    assert surfaces_seen == ["schedule", "chat"]  # 拒绝的提交没有入队


@pytest.mark.asyncio
async def test_archived_session_rejects_submit_answer_cancel_and_approval_change():
    """旧智能体会话只读：继续提交、回答、取消与改审批模式均返回 409。"""
    archived = _conversation(agent_id="legacy-agent", extra_metadata={})
    for call in (
        lambda svc: svc.submit_run(thread_id="t1", user=USER, text="继续"),
        lambda svc: svc.answer_run("v1-run", USER, "允许"),
        lambda svc: svc.cancel_run("v1-run", USER),
        lambda svc: svc.patch_session("t1", USER, {"approval_mode": "always_allow"}),
    ):
        svc = _make_service(FakeDb(results=[archived]), [_mapping()])
        with pytest.raises(HTTPException) as failure:
            await call(svc)
        assert failure.value.status_code == 409


# ---------------------------------------------------------------------------
# 上下文校验
# ---------------------------------------------------------------------------


def _context(**overrides):
    values = {
        "schema_version": "agent-context.v3",
        "context_id": "ctx-1",
        "context_hash": "hash-1",
        "issuer": "http://plane.test",
        "target": {"type": "WORKSPACE", "workspace_id": "ws-1", "workspace_slug": "ws-slug"},
        "subject": {"plane_user_id": "p1"},
        "policy": {"policy_id": "pol-1", "policy_hash": "ph-1", "allowed_tools": ["plane_get_context"]},
        "manifest": {"version": 1, "hash": "mh-1"},
    }
    values.update(overrides)
    return ResearchContextMetadata(**values)


def test_plane_mcp_scope_validation():
    ok = PlaneMcpRuntime(url="http://plane.test/api/mcp/", connection_id="c1", allowed_tools=["plane_get_context"])
    context_service.validate_plane_mcp_scope(ok, _context())
    bad_url = PlaneMcpRuntime(url="http://evil.test/api/mcp/", connection_id="c1", allowed_tools=[])
    with pytest.raises(ResearchContextError) as exc:
        context_service.validate_plane_mcp_scope(bad_url, _context())
    assert exc.value.status_code == 403
    too_many = PlaneMcpRuntime(url="http://plane.test/api/mcp/", connection_id="c1", allowed_tools=["plane_write"])
    with pytest.raises(ResearchContextError):
        context_service.validate_plane_mcp_scope(too_many, _context())


def test_system_mcp_must_bind_the_signed_grant_and_exact_research_endpoint():
    """SYSTEM 只接受同一 grant、目标工作区与只读科研 MCP 入口。"""
    context = _context(
        subject={"plane_user_id": "p1", "scope_kind": "SYSTEM_AUTOMATION"},
        policy={"policy_id": "automation:research_alert.action_match", "allowed_tools": ["list_research_node_tasks"]},
    )
    mcp = PlaneMcpRuntime(
        url="http://plane.test/api/research/workspaces/ws-slug/agent-access/mcp/",
        connection_id=context.context_id,
        allowed_tools=["list_research_node_tasks"],
    )
    context_service.validate_plane_mcp_scope(mcp, context)
    for update in ({"connection_id": "another-grant"}, {"url": "http://plane.test/api/mcp/"}, {"allowed_tools": []}):
        with pytest.raises(ResearchContextError):
            context_service.validate_plane_mcp_scope(mcp.model_copy(update=update), context)

    from yuxi.services.plane_auth_service import system_plane_identity
    from yuxi.storage.postgres.models_business import Agent

    trusted = {
        "slug": "plane-alert-judge",
        "backend_id": "ChatbotAgent",
        "is_subagent": False,
        "created_by": None,
        "config_json": {"context": {}},
    }
    agent = Agent(**trusted)
    scoped_uid = f"plane:{system_plane_identity('ws-1', 'p1')}"
    context_service.validate_system_agent(context, uid=scoped_uid, agent=agent)
    for uid in ("plane:p1", f"plane:{system_plane_identity('ws-other', 'p1')}"):
        with pytest.raises(ResearchContextError):
            context_service.validate_system_agent(context, uid=uid, agent=agent)
    for changes in (
        {"backend_id": "SubAgentBackend"},
        {"created_by": "member"},
        {"is_subagent": True},
        {"config_json": {"context": {"tools": ["ask_user_question"]}}},
    ):
        with pytest.raises(ResearchContextError):
            context_service.validate_system_agent(context, uid=scoped_uid, agent=Agent(**{**trusted, **changes}))
    with pytest.raises(ResearchContextError):
        context_service.validate_system_agent(context, uid=scoped_uid, agent=None)


def test_plane_metadata_scope_validation():
    meta = {"workspace": {"id": "ws-1", "slug": "ws-slug"}, "target": {"type": "WORKSPACE"}}
    context_service.validate_plane_metadata_scope(meta, _context())
    with pytest.raises(ResearchContextError):
        context_service.validate_plane_metadata_scope(
            {"workspace": {"id": "ws-other", "slug": "x"}, "target": {"type": "WORKSPACE"}}, _context()
        )


def test_plane_metadata_scope_accepts_node_target_id():
    """节点目标的 target.id 是 chain_node_id，不能与 project_id 比较。"""
    node_context = _context(
        target={
            "type": "RESEARCH_CHAIN_NODE",
            "workspace_id": "ws-1",
            "workspace_slug": "ws-slug",
            "project_id": "proj-1",
            "research_chain_id": "chain-1",
            "chain_node_id": "node-1",
        }
    )
    meta = {
        "workspace": {"id": "ws-1", "slug": "ws-slug"},
        "target": {"type": "RESEARCH_CHAIN_NODE", "id": "node-1"},
    }
    context_service.validate_plane_metadata_scope(meta, node_context)
    with pytest.raises(ResearchContextError):
        context_service.validate_plane_metadata_scope(
            {**meta, "target": {"type": "RESEARCH_CHAIN_NODE", "id": "other-node"}},
            node_context,
        )


def test_v2_context_synthesizes_target():
    v2 = ResearchContextMetadata(
        schema_version="agent-context.v2",
        context_id="ctx-2",
        context_hash="hash-2",
        issuer="http://plane.test",
        workspace_id="ws-1",
        workspace_slug="ws-slug",
        research_project_id="proj-1",
        chain_node_id="",
    )
    projection = v2.normalized_projection()
    assert projection["target"]["workspace_id"] == "ws-1"
    assert projection["target"]["type"] == "PROJECT"


@pytest.mark.asyncio
async def test_validate_research_context_rejects_foreign_issuer():
    with pytest.raises(ResearchContextError) as exc:
        await context_service.validate_research_context(token="t", expected=_context(issuer="http://evil.test"))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_validate_research_context_compares_remote(monkeypatch):
    class FakeResponse:
        status_code = 200

        def json(self):
            # Plane 真实返回是信封，元数据在 context 键下
            return {"schema_version": "2026-09-18", "context": _context().model_dump()}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(context_service.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(
        context_service,
        "plane_config",
        SimpleNamespace(
            plane_base_url="http://plane.test", plane_allowed_issuers="", plane_request_timeout_seconds=3.0
        ),
    )
    await context_service.validate_research_context(token="t", expected=_context())

    # 远端不一致 → 403
    class MismatchResponse(FakeResponse):
        def json(self):
            return {"schema_version": "2026-09-18", "context": _context(context_hash="hash-CHANGED").model_dump()}

    async def mismatch_get(_self, _url, headers=None):
        return MismatchResponse()

    FakeClient.get = mismatch_get
    with pytest.raises(ResearchContextError) as exc:
        await context_service.validate_research_context(token="t", expected=_context())
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_validate_research_context_detects_policy_inflation(monkeypatch):
    """保留真实哈希但放大 allowed_tools 的篡改必须被完整 policy 比较拒绝。"""

    class InflatedResponse:
        status_code = 200

        def json(self):
            inflated = _context().model_dump()
            inflated["policy"]["allowed_tools"] = ["plane_get_context", "plane_write"]
            return {"schema_version": "2026-09-18", "context": inflated}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url, headers=None):
            return InflatedResponse()

    monkeypatch.setattr(context_service.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(
        context_service,
        "plane_config",
        SimpleNamespace(
            plane_base_url="http://plane.test", plane_allowed_issuers="", plane_request_timeout_seconds=3.0
        ),
    )
    with pytest.raises(ResearchContextError) as exc:
        await context_service.validate_research_context(token="t", expected=_context())
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_projection_duplicate_end_envelope_projects_once(monkeypatch):
    """worker 终态与 SSE 兜底各发一条 end 信标时，终态只投影一次。"""
    db = FakeDb(
        results=[
            "run-internal",
            _completed_run(),
            SimpleNamespace(id=9, content="回复"),
            [
                SimpleNamespace(
                    id=77,
                    content="ls 输出",
                    execution_status="completed",
                    extra_metadata={"tool_name": "execute"},
                )
            ],
        ]
    )
    svc = _make_service(db, [_mapping()])
    redis = FakeRedis()
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))
    events = [
        _envelope("end", {"status": "completed"}),
        _envelope("end", {"status": "completed"}),
    ]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    types = [row.event_type for row in svc.events.rows]
    assert types == ["assistant/message", "tool/result", "turn/end"]


@pytest.mark.asyncio
async def test_projection_emits_tool_call_started_events(monkeypatch):
    """messages 信标中的 tool_call 终态块投影为 tool/call（Plane 耗时计算依赖）。"""
    db = FakeDb(results=["run-internal"])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    chunk = {
        "request_id": "r",
        "response": None,
        "thread_id": "t1",
        "status": "loading",
        "stream_event": {
            "type": "tool_call",
            "message_id": "m1",
            "tool_call_id": "tc-1",
            "name": "ls",
            "args": {"path": "/tmp"},
            "index": 0,
        },
    }
    import json as json_mod

    items_form = _envelope("messages", {"items": [json_mod.dumps(chunk)]})
    single_form = dict(_envelope("messages", {"chunk": chunk}), seq="2-messages")  # 单块形式
    events = [items_form, single_form]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")
    calls = [row for row in svc.events.rows if row.event_type == "tool/call"]
    assert len(calls) == 2
    assert calls[0].payload["tool_call"] == {"name": "ls", "id": "tc-1", "arguments": {"path": "/tmp"}}
    assert calls[0].source_key.endswith(":call:tc-1")


def _tool_call_chunk(call_id: str) -> dict:
    return {
        "request_id": "r",
        "response": "",
        "thread_id": "t1",
        "status": "loading",
        "stream_event": {
            "type": "tool_call",
            "message_id": "m1",
            "tool_call_id": call_id,
            "name": "ls",
            "args": {},
            "index": 0,
        },
    }


def _tool_message(message_id: int, call_id: str, *, content: str = "输出", execution_status: str = "completed"):
    return SimpleNamespace(
        id=message_id,
        content=content,
        execution_status=execution_status,
        extra_metadata={"tool_name": "ls", "tool_call_id": call_id},
    )


@pytest.mark.asyncio
async def test_projection_emits_tool_call_before_pending_tool_result(monkeypatch):
    """调用信标与结果消息在同一轮同时可见时，tool/call 必须先于它的 tool/result。"""
    plane_failure = '{"ok": false, "error": "Plane MCP 工具 ls 执行失败: not_found"}'
    # run 事件流先消费，再读工具结果：第 2 次 execute 是工具结果查询
    db = FakeDb(results=["run-internal", [_tool_message(51, "tc-1", content=plane_failure)]])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    events = [_envelope("messages", {"chunk": _tool_call_chunk("tc-1")})]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(events))
    await svc.project_pending_events("t1")

    assert [row.event_type for row in svc.events.rows] == ["tool/call", "tool/result"]
    assert svc.events.rows[1].payload["ok"] is False
    assert svc.events.rows[1].payload["error"] == "Plane MCP 工具 ls 执行失败: not_found"


@pytest.mark.asyncio
async def test_projection_holds_tool_result_until_its_call_is_projected(monkeypatch):
    """调用尚未投影时结果不落库、水位不前进；调用出现后下一轮补上，仍是先调用后结果。"""
    redis = FakeRedis()
    redis.store["plane:proj:tools:run-internal"] = "40"
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))
    svc = _make_service(FakeDb(results=["run-internal", [_tool_message(51, "tc-1")]]), [_mapping()])
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return([]))
    await svc.project_pending_events("t1")

    assert svc.events.rows == []
    assert int(redis.store["plane:proj:tools:run-internal"]) == 40  # 水位没有前进

    svc2 = _make_service(FakeDb(results=["run-internal", [_tool_message(51, "tc-1")]]), [_mapping()])
    svc2.events = svc.events
    call_pending = [_envelope("messages", {"chunk": _tool_call_chunk("tc-1")})]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(call_pending))
    await svc2.project_pending_events("t1")

    assert [row.event_type for row in svc.events.rows] == ["tool/call", "tool/result"]
    assert redis.store["plane:proj:tools:run-internal"] == 51


@pytest.mark.asyncio
async def test_projection_marks_failed_tool_results_at_run_end(monkeypatch):
    """ToolMessage 失败态与 Plane MCP 失败信封都投影为 ok=false 并带 error，成功结果保持 ok=true。"""
    plane_failure = '{"ok": false, "error": "Plane MCP 工具 plane_list_tasks 执行失败: invalid_arguments"}'
    db = FakeDb(
        results=[
            "run-internal",
            _completed_run(),
            SimpleNamespace(id=9, content="回复"),
            [
                _tool_message(61, "tc-failed", content="Error: exit 1", execution_status="failed"),
                _tool_message(62, "tc-plane", content=plane_failure),
                _tool_message(63, "tc-ok", content="ok 输出"),
                _tool_message(64, "tc-running", content="", execution_status="running"),
            ],
        ]
    )
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    monkeypatch.setattr(
        service, "list_run_stream_events", lambda *a, **k: _async_return([_envelope("end", {"status": "completed"})])
    )
    await svc.project_pending_events("t1")

    results = {row.payload["tool_call_id"]: row.payload for row in svc.events.rows if row.event_type == "tool/result"}
    assert results["tc-failed"]["ok"] is False
    assert results["tc-failed"]["error"] == "Error: exit 1"
    assert results["tc-plane"]["ok"] is False
    assert results["tc-plane"]["error"] == "Plane MCP 工具 plane_list_tasks 执行失败: invalid_arguments"
    assert results["tc-ok"]["ok"] is True
    assert "error" not in results["tc-ok"]
    assert "tc-running" not in results  # 还在执行的工具没有结果


@pytest.mark.asyncio
async def test_projection_emits_finished_tool_results_before_turn_aborted(monkeypatch):
    """失败或取消的 run 先补齐已结束的工具结果再收尾；未结束的工具不产生结果。"""
    db = FakeDb(
        results=[
            "run-internal",
            None,
            [
                _tool_message(61, "tc-done", content="完成"),
                _tool_message(62, "tc-running", content="", execution_status="running"),
                _tool_message(63, "tc-err", content="Error: exit 1", execution_status="failed"),
            ],
        ]
    )
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(FakeRedis()))
    aborted = [_envelope("end", {"status": "cancelled"})]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(aborted))
    await svc.project_pending_events("t1")

    assert [(row.event_type, row.payload.get("tool_call_id")) for row in svc.events.rows] == [
        ("tool/result", "tc-done"),
        ("tool/result", "tc-err"),
        ("turn/aborted", None),
    ]


@pytest.mark.asyncio
async def test_projection_waits_for_running_tool_before_its_result(monkeypatch):
    """还在执行的工具行不是结果：不投影、水位停在它前面，后面的结果一并等待；结束后按顺序补投影。"""
    redis = FakeRedis()
    redis.store["plane:proj:tools:run-internal"] = "40"
    monkeypatch.setattr(service, "get_async_redis_client", lambda: _async(redis))
    running_rows = [_tool_message(51, "tc-1", content="", execution_status="running"), _tool_message(52, "tc-2")]
    svc = _make_service(FakeDb(results=["run-internal", running_rows]), [_mapping()])
    calls = [
        _envelope("messages", {"items": [json.dumps(_tool_call_chunk("tc-1")), json.dumps(_tool_call_chunk("tc-2"))]})
    ]
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return(calls))
    await svc.project_pending_events("t1")

    assert [row.event_type for row in svc.events.rows] == ["tool/call", "tool/call"]
    assert int(redis.store["plane:proj:tools:run-internal"]) == 40  # 水位没有越过运行中的工具

    finished_rows = [_tool_message(51, "tc-1", content="慢工具输出"), _tool_message(52, "tc-2", content="快工具输出")]
    svc2 = _make_service(FakeDb(results=["run-internal", finished_rows]), [_mapping()])
    svc2.events = svc.events
    monkeypatch.setattr(service, "list_run_stream_events", lambda *a, **k: _async_return([]))
    await svc2.project_pending_events("t1")

    assert [(row.payload.get("tool_call_id"), row.payload.get("content")) for row in svc.events.rows[2:]] == [
        ("tc-1", "慢工具输出"),
        ("tc-2", "快工具输出"),
    ]
    assert redis.store["plane:proj:tools:run-internal"] == 52


def _data_tool_message():
    return SimpleNamespace(
        id=91,
        content=json.dumps(
            {"data": {"citation": {"asset_revision_id": "11111111-1111-4111-8111-111111111111", "asset_version": 1}}}
        ),
        execution_status="completed",
        extra_metadata={"tool_name": "plane_read_instrument_data", "tool_call_id": "tc-data"},
    )


def _plane_conversation():
    return SimpleNamespace(
        extra_metadata={
            "plane": {
                "plane_mcp": {"url": "http://plane/api/mcp/"},
                "plane_meta": {"workspace": {"slug": "ws"}},
            }
        }
    )


@pytest.mark.asyncio
async def test_projection_backflows_data_citations_when_enabled(monkeypatch):
    message = _data_tool_message()
    db = FakeDb(results=[[message], _plane_conversation()])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "plane_config", SimpleNamespace(plane_data_backflow_enabled=True))
    captured = {}

    async def fake_record(thread_id, run_id, messages, *, plane_mcp, workspace_slug):
        captured.update(
            thread_id=thread_id, run_id=run_id, messages=messages, plane_mcp=plane_mcp, workspace_slug=workspace_slug
        )
        return 1

    monkeypatch.setattr(service, "record_data_citations", fake_record)
    await svc._project_tool_results("t1", "v1-run", "run-internal", "end")
    assert captured["thread_id"] == "t1" and captured["run_id"] == "v1-run"
    assert captured["messages"] == [message]
    assert captured["workspace_slug"] == "ws"
    assert captured["plane_mcp"] == {"url": "http://plane/api/mcp/"}


@pytest.mark.asyncio
async def test_projection_skips_data_backflow_when_disabled(monkeypatch):
    db = FakeDb(results=[[_data_tool_message()]])
    svc = _make_service(db, [_mapping()])
    monkeypatch.setattr(service, "plane_config", SimpleNamespace(plane_data_backflow_enabled=False))
    called = False

    async def fake_record(*args, **kwargs):
        nonlocal called
        called = True
        return 0

    monkeypatch.setattr(service, "record_data_citations", fake_record)
    await svc._project_tool_results("t1", "v1-run", "run-internal", "end")
    assert called is False
