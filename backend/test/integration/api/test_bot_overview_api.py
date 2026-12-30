"""常驻 Bot 跨实例总览的真实 HTTP 与权限边界。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import PLANE_USER, WORKSPACE, integration  # noqa: F401
from yuxi.repositories.bot_repository import BotRepository
from yuxi.services import bot_service, plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.services.plane_auth_service import issue_plane_delegated_token
from yuxi.storage.postgres.models_business import AgentRun, BotInstance, PlaneAccountLink, User

pytestmark = pytest.mark.integration

# 概览用例只关心可见性聚合；小组范围成员由各用例登记，判定仍走真实范围解析。
SCOPE_UNITS: dict[str, list[str]] = {}


@pytest.fixture(autouse=True)
def _bot_scope_stub(monkeypatch):
    """把 Plane 组织范围读取换成按登记成员返回的替身。"""

    async def fake_fetch_bot_scopes(db, *, user, workspace_id, org_unit_ids=None):
        units = [
            {
                "org_unit_id": str(unit_id),
                "name": f"小组 {str(unit_id)[:8]}",
                "unit_type": "TEAM",
                "business_category": "BASIC_RESEARCH",
                "depth": 2,
                "member_plane_user_ids": list(SCOPE_UNITS.get(str(unit_id), [])),
            }
            for unit_id in SCOPE_UNITS
        ]
        return {
            "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
            "is_research_member": bool(units),
            "authority": {"is_main_pi": False, "is_research_admin": False, "is_workspace_admin": False},
            "memberships": [{**unit, "org_role": "OWNER", "is_primary": True} for unit in units],
            "manageable_units": units,
            "requested_units": units,
        }

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fake_fetch_bot_scopes)
    SCOPE_UNITS.clear()


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


async def _member(integration):
    async with integration.db() as db:
        return await db.scalar(select(User).where(User.uid == "manifest-member"))


async def _add_instance(
    integration,
    *,
    owner: User,
    slug: str = "plane-topic-patrol",
    scope_members: list[str] | None = None,
    **overrides,
) -> BotInstance:
    """直接建一个不经过 Plane 绑定的实例，供概览过滤测试使用。"""
    async with integration.db() as db:
        payload = {
            "request_id": f"overview-instance-{uuid.uuid4().hex[:16]}",
            "bot_slug": slug,
            "visibility": "personal",
            "memory_enabled": True,
            "concurrency_limit": 2,
        }
        payload.update(overrides)
        if scope_members is not None:
            # 新范围模型：团队实例引用一个科研小组，成员快照来自真实账号映射。
            workspace_id = str(uuid.uuid4())
            unit_id = str(uuid.uuid4())
            plane_user_ids: list[str] = []
            for uid in scope_members:
                member = await db.scalar(select(User).where(User.uid == uid))
                link = PlaneAccountLink(
                    account_link_id=f"overview-scope-link-{uuid.uuid4().hex[:12]}",
                    plane_workspace_id=workspace_id,
                    plane_user_id=f"overview-scope-user-{uuid.uuid4().hex[:12]}",
                    synlora_user_id=int(member.id),
                    synlora_username=member.username,
                )
                db.add(link)
                await db.flush()
                plane_user_ids.append(str(link.plane_user_id))
            SCOPE_UNITS[unit_id] = plane_user_ids
            payload["visibility"] = "team"
            payload["scope"] = {"org_unit_ids": [unit_id]}
            payload["plane_workspace"] = {
                "workspace_id": workspace_id,
                "workspace_slug": "lab",
                "ask_scope": "members",
            }
        has_workspace = bool(payload.get("plane_workspace"))
        if has_workspace:
            workspace_id = str(payload["plane_workspace"].get("workspace_id") or "")
            existing_link = await db.scalar(
                select(PlaneAccountLink).where(
                    PlaneAccountLink.synlora_user_id == int(owner.id),
                    PlaneAccountLink.plane_workspace_id == workspace_id,
                )
            )
            if existing_link is None:
                db.add(
                    PlaneAccountLink(
                        account_link_id=f"overview-owner-link-{uuid.uuid4().hex[:12]}",
                        plane_workspace_id=workspace_id,
                        plane_user_id=f"overview-user-{uuid.uuid4().hex[:12]}",
                        synlora_user_id=int(owner.id),
                        synlora_username=owner.username,
                    )
                )
                await db.flush()
        instance = await bot_service.create_instance(
            db,
            user=owner,
            payload=payload,
            commit=not has_workspace,
        )
        if has_workspace:
            instance.status = "ACTIVE"
            await db.commit()
        else:
            await db.commit()
        return instance


async def _add_item(
    integration,
    instance_id: str,
    *,
    title: str,
    status: str,
    updated_at: datetime,
    requester_uid: str = "manifest-member",
    required_actor_uid: str | None = None,
    run_uid: str | None = None,
) -> str:
    """写一条事项并设置稳定更新时间，便于验证排序与游标。"""
    async with integration.db() as db:
        instance = await BotRepository(db).get_instance(instance_id)
        item = await bot_service.create_item(
            db,
            instance=instance,
            source="DISPATCH",
            title=title,
            intent=title,
            requester={"kind": "user", "uid": requester_uid, "label": requester_uid},
            request_id=f"overview-item-{uuid.uuid4().hex[:16]}",
        )
        item.status = status
        item.updated_at = updated_at
        if status == "IN_PROGRESS" and run_uid is None:
            run_uid = requester_uid
        if status == "NEEDS_YOU":
            item.decision = {
                "kind": "question",
                "run_id": f"run-{item.id}",
                **({"required_actor_uid": required_actor_uid} if required_actor_uid else {}),
                "created_at": updated_at.isoformat(),
                "expires_at": "2030-01-01T00:00:00Z",
                "questions": [
                    {
                        "question_id": "q1",
                        "question": "是否继续？",
                        "options": [{"key": "yes", "label": "继续"}],
                        "multi_select": False,
                        "allow_other": True,
                    }
                ],
            }
            await bot_service.append_item_event(
                db,
                item=item,
                event_type="item.needs_you",
                payload={"decision": item.decision, "evidence_refs": []},
                source_key=f"overview-decision-{item.id}",
            )
        if run_uid:
            run_id = f"overview-run-{item.id}"
            db.add(
                AgentRun(
                    id=run_id,
                    conversation_thread_id=run_id,
                    runtime_scope_id=run_id,
                    agent_slug="plane-topic-patrol",
                    uid=run_uid,
                    status="running" if status == "IN_PROGRESS" else "interrupted",
                    request_id=f"overview-run-request-{uuid.uuid4().hex[:16]}",
                    run_type="bot",
                    origin_metadata={"bot": {"item_id": str(item.id)}},
                    input_payload={},
                    token_usage={},
                )
            )
            item.run_id = run_id
        await db.commit()
        return str(item.id)


@pytest.mark.asyncio
async def test_overview_items_aggregate_askable_instances_with_stable_pagination(integration):
    member = await _member(integration)
    personal = await _add_instance(integration, owner=member)
    team = await _add_instance(integration, owner=member, scope_members=[member.uid])
    paused = await _add_instance(integration, owner=member, slug="plane-experiment-watch")
    async with integration.db() as db:
        paused_row = await db.get(BotInstance, paused.id)
        paused_row.status = "PAUSED"
        await db.commit()

    async with integration.db() as db:
        admin = await db.scalar(select(User).where(User.uid == "manifest-admin"))
    other = await _add_instance(integration, owner=admin)

    old = datetime(2026, 12, 27, 8, 0, 0)
    middle = datetime(2026, 12, 27, 9, 0, 0)
    newest = datetime(2026, 12, 27, 10, 0, 0)
    needs_a = await _add_item(integration, str(personal.id), title="个人待处理", status="NEEDS_YOU", updated_at=old)
    needs_b = await _add_item(integration, str(team.id), title="团队待处理", status="NEEDS_YOU", updated_at=newest)
    needs_c = await _add_item(
        integration, str(personal.id), title="个人待处理二", status="NEEDS_YOU", updated_at=middle
    )
    await _add_item(integration, str(personal.id), title="进行中事项", status="IN_PROGRESS", updated_at=newest)
    await _add_item(integration, str(personal.id), title="建议事项", status="SUGGESTED", updated_at=newest)
    await _add_item(integration, str(personal.id), title="已关闭事项", status="CLOSED", updated_at=newest)
    await _add_item(integration, str(personal.id), title="计划事项", status="PLANNED", updated_at=newest)
    await _add_item(integration, str(paused.id), title="暂停实例事项", status="NEEDS_YOU", updated_at=newest)
    await _add_item(integration, str(other.id), title="他人实例事项", status="NEEDS_YOU", updated_at=newest)

    first = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "NEEDS_YOU", "limit": 2},
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert [item["item_id"] for item in first_body["items"]] == [needs_b, needs_c]
    assert first_body["next_cursor"]
    assert all(item["status"] == "NEEDS_YOU" for item in first_body["items"])
    assert all(item["instance_id"] in {str(personal.id), str(team.id)} for item in first_body["items"])
    assert all(item["decision"] for item in first_body["items"])

    second = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "NEEDS_YOU", "limit": 2, "cursor": first_body["next_cursor"]},
    )
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert [item["item_id"] for item in second_body["items"]] == [needs_a]
    assert second_body["next_cursor"] is None

    active = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "IN_PROGRESS", "limit": 20},
    )
    assert active.status_code == 200, active.text
    assert len(active.json()["items"]) == 1
    assert active.json()["items"][0]["title"] == "进行中事项"

    invalid_status = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "CLOSED"},
    )
    assert invalid_status.status_code == 422
    assert invalid_status.json()["code"] == "bot_invalid_request"

    bad_cursor = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "NEEDS_YOU", "cursor": "not-a-cursor"},
    )
    assert bad_cursor.status_code == 422
    assert bad_cursor.json()["code"] == "bot_invalid_request"


@pytest.mark.asyncio
async def test_decision_payload_answer_overview_and_run_events_follow_effective_actor(integration, monkeypatch):
    member = await _member(integration)
    async with integration.db() as db:
        superadmin = await db.scalar(select(User).where(User.uid == "manifest-superadmin"))
    team = await _add_instance(
        integration, owner=member, scope_members=[member.uid, superadmin.uid]
    )
    item_id = await _add_item(
        integration,
        str(team.id),
        title="发起人的审批",
        status="NEEDS_YOU",
        updated_at=datetime(2026, 12, 29, 1, 0, 0),
        requester_uid=member.uid,
    )

    hidden = await integration.client.get(f"/api/bots/items/{item_id}", headers=integration.superadmin)
    assert hidden.status_code == 200, hidden.text
    hidden_decision = hidden.json()["decision"]
    assert hidden_decision["can_answer"] is False
    assert hidden_decision["blocked_reason"] == "not_requester"
    assert "questions" not in hidden_decision
    assert "是否继续" not in hidden.text

    hidden_events = await integration.client.get(
        f"/api/bots/items/{item_id}/events",
        headers=integration.superadmin,
    )
    assert hidden_events.status_code == 200, hidden_events.text
    assert "是否继续" not in hidden_events.text

    denied = await integration.client.post(
        f"/api/bots/items/{item_id}/answer",
        headers=integration.superadmin,
        json={
            "request_id": f"answer-{uuid.uuid4().hex[:16]}",
            "payload": {"answers": {"q1": "yes"}},
        },
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "bot_decision_forbidden"

    hidden_v1 = await integration.client.get(
        f"/api/v1/bot-items/{item_id}",
        headers=integration.superadmin,
    )
    assert hidden_v1.status_code == 200, hidden_v1.text
    assert hidden_v1.json()["decision"]["can_answer"] is False
    denied_v1 = await integration.client.post(
        f"/api/v1/bot-items/{item_id}/answer",
        headers=integration.superadmin,
        json={
            "request_id": f"answer-{uuid.uuid4().hex[:16]}",
            "payload": {"answers": {"q1": "yes"}},
        },
    )
    assert denied_v1.status_code == 403
    assert denied_v1.json()["code"] == "bot_decision_forbidden"

    visible = await integration.client.get(f"/api/bots/items/{item_id}", headers=integration.member)
    assert visible.status_code == 200, visible.text
    assert visible.json()["decision"]["can_answer"] is True
    assert visible.json()["decision"]["questions"][0]["question"] == "是否继续？"

    visible_events = await integration.client.get(
        f"/api/bots/items/{item_id}/events",
        headers=integration.member,
    )
    assert visible_events.status_code == 200, visible_events.text
    assert "是否继续" in visible_events.text

    actor_item_id = await _add_item(
        integration,
        str(team.id),
        title="超管发起的事项",
        status="NEEDS_YOU",
        updated_at=datetime(2026, 12, 29, 2, 0, 0),
        requester_uid=member.uid,
        required_actor_uid=superadmin.uid,
        run_uid=superadmin.uid,
    )
    overview = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "NEEDS_YOU"},
    )
    assert overview.status_code == 200, overview.text
    assert [item["item_id"] for item in overview.json()["items"]] == [item_id]

    member_instance = await integration.client.get(f"/api/bots/{team.id}", headers=integration.member)
    assert member_instance.status_code == 200, member_instance.text
    assert member_instance.json()["counts"]["needs_you"] == 1
    superadmin_instance = await integration.client.get(f"/api/bots/{team.id}", headers=integration.superadmin)
    assert superadmin_instance.status_code == 200, superadmin_instance.text
    assert superadmin_instance.json()["counts"]["needs_you"] == 1

    superadmin_overview = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.superadmin,
        params={"status": "NEEDS_YOU"},
    )
    assert superadmin_overview.status_code == 200, superadmin_overview.text
    assert [item["item_id"] for item in superadmin_overview.json()["items"]] == [actor_item_id]

    run_id = f"overview-run-{actor_item_id}"
    stream_reads: list[str] = []

    async def fake_run_stream(target_run_id: str, **_kwargs):
        stream_reads.append(target_run_id)
        return [
            {
                "seq": "1-0",
                "event_type": "end",
                "payload": {
                    "payload": {
                        "chunk": {
                            "approval": {
                                "action_requests": [
                                    {"name": "execute_weekly_report_operation", "args": {"secret": "RUN_EVENT_SECRET"}}
                                ]
                            }
                        }
                    }
                },
            }
        ]

    monkeypatch.setattr("yuxi.services.run_queue_service.list_run_stream_events", fake_run_stream)
    member_run = await integration.client.get(f"/api/bots/runs/{run_id}/events", headers=integration.member)
    assert member_run.status_code == 404
    assert "RUN_EVENT_SECRET" not in member_run.text
    member_run_v1 = await integration.client.get(f"/api/v1/bot-runs/{run_id}/events", headers=integration.member)
    assert member_run_v1.status_code == 404
    assert stream_reads == []

    actor_run = await integration.client.get(f"/api/bots/runs/{run_id}/events", headers=integration.superadmin)
    assert actor_run.status_code == 200, actor_run.text
    assert "RUN_EVENT_SECRET" in actor_run.text
    assert stream_reads == [run_id]


@pytest.mark.asyncio
async def test_overview_workspace_items_follow_ask_scope_and_delegated_workspace(integration, monkeypatch):
    member = await _member(integration)
    async with integration.db() as db:
        admin = await db.scalar(select(User).where(User.uid == "manifest-admin"))
        existing_link = await db.scalar(
            select(PlaneAccountLink).where(
                PlaneAccountLink.synlora_user_id == int(member.id),
                PlaneAccountLink.plane_workspace_id == WORKSPACE,
            )
        )
        if existing_link is None:
            db.add(
                PlaneAccountLink(
                    account_link_id=f"overview-link-{uuid.uuid4().hex[:12]}",
                    plane_workspace_id=WORKSPACE,
                    plane_user_id=PLANE_USER,
                    synlora_user_id=int(member.id),
                    delegated_subject="",
                    core="ai4ms",
                    source="repair",
                    synlora_username=member.username,
                )
            )
            await db.commit()

    allowed = await _add_instance(
        integration,
        owner=admin,
        visibility="workspace",
        plane_workspace={
            "workspace_id": WORKSPACE,
            "workspace_slug": "manifest-workspace",
            "ask_scope": "users",
            "ask_user_ids": [str(uuid.uuid4())],
        },
    )
    denied = await _add_instance(
        integration,
        owner=admin,
        slug="plane-experiment-watch",
        visibility="workspace",
        plane_workspace={
            "workspace_id": WORKSPACE,
            "workspace_slug": "manifest-workspace",
            "ask_scope": "users",
            "ask_user_ids": [str(uuid.uuid4())],
        },
    )

    updated_at = datetime(2026, 12, 27, 10, 0, 0)
    allowed_item = await _add_item(
        integration, str(allowed.id), title="可问实例事项", status="NEEDS_YOU", updated_at=updated_at
    )
    await _add_item(integration, str(denied.id), title="不可问实例事项", status="NEEDS_YOU", updated_at=updated_at)

    calls: list[tuple[str, tuple[str, ...]]] = []

    async def fake_authorize_ask(_db, *, user, workspace_id, instance_ids):
        calls.append((workspace_id, tuple(instance_ids)))
        if str(user.uid) == str(member.uid):
            allowed_ids = {str(allowed.id)}
        else:
            allowed_ids = {str(allowed.id), str(denied.id)}
        return {
            "allowed": [
                {"instance_id": item_id, "visibility": "workspace", "ask_scope": "users"}
                for item_id in instance_ids
                if item_id in allowed_ids
            ],
            "denied": [
                {"instance_id": item_id, "reason": "ask_scope"}
                for item_id in instance_ids
                if item_id not in allowed_ids
            ],
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_ask", fake_authorize_ask)

    native = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "NEEDS_YOU"},
    )
    assert native.status_code == 200, native.text
    assert [item["item_id"] for item in native.json()["items"]] == [allowed_item]
    assert calls and set(calls[-1][1]) == {str(allowed.id), str(denied.id)}

    token = issue_plane_delegated_token(
        member,
        plane_user_id=PLANE_USER,
        plane_workspace_id=WORKSPACE,
        account_link_id="overview-fixture",
    )
    compat = await integration.client.get(
        "/api/v1/bots/overview/items",
        headers={"Authorization": f"Bearer {token}"},
        params={"plane_workspace_id": WORKSPACE, "status": "NEEDS_YOU"},
    )
    assert compat.status_code == 200, compat.text
    assert [item["item_id"] for item in compat.json()["items"]] == [allowed_item]

    mismatch = await integration.client.get(
        "/api/v1/bots/overview/items",
        headers={"Authorization": f"Bearer {token}"},
        params={"plane_workspace_id": "00000000-0000-4000-8000-000000000002", "status": "NEEDS_YOU"},
    )
    assert mismatch.status_code == 403

    async def plane_down(_db, **_kwargs):
        raise BotError("plane_unavailable", "Plane 服务不可达")

    monkeypatch.setattr(bot_service.plane_bot_client, "authorize_ask", plane_down)
    degraded = await integration.client.get(
        "/api/bots/overview/items",
        headers=integration.member,
        params={"status": "NEEDS_YOU"},
    )
    assert degraded.status_code == 503
    assert degraded.json()["code"] == "plane_unavailable"
