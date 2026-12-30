"""常驻 Bot 可见范围治理的真实 HTTP 边界：创建校验、审批生效与主 PI 代归档。"""

# ruff: noqa: F811

from __future__ import annotations

from datetime import timedelta
import json
import uuid

import pytest
from sqlalchemy import select

from test_plane_agent_manifest_api import WORKSPACE, integration  # noqa: F401
from yuxi.services import bot_scope_service, bot_service, plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import (
    BotInstance,
    BotScopeApprovalRequest,
    OperationLog,
    PlaneAccountLink,
    User,
)
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

UNIT_MANAGED = "11111111-1111-4111-8111-111111111111"
UNIT_FOREIGN = "22222222-2222-4222-8222-222222222222"
PLANE_MEMBER = "aaaaaaaa-0000-4000-8000-000000000001"
PLANE_ADMIN = "aaaaaaaa-0000-4000-8000-000000000002"
PLANE_SUPERADMIN = "aaaaaaaa-0000-4000-8000-000000000003"
PLANE_IDS = {
    "manifest-member": PLANE_MEMBER,
    "manifest-admin": PLANE_ADMIN,
    "manifest-superadmin": PLANE_SUPERADMIN,
}
MANAGEABLE = {
    "manifest-member": {UNIT_MANAGED},
    "manifest-admin": set(),
    "manifest-superadmin": {UNIT_MANAGED, UNIT_FOREIGN},
}
MEMBERSHIPS = {
    "manifest-member": {UNIT_MANAGED, UNIT_FOREIGN},
    "manifest-admin": {UNIT_FOREIGN},
    "manifest-superadmin": {UNIT_MANAGED, UNIT_FOREIGN},
}
UNIT_MEMBERS = {
    UNIT_MANAGED: [PLANE_MEMBER],
    UNIT_FOREIGN: [PLANE_MEMBER, PLANE_ADMIN],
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
async def governance(integration, monkeypatch):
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
                "member_plane_user_ids": list(UNIT_MEMBERS.get(unit_id, [])),
            }

        manageable = [unit(item) for item in sorted(MANAGEABLE.get(uid, set()))]
        units = [unit(item) for item in sorted(requested)]
        return {
            "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
            "workspace_id": str(workspace_id),
            "viewer": {"plane_user_id": PLANE_IDS.get(uid, ""), "display_name": uid},
            # 行政人员判定只认真实组织成员关系，与管理员标签无关。
            "is_research_member": bool(MEMBERSHIPS.get(uid)),
            "authority": {
                "is_main_pi": uid == "manifest-superadmin",
                "is_research_admin": uid == "manifest-superadmin",
                "is_workspace_admin": uid == "manifest-superadmin",
            },
            "memberships": [
                {
                    "org_unit_id": item,
                    "name": f"小组 {item[:8]}",
                    "unit_type": "TEAM",
                    "business_category": "BASIC_RESEARCH",
                    "depth": 2,
                    "org_role": "REVIEWER",
                    "is_primary": False,
                }
                for item in sorted(MEMBERSHIPS.get(uid, set()))
            ],
            "manageable_units": manageable,
            "requested_units": units,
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
                    account_link_id=f"governance-link-{uid}",
                    plane_workspace_id=WORKSPACE,
                    plane_user_id=plane_user_id,
                    synlora_user_id=int(user.id),
                    synlora_username=str(user.username),
                )
            )
        await db.commit()
    return integration


def _create_payload(**changes) -> dict:
    payload = {
        "request_id": f"scope-create-{uuid.uuid4().hex[:16]}",
        "bot_slug": "plane-topic-patrol",
        "visibility": "team",
    }
    payload.update(changes)
    return payload


def _as_administrative(monkeypatch, uid: str) -> None:
    """把指定账号的组织范围响应改成行政人员：不在任何科研组织。"""
    fixture_fetch = plane_bot_client.fetch_bot_scopes

    async def fetch(db, *, user, workspace_id, org_unit_ids=None):
        scopes = await fixture_fetch(db, user=user, workspace_id=workspace_id, org_unit_ids=org_unit_ids)
        if str(user.uid) != uid:
            return scopes
        return {**scopes, "is_research_member": False, "memberships": [], "manageable_units": []}

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fetch)


