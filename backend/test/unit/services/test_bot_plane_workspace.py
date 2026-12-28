"""常驻 Bot 自动接入 Plane 工作区的纯用例测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from yuxi.services import bot_service
from yuxi.services.bot_errors import ERROR_STATUS, BotError


class _FakeDb:
    """只记录提交次数，避免单元测试连接数据库。"""

    def __init__(self):
        self.commits = 0

    async def commit(self):
        self.commits += 1


def _user(*, workspace_ids: list[str], role: str = "user") -> SimpleNamespace:
    return SimpleNamespace(
        id=1,
        uid="plane:user-1",
        role=role,
        plane_admin_workspace_id="",
        _workspace_ids=workspace_ids,
    )


def _link(workspace_id: str) -> SimpleNamespace:
    return SimpleNamespace(plane_workspace_id=workspace_id)


def _instance(
    *,
    owner_uid: str = "plane:user-1",
    plane_workspace_id: str | None = None,
    status: str = "ACTIVE",
    manifest_snapshot: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        bot_slug="plane-topic-patrol",
        visibility="personal",
        scope_key=f"user:{owner_uid}",
        owner_uid=owner_uid,
        status=status,
        manifest_snapshot=manifest_snapshot
        if manifest_snapshot is not None
        else {
            "capabilities": {
                "roles": ["research.topic_patrol"],
                "requires_tools": ["research.read"],
            }
        },
        manifest_revision="",
        notification_config={},
        plane_workspace_id=plane_workspace_id,
        plane_workspace_key=plane_workspace_id,
        plane_workspace_slug="public" if plane_workspace_id else "",
        plane_ask_scope="members" if plane_workspace_id else "",
        plane_ask_user_ids=[],
        pending_binding_since=None,
        revision=1,
        updated_at=None,
    )


@pytest.fixture
def plane_links(monkeypatch):
    """替换账户绑定仓储，按用户返回指定工作区。"""
    repository = SimpleNamespace()

    class _Repo:
        def __init__(self, db):
            del db

        async def list_for_synlora_user(self, user_id):
            del self, user_id
            return [_link(item) for item in repository.workspace_ids]

    monkeypatch.setattr(
        "yuxi.repositories.plane_account_link_repository.PlaneAccountLinkRepository",
        _Repo,
    )
    return repository


@pytest.fixture
def plane_workspace(monkeypatch):
    """替换 Plane 工作区解析，记录调用并返回固定 slug。"""
    calls: list[str] = []

    async def resolve_workspace(db, *, user, workspace_id):
        del db, user
        calls.append(workspace_id)
        return {
            "workspace_id": workspace_id,
            "workspace_slug": "public",
            "workspace_name": "公共工作区",
        }

    monkeypatch.setattr(bot_service.plane_bot_client, "resolve_workspace", resolve_workspace)
    return calls


async def test_resolve_default_workspace_requires_exactly_one_link(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4())]
    resolved = await bot_service.resolve_default_plane_workspace(_FakeDb(), user=_user(workspace_ids=[]))
    assert resolved == {
        "workspace_id": plane_links.workspace_ids[0],
        "workspace_slug": "public",
        "ask_scope": "members",
        "ask_user_ids": [],
    }
    assert plane_workspace == [plane_links.workspace_ids[0]]


async def test_resolve_default_workspace_skips_multiple_links(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    assert await bot_service.resolve_default_plane_workspace(_FakeDb(), user=_user(workspace_ids=[])) is None
    assert plane_workspace == []


async def test_resolve_default_workspace_survives_plane_outage(plane_links, monkeypatch):
    plane_links.workspace_ids = [str(uuid.uuid4())]

    async def resolve_workspace(db, *, user, workspace_id):
        del db, user, workspace_id
        raise BotError("plane_unavailable", "Plane 服务不可达")

    monkeypatch.setattr(bot_service.plane_bot_client, "resolve_workspace", resolve_workspace)
    assert await bot_service.resolve_default_plane_workspace(_FakeDb(), user=_user(workspace_ids=[])) is None


async def test_attach_workspace_binds_unbound_instance(plane_links, plane_workspace, monkeypatch):
    plane_links.workspace_ids = [str(uuid.uuid4())]
    bound: list[str] = []
    synced: list[str] = []

    class _Repo:
        def __init__(self, db):
            del db

        async def get_instance(self, instance_id, *, lock=False):
            del instance_id, lock
            return instance

        async def get_instance_by_scope(self, **kwargs):
            del kwargs
            return None

    instance = _instance()

    async def bind_instance_now(db, *, instance):
        del db
        bound.append(instance.id)
        instance.status = "ACTIVE"
        return True

    async def sync_instance_subscriptions(db, *, instance):
        del db
        synced.append(str(instance.id))

    monkeypatch.setattr(bot_service, "BotRepository", _Repo)
    monkeypatch.setattr(bot_service, "bind_instance_now", bind_instance_now)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", sync_instance_subscriptions)
    db = _FakeDb()
    updated = await bot_service.attach_plane_workspace(
        db,
        instance=instance,
        user=_user(workspace_ids=[]),
    )
    assert updated.plane_workspace_id == plane_links.workspace_ids[0]
    assert updated.plane_workspace_slug == "public"
    assert updated.status == "ACTIVE"
    assert db.commits == 1
    assert bound == [instance.id]
    assert synced == [str(instance.id)]


async def test_attach_workspace_preserves_paused_status(plane_links, plane_workspace, monkeypatch):
    plane_links.workspace_ids = [str(uuid.uuid4())]

    class _Repo:
        def __init__(self, db):
            del db

        async def get_instance(self, instance_id, *, lock=False):
            del instance_id, lock
            return instance

        async def get_instance_by_scope(self, **kwargs):
            del kwargs
            return None

    instance = _instance(status="PAUSED")

    async def bind_instance_now(db, *, instance):
        del db
        assert instance.status == "PAUSED"
        return True

    async def sync_instance_subscriptions(db, *, instance):
        del db, instance

    monkeypatch.setattr(bot_service, "BotRepository", _Repo)
    monkeypatch.setattr(bot_service, "bind_instance_now", bind_instance_now)
    monkeypatch.setattr(bot_service, "sync_instance_subscriptions", sync_instance_subscriptions)
    updated = await bot_service.attach_plane_workspace(
        _FakeDb(),
        instance=instance,
        user=_user(workspace_ids=[]),
    )
    assert updated.status == "PAUSED"
    assert updated.pending_binding_since is None


def test_bind_payload_workspace_only_syncs_metadata():
    """工作区绑定的快照同步不携带状态与提问范围等受保护字段。"""
    instance = _instance(plane_workspace_id=str(uuid.uuid4()), status="PAUSED")
    instance.visibility = "workspace"
    instance.manifest_revision = "rev-1"
    instance.notification_config = {"limits": {"daily_cap": 3}}
    payload = bot_service.bind_payload(instance)
    assert payload["visibility"] == "workspace"
    assert payload["manifest_revision"] == "rev-1"
    assert payload["notification"] == {"limits": {"daily_cap": 3}}
    assert "status" not in payload
    assert "ask_scope" not in payload
    assert "ask_user_ids" not in payload

    personal = _instance(plane_workspace_id=str(uuid.uuid4()), status="PAUSED")
    personal_payload = bot_service.bind_payload(personal)
    assert personal_payload["status"] == "PAUSED"
    assert personal_payload["ask_scope"] == "members"
    assert personal_payload["ask_user_ids"] == []


async def test_attach_workspace_requires_existing_plane_link(plane_links, plane_workspace):
    plane_links.workspace_ids = []
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=_instance(),
            user=_user(workspace_ids=[]),
        )
    assert failure.value.code == "bot_plane_binding_required"
    assert "尚未绑定" in failure.value.message


async def test_attach_workspace_rejects_admin_for_other_owner(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4())]
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=_instance(owner_uid="someone-else"),
            user=_user(workspace_ids=[], role="admin"),
        )
    assert failure.value.code == "bot_forbidden"


async def test_attach_workspace_rejects_bot_without_plane_capabilities(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4())]
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=_instance(manifest_snapshot={"surfaces": ["dispatch"]}),
            user=_user(workspace_ids=[]),
        )
    assert failure.value.code == "bot_invalid_request"


async def test_attach_workspace_conflict_returns_stable_error(plane_links, plane_workspace, monkeypatch):
    workspace_id = str(uuid.uuid4())
    plane_links.workspace_ids = [workspace_id]
    existing = SimpleNamespace(id=uuid.uuid4())
    instance = _instance()

    class _Repo:
        def __init__(self, db):
            del db

        async def get_instance(self, instance_id, *, lock=False):
            del instance_id, lock
            return instance

        async def get_instance_by_scope(self, **kwargs):
            assert kwargs["plane_workspace_key"] == workspace_id
            return existing

    monkeypatch.setattr(bot_service, "BotRepository", _Repo)
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=instance,
            user=_user(workspace_ids=[]),
        )
    assert failure.value.code == "bot_request_conflict"


async def test_attach_workspace_rejects_other_workspace(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4())]
    instance = _instance(plane_workspace_id=str(uuid.uuid4()))
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=instance,
            user=_user(workspace_ids=[]),
            workspace_id=str(uuid.uuid4()),
        )
    assert failure.value.code == "bot_workspace_conflict"
    assert plane_workspace == []


async def test_attach_workspace_requires_choice_for_multiple_links(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=_instance(),
            user=_user(workspace_ids=[]),
        )
    assert failure.value.code == "plane_workspace_required"
    assert plane_workspace == []


async def test_attach_workspace_rejects_non_owner(plane_links, plane_workspace):
    plane_links.workspace_ids = [str(uuid.uuid4())]
    with pytest.raises(BotError) as failure:
        await bot_service.attach_plane_workspace(
            _FakeDb(),
            instance=_instance(owner_uid="someone-else"),
            user=_user(workspace_ids=[]),
        )
    assert failure.value.code == "bot_forbidden"


def test_plane_errors_have_stable_http_status():
    assert ERROR_STATUS["bot_plane_binding_required"] == 409
    assert ERROR_STATUS["bot_plane_context_missing"] == 409
