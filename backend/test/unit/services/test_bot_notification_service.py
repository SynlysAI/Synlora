"""通知设置投影的权限、稳定原因与不替代收件人语义。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yuxi.services import bot_collaboration_client, bot_notification_service, bot_service
from yuxi.services.bot_errors import BotError

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]

INSTANCE_ID = "11111111-1111-4111-8111-111111111111"
MEMBER_ID = "22222222-2222-4222-8222-222222222222"
SKIPPED_ID = "33333333-3333-4333-8333-333333333333"


def _instance(**changes):
    values = {
        "id": INSTANCE_ID,
        "plane_workspace_id": "workspace-1",
        "manifest_snapshot": {},
        "notification_config": {
            "recipients": {
                "mode": "users",
                "user_ids": [MEMBER_ID, SKIPPED_ID],
                "include_owner": False,
            },
            "escalation": {"enabled": False, "mode": "owner"},
        },
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _directory() -> dict:
    return {
        "schema_version": "plane-bot-notification-directory.v1",
        "instance_id": INSTANCE_ID,
        "members": [
            {"user_id": MEMBER_ID, "display_name": "林研究员"},
            {"user_id": SKIPPED_ID, "display_name": "已退出成员"},
        ],
        "selectors": [
            {"key": "owner", "label": "Bot 启用者", "kind": "dynamic", "subject_required": False},
            {"key": "users", "label": "指定成员", "kind": "members", "subject_required": False},
        ],
        "roles": [{"key": "mentor", "label": "导师", "subject_required": True}],
        "delivery_recheck": "workspace_membership_active",
    }


def _resolution(*, selector: str, skipped: bool = False) -> dict:
    return {
        "schema_version": "plane-bot-notification-directory.v1",
        "selector": selector,
        "status": "resolved",
        "reason": "",
        "recipients": [{"user_id": MEMBER_ID, "display_name": "林研究员"}],
        "skipped": (
            [
                {
                    "user_id": SKIPPED_ID,
                    "display_name": "已退出成员",
                    "reason": "workspace_membership_inactive",
                }
            ]
            if skipped
            else []
        ),
        "skipped_user_ids": [SKIPPED_ID] if skipped else [],
        "context": None,
        "resolved_at": "2027-01-02T10:00:00Z",
    }


async def test_projection_shows_saved_members_and_skipped_reason_without_replacement(monkeypatch):
    """失效成员保留在跳过列表并说明原因，当前收件人只包含仍有资格者。"""
    instance = _instance()

    async def fake_get_instance(*_args, **_kwargs):
        return instance

    async def fake_directory(*_args, **_kwargs):
        return _directory()

    async def fake_resolve(_db, *, workspace_id, payload, **_kwargs):
        assert workspace_id == "workspace-1"
        return _resolution(
            selector=str(payload["mode"]),
            skipped=payload["mode"] == "users",
        )

    monkeypatch.setattr(bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(bot_collaboration_client, "fetch_notification_directory", fake_directory)
    monkeypatch.setattr(bot_collaboration_client, "resolve_notification_selection", fake_resolve)

    payload = await bot_notification_service.get_instance_notification_settings(
        SimpleNamespace(),
        user=SimpleNamespace(),
        instance_id=INSTANCE_ID,
    )

    assert payload["available"] is True
    assert payload["directory"]["members"][0] == {
        "user_id": MEMBER_ID,
        "display_name": "林研究员",
    }
    current = payload["current"]["recipients"]
    assert [item["user_id"] for item in current["recipients"]] == [MEMBER_ID]
    assert current["skipped"] == [
        {
            "user_id": SKIPPED_ID,
            "display_name": "已退出成员",
            "reason_code": "workspace_membership_inactive",
            "reason": "已不是当前工作区成员",
        }
    ]
    assert payload["current"]["escalation"]["enabled"] is False


async def test_role_selection_is_preserved_and_waits_for_item_context(monkeypatch):
    """角色选择只传角色键；没有事项上下文时保留 needs_context，不猜测成员。"""
    instance = _instance(
        notification_config={
            "recipients": {
                "mode": "roles",
                "roles": ["mentor", "main_pi"],
                "include_owner": False,
            }
        }
    )
    captured = []

    async def fake_get_instance(*_args, **_kwargs):
        return instance

    async def fake_directory(*_args, **_kwargs):
        return _directory()

    async def fake_resolve(_db, *, payload, **_kwargs):
        captured.append(dict(payload))
        if payload["mode"] == "roles":
            return {
                "schema_version": "plane-bot-notification-directory.v1",
                "selector": "roles",
                "status": "needs_context",
                "reason": "subject_required",
                "recipients": [],
                "skipped": [],
                "skipped_user_ids": [],
                "context": None,
                "resolved_at": "2027-01-02T10:00:00Z",
            }
        return _resolution(selector=str(payload["mode"]))

    monkeypatch.setattr(bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(bot_collaboration_client, "fetch_notification_directory", fake_directory)
    monkeypatch.setattr(bot_collaboration_client, "resolve_notification_selection", fake_resolve)

    payload = await bot_notification_service.get_instance_notification_settings(
        SimpleNamespace(),
        user=SimpleNamespace(),
        instance_id=INSTANCE_ID,
    )

    assert captured[0] == {
        "instance_id": INSTANCE_ID,
        "mode": "roles",
        "roles": ["mentor", "main_pi"],
    }
    current = payload["current"]["recipients"]
    assert current["status"] == "needs_context"
    assert current["reason"] == "角色收件人需要在具体事项上解析"
    assert current["recipients"] == []


async def test_unbound_and_unavailable_projection_keep_structured_reason(monkeypatch):
    """实例未绑定或 Plane 暂不可达时返回结构化不可用原因，不伪装为空目录。"""
    unbound = _instance(plane_workspace_id=None)

    async def fake_unbound(*_args, **_kwargs):
        return unbound

    async def forbidden_directory(*_args, **_kwargs):
        raise AssertionError("未绑定实例不能读取 Plane 通知目录")

    monkeypatch.setattr(bot_service, "get_instance", fake_unbound)
    monkeypatch.setattr(bot_collaboration_client, "fetch_notification_directory", forbidden_directory)
    payload = await bot_notification_service.get_instance_notification_settings(
        SimpleNamespace(),
        user=SimpleNamespace(),
        instance_id=INSTANCE_ID,
    )
    assert payload["available"] is False
    assert payload["reason_code"] == "plane_binding_required"
    assert payload["current"]["recipients"]["status"] == "unavailable"

    async def bound_instance(*_args, **_kwargs):
        return _instance()

    async def unavailable_directory(*_args, **_kwargs):
        raise BotError("bot_collaboration_unavailable", "upstream unavailable")

    monkeypatch.setattr(bot_service, "get_instance", bound_instance)
    monkeypatch.setattr(bot_collaboration_client, "fetch_notification_directory", unavailable_directory)
    payload = await bot_notification_service.get_instance_notification_settings(
        SimpleNamespace(),
        user=SimpleNamespace(),
        instance_id=INSTANCE_ID,
    )
    assert payload["available"] is False
    assert payload["reason_code"] == "notification_directory_unavailable"
    assert payload["directory"] == {"members": [], "selectors": [], "roles": []}


async def test_management_denial_propagates_instead_of_degrading(monkeypatch):
    """权限拒绝必须保持 403，不能降级成通知目录暂时不可用。"""

    async def denied(*_args, **_kwargs):
        raise BotError("bot_forbidden", "只有启用者或管理员可以管理该实例")

    monkeypatch.setattr(bot_service, "get_instance", denied)
    with pytest.raises(BotError) as excinfo:
        await bot_notification_service.get_instance_notification_settings(
            SimpleNamespace(),
            user=SimpleNamespace(),
            instance_id=INSTANCE_ID,
        )
    assert excinfo.value.code == "bot_forbidden"


async def test_preview_validates_selection_and_sends_only_safe_resolve_fields(monkeypatch):
    """只读预览拒绝未知字段，并不把 include_owner 等本地配置发送给 Plane。"""
    instance = _instance()
    captured = {}

    async def fake_get_instance(*_args, **_kwargs):
        return instance

    async def fake_resolve(_db, *, workspace_id, payload, **_kwargs):
        captured.update({"workspace_id": workspace_id, "payload": payload})
        return _resolution(selector="users", skipped=True)

    monkeypatch.setattr(bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(bot_collaboration_client, "resolve_notification_selection", fake_resolve)

    response = await bot_notification_service.resolve_instance_notification_selection(
        SimpleNamespace(),
        user=SimpleNamespace(),
        instance_id=INSTANCE_ID,
        payload={
            "section": "recipients",
            "selection": {
                "mode": "users",
                "user_ids": [MEMBER_ID, SKIPPED_ID],
                "include_owner": False,
            },
        },
    )

    assert captured == {
        "workspace_id": "workspace-1",
        "payload": {
            "instance_id": INSTANCE_ID,
            "mode": "users",
            "user_ids": [MEMBER_ID, SKIPPED_ID],
        },
    }
    assert response["resolution"]["skipped"][0]["reason"] == "已不是当前工作区成员"

    with pytest.raises(BotError) as excinfo:
        await bot_notification_service.resolve_instance_notification_selection(
            SimpleNamespace(),
            user=SimpleNamespace(),
            instance_id=INSTANCE_ID,
            payload={
                "section": "recipients",
                "selection": {"mode": "owner", "cookie": "secret"},
            },
        )
    assert excinfo.value.code == "bot_invalid_request"