def _with_extra_unit(monkeypatch, uid: str, unit_id: str, *, unit_type: str = "TEAM") -> None:
    """给指定账号注入一个仅所属的额外小组，避免用例之间共用同一作用域键。"""
    fixture_fetch = plane_bot_client.fetch_bot_scopes

    async def fetch(db, *, user, workspace_id, org_unit_ids=None):
        scopes = await fixture_fetch(db, user=user, workspace_id=workspace_id, org_unit_ids=org_unit_ids)
        if str(user.uid) != uid:
            return scopes
        unit = {
            "org_unit_id": unit_id,
            "name": f"小组 {unit_id[:8]}",
            "unit_type": unit_type,
            "business_category": "BASIC_RESEARCH",
            "depth": 2,
        }
        return {
            **scopes,
            "memberships": [
                *scopes.get("memberships", []),
                {**unit, "org_role": "REVIEWER", "is_primary": False},
            ],
        }

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fetch)


async def _pending_approval_count(governance) -> int:
    """统计当前待裁决申请数，用于证明非法范围不会落成申请。"""
    async with governance.db() as db:
        rows = (await db.execute(select(BotScopeApprovalRequest))).scalars().all()
    return len([row for row in rows if row.status == "PENDING"])


async def test_legacy_roster_scope_is_rejected(governance):
    """部门与成员名单范围已停用，创建必须显式失败而不是静默放行。"""
    response = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(team={"department_ids": [1], "user_uids": ["manifest-member"]}),
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "bot_scope_invalid"

    missing = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(),
    )
    assert missing.status_code == 422, missing.text
    assert missing.json()["code"] == "bot_scope_invalid"


async def test_member_scope_beyond_own_units_stays_owner_only_until_approved(governance):
    """超出可管理小组的范围先落成申请：批准前只有 owner 可见，批准后成员才可见。"""
    without_reason = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [UNIT_FOREIGN]}),
    )
    assert without_reason.status_code == 422, without_reason.text
    assert without_reason.json()["code"] == "bot_invalid_request"

    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"org_unit_ids": [UNIT_FOREIGN]},
            scope_reason="需要和兄弟小组共享巡检结果",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]

    owner_state = await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    assert owner_state.status_code == 200, owner_state.text
    assert owner_state.json()["scope"]["pending"] is True
    assert owner_state.json()["scope"]["org_unit_ids"] == []
    assert owner_state.json()["approval"]["status"] == "PENDING"
    assert owner_state.json()["approval"]["reason"] == "需要和兄弟小组共享巡检结果"
    approval_id = owner_state.json()["approval"]["approval_id"]

    hidden = await governance.client.get(f"/api/bots/{instance_id}", headers=governance.admin)
    assert hidden.status_code == 404, hidden.text
    assert hidden.json()["code"] == "bot_instance_not_found"

    pending_list = await governance.client.get(
        "/api/bots/scope-approvals", headers=governance.superadmin, params={"workspace_id": WORKSPACE}
    )
    assert pending_list.status_code == 200, pending_list.text
    assert [item["instance_id"] for item in pending_list.json()["approvals"]] == [instance_id]

    denied = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.member,
        json={"approval_id": approval_id, "approve": True},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "bot_forbidden"

    approved = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True, "note": "同意共享"},
    )
    assert approved.status_code == 200, approved.text
    state = approved.json()
    assert state["scope"]["pending"] is False
    assert state["scope"]["org_unit_ids"] == [UNIT_FOREIGN]
    assert state["scope"]["member_count"] == 2
    assert state["approval"]["status"] == "APPROVED"

    visible = await governance.client.get(f"/api/bots/{instance_id}", headers=governance.admin)
    assert visible.status_code == 200, visible.text

    replay = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True},
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "bot_scope_approval_decided"


