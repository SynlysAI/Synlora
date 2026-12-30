"""常驻 Bot 可见范围治理的纯逻辑：范围解析、判定、快照与审批序列化。"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from yuxi.services import bot_scope_service, plane_bot_client
from yuxi.services.bot_errors import BotError
from yuxi.storage.postgres.models_business import BotInstance, BotScopeApprovalRequest
from yuxi.utils.datetime_utils import utc_now_naive

pytestmark = pytest.mark.unit

UNIT_A = "11111111-1111-4111-8111-111111111111"
UNIT_B = "22222222-2222-4222-8222-222222222222"
UNIT_ROOT = "33333333-3333-4333-8333-333333333333"


def _instance(**changes) -> BotInstance:
    values = {
        "id": "44444444-4444-4444-8444-444444444444",
        "bot_slug": "plane-topic-patrol",
        "manifest_revision": "a" * 64,
        "manifest_snapshot": {},
        "visibility": "team",
        "scope_key": "team:key",
        "owner_uid": "u1",
        "team_department_ids": [],
        "team_user_uids": [],
        "team_org_unit_ids": [],
        "team_all_workspace": False,
        "team_member_uids": [],
        "scope_revision": 0,
        "scope_refreshed_at": None,
        "scope_pending": False,
        "plane_workspace_id": "55555555-5555-4555-8555-555555555555",
        "plane_workspace_key": "55555555-5555-4555-8555-555555555555",
        "plane_workspace_slug": "lab",
        "plane_ask_scope": "members",
        "plane_ask_user_ids": [],
        "status": "ACTIVE",
        "invalid_reason": "",
        "binding_error": "",
        "archived_at": None,
        "approval_mode": None,
        "memory_enabled": False,
        "look_around_enabled": False,
        "memory_upkeep_enabled": False,
        "concurrency_limit": 2,
        "daily_unattended_limit": 20,
        "display_name": "巡检",
        "display_avatar": {"kind": "builtin", "key": "general-bot"},
        "revision": 1,
        "creation_request_id": "req-1",
        "creation_intent_hash": "hash",
        "last_activity_at": None,
        "created_at": utc_now_naive(),
        "updated_at": utc_now_naive(),
    }
    values.update(changes)
    return BotInstance(**values)


def _user(uid: str = "u1", role: str = "user") -> SimpleNamespace:
    return SimpleNamespace(uid=uid, id=1, role=role)


def _unit(unit_id: str, *, unit_type: str = "TEAM", members: list[str] | None = None) -> dict:
    return {
        "org_unit_id": unit_id,
        "name": f"小组 {unit_id[:4]}",
        "unit_type": unit_type,
        "business_category": "BASIC_RESEARCH",
        "depth": 2,
        "member_plane_user_ids": list(members or []),
    }


def _membership(unit_id: str, *, unit_type: str = "TEAM", org_role: str = "REVIEWER") -> dict:
    """仅所属小组的判定字段：Plane 不返回成员名单。"""
    return {
        "org_unit_id": unit_id,
        "name": f"小组 {unit_id[:4]}",
        "unit_type": unit_type,
        "business_category": "BASIC_RESEARCH",
        "depth": 2,
        "org_role": org_role,
        "is_primary": False,
    }


class _FakeLinks:
    """替换账号关联仓储：按 Plane 用户标识返回固定的 Synlora uid。"""

    def __init__(self, db):
        self.db = db

    async def map_plane_users_to_synlora_uids(
        self, plane_user_ids: list[str], *, plane_workspace_id: str
    ) -> dict[str, list[str]]:
        return {str(item): [f"synlora-{item}"] for item in plane_user_ids}

    async def list_synlora_uids_for_workspace(self, plane_workspace_id: str) -> list[str]:
        return ["synlora-ws-1", "synlora-ws-2"]


@pytest.fixture
def links(monkeypatch):
    monkeypatch.setattr(bot_scope_service, "PlaneAccountLinkRepository", _FakeLinks)


def _patch_scopes(
    monkeypatch,
    calls: list[list[str]],
    *,
    manageable=(),
    memberships=(),
    requested=(),
    authority=None,
    research_member: bool = True,
):
    """按调用是否带 ``org_unit_ids`` 返回探测视图或按请求读取的视图。"""

    async def _fake(db, *, user, workspace_id, org_unit_ids=None):
        calls.append([str(item) for item in (org_unit_ids or [])])
        if org_unit_ids:
            return {
                "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
                "is_research_member": research_member,
                "authority": dict(authority or {}),
                "manageable_units": [],
                "memberships": [],
                "requested_units": [item for item in requested if item["org_unit_id"] in set(org_unit_ids)],
            }
        return {
            "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
            "is_research_member": research_member,
            "authority": dict(authority or {}),
            "manageable_units": list(manageable),
            "memberships": list(memberships),
            "requested_units": [],
        }

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", _fake)


def test_parse_scope_rejects_legacy_roster_and_incomplete_requests():
    """部门与成员名单范围已停用；小组与全员必须二选一。"""
    with pytest.raises(BotError) as legacy:
        bot_scope_service.parse_scope(
            {"team": {"department_ids": [1], "user_uids": []}}, visibility="team"
        )
    assert legacy.value.code == "bot_scope_invalid"
    with pytest.raises(BotError) as missing:
        bot_scope_service.parse_scope({}, visibility="team")
    assert missing.value.code == "bot_scope_invalid"
    with pytest.raises(BotError) as both:
        bot_scope_service.parse_scope(
            {"scope": {"org_unit_ids": [UNIT_A], "all_workspace": True}}, visibility="team"
        )
    assert both.value.code == "bot_scope_invalid"
    with pytest.raises(BotError) as empty:
        bot_scope_service.parse_scope({"scope": {"org_unit_ids": []}}, visibility="team")
    assert empty.value.code == "bot_scope_invalid"
    with pytest.raises(BotError) as too_many:
        bot_scope_service.parse_scope(
            {"scope": {"org_unit_ids": [f"unit-{index}" for index in range(51)]}}, visibility="team"
        )
    assert too_many.value.code == "bot_scope_invalid"


def test_parse_scope_normalizes_and_ignores_non_team_visibility():
    assert bot_scope_service.parse_scope(
        {"scope": {"org_unit_ids": [UNIT_A, UNIT_A, f" {UNIT_B} "]}}, visibility="team"
    ) == {"org_unit_ids": [UNIT_A, UNIT_B], "all_workspace": False}
    assert bot_scope_service.parse_scope({"team": {"department_ids": [1]}}, visibility="personal") == {
        "org_unit_ids": [],
        "all_workspace": False,
    }
    with pytest.raises(BotError) as stray:
        bot_scope_service.parse_scope({"scope": {"all_workspace": True}}, visibility="personal")
    assert stray.value.code == "bot_scope_invalid"


def test_has_platform_authority_only_accepts_superadmin_and_plane_authority():
    assert bot_scope_service.has_platform_authority(_user(role="superadmin"), None) is True
    assert bot_scope_service.has_platform_authority(_user(), {"authority": {"is_main_pi": True}}) is True
    assert bot_scope_service.has_platform_authority(_user(), {"authority": {"is_research_admin": True}}) is True
    assert bot_scope_service.has_platform_authority(_user(), {"authority": {}}) is False
    assert bot_scope_service.has_platform_authority(_user(), None) is False


def test_is_administrative_account_follows_plane_research_membership():
    """行政人员只看 Plane 的真实组织成员关系；缺字段按行政人员处理。"""
    assert bot_scope_service.is_administrative_account({"is_research_member": True}) is False
    assert bot_scope_service.is_administrative_account({"is_research_member": False}) is True
    # 没有组织关系的主 PI 仍然是行政人员，但平台权限独立判定。
    assert (
        bot_scope_service.is_administrative_account(
            {"is_research_member": False, "authority": {"is_main_pi": True}}
        )
        is True
    )
    assert bot_scope_service.is_administrative_account({}) is True
    assert bot_scope_service.is_administrative_account(None) is True


def test_scope_is_stale_only_tracks_group_snapshots():
    now = utc_now_naive()
    assert bot_scope_service.scope_is_stale(_instance()) is False
    assert bot_scope_service.scope_is_stale(_instance(team_org_unit_ids=[UNIT_A])) is True
    assert (
        bot_scope_service.scope_is_stale(
            _instance(team_org_unit_ids=[UNIT_A], scope_refreshed_at=now - timedelta(days=1)), now=now
        )
        is False
    )
    assert (
        bot_scope_service.scope_is_stale(
            _instance(team_org_unit_ids=[UNIT_A], scope_refreshed_at=now - timedelta(days=8)), now=now
        )
        is True
    )


def test_apply_pending_and_reset_scope_write_the_expected_columns():
    instance = _instance()
    bot_scope_service.apply_scope(
        instance, resolution={"org_unit_ids": [UNIT_A], "all_workspace": False, "member_uids": ["u2"]}
    )
    assert instance.team_org_unit_ids == [UNIT_A]
    assert instance.team_member_uids == ["u2"]
    assert instance.scope_pending is False
    assert instance.scope_revision == 1
    assert instance.scope_refreshed_at is not None

    bot_scope_service.mark_scope_pending(instance)
    assert instance.team_org_unit_ids == []
    assert instance.team_member_uids == []
    assert instance.scope_pending is True

    bot_scope_service.reset_scope(instance)
    assert instance.scope_pending is False
    assert instance.team_all_workspace is False


async def test_resolve_scope_requires_a_plane_workspace():
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None, user=_user(), workspace_id="", scope={"org_unit_ids": [UNIT_A], "all_workspace": False}
        )
    assert excinfo.value.code == "plane_workspace_required"


async def test_resolve_scope_snapshots_members_of_manageable_units(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, manageable=[_unit(UNIT_A, members=["p1", "p2"])])
    resolution = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_A], "all_workspace": False}
    )
    assert resolution == {
        "pending": False,
        "org_unit_ids": [UNIT_A],
        "all_workspace": False,
        "member_uids": ["synlora-p1", "synlora-p2"],
    }
    # 普通成员不按请求读取成员，只用探测视图判定权限。
    assert calls == [[]]


async def test_resolve_scope_marks_pending_for_units_the_caller_only_belongs_to(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(
        monkeypatch,
        calls,
        manageable=[_unit(UNIT_A, members=["p1"])],
        memberships=[_membership(UNIT_B)],
    )
    resolution = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_A, UNIT_B], "all_workspace": False}
    )
    assert resolution == {
        "pending": True,
        "org_unit_ids": [UNIT_A, UNIT_B],
        "all_workspace": False,
        "member_uids": [],
    }


async def test_resolve_scope_rejects_group_scope_for_administrative_account(monkeypatch, links):
    """行政人员没有任何科研小组：请求小组范围必须直接拒绝，不能落成待审批申请。"""
    calls: list[list[str]] = []
    _patch_scopes(
        monkeypatch,
        calls,
        manageable=[_unit(UNIT_A, members=["p1"])],
        research_member=False,
    )
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_A], "all_workspace": False}
        )
    assert excinfo.value.code == "bot_scope_invalid"
    assert excinfo.value.details["administrative"] is True
    assert calls == [[]]


async def test_resolve_scope_keeps_all_workspace_pending_for_administrative_account(monkeypatch, links):
    """行政人员只能申请全员可见，且必须走审批。"""
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, research_member=False)
    resolution = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [], "all_workspace": True}
    )
    assert resolution == {"pending": True, "org_unit_ids": [], "all_workspace": True, "member_uids": []}


async def test_resolve_scope_keeps_platform_authority_for_administrative_account(monkeypatch, links):
    """没有组织关系的主 PI 与管理员不受行政人员限制：平台权限优先于身份判定。"""
    calls: list[list[str]] = []
    _patch_scopes(
        monkeypatch,
        calls,
        authority={"is_main_pi": True},
        research_member=False,
        requested=[_unit(UNIT_B, members=["p9"])],
    )
    resolution = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_B], "all_workspace": False}
    )
    assert resolution["pending"] is False
    assert resolution["member_uids"] == ["synlora-p9"]
    assert calls == [[], [UNIT_B]]


async def test_resolve_scope_rejects_non_team_units_the_caller_only_belongs_to(monkeypatch, links):
    """仅所属的非科研节点在申请阶段就拒绝，不留到批准时才发现。"""
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, memberships=[_membership(UNIT_ROOT, unit_type="ROOT")])
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None,
            user=_user(),
            workspace_id="ws",
            scope={"org_unit_ids": [UNIT_ROOT], "all_workspace": False},
        )
    assert excinfo.value.code == "bot_scope_invalid"
    assert excinfo.value.details["invalid"] == [UNIT_ROOT]


async def test_resolve_scope_rejects_units_the_caller_neither_manages_nor_belongs_to(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, manageable=[], memberships=[])
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_A], "all_workspace": False}
        )
    assert excinfo.value.code == "bot_scope_invalid"
    assert excinfo.value.details["unknown"] == [UNIT_A]


async def test_resolve_scope_reads_requested_units_for_platform_authority(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(
        monkeypatch,
        calls,
        authority={"is_main_pi": True},
        requested=[_unit(UNIT_B, members=["p9"])],
    )
    resolution = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_B], "all_workspace": False}
    )
    assert resolution["pending"] is False
    assert resolution["member_uids"] == ["synlora-p9"]
    assert calls == [[], [UNIT_B]]


async def test_resolve_scope_rejects_units_missing_for_platform_authority(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, authority={"is_main_pi": True}, requested=[])
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_A], "all_workspace": False}
        )
    assert excinfo.value.code == "bot_scope_invalid"
    assert excinfo.value.details["missing"] == [UNIT_A]


async def test_resolve_scope_rejects_non_team_units(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, manageable=[_unit(UNIT_ROOT, unit_type="ROOT", members=["p1"])])
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None,
            user=_user(),
            workspace_id="ws",
            scope={"org_unit_ids": [UNIT_ROOT], "all_workspace": False},
        )
    assert excinfo.value.code == "bot_scope_invalid"
    assert excinfo.value.details["invalid"] == [UNIT_ROOT]


async def test_resolve_scope_gates_all_workspace_on_platform_authority(monkeypatch, links):
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, authority={"is_main_pi": False})
    member = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [], "all_workspace": True}
    )
    assert member == {"pending": True, "org_unit_ids": [], "all_workspace": True, "member_uids": []}

    _patch_scopes(monkeypatch, calls, authority={"is_main_pi": True})
    principal = await bot_scope_service.resolve_scope(
        None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [], "all_workspace": True}
    )
    assert principal == {
        "pending": False,
        "org_unit_ids": [],
        "all_workspace": True,
        "member_uids": ["synlora-ws-1", "synlora-ws-2"],
    }


async def test_resolve_scope_fails_closed_on_ambiguous_account_links(monkeypatch):
    class _AmbiguousLinks:
        def __init__(self, db):
            self.db = db

        async def map_plane_users_to_synlora_uids(self, plane_user_ids, *, plane_workspace_id):
            return {str(item): ["a", "b"] for item in plane_user_ids}

    monkeypatch.setattr(bot_scope_service, "PlaneAccountLinkRepository", _AmbiguousLinks)
    calls: list[list[str]] = []
    _patch_scopes(monkeypatch, calls, manageable=[_unit(UNIT_A, members=["p1"])])
    with pytest.raises(BotError) as excinfo:
        await bot_scope_service.resolve_scope(
            None, user=_user(), workspace_id="ws", scope={"org_unit_ids": [UNIT_A], "all_workspace": False}
        )
    assert excinfo.value.code == "bot_scope_unverified"
    assert excinfo.value.details["plane_user_ids"] == ["p1"]


async def test_require_platform_authority_fails_closed(monkeypatch):
    async def _unavailable(db, *, user, workspace_id, org_unit_ids=None):
        raise BotError("plane_unavailable", "Plane 服务不可达")

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", _unavailable)
    with pytest.raises(BotError) as unverified:
        await bot_scope_service.require_platform_authority(None, user=_user(), workspace_id="ws")
    assert unverified.value.code == "bot_scope_unverified"

    async def _denied(db, *, user, workspace_id, org_unit_ids=None):
        raise BotError("plane_authorize_denied", "没有绑定", details={"reason": "not_member"})

    monkeypatch.setattr(plane_bot_client, "fetch_bot_scopes", _denied)
    with pytest.raises(BotError) as forbidden:
        await bot_scope_service.require_platform_authority(None, user=_user(), workspace_id="ws")
    assert forbidden.value.code == "bot_forbidden"

    with pytest.raises(BotError) as unbound:
        await bot_scope_service.require_platform_authority(None, user=_user(), workspace_id="")
    assert unbound.value.code == "bot_forbidden"
    assert await bot_scope_service.require_platform_authority(
        None, user=_user(role="superadmin"), workspace_id=""
    ) == {}


def test_serialize_approval_exposes_only_decision_fields():
    approval = BotScopeApprovalRequest(
        id="a1",
        request_id="req-approval",
        instance_id="44444444-4444-4444-8444-444444444444",
        requester_uid="u1",
        requested_org_unit_ids=[UNIT_A],
        requested_all_workspace=False,
        reason="跨组协作",
        status="PENDING",
        reviewer_uid=None,
        decision_note="",
        decided_at=None,
        created_at=utc_now_naive(),
        updated_at=utc_now_naive(),
    )
    payload = bot_scope_service.serialize_approval(approval)
    assert payload["request_id"] == "req-approval"
    assert payload["requested_org_unit_ids"] == [UNIT_A]
    assert payload["status"] == "PENDING"
    assert payload["decided_at"] is None
    assert "member_uids" not in payload


def test_validated_bot_scopes_body_requires_v2_and_research_membership():
    """范围响应必须是 v2 且带行政人员判定字段，缺一即按响应不完整显式失败。"""
    valid = {
        "schema_version": plane_bot_client.BOT_SCOPES_SCHEMA_VERSION,
        "authority": {},
        "is_research_member": False,
    }
    body = plane_bot_client.validated_bot_scopes_body(httpx.Response(200, json=valid))
    assert body["is_research_member"] is False

    for broken in (
        {**valid, "schema_version": "research-bot-scopes.v1"},
        {**valid, "authority": None},
        {key: value for key, value in valid.items() if key != "is_research_member"},
        {**valid, "is_research_member": "false"},
    ):
        with pytest.raises(BotError) as excinfo:
            plane_bot_client.validated_bot_scopes_body(httpx.Response(200, json=broken))
        assert excinfo.value.code == "plane_unavailable"


def test_bot_scopes_error_reads_missing_units_from_details():
    """Plane 统一错误体后，缺失小组从 ``details`` 里读。"""
    error = plane_bot_client.bot_scopes_error(
        httpx.Response(
            404,
            json={
                "error_code": "org_unit_not_found",
                "message": "小组不存在或不在当前工作区。",
                "details": {"missing": [UNIT_A]},
            },
        )
    )
    assert error.code == "bot_scope_invalid"
    assert error.details["missing"] == [UNIT_A]
    assert error.status_code == 422


def test_bot_scopes_error_maps_workspace_module_and_unit_denial():
    """工作区级 404 不能报成实例不存在；模块未启用与小组越权按各自语义收敛。"""
    workspace = plane_bot_client.bot_scopes_error(
        httpx.Response(
            404,
            json={"error_code": "research_workspace_not_found", "message": "Workspace not found."},
        )
    )
    assert workspace.code == "bot_forbidden"
    assert workspace.status_code == 403

    module = plane_bot_client.bot_scopes_error(
        httpx.Response(
            404,
            json={"error_code": "research_module_disabled", "message": "Research module is not enabled."},
        )
    )
    assert module.code == "plane_unavailable"
    assert module.status_code == 503

    denied = plane_bot_client.bot_scopes_error(
        httpx.Response(
            403,
            json={
                "error_code": "research_permission_denied",
                "message": "无权读取该小组的成员。",
                "details": {"denied": [UNIT_A]},
            },
        )
    )
    assert denied.code == "bot_forbidden"
    assert denied.details["denied"] == [UNIT_A]
