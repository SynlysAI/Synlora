"""通知目录/跳过原因与执行技术详情的真实 PostgreSQL、HTTP 边界。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.services import bot_collaboration_client, plane_bot_client
from yuxi.storage.postgres.models_business import (
    AgentRun,
    AgentRunAttempt,
    BotInstance,
    BotItem,
    BotOutboxCall,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

NOTIFIED_USER_ID = "22222222-2222-4222-8222-222222222222"
SKIPPED_USER_ID = "33333333-3333-4333-8333-333333333333"


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


async def _users(integration) -> tuple[User, User]:
    async with integration.db() as db:
        owner = await db.scalar(select(User).where(User.uid == "manifest-member"))
        other = await db.scalar(select(User).where(User.uid == "manifest-superadmin"))
        assert owner is not None and other is not None
        return owner, other


async def _add_instance(
    integration,
    *,
    owner: User,
    other: User,
    visibility: str = "team",
) -> str:
    instance_id = str(uuid.uuid4())
    async with integration.db() as db:
        db.add(
            BotInstance(
                id=instance_id,
                bot_slug=f"notifications-{uuid.uuid4().hex[:12]}",
                manifest_revision="d" * 64,
                manifest_snapshot={
                    "capabilities": {"roles": [], "requires_tools": []},
                    "system_prompt": "SECRET-PROMPT",
                    "service_token": "secret-service-token",
                    "host_path": "/home/private/workspace",
                },
                visibility=visibility,
                scope_key=f"{visibility}:{instance_id}",
                owner_uid=str(owner.uid),
                team_user_uids=([str(owner.uid), str(other.uid)] if visibility == "team" else []),
                plane_workspace_id=WORKSPACE,
                plane_workspace_key=WORKSPACE,
                plane_workspace_slug="lab",
                plane_ask_scope="members",
                status="ACTIVE",
                approval_mode="default",
                memory_enabled=True,
                notification_config={
                    "recipients": {
                        "mode": "users",
                        "user_ids": [NOTIFIED_USER_ID, SKIPPED_USER_ID],
                        "include_owner": False,
                    },
                    "escalation": {"enabled": False, "mode": "owner"},
                },
                creation_request_id=f"notification-create-{uuid.uuid4().hex}",
                creation_intent_hash="intent",
            )
        )
        await db.commit()
    return instance_id


async def _add_item(
    integration,
    *,
    instance_id: str,
    status: str = "PLANNED",
    run_id: str | None = None,
) -> str:
    item_id = str(uuid.uuid4())
    async with integration.db() as db:
        db.add(
            BotItem(
                id=item_id,
                instance_id=instance_id,
                status=status,
                source="DISPATCH",
                title="SECRET-TITLE",
                summary="SECRET-SUMMARY",
                intent="SECRET-PROMPT",
                requester={"kind": "user", "uid": "private-user-id", "label": "林研究员"},
                run_id=run_id,
                run_status="failed" if run_id else None,
                evidence_refs=[],
                creation_request_id=f"item-create-{uuid.uuid4().hex}",
                created_at=utc_now_naive(),
                updated_at=utc_now_naive(),
            )
        )
        await db.commit()
    return item_id


def _install_plane_notifications(monkeypatch, *, captured: dict) -> None:
    async def request(_db, *, workspace_id, method, path, payload=None, params=None, **_kwargs):
        assert workspace_id == WORKSPACE
        if method == "GET" and path == "notification-recipients/":
            instance_id = str((params or {}).get("instance_id") or "")
            return {
                "schema_version": "plane-bot-notification-directory.v1",
                "instance_id": instance_id,
                "members": [
                    {
                        "user_id": NOTIFIED_USER_ID,
                        "display_name": "林研究员",
                        "avatar_url": "https://example.invalid/avatar.png?token=avatar-secret",
                    },
                    {
                        "user_id": SKIPPED_USER_ID,
                        "display_name": "已退出成员",
                        "avatar_url": "",
                    },
                ],
                "selectors": [
                    {"key": "owner", "label": "Bot 启用者", "kind": "dynamic", "subject_required": False},
                    {"key": "users", "label": "指定成员", "kind": "members", "subject_required": False},
                ],
                "roles": [{"key": "mentor", "label": "导师", "subject_required": True}],
                "delivery_recheck": "workspace_membership_active",
            }
        assert method == "POST" and path == "notification-recipients/resolve/"
        assert payload is not None
        captured.setdefault("resolve_payloads", []).append(dict(payload))
        selector = str(payload["mode"])
        skipped = selector == "users"
        return {
            "schema_version": "plane-bot-notification-directory.v1",
            "selector": selector,
            "status": "resolved",
            "reason": "",
            "recipients": [
                {
                    "user_id": NOTIFIED_USER_ID,
                    "display_name": "林研究员",
                    "avatar_url": "",
                }
            ],
            "skipped": (
                [
                    {
                        "user_id": SKIPPED_USER_ID,
                        "display_name": "已退出成员",
                        "reason": "workspace_membership_inactive",
                    }
                ]
                if skipped
                else []
            ),
            "skipped_user_ids": [SKIPPED_USER_ID] if skipped else [],
            "context": (
                {
                    "item_id": payload["item_id"],
                    "subject_user_id": NOTIFIED_USER_ID,
                    "subject_source": "task",
                }
                if payload.get("item_id")
                else None
            ),
            "resolved_at": "2027-01-02T10:00:00Z",
        }

    monkeypatch.setattr(bot_collaboration_client, "_request", request)


async def test_notification_settings_projection_permissions_and_item_skips(integration, monkeypatch):
    """通知目录只给管理者；事项投影保留退出成员原因且不返回替代人或敏感字段。"""
    owner, other = await _users(integration)
    instance_id = await _add_instance(integration, owner=owner, other=other)
    item_id = await _add_item(integration, instance_id=instance_id, status="NEEDS_YOU")
    captured: dict = {}
    _install_plane_notifications(monkeypatch, captured=captured)

    response = await integration.client.get(
        f"/api/bots/{instance_id}/notification-settings",
        headers=integration.member,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is True
    assert payload["directory"]["members"][0]["display_name"] == "林研究员"
    assert payload["current"]["recipients"]["recipients"] == [{"user_id": NOTIFIED_USER_ID, "display_name": "林研究员"}]
    assert payload["current"]["recipients"]["skipped"][0]["reason"] == "已不是当前工作区成员"
    serialized = response.text
    for forbidden in (
        "avatar-secret",
        "SECRET-PROMPT",
        "secret-service-token",
        "/home/private/workspace",
        "private-user-id",
    ):
        assert forbidden not in serialized

    forbidden = await integration.client.get(
        f"/api/bots/{instance_id}/notification-settings",
        headers=integration.superadmin,
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "bot_forbidden"

    missing = await integration.client.get(
        f"/api/bots/{uuid.uuid4()}/notification-settings",
        headers=integration.member,
    )
    assert missing.status_code == 404
    assert missing.json()["code"] == "bot_instance_not_found"

    item_payload = await integration.client.get(
        f"/api/bots/items/{item_id}/notification-settings",
        headers=integration.member,
    )
    assert item_payload.status_code == 200, item_payload.text
    item_view = item_payload.json()
    assert item_view["item_id"] == item_id
    assert item_view["current"]["recipients"]["context"]["item_id"] == item_id
    assert item_view["current"]["recipients"]["skipped"][0]["reason_code"] == "workspace_membership_inactive"
    assert any(call.get("item_id") == item_id for call in captured["resolve_payloads"])

    item_forbidden = await integration.client.get(
        f"/api/bots/items/{item_id}/notification-settings",
        headers=integration.superadmin,
    )
    assert item_forbidden.status_code == 403
    assert item_forbidden.json()["code"] == "bot_forbidden"


async def test_workspace_item_notifications_allow_owner_and_live_admin_outside_ask_scope(
    integration,
    monkeypatch,
):
    """工作区事项通知先按管理资格放行，不要求启用者或实时管理员位于 ask_scope。"""
    owner, other = await _users(integration)
    async with integration.db() as db:
        admin_user = await db.scalar(select(User).where(User.uid == "manifest-admin"))
        assert admin_user is not None
    instance_id = await _add_instance(
        integration,
        owner=owner,
        other=other,
        visibility="workspace",
    )
    item_id = await _add_item(integration, instance_id=instance_id, status="NEEDS_YOU")
    captured: dict = {}
    _install_plane_notifications(monkeypatch, captured=captured)

    async def workspace_management(
        _db,
        *,
        user,
        workspace_id,
        instance_id=None,
        **_kwargs,
    ):
        assert workspace_id == WORKSPACE
        if str(user.uid) == str(other.uid):
            return {"can_manage": True, "bindings": []}
        if str(user.uid) == str(owner.uid):
            return {
                "can_manage": False,
                "bindings": [
                    {
                        "instance_id": instance_id,
                        "status": "ACTIVE",
                    }
                ],
            }
        return {"can_manage": False, "bindings": []}

    async def unexpected_ask(*_args, **_kwargs):
        raise AssertionError("事项通知权限不应回落到 ask_scope")

    monkeypatch.setattr(plane_bot_client, "workspace_management", workspace_management)
    monkeypatch.setattr(plane_bot_client, "authorize_ask", unexpected_ask)

    for headers in (integration.member, integration.superadmin):
        response = await integration.client.get(
            f"/api/bots/items/{item_id}/notification-settings",
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["current"]["recipients"]["skipped"][0]["reason_code"] == (
            "workspace_membership_inactive"
        )

    forbidden = await integration.client.get(
        f"/api/bots/items/{item_id}/notification-settings",
        headers=integration.admin,
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == "bot_forbidden"


async def test_execution_queue_and_attempt_projection_use_persisted_facts(integration):
    """队列和 Worker 技术详情来自外呼与 attempt 行，不泄露载荷、Prompt 或错误正文。"""
    owner, _other = await _users(integration)
    instance_id = await _add_instance(integration, owner=owner, other=owner)
    queued_item_id = await _add_item(integration, instance_id=instance_id)
    now = utc_now_naive()
    async with integration.db() as db:
        db.add(
            BotOutboxCall(
                id=f"runstart:{queued_item_id}",
                kind="start_run",
                payload={
                    "intent": "SECRET-PROMPT",
                    "envelope": {"token": "secret-outbox-token"},
                },
                attempts=2,
                next_attempt_at=now + timedelta(seconds=10),
                last_error="bot_run_busy",
                created_at=now,
                updated_at=now,
            )
        )
        await db.commit()

    queue = await integration.client.get(
        f"/api/bots/{instance_id}/execution-queue",
        headers=integration.member,
    )
    assert queue.status_code == 200, queue.text
    queued = queue.json()["items"]
    assert len(queued) == 1
    assert queued[0]["item_id"] == queued_item_id
    assert queued[0]["reason"] == "等待执行容量，系统会自动继续"
    assert queued[0]["attempts"] == 2
    assert "SECRET-PROMPT" not in queue.text
    assert "secret-outbox-token" not in queue.text
    assert "SECRET-TITLE" not in queue.text

    detail = await integration.client.get(
        f"/api/bots/items/{queued_item_id}/execution-detail",
        headers=integration.member,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["queue"]["reason_code"] == "waiting_capacity"
    assert detail.json()["attempts"] == []
    assert "SECRET-PROMPT" not in detail.text

    run_id = str(uuid.uuid4())
    item_id = await _add_item(integration, instance_id=instance_id, status="CLOSED", run_id=run_id)
    async with integration.db() as db:
        db.add(
            AgentRun(
                id=run_id,
                conversation_thread_id=str(uuid.uuid4()),
                runtime_scope_id="",
                agent_slug="fixture-bot",
                uid=str(owner.uid),
                status="failed",
                request_id=f"run-request-{uuid.uuid4().hex}",
                source="bot",
                channel="web",
                origin_metadata={},
                run_type="bot",
                input_payload={"prompt": "SECRET-PROMPT"},
                error_type="worker_lease_expired",
                error_message="/home/private/workspace/secret.txt SECRET-PROMPT",
                started_at=now,
                finished_at=now + timedelta(seconds=20),
                created_at=now,
                updated_at=now,
            )
        )
        await db.flush()
        db.add_all(
            [
                AgentRunAttempt(
                    run_id=run_id,
                    attempt_no=attempt_no,
                    worker_id=f"worker-{attempt_no}:private-attempt-token-{attempt_no}",
                    started_at=now,
                    heartbeat_at=now + timedelta(seconds=5),
                    lease_expires_at=now + timedelta(seconds=60),
                    finished_at=now + timedelta(seconds=20),
                    outcome="lease_expired",
                    error_type="worker_lease_expired",
                    error_message="/home/private/workspace/secret.txt SECRET-PROMPT",
                    created_at=now,
                    updated_at=now,
                )
                for attempt_no in range(1, 102)
            ]
        )
        await db.commit()

    run_detail = await integration.client.get(
        f"/api/bots/items/{item_id}/execution-detail",
        headers=integration.member,
    )
    assert run_detail.status_code == 200, run_detail.text
    payload = run_detail.json()
    assert payload["run"]["status_label"] == "未能完成"
    attempts = payload["attempts"]
    assert payload["attempts_truncated"] is True
    assert [item["attempt_no"] for item in attempts] == list(range(2, 102))
    assert attempts[-1]["worker"] == "worker-101"
    assert attempts[-1]["outcome"] == "lease_expired"
    assert attempts[-1]["outcome_label"] == "租约已过期"
    assert attempts[-1]["error_code"] == "worker_lease_expired"
    for forbidden in (
        "SECRET-PROMPT",
        "private-attempt-token",
        "/home/private/workspace",
        "error_message",
        "input_payload",
    ):
        assert forbidden not in run_detail.text

    invisible = await integration.client.get(
        f"/api/bots/{uuid.uuid4()}/execution-queue",
        headers=integration.member,
    )
    assert invisible.status_code == 404
    assert invisible.json()["code"] == "bot_instance_not_found"

    async with integration.db() as db:
        await db.execute(delete(BotOutboxCall).where(BotOutboxCall.id == f"runstart:{queued_item_id}"))
        await db.commit()
    after_delete = await integration.client.get(
        f"/api/bots/{instance_id}/execution-queue",
        headers=integration.member,
    )
    assert after_delete.status_code == 200
    assert after_delete.json()["items"] == []
    queued_detail_after_delete = await integration.client.get(
        f"/api/bots/items/{queued_item_id}/execution-detail",
        headers=integration.member,
    )
    assert queued_detail_after_delete.status_code == 200
    assert queued_detail_after_delete.json()["queue"] is None