async def test_all_workspace_scope_requires_platform_authority(governance):
    """全员可见只有主 PI 与管理员能直接生效，普通成员必须走审批。"""
    pending = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"all_workspace": True},
            scope_reason="希望全员看到巡检",
        ),
    )
    assert pending.status_code == 201, pending.text
    pending_id = pending.json()["instance_id"]
    state = await governance.client.get(f"/api/bots/{pending_id}/governance", headers=governance.member)
    assert state.json()["scope"]["pending"] is True
    assert state.json()["scope"]["all_workspace"] is False

    direct = await governance.client.post(
        "/api/bots",
        headers=governance.superadmin,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"all_workspace": True},
        ),
    )
    assert direct.status_code == 201, direct.text
    direct_state = await governance.client.get(
        f"/api/bots/{direct.json()['instance_id']}/governance", headers=governance.superadmin
    )
    assert direct_state.json()["scope"]["pending"] is False
    assert direct_state.json()["scope"]["all_workspace"] is True
    # 全员范围只覆盖与该 Plane 工作区关联的账号，不是全部 Synlora 账号。
    assert direct_state.json()["scope"]["member_count"] == 3
    visible = await governance.client.get(f"/api/bots/{direct.json()['instance_id']}", headers=governance.admin)
    assert visible.status_code == 200, visible.text


async def test_pending_request_does_not_block_the_unit_manager(governance):
    """待审批实例不占用生效作用域键；批准时若已有生效实例则显式拒绝。"""
    squatter = await governance.client.post(
        "/api/bots",
        headers=governance.admin,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [UNIT_FOREIGN]},
            scope_reason="想看兄弟小组",
        ),
    )
    assert squatter.status_code == 201, squatter.text
    squatter_id = squatter.json()["instance_id"]
    approval_id = (
        await governance.client.get(f"/api/bots/{squatter_id}/governance", headers=governance.admin)
    ).json()["approval"]["approval_id"]

    # 小组管理员可以直接创建同一范围的生效实例，不被待审批申请阻塞。
    manager = await governance.client.post(
        "/api/bots",
        headers=governance.superadmin,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [UNIT_FOREIGN]},
        ),
    )
    assert manager.status_code == 201, manager.text

    blocked = await governance.client.post(
        f"/api/bots/{squatter_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "bot_request_conflict"


async def test_scope_options_only_expose_manageable_units(governance):
    """范围候选项只返回可管理小组与全员资格，不含成员名单。"""
    response = await governance.client.get("/api/bots/scope-options", headers=governance.member)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["org_unit_id"] for item in body["units"]] == [UNIT_MANAGED]
    assert body["units"][0]["member_count"] == 1
    assert [item["org_unit_id"] for item in body["requestable_units"]] == [UNIT_FOREIGN]
    # 只所属的小组不带成员名单：读不到人数时必须是 null，不能显示成 0 人。
    assert body["requestable_units"][0]["member_count"] is None
    assert body["all_workspace_allowed"] is False
    assert body["is_administrative"] is False
    assert "member_plane_user_ids" not in response.text


