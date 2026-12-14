from types import SimpleNamespace

import pytest

from yuxi.services import workspace_service as svc

pytestmark = [pytest.mark.asyncio, pytest.mark.unit]


class _ProjectRepository:
    def __init__(self, _db):
        pass

    async def list_active_workdir_paths_for_user(self, uid: str) -> list[str]:
        assert uid == "user-1"
        return ["projects/client", "projects/session-1", "projects/group/nested", "outside"]


async def test_project_tree_shows_implicit_and_selectable_projects_and_hides_unbound_directories(monkeypatch):
    """每个会话的 implicit 目录与手动项目目录对本人可见，只有未绑定任何 Project 的目录被隐藏。"""

    monkeypatch.setattr(svc, "ProjectRepository", _ProjectRepository)
    entries = [
        {"path": "/projects/", "is_dir": True},
        {"path": "/projects/unbound/", "is_dir": True},
        {"path": "/projects/session-1/", "is_dir": True},
        {"path": "/projects/client/", "is_dir": True},
        {"path": "/projects/client/report.txt", "is_dir": False},
        {"path": "/projects/group/", "is_dir": True},
        {"path": "/projects/group/nested/", "is_dir": True},
        {"path": "/projects/orphan.txt", "is_dir": False},
        {"path": "/notes/", "is_dir": True},
    ]

    filtered = await svc._filter_project_tree_entries(
        entries,
        uid="user-1",
        db=SimpleNamespace(),
    )

    assert [entry["path"] for entry in filtered] == [
        "/projects/",
        "/projects/session-1/",
        "/projects/client/",
        "/projects/client/report.txt",
        "/projects/group/",
        "/projects/group/nested/",
        "/notes/",
    ]


async def test_selected_projects_root_exposes_its_complete_subtree(monkeypatch):
    class _RootProjectRepository:
        def __init__(self, _db):
            pass

        async def list_active_workdir_paths_for_user(self, _uid: str) -> list[str]:
            return ["projects"]

    monkeypatch.setattr(svc, "ProjectRepository", _RootProjectRepository)
    entries = [
        {"path": "/projects/unbound/", "is_dir": True},
        {"path": "/projects/unbound/report.txt", "is_dir": False},
    ]

    assert await svc._filter_project_tree_entries(
        entries,
        uid="user-1",
        db=SimpleNamespace(),
    ) == entries


async def test_tree_without_projects_descendants_does_not_query_projects(monkeypatch):
    class _UnexpectedRepository:
        def __init__(self, _db):
            raise AssertionError("普通 Workspace 目录不应读取 Project")

    monkeypatch.setattr(svc, "ProjectRepository", _UnexpectedRepository)
    entries = [{"path": "/notes/readme.md", "is_dir": False}]

    assert await svc._filter_project_tree_entries(
        entries,
        uid="user-1",
        db=SimpleNamespace(),
    ) == entries


async def test_project_picker_tree_keeps_unbound_project_directories(monkeypatch):
    """Project 选目录用途绕过展示投影，但仍复用 Workspace 文件边界。"""

    entries = [{"path": "/projects/unbound/", "name": "unbound", "is_dir": True}]
    monkeypatch.setattr(svc, "_workspace_backend", lambda _user: SimpleNamespace())
    monkeypatch.setattr(svc, "_list_workspace_directory", lambda *_args, **_kwargs: entries)

    result = await svc.list_workspace_tree(
        path="/projects",
        include_unbound_project_dirs=True,
        current_user=SimpleNamespace(uid="user-1"),
        db=SimpleNamespace(),
    )

    assert result == {"entries": entries}


class _SummaryProjectRepository:
    def __init__(self, _db):
        pass

    async def list_active_workdir_paths_for_user(self, _uid: str) -> list[str]:
        return ["projects/session-1", "projects/client", "projects/empty-project"]

    async def list_workdir_summaries_for_user(self, uid: str) -> dict[str, dict]:
        assert uid == "user-1"
        return {
            "projects/session-1": {
                "project_name": None,
                "title": "查询吴奇坤近期动态",
                "agent_name": "OpenEVA 助手",
                "thread_id": "thread-1",
                "conversation_count": 1,
                "conversation_updated_at": "2026-12-14T03:19:41+00:00",
            },
            "projects/client": {
                "project_name": "客户项目",
                "title": None,
                "agent_name": "default-chatbot",
                "thread_id": "thread-2",
                "conversation_count": 3,
                "conversation_updated_at": "2026-12-13T09:29:25+00:00",
            },
            "projects/empty-project": {
                "project_name": "空项目",
                "title": None,
                "agent_name": None,
                "thread_id": None,
                "conversation_count": 0,
                "conversation_updated_at": None,
            },
        }


def _entry(path: str) -> dict:
    return {"path": path, "name": path.rstrip("/").rsplit("/", 1)[-1], "is_dir": True, "size": 0, "modified_at": ""}


