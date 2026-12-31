"""Synlora 原生 Bot 路由的授权边界与记忆总开关。"""

from __future__ import annotations

import importlib
import uuid
from types import SimpleNamespace

import pytest
from yuxi.services import bot_memory_service, bot_service
from yuxi.services.bot_errors import BotError

pytestmark = pytest.mark.unit


def _router():
    return importlib.import_module("server.routers.bot_router")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"bot_slug": "bot", "visibility": "workspace"},
        {"bot_slug": "bot", "plane_workspace": {"workspace_id": str(uuid.uuid4())}},
        {"bot_slug": "bot", "ask_scope": "users"},
        {"bot_slug": "bot", "ask_user_ids": [str(uuid.uuid4())]},
    ],
)
async def test_native_create_rejects_delegated_workspace_fields(payload):
    """原生创建接口不能写入 Plane 托管的工作区绑定与提问范围。"""
    router = _router()
    with pytest.raises(BotError) as failure:
        await router.create_bot(
            payload=payload,
            user=SimpleNamespace(uid="user-1", role="user"),
            db=object(),
        )
    assert failure.value.code == "bot_forbidden"


@pytest.mark.asyncio
async def test_native_create_inherits_plane_workspace(monkeypatch):
    """原生创建个人实例时自动继承已绑定的工作区。"""
    router = _router()
    captured: dict[str, object] = {}

    async def fake_create_instance(db, *, user, payload, **kwargs):
        del db, user, payload
        captured.update(kwargs)
        return SimpleNamespace(instance_id="instance-1")

    async def fake_counts(db, instance, *, user):
        del db, user
        return {"instance_id": instance.instance_id}

    monkeypatch.setattr(router.bot_service, "create_instance", fake_create_instance)
    monkeypatch.setattr(router, "_instance_with_counts", fake_counts)
    await router.create_bot(
        payload={"bot_slug": "bot", "visibility": "personal"},
        user=SimpleNamespace(uid="user-1", role="user"),
        db=object(),
    )
    assert captured["inherit_plane_workspace"] is True