async def test_scope_approvals_without_workspace_id_follow_linked_workspaces(governance, monkeypatch):
    """不带工作区时按账号已关联工作区判定：Plane 主 PI 可列出，其余显式失败。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"org_unit_ids": [UNIT_FOREIGN]},
            scope_reason="需要和兄弟小组共享巡检结果",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]

    denied = await governance.client.get("/api/bots/scope-approvals", headers=governance.member)
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "bot_forbidden"

    # 工作区管理员在 Plane 侧具备平台权限，但 Synlora 角色不是超级管理员。
    fixture_fetch = plane_bot_client.fetch_bot_scopes

    async def fetch_with_admin_authority(db, *, user, workspace_id, org_unit_ids=None):
        scopes = await fixture_fetch(db, user=user, workspace_id=workspace_id, org_unit_ids=org_unit_ids)
        if str(user.uid) == "manifest-admin":
            return {**scopes, "authority": {"is_main_pi": True, "is_research_admin": True}}
        return scopes

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", fetch_with_admin_authority)

    listed = await governance.client.get("/api/bots/scope-approvals", headers=governance.admin)
    assert listed.status_code == 200, listed.text
    assert instance_id in [item["instance_id"] for item in listed.json()["approvals"]]

    from yuxi.repositories.plane_account_link_repository import PlaneAccountLinkRepository

    async def no_links(self, synlora_user_id):
        return []

    monkeypatch.setattr(PlaneAccountLinkRepository, "list_for_synlora_user", no_links)
    unlinked = await governance.client.get("/api/bots/scope-approvals", headers=governance.admin)
    assert unlinked.status_code == 422, unlinked.text
    assert unlinked.json()["code"] == "plane_workspace_required"


async def test_superadmin_archive_requires_reason_and_leaves_audit(governance):
    """代归档必须填原因并回显 owner；owner 能读到归档人与原因。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    owner_uid = created.json()["owner_uid"]

    forbidden = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.admin,
        json={"request_id": f"admin-archive-{uuid.uuid4().hex[:16]}", "reason": "越权", "owner_uid": owner_uid},
    )
    assert forbidden.status_code == 403, forbidden.text
    assert forbidden.json()["code"] == "bot_forbidden"

    without_reason = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={"request_id": f"admin-archive-{uuid.uuid4().hex[:16]}", "owner_uid": owner_uid},
    )
    assert without_reason.status_code == 422, without_reason.text

    wrong_owner = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "范围越权",
            "owner_uid": "someone-else",
        },
    )
    assert wrong_owner.status_code == 422, wrong_owner.text

    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "可见范围覆盖全员，先归档",
            "owner_uid": owner_uid,
        },
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived_at"]

    owner_state = await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    assert owner_state.status_code == 200, owner_state.text
    archive = owner_state.json()["admin_archive"]
    assert archive["actor_uid"] == "manifest-superadmin"
    assert archive["reason"] == "可见范围覆盖全员，先归档"

    async with governance.db() as db:
        rows = (
            await db.execute(
                select(OperationLog).where(OperationLog.operation == "bot_instance_admin_archive")
            )
        ).scalars().all()
    assert any(instance_id in str(row.details or "") for row in rows)


async def test_bind_payload_never_falls_back_to_workspace_members(governance):
    """待审批实例只绑定启用者本人；范围成员解析不出时拒绝绑定而不是回落工作区全员。"""
    pending = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [UNIT_FOREIGN]},
            scope_reason="需要和兄弟小组共享巡检结果",
        ),
    )
    assert pending.status_code == 201, pending.text
    pending_id = pending.json()["instance_id"]

    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == pending_id))
        payload = await bot_service.effective_bind_payload(db, instance=instance)
    assert payload["ask_scope"] == "users"
    assert payload["ask_user_ids"] == [PLANE_MEMBER]

    effective = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert effective.status_code == 201, effective.text
    effective_id = effective.json()["instance_id"]
    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == effective_id))
        instance.team_member_uids = []
        await db.commit()

    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == effective_id))
        with pytest.raises(BotError) as excinfo:
            await bot_service.effective_bind_payload(db, instance=instance)
    assert excinfo.value.code == "bot_scope_unverified"


async def test_stale_scope_recheck_fails_closed_when_plane_unreachable(governance, monkeypatch):
    """快照过期且 Plane 不可达时，派发前复核必须拒绝而不是静默放行。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]

    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == instance_id))
        instance.scope_refreshed_at = utc_now_naive() - timedelta(days=8)
        instance.status = "ACTIVE"
        await db.commit()

    async def unreachable(db, *, user, workspace_id, org_unit_ids=None):
        raise BotError("plane_unavailable", "Plane 不可达")

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", unreachable)

    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == instance_id))
        user = await db.scalar(select(User).where(User.uid == "manifest-member"))
        with pytest.raises(BotError) as excinfo:
            await bot_service.require_askable(db, user=user, instance=instance)
    assert excinfo.value.code == "bot_scope_unverified"


async def test_approval_rejected_when_reviewer_cannot_resolve_members(governance, monkeypatch):
    """审批人解析不出范围成员时拒绝批准，且不写入空成员快照。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"org_unit_ids": [UNIT_FOREIGN]},
            scope_reason="需要和兄弟小组共享巡检结果",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    approval_id = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]["approval_id"]

    async def pending_resolution(db, *, user, workspace_id, scope):
        return {
            "pending": True,
            "org_unit_ids": [str(item) for item in (scope.get("org_unit_ids") or [])],
            "all_workspace": bool(scope.get("all_workspace")),
            "member_uids": [],
        }

    monkeypatch.setattr(bot_scope_service, "resolve_scope", pending_resolution)

    decided = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True},
    )
    assert decided.status_code == 503, decided.text
    assert decided.json()["code"] == "bot_scope_unverified"

    state = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()
    assert state["scope"]["pending"] is True
    assert state["scope"]["member_count"] == 0
    assert state["approval"]["status"] == "PENDING"


