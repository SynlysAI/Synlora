"""Plane 通知目录与资格解析协议的严格消费测试。"""

from __future__ import annotations

from types import SimpleNamespace
import uuid

import pytest
from yuxi.services import bot_collaboration_client
from yuxi.services.bot_errors import BotError

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]

INSTANCE_ID = "11111111-1111-4111-8111-111111111111"
MEMBER_ID = "22222222-2222-4222-8222-222222222222"


def _directory() -> dict:
    return {
        "schema_version": "plane-bot-notification-directory.v1",
        "instance_id": INSTANCE_ID,
        "members": [
            {
                "user_id": MEMBER_ID,
                "display_name": "林研究员",
                "avatar_url": "https://example.invalid/avatar.png",
            }
        ],
        "selectors": [
            {"key": "owner", "label": "Bot 启用者", "kind": "dynamic", "subject_required": False},
            {"key": "users", "label": "指定成员", "kind": "members", "subject_required": False},
        ],
        "roles": [{"key": "mentor", "label": "导师", "subject_required": True}],
        "delivery_recheck": "workspace_membership_active",
    }


def _resolution() -> dict:
    return {
        "schema_version": "plane-bot-notification-directory.v1",
        "selector": "users",
        "status": "resolved",
        "reason": "",
        "recipients": [
            {
                "user_id": MEMBER_ID,
                "display_name": "林研究员",
                "avatar_url": "",
            }
        ],
        "skipped": [
            {
                "user_id": "33333333-3333-4333-8333-333333333333",
                "display_name": "已退出成员",
                "reason": "workspace_membership_inactive",
            }
        ],
        "skipped_user_ids": ["33333333-3333-4333-8333-333333333333"],
        "context": None,
        "resolved_at": "2027-01-02T10:00:00Z",
    }


async def test_directory_protocol_is_validated_and_avatar_is_not_projected(monkeypatch):
    """目录字段完整时只保留成员标识与展示名，未知协议或字段失败关闭。"""

    async def fake_request(_db, **_kwargs):
        return _directory()

    monkeypatch.setattr(bot_collaboration_client, "_request", fake_request)
    payload = await bot_collaboration_client.fetch_notification_directory(
        SimpleNamespace(),
        user=SimpleNamespace(),
        workspace_id="workspace-1",
        instance_id=INSTANCE_ID,
    )

    assert payload["members"] == [{"user_id": MEMBER_ID, "display_name": "林研究员"}]
    assert "avatar_url" not in payload["members"][0]

    async def unsupported(_db, **_kwargs):
        return {**_directory(), "schema_version": "plane-bot-notification-directory.v2"}

    monkeypatch.setattr(bot_collaboration_client, "_request", unsupported)
    with pytest.raises(BotError) as excinfo:
        await bot_collaboration_client.fetch_notification_directory(
            SimpleNamespace(),
            user=SimpleNamespace(),
            workspace_id="workspace-1",
            instance_id=INSTANCE_ID,
        )
    assert excinfo.value.code == "bot_collaboration_protocol_unsupported"

    async def unknown_field(_db, **_kwargs):
        return {**_directory(), "cookie": "secret"}

    monkeypatch.setattr(bot_collaboration_client, "_request", unknown_field)
    with pytest.raises(BotError) as excinfo:
        await bot_collaboration_client.fetch_notification_directory(
            SimpleNamespace(),
            user=SimpleNamespace(),
            workspace_id="workspace-1",
            instance_id=INSTANCE_ID,
        )
    assert excinfo.value.code == "bot_collaboration_unavailable"

    async def duplicate_member(_db, **_kwargs):
        directory = _directory()
        directory["members"] = [directory["members"][0], directory["members"][0]]
        return directory

    monkeypatch.setattr(bot_collaboration_client, "_request", duplicate_member)
    with pytest.raises(BotError) as excinfo:
        await bot_collaboration_client.fetch_notification_directory(
            SimpleNamespace(),
            user=SimpleNamespace(),
            workspace_id="workspace-1",
            instance_id=INSTANCE_ID,
        )
    assert excinfo.value.code == "bot_collaboration_unavailable"

    async def oversized_directory(_db, **_kwargs):
        directory = _directory()
        directory["members"] = [
            {
                "user_id": str(uuid.UUID(int=index + 1)),
                "display_name": f"成员 {index + 1}",
                "avatar_url": "",
            }
            for index in range(1001)
        ]
        return directory

    monkeypatch.setattr(bot_collaboration_client, "_request", oversized_directory)
    with pytest.raises(BotError) as excinfo:
        await bot_collaboration_client.fetch_notification_directory(
            SimpleNamespace(),
            user=SimpleNamespace(),
            workspace_id="workspace-1",
            instance_id=INSTANCE_ID,
        )
    assert excinfo.value.code == "bot_collaboration_unavailable"


async def test_resolution_projects_current_recipients_and_preserves_skipped_users(monkeypatch):
    """解析只返回当前收件人与稳定跳过原因，不补入替代成员。"""

    async def fake_request(_db, **_kwargs):
        return _resolution()

    monkeypatch.setattr(bot_collaboration_client, "_request", fake_request)
    payload = await bot_collaboration_client.resolve_notification_selection(
        SimpleNamespace(),
        user=SimpleNamespace(),
        workspace_id="workspace-1",
        payload={"instance_id": INSTANCE_ID, "mode": "users", "user_ids": [MEMBER_ID]},
    )

    assert [item["user_id"] for item in payload["recipients"]] == [MEMBER_ID]
    assert payload["skipped"] == [
        {
            "user_id": "33333333-3333-4333-8333-333333333333",
            "display_name": "已退出成员",
            "reason": "workspace_membership_inactive",
        }
    ]
    assert payload["skipped_user_ids"] == ["33333333-3333-4333-8333-333333333333"]


async def test_resolution_rejects_selector_and_skip_mismatch(monkeypatch):
    """响应选择器或 skipped_user_ids 与请求不一致时失败关闭。"""

    async def wrong_selector(_db, **_kwargs):
        return {**_resolution(), "selector": "owner"}

    monkeypatch.setattr(bot_collaboration_client, "_request", wrong_selector)
    with pytest.raises(BotError) as excinfo:
        await bot_collaboration_client.resolve_notification_selection(
            SimpleNamespace(),
            user=SimpleNamespace(),
            workspace_id="workspace-1",
            payload={"instance_id": INSTANCE_ID, "mode": "users", "user_ids": [MEMBER_ID]},
        )
    assert excinfo.value.code == "bot_collaboration_unavailable"

    async def missing_skip(_db, **_kwargs):
        return {**_resolution(), "skipped_user_ids": []}

    monkeypatch.setattr(bot_collaboration_client, "_request", missing_skip)
    with pytest.raises(BotError) as excinfo:
        await bot_collaboration_client.resolve_notification_selection(
            SimpleNamespace(),
            user=SimpleNamespace(),
            workspace_id="workspace-1",
            payload={"instance_id": INSTANCE_ID, "mode": "users", "user_ids": [MEMBER_ID]},
        )
    assert excinfo.value.code == "bot_collaboration_unavailable"