@pytest.mark.asyncio
async def test_native_attach_workspace_calls_service(monkeypatch):
    """存量接入按实例 ID 读取并透传工作区选择。"""
    router = _router()
    instance = SimpleNamespace(instance_id="instance-1")

    async def fake_get_instance(db, *, user, instance_id, for_manage=False):
        del db, user, instance_id
        assert for_manage is True
        return instance

    async def fake_attach(db, *, instance, user, workspace_id):
        del db, instance, user
        assert workspace_id == "workspace-1"
        return {"instance_id": "instance-1"}

    async def fake_counts(db, instance, *, user):
        del db, user
        return instance

    monkeypatch.setattr(router.bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(router.bot_service, "attach_plane_workspace", fake_attach)
    monkeypatch.setattr(router, "_instance_with_counts", fake_counts)
    result = await router.attach_workspace(
        instance_id="instance-1",
        payload={"workspace_id": "workspace-1"},
        user=SimpleNamespace(uid="user-1", role="user"),
        db=object(),
    )
    assert result == {"instance_id": "instance-1"}


@pytest.mark.asyncio
async def test_native_list_reports_plane_account_linked(monkeypatch):
    """列表响应带上账号是否绑定 Plane，供前端显示未接入提示。"""
    router = _router()

    async def fake_list_visible(db, *, user, plane_workspace_id=None, archived="exclude", limit=50, cursor=None):
        del db, user, plane_workspace_id, archived, limit, cursor
        return [], None

    class _Repo:
        def __init__(self, db):
            del db

        async def list_for_synlora_user(self, user_id):
            del self, user_id
            return [SimpleNamespace(plane_workspace_id="workspace-1")]

    monkeypatch.setattr(router.bot_service, "list_visible_instances", fake_list_visible)
    monkeypatch.setattr(
        "yuxi.repositories.plane_account_link_repository.PlaneAccountLinkRepository",
        _Repo,
    )
    result = await router.list_bots(user=SimpleNamespace(id=1), db=object())
    assert result["plane_account_linked"] is True


@pytest.mark.asyncio
async def test_native_patch_rejects_workspace_visibility_change(monkeypatch):
    """已有工作区实例不能经原生接口被改回个人或团队。"""
    router = _router()
    instance = SimpleNamespace(visibility="workspace")

    async def fake_get_instance(*_args, **_kwargs):
        return instance

    monkeypatch.setattr(router.bot_service, "get_instance", fake_get_instance)
    with pytest.raises(BotError) as failure:
        await router.patch_bot(
            instance_id="instance-1",
            payload={"visibility": "team"},
            user=SimpleNamespace(uid="user-1", role="user"),
            db=object(),
        )
    assert failure.value.code == "bot_forbidden"


@pytest.mark.asyncio
async def test_native_draft_routes_reject_delegated_binding_fields():
    """原生草稿生成与确认都不能写工作区绑定或谁能问。"""
    router = _router()
    for call in (
        lambda: router.create_draft(
            payload={"name": "draft", "purpose": "p", "visibility": "workspace"},
            user=SimpleNamespace(uid="user-1", role="user"),
            db=object(),
        ),
        lambda: router.apply_draft(
            draft_id="draft-1",
            payload={"plane_workspace": {"workspace_id": str(uuid.uuid4()), "workspace_slug": "lab"}},
            user=SimpleNamespace(uid="user-1", role="user"),
            db=object(),
        ),
    ):
        with pytest.raises(BotError) as failure:
            await call()
        assert failure.value.code == "bot_forbidden"


def test_plane_workspace_ask_users_must_be_uuids():
    """ask_user_ids 必须是 UUID 列表，非法值在写入前拒绝。"""
    user_id = str(uuid.uuid4())
    normalized = bot_service._validate_plane_workspace(
        {
            "workspace_id": str(uuid.uuid4()),
            "workspace_slug": "lab",
            "ask_scope": "users",
            "ask_user_ids": [user_id],
        },
        visibility="workspace",
    )
    assert normalized["ask_user_ids"] == [user_id]

    with pytest.raises(BotError) as failure:
        bot_service._validate_plane_workspace(
            {
                "workspace_id": str(uuid.uuid4()),
                "workspace_slug": "lab",
                "ask_scope": "users",
                "ask_user_ids": ["not-a-uuid"],
            },
            visibility="workspace",
        )
    assert failure.value.code == "bot_invalid_request"


@pytest.mark.asyncio
async def test_memory_write_and_restore_respect_feature_gate(monkeypatch):
    """Bot 总开关关闭后，记忆写入与撤销也统一返回 bot_disabled。"""
    monkeypatch.setattr(bot_memory_service, "bots_enabled", lambda: False)
    instance = SimpleNamespace(id="instance-1", owner_uid="user-1")
    user = SimpleNamespace(uid="user-1", role="user")
    with pytest.raises(BotError) as write_failure:
        await bot_memory_service.write_memory(
            db=None,
            instance=instance,
            user=user,
            content="记忆",
            request_id="memory-write-1",
        )
    assert write_failure.value.code == "bot_disabled"
    with pytest.raises(BotError) as restore_failure:
        await bot_memory_service.restore_memory(
            db=None,
            instance=instance,
            user=user,
            revision=1,
            request_id="memory-restore-1",
        )
    assert restore_failure.value.code == "bot_disabled"
    with pytest.raises(BotError) as review_failure:
        await bot_memory_service.acknowledge_memory_review(
            db=None,
            instance=instance,
            user=user,
            revision=1,
            request_id="memory-review-1",
        )
    assert review_failure.value.code == "bot_disabled"


def test_plane_workspace_admin_claim_grants_management_only_for_same_workspace():
    """委托令牌里的工作区管理员声明只管理同一工作区的实例。"""
    workspace_id = str(uuid.uuid4())
    other_workspace = str(uuid.uuid4())
    admin = SimpleNamespace(uid="plane-admin", role="user", plane_admin_workspace_id=workspace_id)
    instance = SimpleNamespace(
        id="instance-1",
        owner_uid="owner",
        plane_workspace_id=workspace_id,
        visibility="workspace",
        status="ACTIVE",
    )
    assert bot_service.can_manage_instance(instance, admin) is True
    assert bot_memory_service.can_read_memory(instance, admin) is True
    instance.visibility = "personal"
    assert bot_service.can_manage_instance(instance, admin) is False
    assert bot_memory_service.can_read_memory(instance, admin) is False
    platform_admin = SimpleNamespace(uid="platform-admin", role="admin", plane_admin_workspace_id="")
    instance.plane_workspace_id = workspace_id
    assert bot_service.can_manage_instance(instance, platform_admin) is False
    assert bot_memory_service.can_read_memory(instance, platform_admin) is False
    instance.visibility = "workspace"
    admin.plane_admin_workspace_id = other_workspace
    assert bot_service.can_manage_instance(instance, admin) is False
    assert bot_memory_service.can_read_memory(instance, admin) is False


@pytest.mark.asyncio
async def test_native_observability_requires_platform_admin():
    """普通用户不能读取全局 Bot 指标，避免跨实例用量与告警泄露。"""
    router = _router()
    with pytest.raises(BotError) as failure:
        await router.get_observability(
            window_hours=24,
            pending_threshold_seconds=None,
            user=SimpleNamespace(role="user"),
            db=object(),
        )
    assert failure.value.code == "bot_forbidden"


@pytest.mark.asyncio
async def test_compat_observability_requires_bots_enabled(monkeypatch):
    """服务端观测端点也受总开关约束，关闭后不返回全局指标。"""
    router = importlib.import_module("server.routers.bot_compat_router")
    monkeypatch.setattr(bot_service, "bots_enabled", lambda: False)

    with pytest.raises(BotError) as failure:
        await router.get_service_observability(
            request=SimpleNamespace(headers={}),
            window_hours=24,
            pending_threshold_seconds=None,
            db=object(),
        )

    assert failure.value.code == "bot_disabled"


def test_compat_user_attaches_plane_workspace_admin_claim(monkeypatch):
    """只有委托令牌中与当前用户匹配的管理员声明才会附加到请求用户。"""
    router = importlib.import_module("server.routers.bot_compat_router")
    user = SimpleNamespace(id=7, uid="plane:p1", role="user")
    monkeypatch.setattr(
        router.AuthUtils,
        "decode_token",
        lambda _token: {
            "sub": "7",
            "plane_delegated": True,
            "plane_workspace_admin": True,
            "plane_workspace_id": "ws-1",
        },
    )
    router._apply_plane_admin_claim(user, "Bearer token")
    assert user.plane_admin_workspace_id == "ws-1"

    unsigned = SimpleNamespace(id=7, uid="plane:p1", role="user")
    monkeypatch.setattr(
        router.AuthUtils,
        "decode_token",
        lambda _token: {"sub": "8", "plane_delegated": True, "plane_workspace_admin": True},
    )
    router._apply_plane_admin_claim(unsigned, "Bearer token")
    assert not hasattr(unsigned, "plane_admin_workspace_id")


@pytest.mark.asyncio
async def test_compat_chat_reads_only_the_current_users_private_turns(monkeypatch):
    """Plane 兼容面沿用当前用户过滤，不新增跨用户会话投影。"""
    router = importlib.import_module("server.routers.bot_compat_router")
    user = SimpleNamespace(uid="plane:member-1")
    captured = {}

    async def list_chat(db, *, user, instance_id, limit):
        captured.update({"db": db, "user": user, "instance_id": instance_id, "limit": limit})
        return [{"item_id": "item-1"}]

    monkeypatch.setattr(bot_service, "require_enabled", lambda: None)
    monkeypatch.setattr(bot_service, "list_chat", list_chat)
    db = object()

    response = await router.list_chat("bot-1", limit=20, user=user, db=db)

    assert response == {"items": [{"item_id": "item-1"}]}
    assert captured == {"db": db, "user": user, "instance_id": "bot-1", "limit": 20}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"bot_slug": "bot", "visibility": "personal", "team": {"user_uids": ["user-2"]}},
        {"bot_slug": "bot", "visibility": "personal", "team": {"department_ids": [1]}},
    ],
)
async def test_compat_create_rejects_legacy_team_roster(payload, monkeypatch):
    """兼容创建面不接受已停用的部门与成员名单范围，非团队可见性也不能静默丢弃。"""
    router = importlib.import_module("server.routers.bot_compat_router")
    calls: list[str] = []

    async def fake_create_instance(*_args, **_kwargs):
        calls.append("create_instance")
        return SimpleNamespace()

    async def fake_serialize(db, instance, *, user):
        del db, instance, user
        return {"instance_id": "instance-1"}

    monkeypatch.setattr(router.bot_service, "create_instance", fake_create_instance)
    monkeypatch.setattr(router, "_serialize_instance", fake_serialize)
    with pytest.raises(BotError) as failure:
        await router.create_bot(
            payload=payload,
            authorization=None,
            user=SimpleNamespace(uid="user-1", role="user"),
            db=object(),
        )
    assert failure.value.code == "bot_scope_invalid"
    assert calls == []