async def test_administrative_account_can_only_request_all_workspace(governance, monkeypatch):
    """行政人员（不在任何科研组织）不能启用小组范围，全员可见必须走审批。"""
    _as_administrative(monkeypatch, "manifest-member")

    denied = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"org_unit_ids": [UNIT_MANAGED]},
            scope_reason="想看小组",
        ),
    )
    assert denied.status_code == 422, denied.text
    assert denied.json()["code"] == "bot_scope_invalid"
    assert denied.json()["administrative"] is True

    requested = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"all_workspace": True},
            scope_reason="行政巡检需要全员可见",
        ),
    )
    assert requested.status_code == 201, requested.text
    state = (
        await governance.client.get(
            f"/api/bots/{requested.json()['instance_id']}/governance", headers=governance.member
        )
    ).json()
    assert state["scope"]["pending"] is True
    assert state["approval"]["status"] == "PENDING"
    assert state["approval"]["requested_all_workspace"] is True

    options = await governance.client.get("/api/bots/scope-options", headers=governance.member)
    assert options.status_code == 200, options.text
    assert options.json()["is_administrative"] is True
    assert options.json()["units"] == []
    assert options.json()["requestable_units"] == []


async def test_non_team_unit_never_becomes_a_pending_request(governance, monkeypatch):
    """仅所属的非科研节点直接拒绝，不产生待审批申请。"""
    unit_id = "66666666-6666-4666-8666-666666666666"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id, unit_type="LAB")
    before = await _pending_approval_count(governance)

    response = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            scope={"org_unit_ids": [unit_id]},
            scope_reason="想看这个节点",
        ),
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "bot_scope_invalid"
    assert response.json()["invalid"] == [unit_id]
    assert await _pending_approval_count(governance) == before


async def test_recreating_after_rejection_opens_a_new_request(governance, monkeypatch):
    """申请被驳回后用同一范围重新创建，必须产生新的待裁决申请。"""
    unit_id = "77777777-7777-4777-8777-777777777777"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)

    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [unit_id]}, scope_reason="第一次申请"),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    first = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]

    rejected = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": first["approval_id"], "approve": False, "note": "范围过大"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["approval"]["status"] == "REJECTED"

    again = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [unit_id]}, scope_reason="补充理由后重报"),
    )
    assert again.status_code == 201, again.text
    assert again.json()["instance_id"] == instance_id

    state = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()
    assert state["scope"]["pending"] is True
    assert state["approval"]["status"] == "PENDING"
    assert state["approval"]["approval_id"] != first["approval_id"]
    assert state["approval"]["reason"] == "补充理由后重报"


