"""Plane 科研空间数据节点预览：服务凭证、渲染与错误映射。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from yuxi.services import plane_data_reference_service as service
from yuxi.utils.filepreview import OfficePreviewConversionError

BINDING = service.PlaneResearchSpaceBinding(plane_user_id="plane-u1", workspace_id="ws-1")
USER = SimpleNamespace(id=7, uid="u1")
NODE = "asset:11111111-1111-4111-8111-111111111111"


class FakeResponse:
    def __init__(self, status_code, content=b"", payload=None, headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self._payload = payload if payload is not None else {}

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


def _install(monkeypatch, *, enabled=True, tree_enabled=True, bound=True, responses=None, render=None):
    monkeypatch.setattr(
        service,
        "plane_config",
        SimpleNamespace(
            plane_data_reference_enabled=enabled,
            plane_workspace_tree_enabled=tree_enabled,
            plane_base_url="http://plane.test",
            plane_service_token="secret",
        ),
    )

    async def _binding(_db, _user):
        return BINDING if bound else None

    monkeypatch.setattr(service, "resolve_research_space_binding", _binding)
    client = FakeAsyncClient(responses or [])
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **_kwargs: client)
    if render is not None:
        monkeypatch.setattr(service, "render_file_preview", render)
    return client


@pytest.mark.asyncio
async def test_read_data_node_preview_renders_text_and_uses_content_hash(monkeypatch):
    calls = []

    async def fake_render(filename, content, *, office_cache_key):
        calls.append((filename, content, office_cache_key))
        return {
            "content": "run,value\n1,2\n",
            "preview_type": "text",
            "supported": True,
            "message": "",
            "truncated": False,
            "limit": None,
        }

    client = _install(
        monkeypatch,
        responses=[
            FakeResponse(
                200,
                content=b"run,value\n1,2\n",
                headers={"x-plane-node-label": "run.csv", "x-plane-content-sha256": "abc123"},
            )
        ],
        render=fake_render,
    )

    result = await service.read_data_node_preview(None, USER, node_id=NODE, version=3)

    call = client.calls[0]
    assert call["url"].endswith(f"/synlora/data-nodes/{NODE}/content/")
    assert call["params"] == {"version": "3"}
    assert call["headers"] == {"Authorization": "Bearer secret", "X-Plane-User-ID": "plane-u1"}
    assert calls == [("run.csv", b"run,value\n1,2\n", f"plane:{NODE}:abc123")]
    assert result["filename"] == "run.csv"
    assert result["preview_type"] == "text"


@pytest.mark.asyncio
async def test_read_data_node_preview_requires_flags_and_binding(monkeypatch):
    _install(monkeypatch, enabled=False)
    with pytest.raises(service.PlaneDataReferenceError) as disabled:
        await service.read_data_node_preview(None, USER, node_id=NODE)
    assert (disabled.value.status_code, disabled.value.code) == (404, "plane_reference_disabled")

    _install(monkeypatch, bound=False)
    with pytest.raises(service.PlaneDataReferenceError) as unbound:
        await service.read_data_node_preview(None, USER, node_id=NODE)
    assert (unbound.value.status_code, unbound.value.code) == (404, "plane_binding_missing")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response,status_code,code",
    [
        (FakeResponse(404, payload={"error_code": "research_data_node_not_found"}), 404, "plane_data_node_not_found"),
        (FakeResponse(404), 503, "plane_preview_unavailable"),
        (FakeResponse(413), 413, "plane_data_node_too_large"),
        (FakeResponse(415), 422, "plane_data_node_unreadable"),
        (FakeResponse(503, payload={"message": "源文件不可用。"}), 502, "plane_data_unavailable"),
    ],
)
async def test_read_data_node_preview_maps_plane_errors(monkeypatch, response, status_code, code):
    _install(monkeypatch, responses=[response])

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.read_data_node_preview(None, USER, node_id=NODE)

    assert (exc.value.status_code, exc.value.code) == (status_code, code)


@pytest.mark.asyncio
async def test_read_data_node_preview_rejects_oversized_content(monkeypatch):
    assert service.PREVIEW_MAX_BYTES == 50 * 1024 * 1024
    monkeypatch.setattr(service, "PREVIEW_MAX_BYTES", 1024 * 1024)
    _install(monkeypatch, responses=[FakeResponse(200, content=b"x" * (2 * 1024 * 1024))])

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.read_data_node_preview(None, USER, node_id=NODE)

    assert (exc.value.status_code, exc.value.code) == (413, "plane_data_node_too_large")
    assert "50 MB" in exc.value.message


@pytest.mark.asyncio
async def test_read_data_node_preview_passes_plane_too_large_message(monkeypatch):
    """Plane 侧上限可能不同：优先透传其实际 message。"""
    _install(
        monkeypatch,
        responses=[FakeResponse(413, payload={"message": "文件超过 20 MB，无法在线预览。"})],
    )

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.read_data_node_preview(None, USER, node_id=NODE)

    assert (exc.value.status_code, exc.value.code) == (413, "plane_data_node_too_large")
    assert exc.value.message == "文件超过 20 MB，无法在线预览。"


@pytest.mark.asyncio
async def test_read_data_node_preview_maps_office_conversion_failure(monkeypatch):
    async def failing_render(*_args, **_kwargs):
        raise OfficePreviewConversionError("Office 文件转换 PDF 失败")

    _install(
        monkeypatch,
        responses=[FakeResponse(200, content=b"PK\x03\x04", headers={"x-plane-node-label": "report.docx"})],
        render=failing_render,
    )

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.read_data_node_preview(None, USER, node_id=NODE)

    assert (exc.value.status_code, exc.value.code) == (422, "plane_preview_unsupported")


@pytest.mark.asyncio
async def test_read_data_node_preview_maps_unexpected_render_failure(monkeypatch):
    async def failing_render(*_args, **_kwargs):
        raise RuntimeError("converter crashed")

    _install(
        monkeypatch,
        responses=[FakeResponse(200, content=b"abc", headers={"x-plane-node-label": "note.txt"})],
        render=failing_render,
    )

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.read_data_node_preview(None, USER, node_id=NODE)

    assert (exc.value.status_code, exc.value.code) == (503, "plane_preview_failed")


def test_reference_rules_require_reading_every_reference():
    assert "逐个读取每一个引用" in service.REFERENCE_RULES
