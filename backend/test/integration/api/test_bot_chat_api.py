"""Bot 主对话 HTTP 边界：只返回当前用户自己的派发轮次。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import integration  # noqa: F401  pytest fixture
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_memory_service, bot_service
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

    compat_response = await integration.client.get(
        f"/api/v1/bots/{instance_id}/chat",
        headers=integration.member,
    )
    assert compat_response.status_code == 200, compat_response.text
    assert [item["item_id"] for item in compat_response.json()["items"]] == [str(own.id)]

    denied = await integration.client.get(
        f"/api/v1/bots/{instance_id}/chat",
        headers=integration.admin,
    )
    assert denied.status_code == 404
    assert denied.json()["code"] == "bot_instance_not_found"


@pytest.mark.asyncio
async def test_thread_api_is_private_idempotent_and_projection_is_rebuildable(integration):
    """Thread 接口按当前用户隔离，重放返回同一 Thread，投影只读重建。"""
    created = await integration.client.post(
        "/api/bots",
        headers=integration.member,
        json={
            "request_id": f"thread-api-create-{uuid.uuid4().hex[:12]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
        },
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    thread_request = f"thread-api-{uuid.uuid4().hex[:12]}"
    first = await integration.client.post(
        f"/api/bots/{instance_id}/threads",
        headers=integration.member,
        json={"request_id": thread_request, "title": "持续协作"},
    )
    assert first.status_code == 201, first.text
    thread_id = first.json()["thread_id"]
    replay = await integration.client.post(
        f"/api/bots/{instance_id}/threads",
        headers=integration.member,
        json={"request_id": thread_request, "title": "持续协作"},
    )
    assert replay.status_code == 201, replay.text
    assert replay.json()["thread_id"] == thread_id
    listed = await integration.client.get(
        f"/api/bots/{instance_id}/threads",
        headers=integration.member,
    )
    assert listed.status_code == 200, listed.text
    assert [item["thread_id"] for item in listed.json()["threads"]] == [thread_id]
    projection = await integration.client.get(
        f"/api/bots/threads/{thread_id}",
        headers=integration.member,
    )
    assert projection.status_code == 200, projection.text
    payload = projection.json()
    assert payload["thread"] == {"thread_id": thread_id}
    assert payload["turns"] == []
    assert payload["runs"] == []
    denied = await integration.client.get(
        f"/api/bots/threads/{thread_id}",
        headers=integration.admin,
    )
    assert denied.status_code == 404
    assert denied.json()["code"] == "bot_thread_not_found"


@pytest.mark.asyncio
async def test_memory_api_keeps_upkeep_revision_pending_until_confirmed(integration):
    """HTTP 记忆审阅在确认前返回原生效正文，并在确认后应用待审修订。"""
    created = await integration.client.post(
        "/api/bots",
        headers=integration.member,
        json={
            "request_id": f"memory-api-create-{uuid.uuid4().hex[:12]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
            "memory_enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    written = await integration.client.put(
        f"/api/bots/{instance_id}/memory",
        headers=integration.member,
        json={"request_id": f"memory-api-write-{uuid.uuid4().hex[:12]}", "content": "旧记忆"},
    )
    assert written.status_code == 200, written.text

    async with integration.db() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        user = await db.scalar(select(User).where(User.uid == "manifest-member"))
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理",
            intent=None,
            requester={"kind": "bot", "uid": user.uid, "plane_user_id": None, "label": "Bot"},
            request_id=f"memory-api-upkeep-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_memory_service.apply_upkeep_output(db, item=item, text="新记忆")
        await db.commit()

    pending = await integration.client.get(f"/api/bots/{instance_id}/memory", headers=integration.member)
    assert pending.status_code == 200, pending.text
    payload = pending.json()
    assert payload["content"] == "旧记忆"
    assert payload["revision"] == 1
    assert payload["pending_review_revision"] == 2
    assert payload["revisions"][0]["pending"] is True

    detail = await integration.client.get(
        f"/api/bots/{instance_id}/memory/revisions/2",
        headers=integration.member,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["pending"] is True
    assert detail.json()["previous_revision"] == 1
    assert detail.json()["previous_content"] == "旧记忆"

    reviewed = await integration.client.post(
        f"/api/bots/{instance_id}/memory/review",
        headers=integration.member,
        json={"request_id": f"memory-api-review-{uuid.uuid4().hex[:12]}", "revision": 2},
    )
    assert reviewed.status_code == 200, reviewed.text
    applied = await integration.client.get(f"/api/bots/{instance_id}/memory", headers=integration.member)
    assert applied.status_code == 200, applied.text
    assert applied.json()["content"] == "新记忆"
    assert applied.json()["revision"] == 2
    assert applied.json()["pending_review_revision"] == 0

    async with integration.db() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        second_item = await bot_service.create_item(
            db,
            instance=instance,
            source="MEMORY_UPKEEP",
            title="记忆整理 2",
            intent=None,
            requester={"kind": "bot", "uid": "manifest-member", "plane_user_id": None, "label": "Bot"},
            request_id=f"memory-api-upkeep-{uuid.uuid4().hex[:12]}",
        )
        await db.commit()
        await bot_memory_service.apply_upkeep_output(db, item=second_item, text="另一版建议")
        await db.commit()

    rejected = await integration.client.post(
        f"/api/bots/{instance_id}/memory/review",
        headers=integration.member,
        json={
            "request_id": f"memory-api-reject-{uuid.uuid4().hex[:12]}",
            "revision": 3,
            "accepted": False,
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["accepted"] is False
    kept = await integration.client.get(f"/api/bots/{instance_id}/memory", headers=integration.member)
    assert kept.status_code == 200, kept.text
    assert kept.json()["content"] == "新记忆"
    assert kept.json()["revision"] == 2
    assert kept.json()["pending_review_revision"] == 0


@pytest.mark.asyncio
async def test_bot_lifecycle_api_archives_hides_and_reactivates_same_instance(integration):
    """HTTP 生命周期：归档后默认列表隐藏，显式筛选可见，重新启用复用实例。"""
    created = await integration.client.post(
        "/api/bots",
        headers=integration.member,
        json={
            "request_id": f"lifecycle-api-create-{uuid.uuid4().hex[:12]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
            "memory_enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    revision = created.json()["revision"]

    archived = await integration.client.post(
        f"/api/bots/{instance_id}/archive",
        headers=integration.member,
        json={"request_id": f"lifecycle-api-archive-{uuid.uuid4().hex[:12]}", "revision": revision},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["status"] == "PAUSED"
    assert archived.json()["archived_at"]

    default_list = await integration.client.get("/api/bots", headers=integration.member)
    archived_list = await integration.client.get(
        "/api/bots",
        headers=integration.member,
        params={"archived": "only"},
    )
    assert instance_id not in {item["instance_id"] for item in default_list.json()["instances"]}
    assert instance_id in {item["instance_id"] for item in archived_list.json()["instances"]}

    restored = await integration.client.post(
        f"/api/bots/{instance_id}/reactivate",
        headers=integration.member,
        json={
            "request_id": f"lifecycle-api-reactivate-{uuid.uuid4().hex[:12]}",
            "revision": archived.json()["revision"],
        },
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["instance_id"] == instance_id
    assert restored.json()["status"] == "ACTIVE"
    assert restored.json().get("archived_at") is None

    compat_archived = await integration.client.post(
        f"/api/v1/bots/{instance_id}/archive",
        headers=integration.member,
        json={
            "request_id": f"lifecycle-compat-archive-{uuid.uuid4().hex[:12]}",
            "revision": restored.json()["revision"],
        },
    )
    assert compat_archived.status_code == 200, compat_archived.text
    assert compat_archived.json()["status"] == "PAUSED"


@pytest.mark.asyncio
async def test_dispatch_http_rejects_non_object_params(integration):
    """HTTP 派发收到非对象 params 时返回 422 参数错误，而不是 500 或静默当成空对象。"""
    created = await integration.client.post(
        "/api/bots",
        headers=integration.member,
        json={
            "request_id": f"dispatch-api-create-{uuid.uuid4().hex[:12]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
            "memory_enabled": True,
            "concurrency_limit": 2,
        },
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]

    response = await integration.client.post(
        f"/api/bots/{instance_id}/dispatch",
        headers=integration.member,
        json={
            "request_id": f"dispatch-api-bad-{uuid.uuid4().hex[:12]}",
            "intent": "巡检本课题",
            "params": ["lookback_days"],
        },
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "bot_automation_invalid"