async def test_archived_instance_keeps_blocking_approval_without_crashing(governance, monkeypatch):
    """归档实例仍占用唯一作用域键：批准必须显式拒绝，不能撞唯一约束变成 500。"""
    unit_id = "88888888-8888-4888-8888-888888888888"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)

    effective = await governance.client.post(
        "/api/bots",
        headers=governance.superadmin,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
        ),
    )
    assert effective.status_code == 201, effective.text
    archived = await governance.client.post(
        f"/api/bots/{effective.json()['instance_id']}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "先下线",
            "owner_uid": effective.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text

    pending = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
            scope_reason="想看这个小组",
        ),
    )
    assert pending.status_code == 201, pending.text
    pending_id = pending.json()["instance_id"]
    approval_id = (
        await governance.client.get(f"/api/bots/{pending_id}/governance", headers=governance.member)
    ).json()["approval"]["approval_id"]

    blocked = await governance.client.post(
        f"/api/bots/{pending_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "bot_request_conflict"
    assert blocked.json()["conflict_archived"] is True


async def test_admin_archive_reason_survives_non_json_audit_rows(governance):
    """审计表里混有非 JSON ``details`` 行时，代归档原因仍能读出来。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "越权范围先下线",
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text

    async with governance.db() as db:
        member = await db.scalar(select(User).where(User.uid == "manifest-member"))
        db.add(
            OperationLog(
                user_id=int(member.id),
                operation="bot_instance_admin_archive",
                details="非 JSON 的历史文本",
            )
        )
        await db.commit()

    state = await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    assert state.status_code == 200, state.text
    assert state.json()["admin_archive"]["reason"] == "越权范围先下线"


async def test_recreating_with_a_pending_request_keeps_it_idempotent(governance, monkeypatch):
    """已有同范围待裁决申请时重复创建不新增申请，避免每次重试都堆一条待办。"""
    unit_id = "99999999-9999-4999-8999-999999999999"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)

    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [unit_id]}, scope_reason="第一次申请"),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    first = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]
    before = await _pending_approval_count(governance)

    again = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(scope={"org_unit_ids": [unit_id]}, scope_reason="重复提交"),
    )
    assert again.status_code == 201, again.text
    assert again.json()["instance_id"] == instance_id

    state = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()
    assert state["approval"]["approval_id"] == first["approval_id"]
    assert state["approval"]["reason"] == "第一次申请"
    assert await _pending_approval_count(governance) == before


async def test_admin_archive_reason_is_length_limited(governance):
    """代归档原因与范围申请理由同样限长，超长必须显式拒绝。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(bot_slug="plane-experiment-watch", scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text

    too_long = await governance.client.post(
        f"/api/bots/{created.json()['instance_id']}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "长" * 501,
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert too_long.status_code == 422, too_long.text
    assert too_long.json()["code"] == "bot_invalid_request"
    state = await governance.client.get(
        f"/api/bots/{created.json()['instance_id']}/governance", headers=governance.member
    )
    assert state.json()["archived_at"] is None
    assert state.json()["admin_archive"] is None


async def test_admin_archive_reason_survives_compact_json_audit_rows(governance):
    """审计行的 JSON 分隔符变化不影响读取：只按实例标识收窄，再逐条解析校验。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(bot_slug="plane-experiment-watch", scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "先下线",
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text

    async with governance.db() as db:
        member = await db.scalar(select(User).where(User.uid == "manifest-superadmin"))
        db.add(
            OperationLog(
                user_id=int(member.id),
                operation="bot_instance_admin_archive",
                details=json.dumps(
                    {
                        "instance_id": instance_id,
                        "owner_uid": created.json()["owner_uid"],
                        "actor_uid": "manifest-superadmin",
                        "reason": "紧凑分隔符写入",
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )
        )
        await db.commit()

    state = await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    assert state.status_code == 200, state.text
    assert state.json()["admin_archive"]["reason"] == "紧凑分隔符写入"


async def test_approved_all_workspace_scope_can_be_refreshed_by_owner(governance):
    """普通成员的「全员可见」获批准后，过期复核与显式刷新由 owner 完成，不要求平台权限。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"all_workspace": True},
            scope_reason="全员可见申请",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    approval_id = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]["approval_id"]
    approved = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["scope"]["pending"] is False
    assert approved.json()["scope"]["all_workspace"] is True

    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == instance_id))
        instance.status = "ACTIVE"
        instance.scope_refreshed_at = utc_now_naive() - timedelta(days=8)
        await db.commit()

    async with governance.db() as db:
        instance = await db.scalar(select(BotInstance).where(BotInstance.id == instance_id))
        owner = await db.scalar(select(User).where(User.uid == "manifest-member"))
        await bot_service.require_askable(db, user=owner, instance=instance)
        member_uids = sorted(instance.team_member_uids or [])
    assert member_uids == ["manifest-admin", "manifest-member", "manifest-superadmin"]

    refreshed = await governance.client.post(
        f"/api/bots/{instance_id}/scope/refresh", headers=governance.member
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["scope"]["stale"] is False


async def test_admin_archive_same_request_id_with_new_reason_conflicts(governance, monkeypatch):
    """代归档同 request_id 换原因必须显式冲突，不能静默重放并丢掉新原因。"""
    unit_id = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
            scope_reason="想看这个小组",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    request_id = f"admin-archive-{uuid.uuid4().hex[:16]}"
    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={"request_id": request_id, "reason": "第一次原因", "owner_uid": created.json()["owner_uid"]},
    )
    assert archived.status_code == 200, archived.text

    replay = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={"request_id": request_id, "reason": "换了原因", "owner_uid": created.json()["owner_uid"]},
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "bot_request_conflict"


