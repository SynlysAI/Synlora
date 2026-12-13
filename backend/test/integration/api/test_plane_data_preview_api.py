"""通过真实 ASGI 应用验证 Plane 数据节点预览端点。"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.responses import StreamingResponse
from httpx import ASGITransport, AsyncClient

from server.main import app
from server.routers import plane_workspace_router
from server.utils.auth_middleware import get_current_user, get_db
from yuxi.services.plane_data_reference_service import PlaneDataReferenceError

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture
def clear_overrides():
    yield
    app.dependency_overrides.clear()


def _client(user):
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: None
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.usefixtures("clear_overrides")
async def test_preview_returns_text_json_with_safe_headers(monkeypatch):
    user = SimpleNamespace(id=1, uid="u1")

    async def fake_preview(_db, _user, *, node_id, version=None):
        assert node_id == "asset:11111111-1111-4111-8111-111111111111"
        assert version == 3
        return {
            "content": "a,b\n1,2\n",
            "preview_type": "text",
            "supported": True,
            "message": "",
            "truncated": False,
            "limit": None,
            "filename": "run.csv",
        }

    monkeypatch.setattr(plane_workspace_router, "read_data_node_preview", fake_preview)

    async with _client(user) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview?version=3"
        )

    assert response.status_code == 200, response.content
    assert response.json()["preview_type"] == "text"
    assert response.headers["x-yuxi-preview-filename"] == "run.csv"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.usefixtures("clear_overrides")
async def test_preview_streams_binary_response(monkeypatch):
    user = SimpleNamespace(id=1, uid="u1")

    async def fake_preview(*_args, **_kwargs):
        return StreamingResponse(
            BytesIO(b"%PDF-1.4\n"),
            media_type="application/pdf",
            headers={"X-Yuxi-Preview-Type": "pdf"},
        )

    monkeypatch.setattr(plane_workspace_router, "read_data_node_preview", fake_preview)

    async with _client(user) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/chain_upload:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 200, response.content
    assert response.content == b"%PDF-1.4\n"
    assert response.headers["x-yuxi-preview-type"] == "pdf"
    assert response.headers["cache-control"] == "private, no-store"


@pytest.mark.usefixtures("clear_overrides")
async def test_preview_maps_business_errors(monkeypatch):
    user = SimpleNamespace(id=1, uid="u1")

    async def fake_preview(*_args, **_kwargs):
        raise PlaneDataReferenceError(404, "plane_data_node_not_found", "数据节点不存在或不在可见范围。")

    monkeypatch.setattr(plane_workspace_router, "read_data_node_preview", fake_preview)

    async with _client(user) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 404, response.content
    assert response.json()["detail"]["code"] == "plane_data_node_not_found"


@pytest.mark.usefixtures("clear_overrides")
async def test_preview_requires_login():
    app.dependency_overrides[get_current_user] = lambda: None
    app.dependency_overrides[get_db] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 401
