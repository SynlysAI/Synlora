"""Plane 科研空间常驻入口的绑定解析、缓存、过期与失败分支。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yuxi.services import plane_research_space_service as service


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value


class FakeLinkRepository:
    def __init__(self, links):
        self.links = links

    async def list_for_synlora_user(self, _user_id):
        return list(self.links)


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeAsyncClient:
    def __init__(self, responses, **_kwargs):
        self.responses = list(responses)
        self.calls: list[dict] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, url, params=None, headers=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        return self.responses.pop(0)


def _install(monkeypatch, *, links=None, responses=None, enabled=True):
    monkeypatch.setattr(
        service,
        "plane_config",
        SimpleNamespace(
            plane_workspace_tree_enabled=enabled,
            plane_base_url="http://plane.test",
            plane_service_token="secret",
        ),
    )
    monkeypatch.setattr(service, "PlaneAccountLinkRepository", lambda _db: FakeLinkRepository(links or []))
    redis = FakeRedis()
    monkeypatch.setattr(service, "get_redis_client", lambda: _async(redis))
    client = FakeAsyncClient(responses or [])
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **_kwargs: client)
    return redis, client


def _async(value):
    class _Wrap:
        def __await__(self):
            if False:
                yield
            return value

    return _Wrap()


def _link(plane_user_id="p1", workspace_id="w1"):
    return SimpleNamespace(
        plane_user_id=plane_user_id,
        plane_workspace_id=workspace_id,
        updated_at=None,
        created_at=None,
    )


def _tree(version=7):
    return {
        "tree_version": version,
        "snapshot_id": "s1",
        "workspace_id": "w1",
        "nodes": [
            {
                "node_id": "workspace:w1",
                "type": "WORKSPACE",
                "label": "公共工作区",
                "plane_object": {"type": "WORKSPACE", "id": "w1"},
                "data": {"slug": "public"},
                "children": [],
            }
        ],
    }


@pytest.mark.asyncio
async def test_disabled_flag_returns_404(monkeypatch):
    _install(monkeypatch, enabled=False)
    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_research_space_tree(object(), user=SimpleNamespace(id=1, uid="u1"))
    assert exc.value.status_code == 404
    assert exc.value.code == "plane_workspace_tree_disabled"


@pytest.mark.asyncio
async def test_missing_binding_returns_404(monkeypatch):
    _install(monkeypatch, links=[])
    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_research_space_tree(object(), user=SimpleNamespace(id=1, uid="u1"))
    assert exc.value.status_code == 404
    assert exc.value.code == "plane_binding_missing"
    # 引导指向真正能解决绑定的操作，而不是误导性的「使用 OpenEVA 账号登录」。
    assert "个人设置" in exc.value.message
    assert "访问令牌" in exc.value.message
    assert "OpenEVA 账号登录" not in exc.value.message


@pytest.mark.asyncio
async def test_returns_tree_with_workspace_summary_and_cache(monkeypatch):
    responses = [FakeResponse(200, {"data": _tree()})]
    redis, client = _install(monkeypatch, links=[_link()], responses=responses)

    result = await service.get_research_space_tree(object(), user=SimpleNamespace(id=1, uid="u1"), scope="group")

    assert result["tree_version"] == 7
    assert result["scope"] == "group"
    assert result["stale"] is False
    assert result["workspace"] == {"id": "w1", "slug": "public", "name": "公共工作区"}
    assert client.calls[0]["headers"]["Authorization"] == "Bearer secret"
    assert client.calls[0]["headers"]["X-Plane-User-ID"] == "p1"
    assert client.calls[0]["params"] == {"scope": "group", "depth": 3}
    assert redis.store


@pytest.mark.asyncio
async def test_stale_version_retries_latest(monkeypatch):
    responses = [
        # 与 Plane 的真实信封一致：最新版本在 details 里，不在顶层。
        FakeResponse(409, {"error_code": "research_workspace_tree_stale", "details": {"latest_tree_version": 9}}),
        FakeResponse(200, {"data": _tree(version=9)}),
    ]
    _, client = _install(monkeypatch, links=[_link()], responses=responses)

    result = await service.get_research_space_tree(object(), user=SimpleNamespace(id=1, uid="u1"), tree_version=1)

    assert result["tree_version"] == 9
    assert result["stale"] is True
    # 重试直接带上 Plane 给的最新版本，而不是再发一次无版本请求。
    assert client.calls[1]["params"] == {"scope": "mine", "tree_version": 9, "depth": 3}


@pytest.mark.asyncio
async def test_plane_auth_failure_maps_to_503(monkeypatch):
    _install(monkeypatch, links=[_link()], responses=[FakeResponse(401, {"detail": "bad token"})])
    with pytest.raises(service.PlaneWorkspaceTreeError) as exc:
        await service.get_research_space_tree(object(), user=SimpleNamespace(id=1, uid="u1"))
    assert exc.value.status_code == 503
    assert exc.value.code == "plane_service_unauthorized"
