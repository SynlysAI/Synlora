"""主会话提示词用结构化 token 列出可派发 Bot。"""

from types import SimpleNamespace

import pytest

from yuxi.agents.middlewares import bot_task

pytestmark = pytest.mark.unit


def _middleware(instances):
    return bot_task.BotTaskMiddleware(
        parent_context=SimpleNamespace(uid="user-1", run_id="run-1"),
        instances=instances,
    )


def test_available_bots_are_listed_as_structured_tokens():
    middleware = _middleware(
        [
            {
                "instance_id": "inst-1",
                "bot_slug": "topic-patrol",
                "name": "课题巡检",
                "visibility": "team",
            },
            {
                "instance_id": "inst-2",
                "bot_slug": "weekly",
                "name": "",
                "visibility": "personal",
            },
        ]
    )

    assert "@bot:inst-1（课题巡检，topic-patrol，team）" in middleware.system_prompt
    assert "@bot:inst-2（weekly，weekly，personal）" in middleware.system_prompt
    assert "`@bot:<instance_id>`" in middleware.system_prompt
    assert "instance_id 必须选择下方可用项之一" in middleware.system_prompt


def test_without_instances_only_draft_prompt_is_used():
    middleware = _middleware([])

    assert middleware.system_prompt == bot_task.BOT_DRAFT_ONLY_SYSTEM_PROMPT
    assert "@bot:" not in middleware.system_prompt
