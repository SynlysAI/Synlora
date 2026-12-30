"""常驻 Bot 范围读取与兼容面旧名单边界：快照成员可见性、旧名单显式拒绝。"""

# ruff: noqa: F811

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.services import bot_service, plane_bot_client
from yuxi.storage.postgres.models_business import BotInstance, PlaneAccountLink, User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

UNIT_MANAGED = "11111111-1111-4111-8111-111111111111"
PLANE_MEMBER = "aaaaaaaa-0000-4000-8000-000000000001"
PLANE_ADMIN = "aaaaaaaa-0000-4000-8000-000000000002"
PLANE_SUPERADMIN = "aaaaaaaa-0000-4000-8000-000000000003"
PLANE_IDS = {
    "manifest-member": PLANE_MEMBER,
    "manifest-admin": PLANE_ADMIN,
    "manifest-superadmin": PLANE_SUPERADMIN,
}


@pytest.fixture(scope="session", autouse=True)
def ensure_live_api_schema():
    """本文件使用 Agent 清单 API 的隔离 Schema。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_knowledge_resources():
    """本文件不创建知识库资源。"""


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_sandboxes():
    """本文件不创建运行沙盒。"""


@pytest.fixture
async def plane_stubs(integration, monkeypatch):
    """补齐 Plane 身份映射，并把组织范围与绑定调用换成可控替身。"""

    async def fake_resolve_workspace(db, *, user, workspace_id):
        return {"workspace_id": str(workspace_id), "workspace_slug": "lab", "workspace_name": "实验室"}

    async def fake_fetch_bot_scopes(db, *, user, workspace_id, org_unit_ids=None):
        uid = str(user.uid)
        requested = {str(item) for item in (org_unit_ids or [])}

        def unit(unit_id: str) -> dict:
            return {
                "org_unit_id": unit_id,
                "name": f"小组 {unit_id[:8]}",
                "unit_type": "TEAM",
                "business_category": "BASIC_RESEARCH",
                "depth": 2,
                "member_plane_user_ids": [PLANE_MEMBER],
            }

        return {
            "schema_version": "research-bot-scopes.v1",
            "workspace_id": str(workspace_id),
            "viewer": {"plane_user_id": PLANE_IDS.get(uid, ""), "display_name": uid},
            "authority": {
                "is_main_pi": uid == "manifest-superadmin",
                "is_research_admin": uid == "manifest-superadmin",
                "is_workspace_admin": uid == "manifest-superadmin",
            },
            "is_research_member": True,
            "memberships": [],
            "manageable_units": [unit(UNIT_MANAGED)],
            "requested_units": [unit(item) for item in sorted(requested)],
        }

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(plane_bot_client, "resolve_workspace", fake_resolve_workspace)
    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fake_fetch_bot_scopes)
    monkeypatch.setattr(bot_service, "bind_instance_now", noop)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", noop)
    monkeypatch.setattr(bot_service, "_revoke_plane_binding", noop)

    async with integration.db() as db:
        for uid, plane_user_id in PLANE_IDS.items():
            user = await db.scalar(select(User).where(User.uid == uid))
            db.add(
                PlaneAccountLink(
                    account_link_id=f"candidate-link-{uid}",
                    plane_workspace_id=WORKSPACE,
                    plane_user_id=plane_user_id,
                    synlora_user_id=int(user.id),
                    synlora_username=str(user.username),
                )
            )
        await db.commit()
    return integration


def _visible_ids(response) -> set[str]:
    return {str(item["instance_id"]) for item in response.json()["instances"]}


async def test_snapshot_member_stays_listed_after_account_link_is_gone(plane_stubs):
    """账号映射失效后读取仍按范围快照：快照成员要能看见实例，快照外成员看不见。"""
    created = await plane_stubs.client.post(
        "/api/bots",
        headers=plane_stubs.superadmin,
        json={
            "request_id": f"candidate-create-{uuid.uuid4().hex[:16]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "team",
            "scope": {"org_unit_ids": [UNIT_MANAGED]},
        },
    )
    assert created.status_code == 201, created.text
    instance_id = str(created.json()["instance_id"])

    async with plane_stubs.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == instance_id))
        assert list(instance.team_member_uids or []) == ["manifest-member"]
        assert list(instance.team_user_uids or []) == []
        assert list(instance.team_department_ids or []) == []
        await db.execute(
            delete(PlaneAccountLink).where(
                PlaneAccountLink.plane_workspace_id == WORKSPACE,
                PlaneAccountLink.plane_user_id == PLANE_MEMBER,
            )
        )
        await db.commit()

    listed = await plane_stubs.client.get("/api/bots", headers=plane_stubs.member)
    assert listed.status_code == 200, listed.text
    assert instance_id in _visible_ids(listed)

    outsider = await plane_stubs.client.get("/api/bots", headers=plane_stubs.admin)
    assert outsider.status_code == 200, outsider.text
    assert instance_id not in _visible_ids(outsider)


async def test_compat_surface_rejects_legacy_team_roster(plane_stubs):
    """Plane 兼容面在个人可见性下也要显式拒绝旧名单，创建与更新都不能静默丢弃。"""
    created = await plane_stubs.client.post(
        "/api/v1/bots",
        headers=plane_stubs.member,
        json={
            "request_id": f"compat-create-{uuid.uuid4().hex[:16]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
        },
    )
    assert created.status_code == 201, created.text
    instance_id = str(created.json()["instance_id"])

    rejected = await plane_stubs.client.post(
        "/api/v1/bots",
        headers=plane_stubs.member,
        json={
            "request_id": f"compat-roster-{uuid.uuid4().hex[:16]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "personal",
            "team": {"user_uids": ["manifest-admin"]},
        },
    )
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["code"] == "bot_scope_invalid"

    patched = await plane_stubs.client.patch(
        f"/api/v1/bots/{instance_id}",
        headers=plane_stubs.member,
        json={
            "request_id": f"compat-patch-{uuid.uuid4().hex[:16]}",
            "team": {"department_ids": [1]},
        },
    )
    assert patched.status_code == 422, patched.text
    assert patched.json()["code"] == "bot_scope_invalid"


async def test_compat_patch_keeps_scope_when_team_roster_is_empty(plane_stubs):
    """空的旧名单不携带范围：兼容更新仍放行并保留已生效范围。"""
    created = await plane_stubs.client.post(
        "/api/bots",
        headers=plane_stubs.superadmin,
        json={
            "request_id": f"compat-scope-{uuid.uuid4().hex[:16]}",
            "bot_slug": "plane-topic-patrol",
            "visibility": "team",
            "scope": {"org_unit_ids": [UNIT_MANAGED]},
        },
    )
    assert created.status_code == 201, created.text
    instance_id = str(created.json()["instance_id"])

    patched = await plane_stubs.client.patch(
        f"/api/v1/bots/{instance_id}",
        headers=plane_stubs.superadmin,
        json={
            "request_id": f"compat-empty-roster-{uuid.uuid4().hex[:16]}",
            "team": {"department_ids": [], "user_uids": []},
        },
    )
    assert patched.status_code == 200, patched.text

    async with plane_stubs.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == instance_id))
        assert list(instance.team_org_unit_ids or []) == [UNIT_MANAGED]
        assert list(instance.team_member_uids or []) == ["manifest-member"]
