"""Bot 主对话 HTTP 边界：只返回当前用户自己的派发轮次。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import integration  # noqa: F401  pytest fixture
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_service
from yuxi.storage.postgres.models_business import User

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


@pytest.mark.asyncio
async def test_chat_endpoint_only_returns_current_users_dispatch_turns(integration):
    created = await integration.client.post(
        "/api/bots",
        headers=integration.member,
        json={
            "request_id": f"chat-api-create-{uuid.uuid4().hex[:12]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
            "memory_enabled": True,
            "concurrency_limit": 2,
        },
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]

    async with integration.db() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        user = await db.scalar(select(User).where(User.uid == "manifest-member"))
        own = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="我的主对话",
            intent="查看我自己的周报草稿",
            requester={"kind": "user", "uid": user.uid, "label": user.username},
            request_id=f"chat-api-own-{uuid.uuid4().hex[:12]}",
        )
        await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title="别人的主对话",
            intent="不应返回给另一个成员",
            requester={"kind": "user", "uid": "another-member", "label": "另一名成员"},
            request_id=f"chat-api-other-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()

    response = await integration.client.get(
        f"/api/bots/{instance_id}/chat",
        headers=integration.member,
    )
    assert response.status_code == 200, response.text
    assert [item["item_id"] for item in response.json()["items"]] == [str(own.id)]