async def test_owner_archive_after_reactivate_hides_stale_admin_archive(governance, monkeypatch):
    """管理员代归档后 owner 重新启用并自行移除，不能再显示更早的代归档原因。"""
    unit_id = "aaaaaaaa-2222-4222-8222-aaaaaaaaaaaa"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
            scope_reason="想看这个小组",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    owner_uid = created.json()["owner_uid"]
    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "管理员代归档",
            "owner_uid": owner_uid,
        },
    )
    assert archived.status_code == 200, archived.text

    reactivated = await governance.client.post(
        f"/api/bots/{instance_id}/reactivate",
        headers=governance.member,
        json={"request_id": f"reactivate-{uuid.uuid4().hex[:16]}"},
    )
    assert reactivated.status_code == 200, reactivated.text
    owner_archived = await governance.client.post(
        f"/api/bots/{instance_id}/archive",
        headers=governance.member,
        json={"request_id": f"owner-archive-{uuid.uuid4().hex[:16]}"},
    )
    assert owner_archived.status_code == 200, owner_archived.text

    state = await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    assert state.status_code == 200, state.text
    assert state.json()["archived_at"]
    assert state.json()["admin_archive"] is None


async def test_reusing_a_decided_request_id_for_scope_update_conflicts(governance, monkeypatch):
    """范围变更用过的 request_id 被已裁决后，再拿同一键创建同范围必须显式冲突。"""
    unit_id = "aaaaaaaa-3333-4333-8333-aaaaaaaaaaaa"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
            scope_reason="第一次申请",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    first_approval = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]["approval_id"]
    reuse_request_id = f"scope-update-{uuid.uuid4().hex[:16]}"

    updated = await governance.client.patch(
        f"/api/bots/{instance_id}",
        headers=governance.member,
        json={
            "request_id": reuse_request_id,
            "scope": {"org_unit_ids": [unit_id]},
            "scope_reason": "再次申请",
        },
    )
    assert updated.status_code == 200, updated.text
    second_approval = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]["approval_id"]
    assert second_approval != first_approval
    rejected = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": second_approval, "approve": False, "note": "范围过大"},
    )
    assert rejected.status_code == 200, rejected.text

    again = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            request_id=reuse_request_id,
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
            scope_reason="第三次申请",
        ),
    )
    assert again.status_code == 409, again.text
    assert again.json()["code"] == "bot_request_conflict"


