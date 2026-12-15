"""Plane 数据节点预览路由的 ASGI 接线测试。"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from httpx import ASGITransport, AsyncClient

from server.routers import plane_workspace_router
from server.utils.auth_middleware import get_current_user, get_db
from yuxi.services.plane_data_reference_service import PlaneDataReferenceError

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]


def _app():
    app = FastAPI()
    app.include_router(plane_workspace_router.plane_workspace, prefix="/api")
    return app


def _client(user):
    app = _app()
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_db] = lambda: None
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_preview_returns_text_json_with_safe_headers(monkeypatch):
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

    async with _client(SimpleNamespace(id=1, uid="u1")) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview?version=3"
        )

    assert response.status_code == 200, response.content
    assert response.json()["preview_type"] == "text"
    assert response.headers["x-yuxi-preview-filename"] == "run.csv"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_preview_streams_binary_response(monkeypatch):
    async def fake_preview(*_args, **_kwargs):
        return StreamingResponse(
            BytesIO(b"%PDF-1.4\n"),
            media_type="application/pdf",
            headers={"X-Yuxi-Preview-Type": "pdf"},
        )

    monkeypatch.setattr(plane_workspace_router, "read_data_node_preview", fake_preview)

    async with _client(SimpleNamespace(id=1, uid="u1")) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/chain_upload:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 200, response.content
    assert response.content == b"%PDF-1.4\n"
    assert response.headers["x-yuxi-preview-type"] == "pdf"
    assert response.headers["cache-control"] == "private, no-store"


async def test_preview_returns_archive_listing_json(monkeypatch):
    async def fake_preview(*_args, **_kwargs):
        return {
            "content": None,
            "preview_type": "archive",
            "supported": True,
            "message": "",
            "truncated": True,
            "limit": 500,
            "entries": [{"name": "run.csv", "size": 8, "is_dir": False}],
            "filename": "materials.zip",
        }

    monkeypatch.setattr(plane_workspace_router, "read_data_node_preview", fake_preview)

    async with _client(SimpleNamespace(id=1, uid="u1")) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 200, response.content
    payload = response.json()
    assert payload["preview_type"] == "archive"
    assert payload["entries"] == [{"name": "run.csv", "size": 8, "is_dir": False}]
    assert payload["truncated"] is True and payload["limit"] == 500
    assert payload["content"] is None
    assert response.headers["x-yuxi-preview-filename"] == "materials.zip"
    assert response.headers["cache-control"] == "private, no-store"


async def test_preview_maps_business_errors(monkeypatch):
    async def fake_preview(*_args, **_kwargs):
        raise PlaneDataReferenceError(404, "plane_data_node_not_found", "数据节点不存在或不在可见范围。")

    monkeypatch.setattr(plane_workspace_router, "read_data_node_preview", fake_preview)

    async with _client(SimpleNamespace(id=1, uid="u1")) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 404, response.content
    assert response.json()["detail"]["code"] == "plane_data_node_not_found"


async def test_preview_requires_login():
    async with _client(None) as client:
        response = await client.get(
            "/api/v1/plane/data-nodes/asset:11111111-1111-4111-8111-111111111111/preview"
        )

    assert response.status_code == 401