async def test_workspace_root_annotates_known_directories_only(monkeypatch):
    """根目录的 agents/projects/saved_artifacts 带说明，其他目录保持原样。"""

    entries = [_entry("/agents/"), _entry("/notes/"), _entry("/projects/"), _entry("/saved_artifacts/")]
    monkeypatch.setattr(svc, "ProjectRepository", _SummaryProjectRepository)
    monkeypatch.setattr(svc, "_workspace_backend", lambda _user: SimpleNamespace())
    monkeypatch.setattr(svc, "_list_workspace_directory", lambda *_args, **_kwargs: [dict(entry) for entry in entries])

    result = await svc.list_workspace_tree(
        path="/", current_user=SimpleNamespace(uid="user-1"), db=SimpleNamespace()
    )

    by_path = {entry["path"]: entry for entry in result["entries"]}
    assert by_path["/agents/"]["title"] == "智能体文件"
    assert "AGENTS.md" in by_path["/agents/"]["description"]
    assert by_path["/projects/"]["title"] == "对话产物"
    assert "对话" in by_path["/projects/"]["description"]
    assert by_path["/saved_artifacts/"]["title"] == "保存的产物"
    assert "主动保存" in by_path["/saved_artifacts/"]["description"]
    assert "title" not in by_path["/notes/"]


async def test_projects_listing_uses_latest_conversation_title_and_falls_back_to_project_name(monkeypatch):
    """/projects 下的对话目录以最近对话标题显示并附带说明，最近更新的排在前面，无对话的排在最后。"""

    entries = [
        _entry("/projects/client/"),
        _entry("/projects/empty-project/"),
        _entry("/projects/session-1/"),
        _entry("/projects/unbound/"),
    ]
    monkeypatch.setattr(svc, "ProjectRepository", _SummaryProjectRepository)
    monkeypatch.setattr(svc, "_workspace_backend", lambda _user: SimpleNamespace())
    monkeypatch.setattr(svc, "_list_workspace_directory", lambda *_args, **_kwargs: [dict(entry) for entry in entries])

    result = await svc.list_workspace_tree(
        path="/projects", current_user=SimpleNamespace(uid="user-1"), db=SimpleNamespace()
    )

    by_path = {entry["path"]: entry for entry in result["entries"]}
    assert [entry["path"] for entry in result["entries"]] == [
        "/projects/session-1/",
        "/projects/client/",
        "/projects/empty-project/",
    ]
    assert "/projects/unbound/" not in by_path
    assert by_path["/projects/session-1/"]["title"] == "查询吴奇坤近期动态"
    assert by_path["/projects/session-1/"]["description"] == "OpenEVA 助手 · 1 个对话"
    assert by_path["/projects/session-1/"]["thread_id"] == "thread-1"
    assert by_path["/projects/session-1/"]["conversation_count"] == 1
    assert by_path["/projects/session-1/"]["conversation_updated_at"] == "2026-12-14T03:19:41+00:00"
    assert by_path["/projects/client/"]["title"] == "客户项目"
    assert by_path["/projects/client/"]["conversation_count"] == 3
    assert by_path["/projects/empty-project/"]["title"] == "空项目"
    assert by_path["/projects/empty-project/"]["description"] == "尚无对话"


async def test_recursive_listing_skips_display_annotations(monkeypatch):
    """递归/搜索式列表保持纯文件元数据，不混入展示标题。"""

    class _UnexpectedRepository:
        def __init__(self, _db):
            raise AssertionError("recursive 列表不应读取 Project")

    backend = SimpleNamespace(search_authorized_tree=lambda *_args, **_kwargs: [{"path": "/agents/", "is_dir": True}])
    monkeypatch.setattr(svc, "ProjectRepository", _UnexpectedRepository)
    monkeypatch.setattr(svc, "_workspace_backend", lambda _user: backend)

    result = await svc.list_workspace_tree(
        path="/",
        recursive=True,
        current_user=SimpleNamespace(uid="user-1"),
        db=SimpleNamespace(),
    )

    assert result["entries"][0]["path"] == "/agents/"
    assert "title" not in result["entries"][0]


async def test_conversation_workdir_listing_labels_internal_directories(monkeypatch):
    """进入对话目录后，outputs 等约定目录沿用对话目录树的说明，普通文件保持原样。"""

    entries = [_entry("/projects/session-1/outputs/"), {**_entry("/projects/session-1/report.md"), "is_dir": False}]
    monkeypatch.setattr(svc, "ProjectRepository", _SummaryProjectRepository)
    monkeypatch.setattr(svc, "_workspace_backend", lambda _user: SimpleNamespace())
    monkeypatch.setattr(svc, "_list_workspace_directory", lambda *_args, **_kwargs: [dict(entry) for entry in entries])

    result = await svc.list_workspace_tree(
        path="/projects/session-1", current_user=SimpleNamespace(uid="user-1"), db=SimpleNamespace()
    )

    by_path = {entry["path"]: entry for entry in result["entries"]}
    assert by_path["/projects/session-1/outputs/"]["title"] == "对话自动产物"
    assert "title" not in by_path["/projects/session-1/report.md"]