async def test_archived_instance_cannot_refresh_scope(governance):
    """已归档实例不能再刷新范围，避免改快照或重新绑定。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(bot_slug="plane-experiment-watch", scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "先下线",
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text

    refreshed = await governance.client.post(
        f"/api/bots/{instance_id}/scope/refresh", headers=governance.member
    )
    assert refreshed.status_code == 409, refreshed.text
    assert refreshed.json()["code"] == "bot_instance_archived"


async def test_archiving_pending_instance_supersedes_its_approval(governance, monkeypatch):
    """归档待审批实例时同事务取代其申请：审批列表不再显示，也不能再被裁决。"""
    unit_id = "aaaaaaaa-4444-4444-8444-aaaaaaaaaaaa"
    _with_extra_unit(monkeypatch, "manifest-member", unit_id)
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [unit_id]},
            scope_reason="想看这个小组",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]
    approval_id = (
        await governance.client.get(f"/api/bots/{instance_id}/governance", headers=governance.member)
    ).json()["approval"]["approval_id"]
    listed = await governance.client.get(
        "/api/bots/scope-approvals", headers=governance.superadmin, params={"workspace_id": WORKSPACE}
    )
    assert instance_id in [item["instance_id"] for item in listed.json()["approvals"]]

    archived = await governance.client.post(
        f"/api/bots/{instance_id}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "待审批实例先下线",
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text

    after = await governance.client.get(
        "/api/bots/scope-approvals", headers=governance.superadmin, params={"workspace_id": WORKSPACE}
    )
    assert instance_id not in [item["instance_id"] for item in after.json()["approvals"]]
    state = await governance.client.get(
        f"/api/bots/{instance_id}/governance", headers=governance.member
    )
    assert state.json()["approval"]["status"] == "SUPERSEDED"

    decide = await governance.client.post(
        f"/api/bots/{instance_id}/scope-approval/decide",
        headers=governance.superadmin,
        json={"approval_id": approval_id, "approve": True},
    )
    assert decide.status_code == 409, decide.text
    assert decide.json()["code"] == "bot_scope_approval_decided"


async def test_admin_archive_response_carries_only_governance(governance):
    """代归档响应只回传治理事实，不把实例声明与通知配置带给平台管理员。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(bot_slug="plane-experiment-watch", scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    archived = await governance.client.post(
        f"/api/bots/{created.json()['instance_id']}/admin-archive",
        headers=governance.superadmin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "越权范围先下线",
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text
    body = archived.json()
    assert body["instance_id"] == created.json()["instance_id"]
    assert body["archived_at"]
    assert body["admin_archive"]["reason"] == "越权范围先下线"
    assert body["scope"]["org_unit_ids"] == [UNIT_MANAGED]
    for leaked in ("bot", "notification", "manifest", "display", "counts"):
        assert leaked not in body


async def test_admin_archive_does_not_reauthorize_after_commit(governance, monkeypatch):
    """代归档提交后不再二次鉴权：第二次 Plane 鉴权失败也不影响已提交的归档结果。"""
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(bot_slug="plane-experiment-watch", scope={"org_unit_ids": [UNIT_MANAGED]}),
    )
    assert created.status_code == 201, created.text
    original = plane_bot_client.fetch_bot_scopes
    calls = {"count": 0}

    async def flaky(db, *, user, workspace_id, org_unit_ids=None):
        calls["count"] += 1
        if calls["count"] > 1:
            raise BotError("plane_unavailable", "Plane 不可达")
        scopes = await original(db, user=user, workspace_id=workspace_id, org_unit_ids=org_unit_ids)
        if str(user.uid) == "manifest-admin":
            return {**scopes, "authority": {"is_main_pi": True, "is_research_admin": True}}
        return scopes

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", flaky)
    archived = await governance.client.post(
        f"/api/bots/{created.json()['instance_id']}/admin-archive",
        headers=governance.admin,
        json={
            "request_id": f"admin-archive-{uuid.uuid4().hex[:16]}",
            "reason": "提交后不再鉴权",
            "owner_uid": created.json()["owner_uid"],
        },
    )
    assert archived.status_code == 200, archived.text
    assert calls["count"] == 1
    assert archived.json()["admin_archive"]["reason"] == "提交后不再鉴权"


async def test_reusing_a_scope_update_request_id_conflicts(governance, monkeypatch):
    """范围变更复用已裁决/已取代的历史 request_id 时显式冲突，不留「待审批无申请」状态。"""
    first_unit = "aaaaaaaa-5555-4555-8555-aaaaaaaaaaaa"
    second_unit = "aaaaaaaa-6666-4666-8666-aaaaaaaaaaaa"
    _with_extra_unit(monkeypatch, "manifest-member", first_unit)
    _with_extra_unit(monkeypatch, "manifest-member", second_unit)
    first_request_id = f"scope-update-{uuid.uuid4().hex[:16]}"
    created = await governance.client.post(
        "/api/bots",
        headers=governance.member,
        json=_create_payload(
            request_id=first_request_id,
            bot_slug="plane-experiment-watch",
            scope={"org_unit_ids": [first_unit]},
            scope_reason="第一次申请",
        ),
    )
    assert created.status_code == 201, created.text
    instance_id = created.json()["instance_id"]

    moved = await governance.client.patch(
        f"/api/bots/{instance_id}",
        headers=governance.member,
        json={
            "request_id": f"scope-move-{uuid.uuid4().hex[:16]}",
            "scope": {"org_unit_ids": [second_unit]},
            "scope_reason": "换一个小组",
        },
    )
    assert moved.status_code == 200, moved.text

    reused = await governance.client.patch(
        f"/api/bots/{instance_id}",
        headers=governance.member,
        json={
            "request_id": first_request_id,
            "scope": {"org_unit_ids": [second_unit]},
            "scope_reason": "复用旧请求号",
        },
    )
    assert reused.status_code == 409, reused.text
    assert reused.json()["code"] == "bot_request_conflict"
