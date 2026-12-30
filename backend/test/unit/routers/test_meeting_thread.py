from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

router = import_module("server.routers.agent_router")


@pytest.fixture
def meeting(monkeypatch):
    thread = SimpleNamespace(
        uid="owner", status="active", agent_id="passport-meeting",
        extra_metadata={"agent_chat_active": True, "plane": {"surface": "schedule", "research_context": {"old": True}}},
    )
    repo = SimpleNamespace(get_conversation_by_thread_id=AsyncMock(return_value=thread))
    monkeypatch.setattr(router, "ConversationRepository", lambda db: repo)
    agent = SimpleNamespace(surfaces=["schedule"])
    monkeypatch.setattr(router, "AgentRepository", lambda db: SimpleNamespace(get_visible_by_slug=AsyncMock(return_value=agent)))
    monkeypatch.setattr(router, "published_manifest", lambda item: item)
    submit = AsyncMock()
    monkeypatch.setattr(router, "submit_agent_request", submit)

    async def send(uid="owner", **overrides):
        args = dict(thread_id="demo", agent_slug="passport-meeting", query="demo", meta={"plane": {"surface": "chat"}})
        return await router.create_agent_run(
            router.AgentRunCreate(**(args | overrides)), current_user=SimpleNamespace(uid=uid), db=object()
        )

    return send, submit, agent, thread


@pytest.mark.asyncio
async def test_web_meeting_continuation_keeps_restrictions(meeting):
    send, submit, _, _ = meeting
    await send(tool_approval_mode="always_allow", model_spec="override")
    req = submit.await_args.kwargs["request_input"]
    assert req.thread_id == "demo" and req.agent_slug == "passport-meeting"
    assert req.origin.metadata == {"plane": {"surface": "schedule"}}
    assert req.model_spec is None and req.tool_approval_mode is None
    assert "plane" not in req.request_metadata


@pytest.mark.asyncio
@pytest.mark.parametrize("args,status", [({"uid": "other"}, 404), ({"agent_slug": "default-chatbot"}, 404), ({"resume": True}, 403)])
async def test_wrong_user_agent_or_resume_rejected(meeting, args, status):
    send, submit, _, _ = meeting
    with pytest.raises(HTTPException) as exc:
        await send(**args)
    assert exc.value.status_code == status
    submit.assert_not_awaited()


@pytest.mark.asyncio
async def test_revoked_surface_rejected(meeting):
    send, submit, agent, _ = meeting
    agent.surfaces = ["chat"]
    with pytest.raises(HTTPException) as exc:
        await send()
    assert exc.value.status_code == 403
    submit.assert_not_awaited()
