from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest

agent_router = importlib.import_module("server.routers.agent_router")
chat_router = importlib.import_module("server.routers.chat_router")


@pytest.mark.asyncio
async def test_new_custom_agent_thread_remains_available_to_existing_api(monkeypatch):
    """M3 固定主会话只约束 UI，既有程序化智能体线程仍可创建并带服务端活跃标记。"""
    calls: dict[str, object] = {}

    async def fake_create_thread_view(**kwargs):
        calls.update(kwargs)
        return {"id": "thread-custom"}

    monkeypatch.setattr(chat_router, "create_thread_view", fake_create_thread_view)
    result = await chat_router.create_thread(
        chat_router.ThreadCreate(agent_id="custom-agent", title="程序化"),
        db=object(),
        current_user=SimpleNamespace(uid="user-1"),
    )

    assert result == {"id": "thread-custom"}
    assert calls["agent_slug"] == "custom-agent"


@pytest.mark.asyncio
async def test_custom_agent_run_still_delegates_to_existing_submit_flow(monkeypatch):
    """新建自定义智能体线程的 run 仍走既有提交服务，不能因主会话固定而返回 409。"""
    calls: dict[str, object] = {}

    class ConversationRepo:
        def __init__(self, db):
            calls["db"] = db

    async def allow(_repo, thread_id, uid):
        calls["thread"] = (thread_id, uid)

    async def fake_submit(*, request_input, **_kwargs):
        calls["request_input"] = request_input
        return {"request_id": request_input.request_id, "status": "dispatched"}

    monkeypatch.setattr(agent_router, "ConversationRepository", ConversationRepo)
    monkeypatch.setattr(agent_router, "require_writable_conversation", allow)
    monkeypatch.setattr(agent_router, "submit_agent_request", fake_submit)
    db = object()
    result = await agent_router.create_agent_run(
        agent_router.AgentRunCreate(
            query="hello",
            agent_slug="custom-agent",
            thread_id="thread-custom",
            meta={"request_id": "request-custom"},
        ),
        current_user=SimpleNamespace(uid="user-1"),
        db=db,
    )

    assert result == {"request_id": "request-custom", "status": "dispatched"}
    assert calls["thread"] == ("thread-custom", "user-1")
    request_input = calls["request_input"]
    assert request_input.agent_slug == "custom-agent"
