"""Plane 科研空间树服务的范围、缓存、过期与失败分支。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from yuxi.services import plane_workspace_tree_service as service


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value


class FakeConversation:
    def __init__(self, *, uid="u1", status="active", plane=None):
        self.uid = uid
        self.status = status
        self.extra_metadata = {"plane": plane or {}}


class FakeRepository:
    def __init__(self, conversation):
        self.conversation = conversation

    async def get_conversation_by_thread_id(self, thread_id):
        return self.conversation


class FakeClient:
    def __init__(self, *, tree, error=None, stale_error=None):
        self.tree = tree
        self.error = error
        self.stale_error = stale_error
        self.calls: list[dict] = []

    async def call_tool(self, name, arguments):
        self.calls.append(dict(arguments))
        if arguments.get("tree_version") is not None and self.stale_error is not None:
            raise self.stale_error
        if self.error is not None:
            raise self.error
        return json.dumps({"data": self.tree})


def _plane_meta(actor=None):
    return {
        "plane_meta": {"workspace": {"slug": "lab"}, "actor": actor or {}},
        "plane_mcp": {
            "url": "http://plane.test/api/mcp/",
            "allowed_tools": ["plane_get_workspace_tree"],
        },
        "research_context": {"target": {"workspace_slug": "lab"}},
    }


ISSUER = service._issuer_key({"url": "http://plane.test/api/mcp/"})


def _key(version, *, scope="mine", depth=3):
    return f"plane:tree:u1:{ISSUER}:lab:{scope}:{version}:{depth}"


def _install(monkeypatch, *, conversation, client, redis=None, enabled=True):
    monkeypatch.setattr(service, "plane_config", SimpleNamespace(plane_workspace_tree_enabled=enabled))
    monkeypatch.setattr(service, "ConversationRepository", lambda _db: FakeRepository(conversation))
    monkeypatch.setattr(service, "load_plane_mcp_token", lambda _thread_id: _async("pum_token"))
    monkeypatch.setattr(service, "PlaneUnifiedMcpClient", lambda **_kwargs: client)
    fake_redis = redis or FakeRedis()
    monkeypatch.setattr(service, "get_redis_client", lambda: _async(fake_redis))
    return fake_redis


def _async(value):
    class _Wrap:
        def __await__(self):
            if False:
                yield
            return value

    return _Wrap()


@pytest.mark.asyncio
async def test_default_scope_follows_plane_actor_flags():
    assert service.default_tree_scope({"actor": {"is_main_pi": True}}) == "group"
    assert service.default_tree_scope({"actor": {"is_research_admin": True}}) == "group"
    assert service.default_tree_scope({"actor": {"is_mentor": True}}) == "mentoring"
    assert service.default_tree_scope({"actor": {}}) == "mine"
    assert service.default_tree_scope(None) == "mine"


@pytest.mark.asyncio
async def test_returns_tree_and_caches_by_version(monkeypatch):
    tree = {"tree_version": 7, "snapshot_id": "s1", "nodes": []}
    client = FakeClient(tree=tree)
    redis = _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    result = await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine")

    assert result["tree_version"] == 7
    assert result["scope"] == "mine"
    assert result["stale"] is False
    assert client.calls == [
        {
            "workspace_slug": "lab",
            "scope": "mine",
            "depth": 3,
        }
    ]
    cached = json.loads(redis.store[_key(7)])
    assert cached["snapshot_id"] == "s1"
    assert _key("latest") in redis.store


@pytest.mark.asyncio
async def test_uses_cache_without_calling_plane(monkeypatch):
    client = FakeClient(tree={"tree_version": 7, "nodes": []})
    redis = FakeRedis()
    redis.store[_key(7)] = json.dumps(
        {"tree_version": 7, "nodes": [{"node_id": "chain:1"}], "scope": "mine", "stale": False}
    )
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client, redis=redis)

    result = await service.get_workspace_tree(
        object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine", tree_version=7
    )

    assert result["nodes"] == [{"node_id": "chain:1"}]
    assert client.calls == []


@pytest.mark.asyncio
async def test_rejects_thread_owned_by_another_user(monkeypatch):
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(
        monkeypatch,
        conversation=FakeConversation(uid="someone-else", plane=_plane_meta()),
        client=client,
    )

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"))

    assert exc.value.status_code == 404
    assert exc.value.code == "plane_thread_not_found"


@pytest.mark.asyncio
async def test_rejects_when_feature_disabled(monkeypatch):
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(
        monkeypatch,
        conversation=FakeConversation(plane=_plane_meta()),
        client=client,
        enabled=False,
    )

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"))

    assert exc.value.status_code == 404
    assert exc.value.code == "plane_workspace_tree_disabled"


@pytest.mark.asyncio
async def test_rejects_missing_plane_context(monkeypatch):
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(monkeypatch, conversation=FakeConversation(plane={}), client=client)

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"))

    assert exc.value.status_code == 409
    assert exc.value.code == "plane_context_missing"


@pytest.mark.asyncio
async def test_rejects_invalid_scope(monkeypatch):
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="everyone")

    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_rejects_missing_token(monkeypatch):
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)
    monkeypatch.setattr(service, "load_plane_mcp_token", lambda _thread_id: _async(""))

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"))

    assert exc.value.status_code == 409
    assert exc.value.code == "plane_token_expired"


@pytest.mark.asyncio
async def test_stale_version_refetches_latest_snapshot(monkeypatch):
    tree = {"tree_version": 8, "snapshot_id": "s8", "nodes": []}
    client = FakeClient(
        tree=tree,
        stale_error=service.PlaneMcpError(
            "Plane MCP 调用失败: stale",
            error={"code": "workspace_tree_stale", "data": {"details": {"latest_tree_version": 8}}},
        ),
    )
    redis = _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    result = await service.get_workspace_tree(
        object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine", tree_version=7
    )

    assert result["tree_version"] == 8
    assert result["stale"] is True
    assert [call.get("tree_version") for call in client.calls] == [7, None]
    assert _key(8) in redis.store
    assert _key("latest") in redis.store


@pytest.mark.asyncio
async def test_stale_version_with_plane_tool_error_envelope_refetches(monkeypatch):
    """统一 MCP 的工具级错误把码放在 error_code：必须按码识别，不依赖消息里的 stale 字样。"""
    stale = service.PlaneMcpError(
        "Plane MCP 工具 plane_get_workspace_tree 执行失败",
        error={
            "error_code": "workspace_tree_stale",
            "message": "Tree snapshot is outdated; request the latest one.",
            "latest_tree_version": 8,
        },
    )
    assert service._error_code(stale) == "workspace_tree_stale"
    client = FakeClient(tree={"tree_version": 8, "snapshot_id": "s8", "nodes": []}, stale_error=stale)
    redis = _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    result = await service.get_workspace_tree(
        object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine", tree_version=7
    )

    assert (result["tree_version"], result["stale"]) == (8, True)
    assert _key("latest") in redis.store


@pytest.mark.asyncio
async def test_non_stale_error_does_not_retry(monkeypatch):
    client = FakeClient(
        tree={"tree_version": 8, "nodes": []},
        error=service.PlaneMcpError("Plane MCP 调用失败: forbidden", error={"code": "scope_denied"}),
    )
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(
            object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine", tree_version=7
        )

    assert exc.value.status_code == 502
    assert exc.value.code == "plane_mcp_error"
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_stale_retry_does_not_cache_stale_flag(monkeypatch):
    """stale 是响应级语义，后续请求最新版本或刷新不应继续显示已过期。"""
    tree = {"tree_version": 8, "snapshot_id": "s8", "nodes": []}
    client = FakeClient(
        tree=tree,
        stale_error=service.PlaneMcpError(
            "Plane MCP 调用失败: stale",
            error={"code": "workspace_tree_stale", "data": {"details": {"latest_tree_version": 8}}},
        ),
    )
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)
    user = SimpleNamespace(uid="u1")

    first = await service.get_workspace_tree(object(), thread_id="t1", user=user, scope="mine", tree_version=7)
    assert first["stale"] is True

    latest = await service.get_workspace_tree(object(), thread_id="t1", user=user, scope="mine", tree_version=8)
    refreshed = await service.get_workspace_tree(object(), thread_id="t1", user=user, scope="mine")

    assert latest["stale"] is False
    assert refreshed["stale"] is False
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_stale_tool_error_without_structured_code_retries(monkeypatch):
    """Plane 以工具级 isError 文本返回 stale 时也必须重取最新快照。"""
    tree = {"tree_version": 8, "nodes": []}
    client = FakeClient(
        tree=tree,
        stale_error=service.PlaneMcpError(
            "Plane MCP 工具 plane_get_workspace_tree 执行失败: stale snapshot",
            error={"message": "stale snapshot"},
        ),
    )
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    result = await service.get_workspace_tree(
        object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine", tree_version=7
    )

    assert result["stale"] is True
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_refresh_bypasses_cache(monkeypatch):
    client = FakeClient(tree={"tree_version": 9, "nodes": []})
    redis = FakeRedis()
    redis.store[_key("latest")] = json.dumps({"tree_version": 1, "nodes": []})
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client, redis=redis)

    result = await service.get_workspace_tree(
        object(), thread_id="t1", user=SimpleNamespace(uid="u1"), scope="mine", refresh=True
    )

    assert result["tree_version"] == 9
    assert len(client.calls) == 1


@pytest.mark.asyncio
async def test_maps_plane_token_invalid_to_expired(monkeypatch):
    client = FakeClient(
        tree={"tree_version": 1, "nodes": []},
        error=service.PlaneMcpError("Plane MCP 凭证无效", error={"code": "plane_token_invalid"}),
    )
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"))

    assert exc.value.status_code == 409
    assert exc.value.code == "plane_token_expired"


@pytest.mark.asyncio
async def test_rejects_missing_tree_tool(monkeypatch):
    plane = _plane_meta()
    plane["plane_mcp"]["allowed_tools"] = ["plane_get_context"]
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(monkeypatch, conversation=FakeConversation(plane=plane), client=client)

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"))

    assert exc.value.status_code == 409
    assert exc.value.code == "plane_tool_unavailable"


@pytest.mark.asyncio
async def test_rejects_invalid_depth(monkeypatch):
    client = FakeClient(tree={"tree_version": 1, "nodes": []})
    _install(monkeypatch, conversation=FakeConversation(plane=_plane_meta()), client=client)

    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_workspace_tree(object(), thread_id="t1", user=SimpleNamespace(uid="u1"), depth=5)

    assert exc.value.status_code == 422
