"""主会话 Bot 工具只向运行发起人返回完整决策。"""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from yuxi.agents.middlewares import bot_task
from yuxi.storage.postgres.models_business import BotItem
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.unit


@pytest.mark.asyncio
async def test_bot_await_redacts_another_users_decision(monkeypatch):
    item = BotItem(
        id="item-decision",
        instance_id="instance-1",
        status="NEEDS_YOU",
        source="DISPATCH",
        title="等待发起人处理",
        summary=None,
        intent="等待发起人处理",
        requester={"kind": "user", "uid": "owner", "label": "发起人"},
        run_id="run-1",
        thread_id="thread-1",
        run_status="interrupted",
        decision={
            "kind": "approval",
            "run_id": "run-1",
            "required_actor_uid": "owner",
            "created_at": "2026-12-29T00:00:00Z",
            "expires_at": "2030-01-01T00:00:00Z",
            "tool": {"name": "execute", "args_preview": "private", "resource": ""},
        },
        created_at=utc_now_naive(),
        updated_at=utc_now_naive(),
    )

    @asynccontextmanager
    async def session_context():
        yield SimpleNamespace()

    async def load_user(_db, uid):
        assert uid == "viewer"
        return SimpleNamespace(uid=uid)

    async def get_item_for_run(_db, *, user, run_id):
        assert user.uid == "viewer"
        assert run_id == "run-1"
        return item, SimpleNamespace()

    async def project_item(_db, *, item):
        return None

    monkeypatch.setattr(bot_task.pg_manager, "get_async_session_context", session_context)
    monkeypatch.setattr(bot_task, "_load_user", load_user)
    monkeypatch.setattr("yuxi.services.bot_service.get_item_for_run", get_item_for_run)
    monkeypatch.setattr("yuxi.services.bot_service.project_item", project_item)
    middleware = bot_task.BotTaskMiddleware(
        parent_context=SimpleNamespace(uid="viewer", run_id="parent-run"),
        instances=[
            {
                "instance_id": "instance-1",
                "name": "验收 Bot",
                "bot_slug": "acceptance-bot",
                "visibility": "team",
            }
        ],
    )
    await_tool = next(tool for tool in middleware.tools if tool.name == "bot_await")

    result = await await_tool.ainvoke({"run_id": "run-1", "timeout_seconds": 5})

    assert result["status"] == "ok"
    assert result["decision"]["can_answer"] is False
    assert result["decision"]["blocked_reason"] == "not_requester"
    assert "tool" not in result["decision"]
    assert "private" not in str(result)
