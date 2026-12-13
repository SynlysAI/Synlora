"""通过真实 ASGI 应用验证 Plane 科研空间常驻端点。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from server.main import app
from server.routers import plane_workspace_router
from server.utils.auth_middleware import get_current_user, get_db

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture
def clear_overrides():
    yield
    app.dependency_overrides.clear()


@pytest.mark.usefixtures("clear_overrides")
async def test_research_space_returns_tree_for_logged_in_user(monkeypatch):
    user = SimpleNamespace(id=1, uid="u1")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: None
    monkeypatch.setattr(
        plane_workspace_router,
        "get_research_space_tree",
        lambda *_args, **_kwargs: _async(
            {
                "tree_version": 3,
                "scope": "mine",
                "stale": False,
                "workspace": {"id": "w1", "slug": "public", "name": "公共工作区"},
                # Plane 给出的范围块必须原样到达前端：范围 tab 不在别处重新推断角色。
                "viewer": {
                    "scopes": [{"value": "mine", "label": "我的"}, {"value": "group", "label": "全组"}],
                    "default_scope": "group",
                },
                "nodes": [],
            }
        ),
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/plane/research-space?scope=mine")

    assert response.status_code == 200, response.content
    assert response.json()["workspace"]["slug"] == "public"
    assert response.json()["viewer"] == {
        "scopes": [{"value": "mine", "label": "我的"}, {"value": "group", "label": "全组"}],
        "default_scope": "group",
    }


@pytest.mark.usefixtures("clear_overrides")
async def test_research_space_requires_login():
    app.dependency_overrides[get_current_user] = lambda: None
    app.dependency_overrides[get_db] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/plane/research-space")

    assert response.status_code == 401


def _async(value):
    class _Wrap:
        def __await__(self):
            if False:
                yield
            return value

    return _Wrap()
