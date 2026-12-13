"""Plane 科研空间引用：访问判定、数据节点读取、课题目录与工具装配。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from yuxi.services import plane_data_reference_service as service
from yuxi.services.plane_auth_service import PlaneConfig, plane_web_base_url

BINDING = service.PlaneResearchSpaceBinding(plane_user_id="plane-u1", workspace_id="ws-1")
USER = SimpleNamespace(id=7, uid="u1")


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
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


def _install(monkeypatch, *, enabled=True, tree_enabled=True, bound=True, configured=True, responses=None):
    monkeypatch.setattr(
        service,
        "plane_config",
        SimpleNamespace(
            plane_data_reference_enabled=enabled,
            plane_workspace_tree_enabled=tree_enabled,
            plane_base_url="http://plane.test" if configured else "",
            plane_service_token="secret" if configured else "",
        ),
    )

    async def _binding(_db, _user):
        return BINDING if bound else None

    monkeypatch.setattr(service, "resolve_research_space_binding", _binding)
    client = FakeAsyncClient(responses or [])
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **_kwargs: client)
    return client


@pytest.mark.asyncio
async def test_reference_access_requires_flag_and_binding(monkeypatch):
    _install(monkeypatch, enabled=False)
    assert await service.resolve_plane_reference_access(None, USER) is False

    _install(monkeypatch, bound=False)
    assert await service.resolve_plane_reference_access(None, USER) is False

    _install(monkeypatch)
    assert await service.resolve_plane_reference_access(None, USER) is True

    # 课题目录复用常驻树：树开关关闭时不装配必然报错的工具。
    _install(monkeypatch, tree_enabled=False)
    assert await service.resolve_plane_reference_access(None, USER) is False


@pytest.mark.asyncio
async def test_read_data_node_sends_service_credentials(monkeypatch):
    client = _install(
        monkeypatch,
        responses=[
            FakeResponse(200, {"success": True, "data": {"content_state": "readable", "text": "a,b\n1,2", "node": {}}})
        ],
    )

    data = await service.read_data_node(None, USER, node_id="asset:11111111-1111-4111-8111-111111111111", max_chars=99)

    assert data["content_state"] == "readable" and "a,b" in data["text"]
    call = client.calls[0]
    assert call["url"].endswith("/synlora/data-nodes/asset:11111111-1111-4111-8111-111111111111/")
    assert call["params"] == {"max_chars": 99}
    assert call["headers"] == {"Authorization": "Bearer secret", "X-Plane-User-ID": "plane-u1"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response,status_code,code",
    [
        (FakeResponse(401), 503, "plane_service_unauthorized"),
        (FakeResponse(403), 403, "plane_permission_denied"),
        (FakeResponse(404, {"error_code": "research_data_node_not_found"}), 404, "plane_data_node_not_found"),
        (FakeResponse(404, {"error_code": "research_workspace_not_found"}), 404, "plane_workspace_missing"),
        (FakeResponse(400), 422, "plane_reference_invalid"),
        (
            FakeResponse(409, {"message": "研究文件仍在解析中。", "details": {"reason_code": "evidence_processing"}}),
            422,
            "plane_data_node_unreadable",
        ),
        (FakeResponse(503, {"message": "源文件不可用。"}), 502, "plane_data_unavailable"),
    ],
)
async def test_read_data_node_maps_plane_errors(monkeypatch, response, status_code, code):
    _install(monkeypatch, responses=[response])

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.read_data_node(None, USER, node_id="chain_upload:11111111-1111-4111-8111-111111111111")

    assert (exc.value.status_code, exc.value.code) == (status_code, code)


@pytest.mark.asyncio
async def test_read_data_node_rejects_bad_input_before_calling_plane(monkeypatch):
    client = _install(monkeypatch)

    with pytest.raises(service.PlaneDataReferenceError) as invalid:
        await service.read_data_node(None, USER, node_id="../../etc/passwd")
    assert invalid.value.status_code == 422

    _install(monkeypatch, bound=False)
    with pytest.raises(service.PlaneDataReferenceError) as unbound:
        await service.read_data_node(None, USER, node_id="asset:11111111-1111-4111-8111-111111111111")
    assert (unbound.value.status_code, unbound.value.code) == (404, "plane_binding_missing")

    _install(monkeypatch, configured=False)
    with pytest.raises(service.PlaneDataReferenceError) as unconfigured:
        await service.read_data_node(None, USER, node_id="asset:11111111-1111-4111-8111-111111111111")
    assert unconfigured.value.code == "plane_not_configured"
    assert client.calls == []


def _chain_id():
    return "22222222-2222-4222-8222-222222222222"


def _tree(*, shared_chain=False):
    chain = _chain_id()
    nodes = [
        {"node_id": "workspace:w", "type": "WORKSPACE", "label": "公共工作区", "children": [f"chain:{chain}"]},
        {
            "node_id": f"chain:{chain}",
            "type": "CHAIN",
            "label": "课题 A",
            "parent_id": "workspace:w",
            "children": ["stage:s1", "stage:s2", "asset:a1", "stage_material:m1", "experiment:e1"],
            "data": {"owner_name": "王同学", "status": "ACTIVE"},
        },
        {
            "node_id": "stage:s1",
            "type": "STAGE",
            "label": "文献调研",
            "parent_id": f"chain:{chain}",
            "children": [],
            "plane_object": {"id": "s1"},
            "data": {"stage_code": "LITERATURE_REVIEW", "sort_order": 1, "status": "APPROVED"},
        },
        {
            "node_id": "stage:s2",
            "type": "STAGE",
            "label": "开题",
            "parent_id": f"chain:{chain}",
            "children": [],
            "plane_object": {"id": "s2"},
            "data": {"stage_code": "OPENING", "sort_order": 6, "status": "NOT_STARTED"},
        },
        {
            "node_id": "asset:a1",
            "type": "ASSET",
            "label": "run.csv",
            "parent_id": f"chain:{chain}",
            "children": [],
            "data": {"readiness": "L2_READABLE", "size_bytes": 12},
        },
        {
            "node_id": "stage_material:m1",
            "type": "STAGE_MATERIAL",
            "label": "paper.pdf",
            "parent_id": f"chain:{chain}",
            "children": [],
            "data": {"stage_id": "s1", "readiness": "L2_READABLE"},
        },
        {
            "node_id": "experiment:e1",
            "type": "EXPERIMENT",
            "label": "实验 #1",
            "parent_id": f"chain:{chain}",
            "children": [],
        },
    ]
    return {"nodes": nodes}


def test_chain_catalog_lists_stages_materials_and_counts():
    catalog = service.build_chain_catalog(_tree(), _chain_id())

    assert catalog["chain"] == {"id": _chain_id(), "label": "课题 A", "owner_name": "王同学", "status": "ACTIVE"}
    assert [stage["code"] for stage in catalog["stages"]] == ["LITERATURE_REVIEW", "OPENING"]
    assert catalog["stages"][0]["material_count"] == 1 and catalog["stages"][1]["material_count"] == 0
    assert [item["node_id"] for item in catalog["data"]] == ["asset:a1", "stage_material:m1"]
    assert catalog["counts"] == {"data": 2, "experiment": 1, "reservation": 0}
    assert catalog["truncated"] is False


def test_chain_catalog_limits_to_one_stage():
    catalog = service.build_chain_catalog(_tree(), _chain_id(), "opening")

    assert catalog["stage"]["code"] == "OPENING" and catalog["data"] == []
    assert catalog["counts"] == {"data": 0, "experiment": 0, "reservation": 0}

    literature = service.build_chain_catalog(_tree(), _chain_id(), "literature_review")
    assert [item["node_id"] for item in literature["data"]] == ["stage_material:m1"]


def test_chain_catalog_hides_invisible_chain_and_survives_cycles():
    with pytest.raises(service.PlaneDataReferenceError) as hidden:
        service.build_chain_catalog(_tree(), "33333333-3333-4333-8333-333333333333")
    assert hidden.value.status_code == 404

    with pytest.raises(service.PlaneDataReferenceError) as missing_stage:
        service.build_chain_catalog(_tree(), _chain_id(), "NOPE")
    assert missing_stage.value.code == "plane_stage_not_found"

    cyclic = _tree()["nodes"][:2]
    cyclic[0]["children"] = [cyclic[1]["node_id"]]
    cyclic[1]["children"] = [cyclic[0]["node_id"], "missing"]
    catalog = service.build_chain_catalog({"nodes": cyclic}, _chain_id())
    assert catalog["data"] == [] and catalog["stages"] == []


@pytest.mark.asyncio
async def test_list_chain_data_uses_visible_tree(monkeypatch):
    _install(monkeypatch)
    calls = []

    async def _tree_service(_db, *, user, scope, depth):
        calls.append((user, scope, depth))
        return _tree()

    monkeypatch.setattr(service, "get_research_space_tree", _tree_service)

    catalog = await service.list_chain_data(None, USER, chain_id=_chain_id())

    assert catalog["chain"]["label"] == "课题 A"
    assert calls == [(USER, "group", 3)]

    with pytest.raises(service.PlaneDataReferenceError) as invalid:
        await service.list_chain_data(None, USER, chain_id="not-a-uuid")
    assert invalid.value.status_code == 422


@pytest.mark.asyncio
async def test_read_data_node_accepts_legacy_asset_id_references(monkeypatch):
    """旧引用只有 asset_id + version：拼成 asset_id:<uuid> 后仍能读取。"""
    client = _install(monkeypatch, responses=[FakeResponse(200, {"data": {"content_state": "readable", "text": "x"}})])

    data = await service.read_data_node(
        None, USER, node_id="asset_id:11111111-1111-4111-8111-111111111111", version="3"
    )

    assert data["text"] == "x"
    assert client.calls[0]["url"].endswith("/synlora/data-nodes/asset_id:11111111-1111-4111-8111-111111111111/")
    assert client.calls[0]["params"] == {"max_chars": 8000, "version": "3"}
    assert "asset_id:<uuid>" in service._ReadDataNodeArgs.model_fields["node_id"].description
    assert "asset_id 拼成 `asset_id:<uuid>`" in service.REFERENCE_RULES


@pytest.mark.asyncio
async def test_reference_tool_passes_version_through_to_plane(monkeypatch):
    """旧引用的版本必须经工具层传到 Plane，否则会按最新版本读取。"""
    client = _install(monkeypatch, responses=[FakeResponse(200, {"data": {"content_state": "readable", "text": "v2"}})])

    class _PresentUser:
        async def get_by_uid_with_db(self, _db, _uid):
            return USER

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(service, "UserRepository", _PresentUser)
    from yuxi.storage.postgres import manager as manager_module

    monkeypatch.setattr(manager_module.pg_manager, "get_async_session_context", lambda: _Session())
    tools = {tool.name: tool for tool in service.build_plane_reference_tools("u1")}

    result = json.loads(
        await tools["plane_read_data_node"].ainvoke(
            {"node_id": "asset_id:11111111-1111-4111-8111-111111111111", "version": "3"}
        )
    )

    assert result["text"] == "v2"
    assert client.calls[0]["params"] == {"max_chars": 8000, "version": "3"}


@pytest.mark.asyncio
async def test_list_chain_data_turns_tree_errors_into_reference_errors(monkeypatch):
    """树服务拒绝（未绑定、无权限、Plane 不可达）时交给模型稳定错误码，而不是异常。"""
    _install(monkeypatch)

    async def denied(*_args, **_kwargs):
        raise service.PlaneWorkspaceTreeError(403, "plane_permission_denied", "当前账号没有该科研空间的访问权限。")

    monkeypatch.setattr(service, "get_research_space_tree", denied)

    with pytest.raises(service.PlaneDataReferenceError) as exc:
        await service.list_chain_data(None, USER, chain_id=_chain_id())

    assert (exc.value.status_code, exc.value.code) == (403, "plane_permission_denied")


@pytest.mark.asyncio
async def test_reference_tools_return_json_and_stable_errors(monkeypatch):
    tools = {tool.name: tool for tool in service.build_plane_reference_tools("u1")}
    assert set(tools) == {"plane_read_data_node", "plane_list_chain_data"}
    assert set(tools["plane_read_data_node"].args) == {"node_id", "version", "max_chars"}

    class _MissingUser:
        async def get_by_uid_with_db(self, _db, _uid):
            return None

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(service, "UserRepository", _MissingUser)
    from yuxi.storage.postgres import manager as manager_module

    monkeypatch.setattr(manager_module.pg_manager, "get_async_session_context", lambda: _Session())

    result = json.loads(
        await tools["plane_read_data_node"].ainvoke({"node_id": "asset:11111111-1111-4111-8111-111111111111"})
    )

    assert result == {"ok": False, "error_code": "plane_user_missing", "message": "用户不存在。"}


@pytest.mark.asyncio
async def test_reference_tool_reports_unexpected_failures_without_interrupting(monkeypatch):
    """工具内部的意外异常也交还稳定错误码，不把异常或内部细节抛进对话。"""

    class _PresentUser:
        async def get_by_uid_with_db(self, _db, _uid):
            return USER

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(service, "UserRepository", _PresentUser)
    from yuxi.storage.postgres import manager as manager_module

    monkeypatch.setattr(manager_module.pg_manager, "get_async_session_context", lambda: _Session())

    async def broken(*_args, **_kwargs):
        raise RuntimeError("storage password is hunter2")

    monkeypatch.setattr(service, "read_data_node", broken)
    tools = {tool.name: tool for tool in service.build_plane_reference_tools("u1")}

    result = json.loads(
        await tools["plane_read_data_node"].ainvoke({"node_id": "asset:11111111-1111-4111-8111-111111111111"})
    )

    assert result["ok"] is False and result["error_code"] == "plane_reference_failed"
    assert "hunter2" not in json.dumps(result)


def test_plane_web_url_prefers_explicit_origin():
    assert plane_web_base_url(
        PlaneConfig(plane_web_url="http://web.test:3300/x/", plane_base_url="http://api.test")
    ) == ("http://web.test:3300")
    assert plane_web_base_url(PlaneConfig(plane_base_url="http://api.test:3300/api")) == "http://api.test:3300"
    assert plane_web_base_url(PlaneConfig()) == ""


def test_plane_session_rules_explain_reference_tokens(monkeypatch):
    """带 Plane 数据工具的会话由 MCP 侧解析引用：规则只描述已授权工具能做的读取。"""
    from yuxi.services import plane_context_service as context_service

    monkeypatch.setattr(context_service, "plane_config", SimpleNamespace(plane_data_agent_enabled=True))
    data_session = {"plane_mcp": {"allowed_tools": ["plane_get_data_asset", "plane_list_tasks"]}}
    catalogue_only = {"plane_mcp": {"allowed_tools": ["plane_get_workspace_tree", "plane_list_tasks"]}}
    plain_session = {"plane_mcp": {"allowed_tools": ["plane_list_tasks"]}}

    rules = context_service.data_rules_section(data_session)
    # 新引用格式、资产版本 ID 的取法与非资产节点的限制都要写清。
    assert "node=<类型>:<uuid>" in rules
    assert "取冒号后的 UUID 作为 asset_revision_id" in rules
    assert "不是资产版本 ID" in rules
    assert "数据产物节点" in rules
    # 没有授权的工具不出现在规则里，避免模型去调并不存在的工具。
    assert "plane_search_data" not in rules

    tree_rules = context_service.data_rules_section(catalogue_only)
    assert "plane_get_data_asset" not in tree_rules and "没有可读取 Plane 数据的工具" in tree_rules
    assert "plane_get_workspace_tree" in tree_rules
    assert context_service.data_rules_section(plain_session) == ""