@pytest.mark.asyncio
async def test_compat_patch_rejects_legacy_team_roster(monkeypatch):
    """兼容更新面同样拒绝旧名单，避免调用方误以为范围已经生效。"""
    router = importlib.import_module("server.routers.bot_compat_router")
    instance = SimpleNamespace(visibility="personal")
    calls: list[str] = []

    async def fake_get_instance(*_args, **_kwargs):
        return instance

    async def fake_update_instance(*_args, **_kwargs):
        calls.append("update_instance")
        return instance

    async def fake_serialize(db, instance, *, user):
        del db, instance, user
        return {"instance_id": "instance-1"}

    monkeypatch.setattr(router.bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(router.bot_service, "update_instance", fake_update_instance)
    monkeypatch.setattr(router, "_serialize_instance", fake_serialize)
    with pytest.raises(BotError) as failure:
        await router.patch_bot(
            instance_id="instance-1",
            payload={"team": {"user_uids": ["user-2"]}},
            user=SimpleNamespace(uid="user-1", role="user"),
            db=object(),
        )
    assert failure.value.code == "bot_scope_invalid"
    assert calls == []


@pytest.mark.asyncio
async def test_compat_patch_keeps_empty_legacy_team_roster(monkeypatch):
    """空的旧名单不携带范围，仍按「不改范围」交给服务层。"""
    router = importlib.import_module("server.routers.bot_compat_router")
    instance = SimpleNamespace(visibility="team")
    captured: dict[str, object] = {}

    async def fake_get_instance(*_args, **_kwargs):
        return instance

    async def fake_update_instance(db, *, user, instance, payload):
        del db, user
        captured["payload"] = payload
        return instance

    async def fake_serialize(db, instance, *, user):
        del db, instance, user
        return {"instance_id": "instance-1"}

    monkeypatch.setattr(router.bot_service, "get_instance", fake_get_instance)
    monkeypatch.setattr(router.bot_service, "update_instance", fake_update_instance)
    monkeypatch.setattr(router, "_serialize_instance", fake_serialize)
    result = await router.patch_bot(
        instance_id="instance-1",
        payload={"team": {"department_ids": [], "user_uids": []}},
        user=SimpleNamespace(uid="user-1", role="user"),
        db=object(),
    )
    assert result == {"instance_id": "instance-1"}
    assert captured["payload"] == {"team": {"department_ids": [], "user_uids": []}}


@pytest.mark.asyncio
async def test_collaboration_run_access_allows_requester_or_instance_owner(monkeypatch):
    """运行契约与恢复只允许运行发起者或实例启用者读取。"""
    router = _router()
    item = SimpleNamespace(instance_id="instance-1")
    run = SimpleNamespace(uid="runner")
    user = SimpleNamespace(uid="viewer")

    async def fake_get_item_for_run(*_args, **_kwargs):
        return item, run

    class Repo:
        def __init__(self, _db):
            pass

        async def get_instance(self, instance_id):
            assert instance_id == "instance-1"
            return SimpleNamespace(owner_uid="owner")

    monkeypatch.setattr(router.bot_service, "get_item_for_run", fake_get_item_for_run)
    monkeypatch.setattr(router, "BotRepository", Repo)
    with pytest.raises(BotError) as denied:
        await router._require_collaboration_run_access(object(), user=user, run_id="run-1")
    assert denied.value.code == "bot_run_not_found"

    owner = SimpleNamespace(uid="owner")
    assert await router._require_collaboration_run_access(object(), user=owner, run_id="run-1") == (item, run)
    requester = SimpleNamespace(uid="runner")
    assert await router._require_collaboration_run_access(object(), user=requester, run_id="run-1") == (item, run)


@pytest.mark.asyncio
async def test_proposal_accept_route_forwards_full_confirmation_binding(monkeypatch):
    """接受接口把版本、摘要与强制规则完整交给服务层。"""
    router = _router()
    captured: dict[str, object] = {}

    async def fake_accept(db, **kwargs):
        captured.update({"db": db, **kwargs})
        return {"proposal": {"status": "ACCEPTED"}}

    monkeypatch.setattr(router, "_require_enabled", lambda: None)
    monkeypatch.setattr(router.bot_collaboration_service, "accept_proposal", fake_accept)
    db = object()
    result = await router.accept_proposal(
        proposal_id="proposal-1",
        payload={
            "request_id": "accept-route-1",
            "proposal_version": 2,
            "confirmation_digest": "a" * 64,
            "confirmed_rules": ["plane.report.submit.confirmation.v1"],
        },
        user=SimpleNamespace(uid="user-1"),
        db=db,
    )
    assert result == {"proposal": {"status": "ACCEPTED"}}
    assert captured["db"] is db
    assert captured["proposal_id"] == "proposal-1"
    assert captured["request_id"] == "accept-route-1"
    assert captured["proposal_version"] == 2
    assert captured["confirmation_digest"] == "a" * 64
    assert captured["confirmed_rules"] == ["plane.report.submit.confirmation.v1"]


@pytest.mark.asyncio
async def test_item_proposals_route_checks_item_access_before_listing(monkeypatch):
    """事项提案列表先通过事项可见性，再读取提案投影。"""
    router = _router()
    calls: list[str] = []

    async def denied_item(*_args, **_kwargs):
        calls.append("item_access")
        raise BotError("bot_item_not_found", "事项不存在或不可见")

    async def fake_list(*_args, **_kwargs):
        calls.append("list_proposals")
        return []

    monkeypatch.setattr(router, "_require_enabled", lambda: None)
    monkeypatch.setattr(router.bot_service, "get_item_for_user", denied_item)
    monkeypatch.setattr(router.bot_collaboration_service, "list_item_proposals", fake_list)
    with pytest.raises(BotError) as failure:
        await router.list_item_proposals(
            item_id="item-1",
            run_id=None,
            user=SimpleNamespace(uid="user-1"),
            db=object(),
        )
    assert failure.value.code == "bot_item_not_found"
    assert calls == ["item_access"]
